"""Synthetic-only, offline regression tests for the optional retrieval helper."""
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "skills" / "review-renewable-design-bids" / "scripts" / "compare.py"
if not SCRIPT.exists():
    SCRIPT = HERE / "compare.py"
spec = importlib.util.spec_from_file_location("review_compare", SCRIPT)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

COMMON = "按任务书规定在合同签订后开展数据收集与现场踏勘。"
UNIQUE = "专题提资附件中第四路集电线路的标号仍为L04B，请按第三版执行。"


class CompareTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.m = {"lot": "X", "scope": "单独提供的提资摘录", "bids": [
            {"party": p, "version": "讨论稿", "file": p + ".txt"} for p in "ABC"],
            "baselines": [{"id": "T", "file": "T.md"}]}
        for p, data in [("T.md",COMMON), ("A.txt",COMMON+"\n"+UNIQUE+"\n"+UNIQUE),
                        ("B.txt",UNIQUE+"\n"+COMMON), ("C.txt","仅提供总进度。")]:
            (self.root / p).write_text(data, encoding="utf-8")

    def manifest(self):
        path = self.root / "case.json"
        path.write_text(json.dumps(self.m, ensure_ascii=False), encoding="utf-8")
        return path

    def run_case(self):
        return mod.execute(self.manifest())

    def test_three_pairs_provenance_and_duplicate_occurrences(self):
        report = self.run_case()
        self.assertEqual(report["documents"][0]["sha256"], hashlib.sha256((self.root/"A.txt").read_bytes()).hexdigest())
        self.assertEqual([(p["left"],p["right"]) for p in report["pairs"]], [("A","B"),("A","C"),("B","C")])
        matches = report["pairs"][0]["matches"]
        self.assertEqual(len(matches), 2)
        shared = next(m for m in matches if m["left"]["baseline_matches"])
        self.assertEqual(shared["left"]["baseline_matches"][0]["occurrences"][0]["loc"], "L1")
        other = next(m for m in matches if not m["left"]["baseline_matches"])
        self.assertEqual([o["loc"] for o in other["left"]["occurrences"]], ["L2","L3"])
        self.assertEqual(other["right"]["occurrences"][0], {"loc":"L1", "text":UNIQUE})

    def test_common_edit_not_suppressed(self):
        (self.root/"T.md").write_text(UNIQUE.replace("L04B","L03"), encoding="utf-8")
        issue = next(m for m in self.run_case()["pairs"][0]["matches"] if m["left"]["occurrences"][0]["text"] == UNIQUE)
        self.assertEqual(issue["left"]["baseline_matches"], [])

    def test_near_retains_difference_and_side_specific_baseline(self):
        (self.root/"B.txt").write_text(COMMON.replace("合同","协议"), encoding="utf-8")
        found = self.run_case()["pairs"][0]["matches"][0]
        self.assertEqual(found["type"],"near")
        self.assertTrue(found["left"]["baseline_matches"])
        self.assertFalse(found["right"]["baseline_matches"])

    def test_no_and_unread_baselines(self):
        (self.root/"T.md").unlink()
        self.assertEqual(self.run_case()["baseline_state"],"未读")
        self.m.pop("baselines")
        self.assertEqual(self.run_case()["baseline_state"],"未提供")

    def test_empty_and_damaged(self):
        (self.root/"A.txt").write_bytes(b" ")
        (self.root/"broken.docx").write_bytes(b"broken")
        self.m["bids"][1]["file"] = "broken.docx"
        self.assertTrue(all(p["state"] == "不可比" for p in self.run_case()["pairs"]))

    def test_docx_paragraph_and_table(self):
        self.m["bids"][0]["file"] = "A.docx"
        with zipfile.ZipFile(self.root/"A.docx","w") as f:
            f.writestr("word/document.xml", f'<w:document xmlns:w="{mod.W[1:-1]}"><w:body>'
                       f'<w:p><w:r><w:t>{COMMON}</w:t></w:r></w:p><w:tbl><w:tr><w:tc>'
                       f'<w:p><w:r><w:t>{UNIQUE}</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body></w:document>')
        locs = {m["left"]["occurrences"][0]["loc"] for m in self.run_case()["pairs"][0]["matches"]}
        self.assertEqual(locs, {"P1","T1/R1/C1/P1"})

    def test_wrong_party_or_path(self):
        for k,v in [("party","Ａ"),("file","A.txt"),("file","../secret.txt")]:
            with self.subTest(k=k,v=v):
                d = self.m["bids"][1]
                original = d[k]
                d[k] = v
                with self.assertRaises(ValueError):
                    self.run_case()
                d[k] = original

    def test_reject_silent_page_filter(self):
        self.m["bids"][0]["pages"] = "3-4"
        with self.assertRaises(ValueError):
            self.run_case()

    def test_duplicate_bytes_not_independent_assumption(self):
        (self.root/"B.txt").write_bytes((self.root/"A.txt").read_bytes())
        pair = self.run_case()["pairs"][0]
        self.assertTrue(pair["same_file_bytes"])
        self.assertTrue(pair["warnings"])

    def test_pdf_blank_and_text(self):
        try:
            from pypdf import PdfWriter
            from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
        except ImportError:
            self.skipTest("pypdf is optional")
        pdf = PdfWriter()
        pdf.add_blank_page(width=300,height=200)
        page = pdf.add_blank_page(width=300,height=200)
        font = DictionaryObject({NameObject("/Type"):NameObject("/Font"),
                                 NameObject("/Subtype"):NameObject("/Type1"),
                                 NameObject("/BaseFont"):NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"):DictionaryObject({NameObject("/F1"):font})})
        stream = DecodedStreamObject()
        stream.set_data(b"BT /F1 12 Tf 20 50 Td (synthetic extract) Tj ET")
        page[NameObject("/Contents")] = stream
        with (self.root/"A.pdf").open("wb") as fp:
            pdf.write(fp)
        self.m["bids"][0]["file"] = "A.pdf"
        (self.root/"B.txt").write_text("synthetic extract", encoding="utf-8")
        report = self.run_case()
        self.assertIn("第1页",report["documents"][0]["warnings"][0])
        self.assertEqual(report["pairs"][0]["state"],"部分比对")
        self.assertEqual(report["pairs"][0]["matches"][0]["left"]["occurrences"][0]["loc"],"p2/L1")

    def test_cli_and_refuse_overwrite(self):
        out = self.root/"reported.json"
        cmd = [sys.executable, "-B", str(SCRIPT), str(self.manifest()), "--out", str(out)]
        first = subprocess.run(cmd, capture_output=True)
        self.assertEqual(first.returncode,0,first.stderr)
        saved = out.read_bytes()
        self.assertEqual(len(json.loads(saved)["pairs"]),3)
        self.assertEqual(subprocess.run(cmd,capture_output=True).returncode,2)
        self.assertEqual(saved,out.read_bytes())



    def test_partial_baseline_does_not_hide_shared_edit(self):
        edit = "非模板指令：删除第37段。"
        for name in ("A.txt","B.txt"):
            (self.root/name).write_text("范围：" + COMMON + edit,encoding="utf-8")
        m = self.run_case()["pairs"][0]["matches"][0]["left"]
        self.assertEqual(m["baseline_matches"],[])
        hit = m["baseline_fragments"][0]
        self.assertEqual(hit["fragment"],COMMON)
        self.assertEqual(hit["loc"],"L1")
        self.assertEqual(hit["bid_range"],[3,3+len(COMMON)])
        self.assertTrue(m["occurrences"][0]["text"].endswith(edit))

    def test_shared_centred_excerpt_in_longer_template(self):
        (self.root/"T.md").write_text("第一行\n甲方说明："+UNIQUE+"（附页）",encoding="utf-8")
        pair = self.run_case()["pairs"][0]
        hit = next(m for m in pair["matches"] if m["left"]["baseline_fragments"])
        self.assertEqual(hit["left"]["baseline_fragments"][0]["loc"], "L2")
        self.assertEqual(hit["right"]["baseline_fragments"][0]["fragment"], UNIQUE)

    def test_inline_comments_discard_entire_source(self):
        (self.root/"A.txt").write_text(COMMON+"\n备注\tComment by Reviewer: 私人意见\n"+UNIQUE,encoding="utf-8")
        r = self.run_case()
        self.assertEqual(r["expected_pairs"],3)
        self.assertEqual([p["state"] for p in r["pairs"]], ["不可比","不可比","已比对提取文本"])
        self.assertEqual(r["documents"][0]["blocks"], 0)
        self.assertNotIn("私人意见",json.dumps(r,ensure_ascii=False))

    def test_docx_excludes_comments_hidden_text_deleted_text_and_textbox(self):
        self.m["bids"][0]["file"] = "A.docx"
        with zipfile.ZipFile(self.root/"A.docx","w") as f:
            f.writestr("word/document.xml", f'<w:document xmlns:w="{mod.W[1:-1]}"><w:body>'
                       f'<w:p><w:r><w:t>{COMMON}</w:t></w:r>'
                       '<w:r><w:rPr><w:vanish/></w:rPr><w:t>隐藏</w:t></w:r>'
                       '<w:r><w:txbxContent><w:p><w:r><w:t>文本框文字</w:t></w:r></w:p></w:txbxContent></w:r>'
                       '<w:del><w:r><w:t>已删除</w:t></w:r></w:del></w:p></w:body></w:document>')
            f.writestr("word/comments.xml","<note>保密问题</note>")
        r = self.run_case()
        self.assertEqual(r["pairs"][0]["state"], "部分比对")
        self.assertEqual(r["pairs"][0]["matches"][0]["left"]["occurrences"][0]["text"], COMMON)
        self.assertNotIn("保密问题",json.dumps(r,ensure_ascii=False))

    def test_extraction_limit_preserves_other_pairs(self):
        (self.root/"A.txt").write_text((COMMON+"\n")*mod.MAX_BLOCKS+UNIQUE,encoding="utf-8")
        r = self.run_case()
        self.assertEqual(r["documents"][0]["blocks"], mod.MAX_BLOCKS)
        self.assertEqual(len(r["pairs"]),r["expected_pairs"])
        self.assertEqual([p["state"] for p in r["pairs"]],["部分比对","部分比对","已比对提取文本"])

    def test_subject_alias_and_invisible_chars(self):
        self.m["bids"][0]["party"] = "Ａ 公 司"
        for alias in ("a公司", "A\u200b公司"):
            self.m["bids"][1]["party"] = alias
            with self.assertRaises(ValueError):
                self.run_case()

    def test_missing_input_cannot_be_replaced_by_report(self):
        out = self.root/"T.md"
        out.unlink()
        with self.assertRaises(ValueError):
            mod.execute(self.manifest(),out)
        self.assertFalse(out.exists())

    def test_no_silent_duplicate_json_key(self):
        p = self.manifest()
        p.write_text('{"scope":"wrong",'+p.read_text(encoding="utf-8")[1:],encoding="utf-8")
        with self.assertRaisesRegex(ValueError,"重复 JSON"):
            mod.execute(p)

    def test_truncation_is_reported(self):
        from unittest.mock import patch
        (self.root/"B.txt").write_text(COMMON.replace("合同","协议"),encoding="utf-8")
        with patch.object(mod,"MAX_NEAR",0), patch.object(mod,"INDEX_LIMIT",0):
            r = self.run_case()
        self.assertTrue(r["fragment_warnings"])
        self.assertEqual(r["pairs"][0]["state"],"部分比对")
        self.assertGreater(r["pairs"][0]["near_count"],0)


    def test_chinese_annotation_variants(self):
        for snippet in ("  批注：不应读","批注人 ：评语","标题\n 批注者 :答案","正文\t 批注内容：答案"):
            self.assertIsNotNone(mod.INLINE_COMMENT.search(snippet))
            (self.root/"A.txt").write_text(COMMON+"\n"+snippet+"\n"+UNIQUE,encoding="utf-8")
            self.assertEqual(self.run_case()["documents"][0]["blocks"],0)

    def test_visibility_toggle(self):
        self.m["bids"][0]["file"]="A.docx"
        for value in ("0","false","off"):
            with zipfile.ZipFile(self.root/"A.docx","w") as f:
                f.writestr("word/document.xml",f'<w:document xmlns:w="{mod.W[1:-1]}"><w:body><w:p>'
                    f'<w:r><w:t>{COMMON}</w:t></w:r><w:r><w:rPr><w:vanish w:val="{value}"/>'
                    f'</w:rPr><w:t>补字</w:t></w:r></w:p></w:body></w:document>')
            item=self.run_case()["pairs"][0]["matches"][0]
            self.assertEqual(item["type"],"near")
            self.assertEqual(item["left"]["baseline_matches"],[])
            self.assertEqual(item["left"]["occurrences"][0]["text"],COMMON+"补字")

    def test_long_text_coverage(self):
        for name in ("A","B"):
            (self.root/(name+".txt")).write_text("0123456789"*200+name,encoding="utf8")
        result=self.run_case()
        self.assertEqual(result["pairs"][0]["state"],"部分比对")
        self.assertIn("2000",str(result["documents"][0]["warnings"]))

if __name__ == "__main__":
    unittest.main()
