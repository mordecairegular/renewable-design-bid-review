"""Build the standalone instruction document from the maintained modules."""
from pathlib import Path
import re

BASE = Path(__file__).resolve().parents[1]
NAME = "review-renewable-design-bids"
SRC = BASE / "skills" / NAME
DEST = BASE / "portable" / (NAME + ".md")


def build():
    body = (SRC / "SKILL.md").read_text(encoding="utf-8").strip()
    body = re.sub(r"若需批量找文字候选，[^\n]+",
                  "本单文件版按授权范围逐项比对。没有实际运行过提取程序或查看原图时，不声称已经完成这些操作。大文件主动缩小首轮范围，并明确剩余覆盖。", body)
    body = re.sub(r"\[([^\]]+)\]\((?:references|assets)/[^)]+\)", r"「\1」附录", body)
    sections = ["references/intake.md", "references/engineering.md",
                "references/evidence.md", "references/law-cn.md", "assets/review.md"]
    for i, file in enumerate(sections, 1):
        part = (SRC / file).read_text(encoding="utf-8").strip()
        body += "\n\n---\n\n" + part.replace("# ", f"# 附录 {i}　", 1)
    return body + "\n"


if __name__ == "__main__":
    DEST.parent.mkdir(exist_ok=True)
    DEST.write_text(build(), encoding="utf-8", newline="\n")
    print(DEST.name)
