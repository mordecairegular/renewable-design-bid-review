import sys, unittest, tempfile, json, subprocess
from zipfile import ZipFile
from pathlib import Path
from xml.parsers.expat import ExpatError
D=Path(__file__).resolve().parents[1]/"skills"/"review-renewable-design-bids"/"scripts"
sys.path.insert(0,str(D))
import blind, excerpt

class SplitTests(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.dir=Path(td.name)
        self.doc=self.dir/"源.docx"
        self.work=self.dir/"work"
        self.report=self.dir/"first.md"
        self.report.write_text("P1 可见，本轮未核图像。","utf-8")
        self.make()
    def make(self, extra="",prefix=""):
        body=f"""<w:document xmlns:w="{blind.W}"><w:body>
        <w:p><w:commentRangeStart w:id="4"/><w:r><w:t>风场</w:t></w:r>
        <w:del><w:r><w:t>删除内容</w:t></w:r></w:del>
        <w:r><w:rPr><w:vanish/></w:rPr><w:t>隐藏</w:t></w:r>
        <w:ins><w:r><w:t>三期</w:t></w:r></w:ins>
        <w:commentRangeEnd w:id="4"/><w:r><w:commentReference w:id="4"/></w:r></w:p>
        <w:tbl><w:tr><w:tc><w:p><w:r><w:t>复核</w:t><w:br/><w:t>量</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
        {extra}</w:body></w:document>"""
        with ZipFile(self.doc,"w") as f:
            f.writestr("word/document.xml",prefix+body)
            f.writestr("word/comments.xml",f"""<w:comments xmlns:w="{blind.W}">
             <w:comment w:id="4" w:author="秘密作者"><w:p><w:r><w:t>答案片段</w:t></w:r></w:p><w:p><w:r><w:t>第二行</w:t></w:r></w:p></w:comment>
             <w:comment w:id="5"/><w:comment w:id="6"><w:p><w:r><w:t>遗留</w:t></w:r></w:p></w:comment></w:comments>""")
    def start(self):
        blind.prepare(self.doc,self.work)
        return blind.seal(self.work,self.report)["seal_sha256"]
    def test_split_and_reveal(self):
        h=blind.digest(self.doc)
        sig=self.start()
        f=(self.work/"body.jsonl").read_text("utf-8")
        self.assertNotRegex(f,"答案|秘密作者|删除内容|隐藏|遗留|comment")
        rows=list(map(json.loads,f.splitlines()))
        self.assertEqual([x["text"] for x in rows],["风场三期","复核\n量"])
        self.assertEqual(rows[1]["cell"],"1.1.1")
        self.assertEqual(blind.reveal(self.doc,self.work,sig),{"located":1,"empty":1,"unlocated":1})
        k=json.loads((self.work/"key.json").read_text("utf-8"))
        self.assertEqual(k["entries"][0]["comment"],"答案片段\n第二行")
        self.assertEqual(k["entries"][0]["quote"],"风场三期")
        self.assertEqual(h,blind.digest(self.doc))
    def test_reveal_before_seal(self):
        blind.prepare(self.doc,self.work)
        with self.assertRaises(FileNotFoundError):blind.reveal(self.doc,self.work,"bad")
    def test_source_changed(self):
        sig=self.start()
        self.make("<w:p/>")
        with self.assertRaises(ValueError):blind.reveal(self.doc,self.work,sig)
    def test_body_changed(self):
        sig=self.start()
        (self.work/"body.jsonl").write_text("x","utf-8")
        with self.assertRaises(ValueError):blind.reveal(self.doc,self.work,sig)
    def test_wrong_seal(self):
        self.start()
        with self.assertRaises(ValueError):blind.reveal(self.doc,self.work,"0"*64)
    def test_refuse_overwrite(self):
        sig=self.start()
        with self.assertRaises(FileExistsError):blind.prepare(self.doc,self.work)
        with self.assertRaises(FileExistsError):blind.seal(self.work,self.report)
        blind.reveal(self.doc,self.work,sig)
        with self.assertRaises(FileExistsError):blind.reveal(self.doc,self.work,sig)
    def test_inline(self):
        self.make('<w:p><w:r><w:t>Comment by someone: leakage</w:t></w:r></w:p>')
        with self.assertRaises(ValueError):blind.prepare(self.doc,self.work)
    def test_dtd(self):
        self.make(prefix='<!DOCTYPE w:document [<!ENTITY xx "unsafe">]>')
        with self.assertRaises(ValueError):blind.prepare(self.doc,self.work)
    def test_scope_and_mapping(self):
        blind.prepare(self.doc,self.work,2,2)
        sig=blind.seal(self.work,self.report)["seal_sha256"]
        self.assertEqual(sum(blind.reveal(self.doc,self.work,sig).values()),0)
        out=self.dir/"B.txt"
        with self.assertRaises(ValueError):excerpt.excerpt(self.work,["1-2"],out)
        self.assertEqual(excerpt.excerpt(self.work,["2","2"],out),1)
        self.assertEqual(out.read_text("utf8"),"复核 量\n")
        self.assertEqual(json.loads(out.with_suffix(".map.json").read_text("utf8"))["mapping"][0]["p"],2)
    def test_cli(self):
        def call(*args):
            return subprocess.check_output([sys.executable,"-B",*map(str,args)],cwd=D)
        call("blind.py","prepare",self.doc,self.work)
        out=self.dir/"A.txt"
        call("excerpt.py",self.work,out,"1-2")
        sig=json.loads(call("blind.py","seal",self.work,self.report))["seal_sha256"]
        self.assertEqual(json.loads(call("blind.py","reveal",self.doc,self.work,sig))["located"],1)


    def test_inline_label_after_break(self):
        self.make("<w:p><w:r><w:t>正文</w:t><w:br/><w:t>  批注人 ：答案</w:t></w:r></w:p>")
        with self.assertRaises(ValueError):blind.prepare(self.doc,self.work)
        self.assertFalse(self.work.exists())

if __name__=="__main__":
    unittest.main()
