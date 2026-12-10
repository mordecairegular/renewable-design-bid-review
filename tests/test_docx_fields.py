"""Synthetic packages for the optional DOCX property inspection entry point."""
from contextlib import redirect_stderr
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import warnings
from zipfile import ZipFile

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/review-renewable-design-bids/scripts"
sys.path.insert(0, str(SCRIPTS))
import docx_fields as d

FMT = "{" + d.STANDARD_FMTID.upper() + "}"
G = "d12abfba-1856-4b00-948e-504898559b8b"
G2 = "ba3aced3-bec0-47fa-b7c1-60c96c9ebedd"
NS = " ".join(f'xmlns:{p}="{uri}"' for p, uri in d.ROOTS.items())


def part(root, contents):
    return f"<{root} {NS}>{contents}</{root}>"


def property_xml(name, value, pid=2):
    return f'<cust:property name="{name}" pid="{pid}" fmtid="{FMT}"><vt:lpwstr>{value}</vt:lpwstr></cust:property>'


class DocxFieldsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def add(self, filename, *, custom="", template="Normal.dotm", settings="", override=None):
        target = self.folder / filename
        parts = {
            "word/document.xml": part("w:document", "<w:body/>"),
            "docProps/core.xml": part("cp:coreProperties", "<dc:creator>private-author</dc:creator>"
                                      "<cp:lastModifiedBy>private-editor</cp:lastModifiedBy>"
                                      "<dcterms:created>2023-06-10T01:00:00Z</dcterms:created>"),
            "docProps/app.xml": part("ep:Properties", f"<ep:Template>{template}</ep:Template>"),
            "docProps/custom.xml": part("cust:Properties", custom),
            "word/settings.xml": part("w:settings", settings),
        }
        parts.update(override or {})
        with ZipFile(target, "w") as package:
            for name, data in parts.items():
                if data is not None:
                    package.writestr(name, data)
        return target

    def read(self, name, **kwargs):
        return d.inspect(self.add(name + ".docx", **kwargs), name, {"Trace"}, document_id=True)

    def test_format_id_does_not_imply_matching_guid_value(self):
        a = self.read("A", custom=property_xml("Trace", G))
        b = self.read("B", custom=property_xml("Trace", G2))
        self.assertEqual(a["fields"][-1]["status"], "field_missing")
        self.assertTrue(any(f.get("meaning") == "standard_property_set_format_id" and f["value"] == FMT for f in a["fields"]))
        groups = d.compare_fields([a, b])
        self.assertFalse(any(g["kind"] == "named_custom_guid" or "@fmtid" in g["field"] for g in groups))
        self.assertTrue(any(g["field"].endswith("#ep:Template") for g in groups))

    def test_guid_namespace_selection_and_location(self):
        obj = f'<w15:docId w15:val="{{{G.upper()}}}"/>'
        a = self.read("A", custom=property_xml("Trace", G), settings=obj)
        b = self.read("B", custom=property_xml("Trace", "{" + G.upper() + "}"), settings=obj)
        c = self.read("C", custom=property_xml("Other", G), settings=f'<w:docId w:val="{G}"/>')
        groups = [g for g in d.compare_fields([a,b,c]) if g["kind"] == "named_custom_guid" or "docId" in g["field"]]
        self.assertEqual(len(groups), 2)
        for g in groups:
            self.assertEqual([o["file"] for o in g["occurrences"]], ["A", "B"])
        self.assertIn("docProps/custom.xml#cust:property[1]/vt:lpwstr",
                      [o["location"] for g in groups for o in g["occurrences"]])

    def test_private_values_and_paths_stay_out_of_default_report(self):
        a = self.add("a.docx", custom=property_xml("Other", "private-note"), template="C:/private-location/t.dotx")
        doc = d.inspect(a,"A",set())
        result = json.dumps(doc)
        for word in ("private-note", "private-author", "private-editor", "private-location", "word/settings.xml"):
            self.assertNotIn(word, result)
        self.assertIn("withheld_path", result)
        self.assertIn("private-author", json.dumps(d.inspect(a,"A",set(),authors=True)))

    def test_invalid_or_ambiguous_custom_values_are_not_matched(self):
        a = self.read("A", custom=property_xml("Trace", G) + property_xml("Trace", G, 3))
        b = self.read("B", custom=property_xml("Trace", "{" + G))
        c = self.read("C", custom=property_xml("Trace", G).replace("vt:lpwstr", "dc:creator"))
        for doc, status in [(a, "duplicate_property_name"), (b, "not_guid"), (c, "unsupported_value_type")]:
            self.assertTrue(any(f["status"] == status for f in doc["fields"]))
        self.assertFalse(any(g["kind"] == "named_custom_guid" for g in d.compare_fields([a,b,c])))

    def test_partial_package_coverage_retains_other_fields(self):
        a = self.read("A", override={"docProps/custom.xml": "<x>", "docProps/core.xml": None})
        b = self.read("B", override={"docProps/custom.xml": "<Properties/>", "docProps/app.xml": "<!DOCTYPE x><x/>"})
        for doc, label in ((a,"unreadable_part"),(b,"unsupported_root")):
            self.assertTrue(any(x.get("selected_property") == "Trace" and x["status"] == label for x in doc["fields"]))
        self.assertEqual(b["parts"]["docProps/app.xml"], "unsupported_xml")
        self.assertEqual(a["parts"]["docProps/core.xml"], "part_missing_at_path")
        self.assertTrue(any(f.get("value") == "Normal.dotm" for f in a["fields"]))
        self.assertEqual(d.compare_fields([a,b]), [])

    def test_package_aliases_duplicate_parts_and_cli_exit(self):
        a = self.add("a.docx")
        b = self.add("b.docx")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            with ZipFile(b, "a") as pkg:
                pkg.writestr("docProps/app.xml", part("ep:Properties", ""))
        result = subprocess.run([sys.executable, "-B", str(SCRIPTS/"docx_fields.py"), str(a), str(b)],
                                capture_output=True, check=True)
        report = json.loads(result.stdout)
        self.assertEqual(report["documents"][1]["parts"]["docProps/app.xml"], "duplicate_part")
        self.assertEqual([row["file"] for row in report["documents"]], ["D1", "D2"])
        b.write_bytes(b"not a package")
        failure = subprocess.run([sys.executable, "-B", str(SCRIPTS/"docx_fields.py"), str(a), str(b)], capture_output=True)
        self.assertEqual(failure.returncode, 1)
        self.assertEqual(json.loads(failure.stdout)["documents"][1]["package_status"], "unreadable_package")
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as error:
            d.main([str(a), str(a)])
        self.assertEqual(error.exception.code, 2)
