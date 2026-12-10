"""Export explicit body ranges for compare.py. No raw Word input here."""
import argparse
import json
import sys
from pathlib import Path
from blind import check, digest, write_new


def excerpt(work, ranges, target):
    m = check(work)
    selected = set()
    for spec in ranges:
        ends = spec.split("-")
        if len(ends) not in (1,2) or not all(x.isdecimal() for x in ends):
            raise ValueError("范围须为正整数或起止段号，如 12-15")
        start, end = int(ends[0]), int(ends[-1])
        if not m["range"][0] <= start <= end <= m["range"][1]:
            raise ValueError("超出已导出的段号范围")
        selected.update(range(start,end+1))
    lines, mapping = [],[]
    with (work/"body.jsonl").open(encoding="utf-8") as f:
        for line in f:
            x=json.loads(line)
            if x["p"] not in selected or not x["text"].strip():
                continue
            lines.append(" ".join(x["text"].splitlines()))
            mapping.append({"line":len(lines), "p":x["p"], "cell":x.get("cell")})
    if not lines or len(lines)>1200:
        raise ValueError("请选择 1 至 1200 个非空段落，必要时按专业拆分")
    if target.suffix.lower()!=".txt" or target.with_suffix(".map.json").exists():
        raise ValueError("请使用全新的 .txt 文件名并保留同名映射")
    with target.open("x",encoding="utf-8",newline="\n") as f:
        f.write("\n".join(lines)+"\n")
    write_new(target.with_suffix(".map.json"),{"sha256":m["sha256"],"ranges":ranges,
              "excerpt_sha256":digest(target),"mapping":mapping})
    return len(lines)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work",type=Path)
    parser.add_argument("target",type=Path)
    parser.add_argument("ranges",nargs="+")
    a=parser.parse_args()
    try:
        print(excerpt(a.work, a.ranges, a.target))
    except (ValueError,OSError,KeyError) as e:
        parser.error(str(e))
