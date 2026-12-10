"""No project data or network access needed."""
import importlib.util
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "skills/review-renewable-design-bids/scripts/recalc.py"
spec = importlib.util.spec_from_file_location("rdb_recalc", SCRIPT)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def case(kind, *values):
    return dict(id="X", kind=kind, source="合成稿 §3，表2 第4行",
                data=dict(zip(m.SCHEMAS[kind].split(), values)))


def calc(kind, *values):
    return m.check(case(kind, *values))["result"]


class Recalc(unittest.TestCase):
    def test_wind_limit(self):
        a = calc("wind", 1.2, 100, 4, 400)
        self.assertAlmostEqual(a["inflow_kW"], 96*math.pi)
        self.assertTrue(a["exceeds_inflow"])
        self.assertFalse(calc("wind", 1.2, 100, 0, 0)["exceeds_inflow"])

    def test_energy(self):
        a = calc("energy", 80, 200000, 180000, 8760)
        self.assertEqual(a["delivered_h"], 2250)
        self.assertEqual(a["curtailed_pct"], 10)
        self.assertTrue(calc("energy", 1, 50, 40, 24)["exceeds_period"])
        self.assertIsNone(calc("energy", 8, 0, 0, 8784)["curtailed_pct"])
        with self.assertRaises(ValueError):
            calc("energy", 8, 5, 10, 8784)

    def test_voltage(self):
        a = calc("pv", 26, 50, -.3, -15, 1450)
        self.assertAlmostEqual(a["cold_V"], 1456)
        self.assertEqual(a["upper_modules"], 25)
        self.assertTrue(a["exceeds_voltage"])

    def test_exact_boundaries(self):
        r = calc("pv", 25, 50, -.3, -15, 1400)
        self.assertFalse(r["exceeds_voltage"])
        self.assertEqual(r["upper_modules"], 25)
        self.assertEqual(r["margin_V"], 0)
        self.assertEqual(calc("sum", [0.1, 0.2], 0.3)["sum_minus_reported_wan"], 0)

    def test_reactive(self):
        a = calc("circuit", 18, 10, 1100)
        self.assertAlmostEqual(a["current_A"], 1800/math.sqrt(3))
        self.assertFalse(a["exceeds_ampacity"])

    def test_sum(self):
        self.assertAlmostEqual(calc("sum", [120, -4, 10.2], 120)["sum_minus_reported_wan"], 6.2)

    def test_cashflows(self):
        a = calc("finance", [-100, 230, -132], 5, 0)
        b = calc("finance", [-100, 230, -132], 5, 1)
        self.assertAlmostEqual(a["fnpv_wan"]/1.05, b["fnpv_wan"])
        self.assertTrue(a["multiple_roots_possible"])
        self.assertEqual([round(x, 5) for x in a["irr_candidates_pct"]], [10, 20])
        self.assertEqual(calc("finance", [25, 30, 0], 0, 1)["irr_candidates_pct"], [])
        self.assertAlmostEqual(calc("finance", [-100, 95], 0, 0)["irr_candidates_pct"][0], -5)
        self.assertEqual(len(calc("finance", [-100, 200, -100], 0, 0)["irr_candidates_pct"]), 1)

    def test_bad_data(self):
        for k in [("pv", 22.5, 50, -.3, -15, 1600),
                  ("wind", 1.2, 100, 3, True), ("finance", [0, 0], 3, 0),
                  ("finance", [1, 2], -100, 1), ("circuit", 10, 0, 10),
                  ("sum", [10, float("nan")], 3)]:
            with self.assertRaises(ValueError):
                calc(*k)
        c = case("sum", [10, 20], 30)
        with self.assertRaises(ValueError):
            m.run(dict(cases=[c, c]))
        for src in ["", {"total_wan":"表 A3"}, None]:
            with self.assertRaises(ValueError):
                m.check(dict(c, source=src))
        with self.assertRaises(ValueError):
            m.check(dict(c, data={"items_yuan":[1000, 2000], "total_wan":0.3}))

    def test_cli_and_example(self):
        raw = (SCRIPT.parents[1]/"references/recalc.md").read_text(encoding="utf-8").split("~~~json\n")[1].split("~~~")[0]
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp)/"复算.json"
            for text, expected in [(raw, 0), ('{"cases": [],"cases": []}', 2)]:
                p.write_text(text, encoding="utf-8-sig")
                proc = subprocess.run([sys.executable, str(SCRIPT), str(p)], capture_output=True)
                self.assertEqual(proc.returncode, expected, proc.stderr)
                if expected:
                    self.assertFalse(proc.stdout)
                else:
                    self.assertEqual(len(json.loads(proc.stdout)["results"]), 6)
