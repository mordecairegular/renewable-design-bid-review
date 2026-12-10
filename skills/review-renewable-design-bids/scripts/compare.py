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
MIN_FRAGMENT = 12
INDEX_LIMIT = 160_000
SEED_LIMIT = 48
PARTIAL_LIMIT = 8
INLINE_COMMENT = re.compile(r"(?i)(?:comment\s+by\s+[^:\n]{1,160}[:：]|(?:^|[\t\r\n])[^\S\r\n]*批注(?:人|者|内容)?[^\S\r\n]*[：:])")
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def normal(s):
    # Keep punctuation, signs, digits, letter case and internal whitespace boundaries.
    return " ".join(unicodedata.normalize("NFC", s).split())


def docx(data, warnings):
    with zipfile.ZipFile(BytesIO(data)) as z:
        if z.namelist().count("word/document.xml") != 1:
            raise ValueError("DOCX 正文缺失或重复")
        if any(n.startswith("word/comments") for n in z.namelist()):
            warnings.append("存在批注部件，未提取批注内容")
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
                       ("moveFrom", "移出修订"), ("moveTo", "移入修订"),
                       ("vanish", "隐藏文字"), ("webHidden", "隐藏文字"),
                       ("pict", "图形"), ("fldChar", "域"), ("altChunk", "其他嵌入内容")]:
        if W + tag in tags:
            warnings.append("需回看原件：" + label)
    # Physical XML rows/cells, not a reconstruction of merged cells or layout.
    skip = {W+t for t in ("txbxContent", "pict", "drawing", "object", "del",
                          "moveFrom", "comment", "commentReference", "annotationRef")}
    def visible(node):
        # Ignore deleted, hidden and non-body annotations; never traverse a text box as body text.
        if node.tag in skip:
            return
        if node.tag == W+"r" and any(
                prop is not None and prop.get(W+"val","1").lower() not in ("false","0","off")
                for prop in (node.find(W+"rPr/"+W+t) for t in ("vanish","webHidden"))):
            return
        yield node
        for child in node:
            yield from visible(child)

    def para(p):
        return "".join(t.text or "" if t.tag == W+"t" else
                       "\t" if t.tag == W+"tab" else "\n" if t.tag in (W+"br",W+"cr")
                       else "" for t in visible(p))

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


class LineRangeError(ValueError):
    """A range that cannot be honored invalidates the manifest."""


def check_line_ranges(ranges, extension):
    if extension != ".txt":
        raise LineRangeError("line_ranges 仅支持 UTF-8 TXT")
    if not isinstance(ranges, list) or not ranges:
        raise LineRangeError("line_ranges 须为非空的起止行号数组")
    previous_end = 0
    for pair in ranges:
        if (not isinstance(pair, list) or len(pair) != 2
                or any(type(n) is not int for n in pair)):
            raise LineRangeError("每段须为两个整数，如 [3, 5]")
        start, end = pair
        if not previous_end < start <= end:
            raise LineRangeError("行号从 1 起，各段须升序且不得重叠")
        previous_end = end


def scoped_text(data, ranges, warnings):
    try:
        lines = data.decode("utf-8-sig").splitlines()
    except UnicodeDecodeError as exc:
        raise ValueError("TXT 不能按 UTF-8 解码") from exc
    last_line = ranges[-1][1]
    if last_line > len(lines):
        raise LineRangeError("line_ranges 超出 TXT 实际行数")
    # An inline note might continue into a selected line with no end marker.
    if any(INLINE_COMMENT.search(lines[i]) for i in range(last_line)):
        warnings.append("所选行或之前存在疑似内联批注，无法区分续行。请提供清洁正文")
        return
    for start, end in ranges:
        for n in range(start, end + 1):
            yield f"L{n}", lines[n - 1]


