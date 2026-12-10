"""Extract referenced inline PNG/JPEG originals only. No external links, no Office."""
import argparse
import json
from pathlib import Path
from zipfile import ZipFile, BadZipFile
from xml.parsers.expat import ExpatError
import blind

REL="http://schemas.openxmlformats.org/officeDocument/2006/relationships|"
BLIP="http://schemas.openxmlformats.org/drawingml/2006/main|blip"
VML="urn:schemas-microsoft-com:vml|imagedata"


def repeats(index):
    groups={}
    for entry in index:
        if "sha256" in entry:
            groups.setdefault(entry["sha256"],[]).append({"p":entry["p"],"file":entry["file"]})
    return {key:rows for key,rows in groups.items() if len(rows)>1}


def extract(source,work,output):
    m=blind.check(work)
    if blind.digest(source)!=m["sha256"]:
        raise ValueError("文件与首审正文不一致")
    rels,refs,stack,paras={ },[],[],[]
    p=0
    def relationship(n,a):
        if n.split("|")[-1]=="Relationship" and a.get("Type","").endswith("/image"):
            key=a["Id"]
            if key in rels:
                raise ValueError("重复的图片关系")
            rels[key]=None if a.get("TargetMode","Internal")!="Internal" else a["Target"]
    def begin(n,a):
        nonlocal p
        t=blind.tag(n)
        stack.append((bool(stack) and stack[-1]) or t in ("del","moveFrom","Fallback","object"))
        if t=="p":
            p+=1
            paras.append(p)
        if not stack[-1] and n in (BLIP,VML) and paras and m["range"][0]<=paras[-1]<=m["range"][1]:
            refs.append((paras[-1],a.get(REL+"embed") or a.get(REL+"id")))
    def end(n):
        if blind.tag(n)=="p":
            paras.pop()
        stack.pop()
    output.mkdir(exist_ok=False)
    total=0
    index=[]
    with ZipFile(source) as z:
        if 'word/_rels/document.xml.rels' in z.namelist():
            blind.parse(z,'word/_rels/document.xml.rels',relationship,lambda *_:None,lambda *_:None)
        blind.parse(z,'word/document.xml',begin,end,lambda *_:None)
        for k,(paragraph,rid) in enumerate(refs,1):
            entry={"p":paragraph}
            index.append(entry)
            target=rels.get(rid)
            if not target or not target.startswith("media/") or "/" in target[6:] or "\\" in target:
                entry["skip"]="外链、缺失或非标准引用"
                continue
            member="word/"+target
            if z.namelist().count(member)!=1 or z.getinfo(member).file_size>25000000:
                entry["skip"]="缺失、重复或单图过大"
                continue
            total+=z.getinfo(member).file_size
            if total>250000000:
                raise ValueError("图片展开总量超过上限，本次输出不完整")
            raw=z.read(member)
            ext="png" if raw.startswith(b"\x89PNG\r\n\x1a\n") else "jpg" if raw.startswith(b"\xff\xd8\xff") else None
            if not ext:
                entry["skip"]="非 PNG/JPEG，回原稿查看"
                continue
            path=output/f"p{paragraph:06}-{k:04}.{ext}"
            path.write_bytes(raw)
            entry.update(file=path.name,sha256=blind.digest(path))
    if blind.digest(source)!=m["sha256"]:
        raise ValueError("读取期间原件变动")
    blind.write_new(output/"index.json",index)
    blind.write_new(output/"duplicates.json",repeats(index))
    return {"references":len(index),"exported":sum("file" in x for x in index)}


if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    for k in ("source","work","output"):
        ap.add_argument(k,type=Path)
    a=ap.parse_args()
    try:
        print(json.dumps(extract(a.source,a.work,a.output)))
    except (ValueError, OSError, KeyError, BadZipFile, ExpatError, RuntimeError) as e:
        ap.error(str(e))
