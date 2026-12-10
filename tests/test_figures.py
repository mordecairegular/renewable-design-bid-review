import unittest, sys, tempfile, json, base64
from pathlib import Path
from zipfile import ZipFile
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"skills"/"review-renewable-design-bids"/"scripts"))
import figures, blind

class TestImages(unittest.TestCase):
    def test_repeat_locations(self):
        entries=[{"p":4,"sha256":"a","file":"a.png"},{"p":10,"skip":"unsupported"},
                 {"p":30,"sha256":"a","file":"b.png"},{"p":31,"sha256":"c","file":"c.png"}]
        self.assertEqual(figures.repeats(entries),{"a":[{"p":4,"file":"a.png"},{"p":30,"file":"b.png"}]})

    def test_reference_scope_and_external(self):
        with tempfile.TemporaryDirectory() as td:
            src=Path(td)/"a.docx"
            w=Path(td)/"w"
            out=Path(td)/"pics"
            png=base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
            with ZipFile(src,"w") as z:
                z.writestr("word/document.xml",f'''<w:document xmlns:w="{blind.W}" xmlns:r="{figures.REL[:-1]}" xmlns:a="{figures.BLIP.split('|')[0]}"><w:body>
                <w:p><w:r><w:t>图</w:t><a:blip r:embed="ok"/><a:blip r:embed="ext"/><a:blip r:embed="other"/></w:r></w:p>
                <w:p><w:r><a:blip r:embed="ok"/></w:r></w:p></w:body></w:document>''')
                z.writestr("word/_rels/document.xml.rels",'''<Relationships>
                <Relationship Id="ok" Target="media/ok.png" Type="a/image"/>
                <Relationship Id="ext" TargetMode="External" Target="media/ok.png" Type="a/image"/>
                <Relationship Id="other" Target="media/other.png" Type="a/image"/></Relationships>''')
                z.writestr("word/media/ok.png",png)
                z.writestr("word/media/other.png",b'not PNG')
            blind.prepare(src,w,1,1)
            self.assertEqual(figures.extract(src,w,out),{"references":3,"exported":1})
            data=json.loads((out/"index.json").read_text("utf8"))
            self.assertEqual((out/data[0]["file"]).read_bytes(),png)
            self.assertTrue("skip" in data[1] and "skip" in data[2])
            with self.assertRaises(FileExistsError):figures.extract(src,w,out)