def check(manifest, root):
    for k in ("lot", "scope"):
        if not isinstance(manifest.get(k), str) or not manifest[k].strip():
            raise ValueError(f"须明确 {k}")
    bids = manifest.get("bids")
    base = manifest.get("baselines", [])
    if not isinstance(bids, list) or len(bids) < 2 or not isinstance(base, list):
        raise ValueError("至少需要两家投标人，baselines 应为数组")
    seen, files, physical, specs = set(), set(), set(), []
    for role, docs in [("bid", bids), ("baseline", base)]:
        for d in docs:
            key = "party" if role == "bid" else "id"
            keys = {key, "file"} | ({"version"} if role == "bid" else set())
            if not isinstance(d, dict) or set(d) - {"line_ranges"} != keys or any(
                    not isinstance(d[k], str) or not d[k].strip() for k in keys):
                raise ValueError(f"{role} 需要非空字段 {sorted(keys)}，TXT 可另填 line_ranges")
            name = "".join(normal(unicodedata.normalize("NFKC", d[key])).casefold().split())
            if not name or any(unicodedata.category(c) == "Cf" for c in name):
                raise ValueError("标识为空或含不可见格式字符")
            if name in seen:
                raise ValueError("标识重复。同一主体一次只对照一个版本")
            seen.add(name)
            rel = Path(d["file"])
            if "line_ranges" in d:
                check_line_ranges(d["line_ranges"], rel.suffix.lower())
            if rel.anchor or ".." in rel.parts or ":" in str(rel) or str(rel).startswith("\\"):
                raise ValueError("文件应为清单目录下的相对路径")
            path = (root / rel).resolve()
            if not path.is_relative_to(root) or path in files:
                raise ValueError("文件重复或超出清单目录")
            if path.is_file():
                stat = path.stat()
                ident = (stat.st_dev, stat.st_ino)
                if stat.st_ino and ident in physical:
                    raise ValueError("两个路径指向同一物理文件")
                if stat.st_ino:
                    physical.add(ident)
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
        if "line_ranges" in d:
            blocks = scoped_text(raw, d["line_ranges"], result["warnings"])
        else:
            result["sha256"] = hashlib.sha256(raw).hexdigest()
            blocks = extract(raw, path.suffix.lower(), result["warnings"])
        for loc, source in blocks:
            if INLINE_COMMENT.search(source):
                # Text exports can have multi-line review notes inline. The end is unknowable.
                groups.clear()
                result["blocks"] = 0
                result["warnings"].append("疑似内联批注，整份停用。请从原件另导出不含批注的正文")
                break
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
    except LineRangeError:
        raise
    except Exception as exc:
        result["warnings"].append(str(exc) if isinstance(exc, ValueError) else type(exc).__name__)
    long_count = sum(len(v) for k,v in groups.items() if len(k)>MAX_LEN)
    if long_count:
        result["warnings"].append(f"{long_count} 个块超过 {MAX_LEN} 字符，仅作整块相同比对，请分段核查近似和局部来源")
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


def unique_keys(items):
    obj = {}
    for name, value in items:
        if name in obj:
            raise ValueError("清单存在重复 JSON 键：" + name)
        obj[name] = value
    return obj


def fragment_finder(base, report):
    """Index literal seeds. Show one longest span per candidate baseline block."""
    from difflib import SequenceMatcher
    from functools import lru_cache
    index = defaultdict(list)
    warnings = report["fragment_warnings"]
    def warn(msg):
        if msg not in warnings:
            warnings.append(msg)
    count = 0
    for r, groups in base:
        for key in groups:
            if len(key) > MAX_LEN:
                warn("底本长块未参与局部匹配")
                continue
            seeds = dict.fromkeys(key[i:i+MIN_FRAGMENT] for i in range(len(key)-MIN_FRAGMENT+1))
            if count + len(seeds) > INDEX_LIMIT:
                warn("底本局部索引已截断，请拆分底本")
                continue
            count += len(seeds)
            for seed in seeds:
                if len(index[seed]) < SEED_LIMIT:
                    index[seed].append((r["id"], key, groups[key]))
                else:
                    warn("底本高频片段候选已截断")

    @lru_cache(maxsize=512)
    def find(key):
        if not index or len(key) < MIN_FRAGMENT:
            return []
        if len(key) > MAX_LEN:
            warn("待比长块未参与局部匹配")
            return []
        candidates = {}
        for i in range(len(key)-MIN_FRAGMENT+1):
            for bid, text, occ in index.get(key[i:i+MIN_FRAGMENT], ()):
                if key != text:
                    candidates[(bid,text)] = occ
            if len(candidates) > SEED_LIMIT:
                warn("单块局部底本检索已截断")
                break
        hits = []
        for (bid,text),occ in list(candidates.items())[:SEED_LIMIT]:
            a,b,n = SequenceMatcher(None,key,text,autojunk=False).find_longest_match()
            hits.append({"id": bid, "loc": occ[0]["loc"], "occurrence_count": len(occ),
                         "fragment": key[a:a+n], "bid_range": [a,a+n], "baseline_range": [b,b+n]})
        if len(hits) > PARTIAL_LIMIT:
            warn("单块局部底本展示已截断")
        return sorted(hits, key=lambda h: -len(h["fragment"]))[:PARTIAL_LIMIT]
    return find


