"""Read-only DOCX evidence split. Python 3.10+. No network or Office automation."""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from xml.parsers import expat
from zipfile import ZipFile, BadZipFile

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
MAX_XML = 160 * 1024 * 1024


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(1024*1024), b""):
            h.update(block)
    return h.hexdigest()


def write_new(path, data):
    with Path(path).open("x", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
        f.write("\n")


def abort_xml(*_):
    raise ValueError("不接受 DTD 或外部实体")


def parse(z, member, start, end, chars):
    if z.namelist().count(member) != 1:
        raise ValueError("缺少或重复的 XML 部件 " + member)
    it = z.getinfo(member)
    if it.file_size > MAX_XML or it.flag_bits & 1:
        raise ValueError("XML 超限或已加密")
    p = expat.ParserCreate(namespace_separator="|")
    p.StartDoctypeDeclHandler = p.ExternalEntityRefHandler = abort_xml
    p.StartElementHandler, p.EndElementHandler, p.CharacterDataHandler = start, end, chars
    with z.open(member) as f:
        for block in iter(lambda: f.read(262144), b""):
            p.Parse(block, False)
    p.Parse(b"", True)


def tag(n):
    if n.startswith(W+"|"):
        return n.split("|", 1)[1]
    if n.endswith("|Fallback") and "markup-compatibility" in n:
        return "Fallback"
    return ""


def body(z, start_p=1, end_p=None, labels=False):
    rows, anchors, opened, stack, paras, tables = [], {}, set(), [], [], []
    count = dict(p=0, tbl=0, drawing=0, pict=0, object=0, del_runs=0,
                 ins=0, altChunk=0, hidden=0, textboxes=0, math=0)
    def begin(n, a):
        t = tag(n)
        blocked = bool(stack and stack[-1][1]) or t in ("del", "moveFrom", "Fallback")
        stack.append([t, blocked])
        if t in ("del","moveFrom"):
            count["del_runs"] += 1
        if t == "p":
            count["p"] += 1
            pos = count["p"]
            row = {"p":pos, "text":""}
            if tables:
                row["cell"] = ".".join(str(k) for k in tables[-1])
            paras.append(row)
            if not blocked and start_p <= pos <= (end_p or sys.maxsize):
                rows.append(row)
        elif t == "tbl":
            count["tbl"] += 1
            tables.append([count["tbl"],0,0])
        elif t == "tr" and tables:
            tables[-1][1] += 1
            tables[-1][2] = 0
        elif t == "tc" and tables:
            tables[-1][2] += 1
        elif t in ("drawing","pict","object","ins","altChunk"):
            count[t] += 1
        elif n.endswith("|oMath"):
            count["math"] += 1
        elif t == "txbxContent":
            count["textboxes"] += 1
        elif t in ("vanish", "webHidden") and a.get(W+"|val","1") not in ("false","0","off"):
            for item in reversed(stack):
                if item[0] == "r":
                    item[1] = True
                    count["hidden"] += 1
                    break
        if blocked:
            return
        if labels and t in ("commentRangeStart","commentRangeEnd","commentReference"):
            i = a.get(W+"|id","?")
            hit = anchors.setdefault(i, {"points":[],"quote":""})
            hit["points"].append([t,paras[-1]["p"] if paras else None])
            if t=="commentRangeStart":
                opened.add(i)
            elif t=="commentRangeEnd":
                opened.discard(i)
        if t in ("tab","br","cr") and paras:
            paras[-1]["text"] += "\t" if t=="tab" else "\n"
    def finish(n):
        t,_ = stack.pop()
        if t=="p":
            paras.pop()
        if t=="tbl":
            tables.pop()
    def chars(s):
        if stack and stack[-1]==["t",False] and paras:
            paras[-1]["text"] += s
            for i in opened:
                if len(anchors[i]["quote"]) < 200:
                    anchors[i]["quote"] = (anchors[i]["quote"]+s)[:200]
    parse(z,"word/document.xml",begin,finish,chars)
    if not count["p"]:
        raise ValueError("没有受支持的 Word 正文段落，检查是否为 Strict OOXML")
    return rows,count,anchors


def comments(z):
    texts, cur, stack = {}, [], []
    def start(n,a):
        t=tag(n)
        stack.append(t)
        if t=="comment":
            i = a[W+"|id"]
            if i in texts:
                raise ValueError("批注 ID 重复")
            texts[i]=""
            cur.append(i)
        elif t=="p" and cur and texts[cur[-1]]:
            texts[cur[-1]]+="\n"
    def end(n):
        if stack.pop()=="comment":
            cur.pop()
    def chars(s):
        if cur and stack[-1]=="t":
            texts[cur[-1]]+=s
    if "word/comments.xml" in z.namelist():
        parse(z,"word/comments.xml",start,end,chars)
    return texts


def prepare(source, target, start_p=1, end_p=None):
    if start_p < 1 or (end_p is not None and end_p < start_p):
        raise ValueError("段落范围不合法")
    source, target = Path(source), Path(target)
    if target.exists():
        raise FileExistsError("请使用新的空目录")
    sha=digest(source)
    with ZipFile(source) as z:
        rows, counts,_ = body(z,start_p,end_p)
    if not any(x["text"].strip() for x in rows):
        raise ValueError("指定范围没有可读内容")
    if end_p is not None and end_p>counts["p"]:
        raise ValueError("范围超过正文末尾，防止误报完整覆盖")
    if any(re.search(r"Comment\s+by\s+[^:\n]{1,160}[:：]|(?:^|[\t\r\n])[^\S\r\n]*批注(?:人|者|内容)?[^\S\r\n]*[：:]|批注(?:者|内容)\s*[:：]",x["text"],re.I) for x in rows):
        raise ValueError("疑似已把批注转为正文。请回到原生 Word 文件核验")
    if digest(source)!=sha:
        raise ValueError("提取时原件发生变化")
    target.mkdir(parents=True)
    data=target/"body.jsonl"
    with data.open("x",encoding="utf-8",newline="\n") as f:
        for row in rows:
            f.write(json.dumps(row,ensure_ascii=False,separators=(",",":"))+"\n")
    meta={"sha256":sha,"body":digest(data),"range":[start_p,end_p or counts["p"]],
          "counts_whole_document":counts,"exported":len(rows),
          "limits":"仅正文文字与物理单元格。未还原图片、公式、自动编号、合并关系、页眉页脚和版面。"}
    write_new(target/"manifest.json",meta)
    return {"exported":len(rows),"source_sha256":sha,"coverage":counts}


def check(work):
    m=json.loads((work/"manifest.json").read_text("utf-8"))
    if digest(work/"body.jsonl")!=m["body"]:
        raise ValueError("首审正文已变动")
    return m


def seal(work, report):
    work=Path(work)
    check(work)
    raw=Path(report).read_text("utf-8-sig")
    if not raw.strip():
        raise ValueError("首审记录为空")
    evidence={"manifest":digest(work/"manifest.json"),"report_sha256":digest(report),"first_pass":raw}
    write_new(work/"seal.json",evidence)
    return {"seal_sha256":digest(work/"seal.json"),"report_sha256":evidence["report_sha256"]}


def reveal(source, work, seal_hash):
    work=Path(work)
    m=check(work)
    if digest(work/"seal.json")!=seal_hash:
        raise ValueError("首审封存摘要不匹配")
    record=json.loads((work/"seal.json").read_text("utf-8"))
    if digest(work/"manifest.json")!=record["manifest"] or digest(source)!=m["sha256"]:
        raise ValueError("原文或提取记录与首轮不同")
    with ZipFile(source) as z:
        _,_,anchors=body(z,labels=True)
        texts=comments(z)
    a,b=m["range"]
    results=[]
    for i in dict.fromkeys([*texts,*anchors]):
        obj=anchors.get(i,{"points":[],"quote":""})
        ps=[p for _,p in obj["points"] if p is not None]
        if (a,b)!=(1,m["counts_whole_document"]["p"]) and (not ps or
            any(p is None or not a<=p<=b for _,p in obj["points"])):
            continue
        msg=texts.get(i,"").strip()
        state="empty" if not msg else "unlocated" if not ps else "located"
        results.append({"id":i,"state":state,"comment":msg,**obj})
    if digest(source)!=m["sha256"]:
        raise ValueError("读取期间文档发生变化")
    write_new(work/"key.json",{"range":[a,b],"seal":seal_hash,"entries":results})
    return {s:sum(x["state"]==s for x in results) for s in ("located","empty","unlocated")}


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    sub=ap.add_subparsers(dest="action",required=True)
    p=sub.add_parser("prepare")
    p.add_argument("source");p.add_argument("work")
    p.add_argument("--start",type=int,default=1);p.add_argument("--end",type=int)
    p=sub.add_parser("seal")
    p.add_argument("work");p.add_argument("report")
    p=sub.add_parser("reveal")
    p.add_argument("source");p.add_argument("work");p.add_argument("seal_hash")
    a=ap.parse_args()
    try:
        if a.action=="prepare":
            out=prepare(a.source,a.work,a.start,a.end)
        elif a.action=="seal":
            out=seal(a.work,a.report)
        else:
            out=reveal(a.source,a.work,a.seal_hash)
        print(json.dumps(out,ensure_ascii=False))
    except (ValueError,KeyError,OSError,BadZipFile,expat.ExpatError,RuntimeError) as e:
        ap.error(str(e))

if __name__=="__main__":
    main()
