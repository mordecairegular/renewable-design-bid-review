"""Read fixed, named OOXML metadata parts locally. Never infer the producing party."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import sys
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile
from zlib import error as CompressionError

ROOTS = {
    "cp": "http://schemas.openxmlformats.org/package/2006/metadata/core-properties",
    "dc": "http://purl.org/dc/elements/1.1/",
    "dcterms": "http://purl.org/dc/terms/",
    "ep": "http://schemas.openxmlformats.org/officeDocument/2006/extended-properties",
    "cust": "http://schemas.openxmlformats.org/officeDocument/2006/custom-properties",
    "vt": "http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes",
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "w15": "http://schemas.microsoft.com/office/word/2012/wordml",
}
PARTS = {
    "docProps/core.xml": "cp:coreProperties",
    "docProps/app.xml": "ep:Properties",
    "docProps/custom.xml": "cust:Properties",
    "word/settings.xml": "w:settings",
}
SIMPLE = {
    "docProps/core.xml": ("dc:creator", "cp:lastModifiedBy", "dcterms:created", "dcterms:modified"),
    "docProps/app.xml": ("ep:Template", "ep:Application", "ep:AppVersion"),
}
STANDARD_FMTID = "d5cdd505-2e9c-101b-9397-08002b2cf9ae"
GUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)
MAX_PACKAGE = 100 * 1024**2
MAX_XML = 2 * 1024**2


def qname(prefixed):
    prefix, local = prefixed.split(":")
    return f"{{{ROOTS[prefix]}}}{local}"


def canonical_guid(text):
    if text is None:
        return None
    value = text.removeprefix("{").removesuffix("}") if text.startswith("{") and text.endswith("}") else text
    return value.lower() if GUID.fullmatch(value) else None


def field(part, source, status, value=None):
    row = {"location": part + "#" + source, "status": status}
    if value is not None:
        row["value"] = value
    return row


def read_part(package, name, counts):
    if counts[name] == 0:
        return None, "part_missing_at_path"
    if counts[name] != 1:
        return None, "duplicate_part"
    info = package.getinfo(name)
    if info.file_size > MAX_XML:
        return None, "part_too_large"
    try:
        raw = package.read(info)
        if b"\x00" in raw or re.search(br"<!\s*(DOCTYPE|ENTITY)", raw, re.I):
            return None, "unsupported_xml"
        root = ET.fromstring(raw)
    except (BadZipFile, CompressionError, EOFError, OSError, RuntimeError, NotImplementedError, ET.ParseError, ValueError, LookupError):
        return None, "unreadable_part"
    if root.tag != qname(PARTS[name]):
        return None, "unsupported_root"
    return root, "read"


def scalar(root, part, tag, part_state, *, reveal=True, guid_attribute=None):
    location = tag if not guid_attribute else tag + "/@" + guid_attribute
    if root is None:
        return field(part, location, part_state)
    elements = root.findall(qname(tag))
    if len(elements) != 1:
        return field(part, location, "duplicate_field" if elements else "field_missing")
    node = elements[0]
    if len(node):
        return field(part, location, "unsupported_value_type")
    value = node.get(qname(guid_attribute)) if guid_attribute else node.text
    if not value or not value.strip():
        return field(part, location, "empty")
    if not reveal:
        return field(part, location, "withheld")
    if guid_attribute:
        value = canonical_guid(value)
        if value is None:
            return field(part, location, "not_guid")
    if tag == "ep:Template" and any(ch in value for ch in ("/", "\\", ":")):
        return field(part, location, "withheld_path")
    return field(part, location, "observed", value)


def custom_fields(root, part, part_status, selected_names):
    rows = []
    props = root.findall(qname("cust:property")) if root is not None else []
    names = Counter(prop.get("name") for prop in props)
    if not props:
        rows.append(field(part, "cust:property", "no_properties" if root is not None else part_status))
    for index, prop in enumerate(props, 1):
        source = f"cust:property[{index}]"
        for attr in ("name", "fmtid", "pid"):
            value = prop.get(attr)
            row = field(part, source + "/@" + attr, "observed" if value else "missing_attribute", value or None)
            if attr == "fmtid" and canonical_guid(value) == STANDARD_FMTID:
                row["meaning"] = "standard_property_set_format_id"
            rows.append(row)
        prop_name = prop.get("name")
        if prop_name not in selected_names:
            continue
        node = prop[0] if len(prop) == 1 else None
        is_string = node is not None and node.tag in {qname("vt:lpwstr"), qname("vt:lpstr"), qname("vt:bstr")}
        if names[prop_name] != 1:
            status, value = "duplicate_property_name", None
        elif not is_string or len(node):
            status, value = "unsupported_value_type", None
        else:
            value = canonical_guid(node.text)
            status = "observed" if value else "not_guid"
        location = source + ("/vt:" + node.tag.rsplit("}", 1)[-1] if is_string else "/value")
        row = field(part, location, status, value)
        row["selected_property"] = prop_name
        rows.append(row)
    for name in sorted(selected_names - names.keys()):
        row = field(part, "cust:property/value", "field_missing" if root is not None else part_status)
        row["selected_property"] = name
        rows.append(row)
    return rows


def inspect(path, alias, names, authors=False, document_id=False):
    report = {"file": alias, "package_status": "read", "parts": {}, "fields": []}
    try:
        if path.suffix.lower() != ".docx":
            raise ValueError("unsupported_extension")
        if path.stat().st_size > MAX_PACKAGE:
            raise ValueError("package_too_large")
        with ZipFile(path) as package:
            counts = Counter(package.namelist())
            if sum(counts.values()) > 10000 or counts["word/document.xml"] != 1:
                raise ValueError("unsupported_package_layout")
            for part in PARTS:
                if part == "word/settings.xml" and not document_id:
                    continue
                root, status = read_part(package, part, counts)
                report["parts"][part] = status
                if part == "docProps/custom.xml":
                    rows = custom_fields(root, part, status, names)
                elif part == "word/settings.xml":
                    rows = [scalar(root, part, "w15:docId", status, guid_attribute="w15:val")]
                else:
                    rows = [scalar(root, part, tag, status,
                                   reveal=authors or tag not in ("dc:creator", "cp:lastModifiedBy"))
                            for tag in SIMPLE[part]]
                report["fields"].extend(rows)
    except ValueError as error:
        report["package_status"] = str(error)
    except (OSError, BadZipFile, RuntimeError, NotImplementedError):
        report["package_status"] = "unreadable_package"
    return report


def compare_fields(files):
    grouped = defaultdict(list)
    for doc in files:
        for row in doc["fields"]:
            if row["status"] != "observed":
                continue
            key = row.get("selected_property")
            loc = row["location"]
            if key is not None:
                kind = "named_custom_guid"
            elif loc.startswith("docProps/custom.xml#"):
                # A format ID, numeric pid or property name describes the property, not its value.
                continue
            else:
                kind, key = "field", loc
            grouped[(kind, key, row["value"])].append({"file": doc["file"], "location": loc})
    return [{"kind": kind, "field": key, "occurrences": hits}
            for (kind, key, _), hits in grouped.items() if len({entry["file"] for entry in hits}) > 1]


def main(argv=None):
    parser = argparse.ArgumentParser(description="仅对获准读取整包属性的 DOCX 使用。输出以输入次序标识 D1、D2 等。")
    parser.add_argument("documents", nargs="+", type=Path)
    parser.add_argument("--custom-guid", action="append", default=[], metavar="NAME",
                        help="只展示该名称自定义属性中完整 GUID 的文本值，可重复。")
    parser.add_argument("--document-id", action="store_true", help="另读取 settings.xml 中的 w15:docId/@w15:val。")
    parser.add_argument("--show-authors", action="store_true", help="有单独授权时才输出创建、修改账户字段的原值。")
    args = parser.parse_args(argv)
    if len(args.documents) < 2:
        parser.error("至少提供两个 DOCX。")
    if len({path.resolve() for path in args.documents}) != len(args.documents):
        parser.error("同一路径重复输入，请按实际文件列一次。")
    docs = [inspect(path, f"D{idx}", set(args.custom_guid), args.show_authors, args.document_id)
            for idx, path in enumerate(args.documents, 1)]
    result = {"documents": docs, "same_observed_fields": compare_fields(docs)}
    sys.stdout.buffer.write((json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    return 0 if all(doc["package_status"] == "read" for doc in docs) else 1


if __name__ == "__main__":
    raise SystemExit(main())