def selected_pairs(requested, parties):
    if not isinstance(requested, list) or not requested:
        raise ValueError("pairs 须列出至少一组投标主体")
    seen = set()
    for pair in requested:
        if (not isinstance(pair, list) or len(pair) != 2
                or any(not isinstance(p, str) or p not in parties for p in pair)):
            raise ValueError("pairs 每项须列出两个与 bids.party 完全一致的标识")
        left, right = pair
        if left == right:
            raise ValueError("pairs 不接受同一主体自比")
        key = frozenset(pair)
        if key in seen:
            raise ValueError("pairs 存在重复或反向重复的组合")
        seen.add(key)
    return requested


def execute(manifest_path, output_path=None):
    root = manifest_path.resolve().parent
    m = json.loads(manifest_path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_keys)
    if not isinstance(m, dict) or set(m) - {"lot", "scope", "bids", "baselines", "pairs"}:
        raise ValueError("清单只接受 lot、scope、bids、baselines、pairs，脚本不会按关键词或页码裁剪")
    specs = check(m, root)
    inputs = {p for _,_,p in specs}
    if manifest_path.resolve() in inputs or (output_path is not None and output_path.resolve() in inputs):
        raise ValueError("清单和输出文件均不得与输入重名，包括尚未提供的文件")
    parties = [d["party"] for role, d, _ in specs if role == "bid"]
    if "pairs" in m:
        plan = selected_pairs(m["pairs"], set(parties))
        expected_pairs = len(plan)
        active = {name for pair in plan for name in pair}
    else:
        plan = combinations(parties, 2)
        expected_pairs = len(parties) * (len(parties) - 1) // 2
        active = set(parties)
    rows = [read_one(role, d, path) for role, d, path in specs
            if role == "baseline" or d["party"] in active]
    docs = [r for r, _ in rows]
    bids = {r["party"]: (r, g, grams(g)) for r, g in rows if r["role"] == "bid"}
    base = [(r, g) for r, g in rows if r["role"] == "baseline"]
    base_state = ("未提供" if not base else "未读" if not any(g for _,g in base)
                  else "部分提取" if any(r["state"] != "已提取文本" for r,g in base)
                  else "已提取文本")
    report = {"lot": m["lot"], "scope": m["scope"], "documents": docs,
              "baseline_state": base_state, "pairs": [], "fragment_warnings": [],
              "expected_pairs": expected_pairs,
              "method": {"near_min": NEAR_MIN, "near_max": MAX_LEN, "dice_min": DICE_MIN,
                         "near_cap_per_pair": MAX_NEAR, "blocks_per_doc": MAX_BLOCKS,
                         "fragment_min": MIN_FRAGMENT, "fragment_max": MAX_LEN,
                         "fragment_cap_per_side": PARTIAL_LIMIT},
              "limits": "仅为文本候选。未命中不能排除问题。底本分整块与局部命中，未标注不能证明原创，局部命中不能解释整段。图像、页眉页脚、版式、修订状态、跨行和语义均需另核。"}
    fragments = fragment_finder(base, report)
    def side(key, rows):
        return {"occurrences": rows[key],
                "baseline_fragments": fragments(key),
                "baseline_matches": [{"id": r["id"], "occurrences": g[key]}
                                     for r,g in base if key in g]}
    if "pairs" in m:
        report["pair_selection"] = "清单指定组合"
    for left, right in plan:
        ra, a, ga = bids[left]
        rb, b, gb = bids[right]
        pair = {"left": ra["party"], "right": rb["party"], "state": "不可比",
                "same_file_bytes": (None if "line_ranges" in ra or "line_ranges" in rb
                                    else bool(ra["sha256"] and ra["sha256"] == rb["sha256"])),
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
            pair["state"] = "部分比对"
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
        report = execute(args.manifest, args.out)
        output = json.dumps(report, ensure_ascii=False, indent=2)
        with args.out.open("x", encoding="utf-8") as f:
            f.write(output + "\n")
    except (OSError, ValueError, RuntimeError) as exc:
        cli.error(str(exc))
    print(f"已写入 {len(report['pairs'])} 组，基线{report['baseline_state']}。请查阅覆盖状态和原件。")
    if report["fragment_warnings"] or any(d["state"] != "已提取文本" for d in report["documents"]) or any(
            p["warnings"] for p in report["pairs"]):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
