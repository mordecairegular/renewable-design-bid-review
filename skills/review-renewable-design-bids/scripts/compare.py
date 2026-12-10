"""Local, explicitly scoped evidence retrieval. No network, verdict or recursive file discovery."""
from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
from io import BytesIO
from itertools import combinations
import json
from pathlib import Path
import re
import sys
import unicodedata
import xml.etree.ElementTree as ET
import zipfile

MAX_BYTES = 25 * 1024 * 1024
MAX_BLOCKS = 1200
MAX_LEN = 2000
NEAR_MIN = 12
DICE_MIN = 0.65
MAX_NEAR = 250
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def normal(s):
    # Keep punctuation, signs, digits, letter case and internal whitespace boundaries.
    return " ".join(unicodedata.normalize("NFC", s).split())


def docx(data, warnings):
    with zipfile.ZipFile(BytesIO(data)) as z:
        info = z.getinfo("word/document.xml")
        if info.file_size > MAX_BYTES or len(z.infolist()) > 4096:
            raise ValueError("DOCX XML 或包内文件数量超过限制")
        raw = z.read(info)
    if b"\x00" in raw or re.search(br"<!\s*(DOCTYPE|ENTITY)", raw, re.I):
        raise ValueError("不支持此 XML 编码或声明")
    body = ET.fromstring(raw).find(W + "body")
    if body is None:
        raise ValueError("未读到 DOCX 正文")
    tags = {e.tag for e in body.iter()}
    for tag, label in [("ins", "修订"), ("del", "修订"), ("txbxContent", "文本框"),
                       ("drawing", "图形"), ("object", "嵌入对象"), ("sdt", "内容控件"),
                       ("fldChar", "域"), ("altChunk", "其他嵌入内容")]:
        if W + tag in tags:
            warnings.append("需回看原件：" + label)
    # Physical XML rows/cells, not a reconstruction of merged cells or layout.
    def para(p):
        return "".join(t.text or "" if t.tag == W+"t" else
                       "\t" if t.tag == W+"tab" else "\n" if t.tag in (W+"br",W+"cr")
                       else "" for t in p.iter())

    def walk(parent, prefix):
        n = t = 0
        for e in parent:
            if e.tag == W+"p":
                n += 1
                yield prefix + f"P{n}", para(e)
            elif e.tag == W+"tbl":
                t += 1
                for r, row in enumerate(e.findall(W+"tr"), 1):
                    for c, cell in enumerate(row.findall(W+"tc"), 1):
                        yield from walk(cell, f"{prefix}T{t}/R{r}/C{c}/")
    yield from walk(body, "")


def extract(data, ext, warnings):
    if ext in {".txt", ".md"}:
        for n, line in enumerate(data.decode("utf-8-sig").splitlines(), 1):
            yield f"L{n}", line
    elif ext == ".docx":
        yield from docx(data, warnings)
    elif ext == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError as exc:
            raise ValueError("未安装可选依赖 pypdf") from exc
        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted:
            raise ValueError("加密 PDF 未读")
        for n, page in enumerate(reader.pages, 1):
            try:
                s = page.extract_text() or ""
            except Exception as exc:
                warnings.append(f"PDF 第{n}页提取失败：{type(exc).__name__}")
                continue
            if not normal(s):
                warnings.append(f"PDF 第{n}页无可用文字层")
            for j, line in enumerate(s.splitlines(), 1):
                yield f"p{n}/L{j}", line
    else:
        raise ValueError("仅支持 UTF-8 TXT/MD、DOCX 和文本 PDF")


def check(manifest, root):
    for k in ("lot", "scope"):
        if not isinstance(manifest.get(k), str) or not manifest[k].strip():
            raise ValueError(f"须明确 {k}")
    bids = manifest.get("bids")
    base = manifest.get("baselines", [])
    if not isinstance(bids, list) or len(bids) < 2 or not isinstance(base, list):
        raise ValueError("至少需要两家投标人，baselines 应为数组")
    seen, files, specs = set(), set(), []
    for role, docs in [("bid", bids), ("baseline", base)]:
        for d in docs:
            key = "party" if role == "bid" else "id"
            keys = {key, "file"} | ({"version"} if role == "bid" else set())
            if not isinstance(d, dict) or set(d) != keys or any(
                    not isinstance(d[k], str) or not d[k].strip() for k in keys):
                raise ValueError(f"{role} 只接受非空字段 {sorted(keys)}，请将所选范围另存为摘录")
            name = unicodedata.normalize("NFKC", d[key]).casefold().strip()
            if name in seen:
                raise ValueError("标识重复。同一主体一次只对照一个版本")
            seen.add(name)
            rel = Path(d["file"])
            if rel.anchor or ".." in rel.parts or ":" in str(rel) or str(rel).startswith("\\"):
                raise ValueError("文件应为清单目录下的相对路径")
            path = (root / rel).resolve()
            if not path.is_relative_to(root) or path in files:
                raise ValueError("文件重复或超出清单目录")
            files.add(path)
            specs.append((role, d, path))
    return specs


