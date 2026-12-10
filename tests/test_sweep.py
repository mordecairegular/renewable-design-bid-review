import unittest, sys, tempfile, json
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"skills"/"review-renewable-design-bids"/"scripts"))
import sweep, blind


class TestTopics(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.w=Path(self.temp.name)
        self.out=self.w/"loc.json"
        self.body=self.w/"body.jsonl"
        rows=[{"p":14,"text":"由主机成套提供","cell":"3.1.3"},
              {"p":15,"text":"年均上网电价和上网电量"},
              {"p":16,"text":"本 区水系包含多个汇水分区。"},
              {"p":17,"text":"220 kV，250 MW，15 台"}]
        self.body.write_text("".join(json.dumps(x)+"\n" for x in rows),encoding="utf-8")
        blind.write_new(self.w/"manifest.json",{"range":[14,17],"exported":4,"body":blind.digest(self.body)})
        (self.w/"key.json").write_text("故意无效的批注文件",encoding="utf-8")

    def test_selected_fields(self):
        self.assertEqual(sweep.collect(self.w,["scope","meter"],self.out),{"scope":1,"meter":1})
        groups=json.loads(self.out.read_text("utf-8"))["groups"]
        self.assertEqual(groups["scope"]["rows"][0]["cell"],"3.1.3")
        self.assertEqual(groups["meter"]["rows"][0]["hits"],["上网电价","上网电量"])
        self.assertNotIn("water",groups)

    def test_spacing_and_water(self):
        self.assertEqual(sweep.collect(self.w,["spacing","water"],self.out),{"spacing":1,"water":1})
        self.assertEqual(json.loads(self.out.read_text("utf-8"))["groups"]["spacing"]["rows"][0]["p"],16)

    def test_invalid_or_tampered(self):
        with self.assertRaises(ValueError):
            sweep.collect(self.w,[],self.out)
        self.body.write_text("{}",encoding="utf-8")
        with self.assertRaises(ValueError):
            sweep.collect(self.w,["meter"],self.out)
        self.assertFalse(self.out.exists())

    def test_preserve_existing_output(self):
        with self.assertRaises(FileExistsError):
            sweep.collect(self.w,["water"],self.body)
