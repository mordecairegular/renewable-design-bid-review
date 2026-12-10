"""Validate this distribution, run two rounds and optionally install a new copy."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from build_portable import build

ROOT=Path(__file__).resolve().parents[1]
NAME="review-renewable-design-bids"
SK=ROOT/"skills"/NAME


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def verify():
    require(sys.version_info >= (3,10),"需 Python 3.10 或更高版本")
    s=(SK/"SKILL.md").read_text("utf-8")
    require(s.startswith("---\nname: "+NAME+"\ndescription: ") and "\n---\n" in s,
            "入口元数据不符合发布约定")
    require("$"+NAME in (SK/"agents/openai.yaml").read_text("utf-8"),"界面关联错误")
    stand=(ROOT/"portable"/(NAME+".md")).read_text("utf8")
    require(stand==build(),"单文件版尚未重建")
    require(not re.search(r"\]\((?:references|assets|scripts)/",stand),"单文件有悬空引用")
    for f in [ROOT/"README.md", *SK.rglob("*.md"), *(ROOT/"docs").glob("*.md")]:
        for path in re.findall(r"\]\(([^)]+)\)",f.read_text("utf-8")):
            if path.startswith(("https://","#")):
                continue
            loc=(f.parent/path.split("#")[0]).resolve()
            require(loc.is_relative_to(ROOT) and loc.is_file(),f"{f.name} 引用不存在 {path}")
    with tempfile.TemporaryDirectory() as td:
        for i in (1,2):
            out=Path(td)/f"out{i}.json"
            subprocess.run([sys.executable,"-B",str(SK/"scripts/compare.py"),
                            str(ROOT/f"examples/round{i}.json"),"--out",str(out)],check=True)
            a=json.loads(out.read_text("utf-8"))
            require(len(a["pairs"])==3 and a["expected_pairs"]==3,"组合不全")
            m=next(x for x in a["pairs"][0]["matches"] if x["left"]["occurrences"][0]["loc"]=="L3")
            for side in ("left","right"):
                require([y["id"] for y in m[side]["baseline_matches"]]==([] if i==1 else ["Q"]),
                        "补证定位错误")
    result=unittest.TextTestRunner(verbosity=1).run(
        unittest.defaultTestLoader.discover(str(ROOT/"tests")))
    require(result.wasSuccessful() and result.testsRun>=49,"回归未完整通过")
    print("完成：%d 项通过，%d 项跳过；两轮共 6 次配对。"%(result.testsRun-len(result.skipped),len(result.skipped)))
    if result.skipped:
        print("未运行：",result.skipped)


def install(parent):
    parent=parent.expanduser().resolve()
    dst=parent/NAME
    require(not dst.exists() and not dst.is_symlink(),"同名目录已存在，请另选位置；未覆盖旧版")
    require(not dst.is_relative_to(ROOT),"安装位置请选在本仓库以外")
    fs=[SK/"SKILL.md", SK/"agents/openai.yaml", *SK.glob("references/*.md"),
        *SK.glob("scripts/*.py"),*SK.glob("assets/*.md")]
    require(all(f.resolve().is_relative_to(SK) and not f.is_symlink() for f in fs),
            "请用未改动的发行包安装")
    dst.mkdir(parents=True, exist_ok=False)
    for f in fs:
        out=dst/f.relative_to(SK)
        out.parent.mkdir(exist_ok=True,parents=True)
        shutil.copyfile(f,out)
        require(hashlib.sha256(out.read_bytes()).digest()==hashlib.sha256(f.read_bytes()).digest(),
                f"安装后校验失败 {f.name}")
    print("已复制并核对文件。平台是否成功识别，请用说明中的首问检查。",dst)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--install",type=Path,help="指定平台的技能父目录；不传时只自检")
    args=parser.parse_args()
    try:
        verify()
        if args.install:
            install(args.install)
    except (ValueError,OSError,StopIteration,subprocess.CalledProcessError) as e:
        parser.error(str(e))