def read_one(role, d, path):
    result = {"role": role, **d, "sha256": None, "state": "未读", "warnings": [], "blocks": 0}
    groups = defaultdict(list)
    try:
        if not path.is_file():
            raise ValueError("文件缺失或非普通文件")
        with path.open("rb") as fp:
            raw = fp.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("文件超过 25 MiB，请缩小范围")
        result["sha256"] = hashlib.sha256(raw).hexdigest()
        for loc, source in extract(raw, path.suffix.lower(), result["warnings"]):
            key = normal(source)
            if not key:
                continue
            if result["blocks"] >= MAX_BLOCKS:
                result["warnings"].append("超过单份块数上限，后续内容未比对")
                break
            groups[key].append({"loc": loc, "text": source})
            result["blocks"] += 1
        if not groups:
            result["warnings"].append("无可比较文本")
    except Exception as exc:
        result["warnings"].append(str(exc) if isinstance(exc, ValueError) else type(exc).__name__)
    result["warnings"] = list(dict.fromkeys(result["warnings"]))
    if groups:
        result["state"] = "部分提取" if result["warnings"] else "已提取文本"
    return result, groups


def grams(groups):
    return {k: {k[i:i+3] for i in range(len(k)-2)} for k in groups if NEAR_MIN <= len(k) <= MAX_LEN}


def similar(left, right):
    # Inverted index avoids comparing unrelated blocks. All matches above the
    # threshold are counted, but only the highest-scoring MAX_NEAR are shown.
    import heapq
    index = defaultdict(list)
    for b, tri in right.items():
        for g in tri:
            index[g].append(b)
    heap, count = [], 0
    for a, tri in left.items():
        hits = defaultdict(int)
        for g in tri:
            for b in index.get(g, ()):
                hits[b] += 1
        for b, n in hits.items():
            if a == b:
                continue
            score = 2 * n / (len(tri) + len(right[b]))
            if score >= DICE_MIN:
                count += 1
                heapq.heappush(heap, (score, a, b))
                if len(heap) > MAX_NEAR:
                    heapq.heappop(heap)
    return sorted(heap, reverse=True), count


def execute(manifest_path):
    root = manifest_path.resolve().parent
    m = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    if not isinstance(m, dict) or set(m) - {"lot", "scope", "bids", "baselines"}:
        raise ValueError("清单只接受 lot、scope、bids、baselines，脚本不会按关键词或页码裁剪")
    rows = [read_one(*spec) for spec in check(m, root)]
    docs = [r for r, _ in rows]
    bids = [(r, g, grams(g)) for r, g in rows if r["role"] == "bid"]
    base = [(r, g) for r, g in rows if r["role"] == "baseline"]
    base_state = ("未提供" if not base else "未读" if not any(g for _,g in base)
                  else "部分提取" if any(r["state"] != "已提取文本" for r,g in base)
                  else "已提取文本")
    report = {"lot": m["lot"], "scope": m["scope"], "documents": docs,
              "baseline_state": base_state, "pairs": [],
              "method": {"near_min": NEAR_MIN, "near_max": MAX_LEN, "dice_min": DICE_MIN,
                         "near_cap_per_pair": MAX_NEAR, "blocks_per_doc": MAX_BLOCKS},
              "limits": "仅为文本候选。未命中不能排除问题。基线仅标注完整块规范化相同，未标注不能证明原创。图像、页眉页脚、版式、修订状态、跨行和语义均需另核。"}
    def side(key, rows):
        return {"occurrences": rows[key],
                "baseline_matches": [{"id": r["id"], "occurrences": g[key]}
                                     for r,g in base if key in g]}
    for (ra,a,ga),(rb,b,gb) in combinations(bids, 2):
        pair = {"left": ra["party"], "right": rb["party"], "state": "不可比",
                "same_file_bytes": bool(ra["sha256"] and ra["sha256"] == rb["sha256"]),
                "matches": [], "warnings": [], "near_count": None}
        report["pairs"].append(pair)
        if not a or not b:
            pair["warnings"].append("至少一方无可比较文本")
            continue
        pair["state"] = "已比对提取文本"
        if ra["state"] != "已提取文本" or rb["state"] != "已提取文本":
            pair["state"] = "部分比对"
        if pair["same_file_bytes"]:
            pair["warnings"].append("文件字节相同，先核是否重复归档或主体映射错误")
        for k in sorted(a.keys() & b.keys()):
            pair["matches"].append({"type": "normalized_equal", "left": side(k,a), "right": side(k,b)})
        near, count = similar(ga,gb)
        pair["near_count"] = count
        if count > len(near):
            pair["warnings"].append("近似项输出已截断，请缩小范围")
        for score, x, y in near:
            pair["matches"].append({"type": "near", "dice": round(score, 5),
                                    "left": side(x,a), "right": side(y,b)})
    return report


def main():
    cli = argparse.ArgumentParser(description="只比对清单列明的独立摘录，默认不覆盖已有结果")
    cli.add_argument("manifest", type=Path)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    try:
        report = execute(args.manifest)
        output = json.dumps(report, ensure_ascii=False, indent=2)
        with args.out.open("x", encoding="utf-8") as f:
            f.write(output + "\n")
    except (OSError, ValueError, RuntimeError) as exc:
        cli.error(str(exc))
    print(f"已写入 {len(report['pairs'])} 组，基线{report['baseline_state']}。请查阅覆盖状态和原件。")
    if any(d["state"] != "已提取文本" for d in report["documents"]) or any(
            p["warnings"] for p in report["pairs"]):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
