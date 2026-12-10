"""Index selected review topics in the authorized body. No comment or source access."""
import argparse
import json
from pathlib import Path
import re
import blind

RULES = {
    "scope": ("供货与计列范围", r"甲供|乙供|业主(?:另行|自行|负责|提供|采购)|利旧|成套(?:供货|提供|配套|供给)|随(?:主机|设备)|不计入|另(?:册|卷|行计)|已含|暂不计|分摊|计入[^\n。]{0,15}费用"),
    "water": ("水文与防洪适用范围", r"洪水|山洪|防洪|洪涝|融雪|水系|径流|汇水|无山体|冲沟|截洪|内涝|积水|行洪"),
    "meter": ("计量和结算术语", r"上网(?:发)?电(?:量|价)|下网电(?:量|价)|直供|自发自用|离网|不反送|关口|结算电(?:量|价)|购售电|自用电量|厂用电率|过网费"),
    "fees": ("费用和优惠依据", r"政府性基金|基金及附加|水利[^\n。]{0,10}基金|移民[^\n。]{0,10}基金|可再生能源[^\n。]{0,10}附加|所得税|免征|减半征收|税收优惠|补贴|折现率|基准收益率"),
    "claims": ("社会效益与受益方", r"社会效(?:益|果)|旅游|小康|居民供电|供电紧张|电力供应|地区电网|替代|减排量|拉动地方|就业机会|产业示范"),
    "spacing": ("字间空白候选", r"(?<=[\u3400-\u9fff])[\u3000 \t\u00a0]+(?=[\u3400-\u9fff“‘《（])|(?<=[”’》）])[\u3000 \t\u00a0]+(?=[\u3400-\u9fff])"),
}
PATTERNS = {k:re.compile(p) for k,(_,p) in RULES.items()}


def collect(work, topics, out):
    if not topics or set(topics)-RULES.keys():
        raise ValueError("请指定有效的核查主题")
    meta=blind.check(work)
    groups={k:{"topic":RULES[k][0],"rows":[]} for k in dict.fromkeys(topics)}
    count=0
    with (work/"body.jsonl").open(encoding="utf-8") as data:
        for line in data:
            row=json.loads(line)
            if not meta["range"][0]<=row["p"]<=meta["range"][1]:
                raise ValueError("段号与授权导出范围不符")
            count+=1
            for k,group in groups.items():
                hits=list(dict.fromkeys(m.group() for m in PATTERNS[k].finditer(row["text"])))
                if hits:
                    group["rows"].append({"p":row["p"],"cell":row.get("cell"),"hits":hits})
    if count!=meta["exported"] or blind.digest(work/"body.jsonl")!=meta["body"]:
        raise ValueError("正文范围或摘要异常")
    result={"body":meta["body"],"range":meta["range"],"read":count,
            "note":"候选段号，不代表存在错误。同一段可归入多组。请回查原文、所在表行及反例。","groups":groups}
    blind.write_new(out,result)
    return {k:len(g["rows"]) for k,g in groups.items()}


if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("work",type=Path)
    ap.add_argument("out",type=Path)
    ap.add_argument("topics",nargs="+",choices=list(RULES))
    a=ap.parse_args()
    try:
        print(json.dumps(collect(a.work,a.topics,a.out)))
    except (ValueError,OSError,KeyError) as e:
        ap.error(str(e))
