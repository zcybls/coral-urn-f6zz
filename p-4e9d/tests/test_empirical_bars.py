import sys; sys.dont_write_bytecode = True

from decimal import Decimal
from io import BytesIO
import json
from pathlib import Path
import subprocess
import unittest

if __package__:
    from .fixture_workspace import workspace
else:
    from fixture_workspace import workspace
from unittest.mock import patch
import xml.etree.ElementTree as ET
from zipfile import ZipFile

CODE = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(CODE))
try:
    import empirical_bars as bars
except ImportError:
    raise
finally:
    sys.path.pop(0)

try:
    from pptx import Presentation
except ImportError:
    Presentation = None


TITER = {"categories": ["F07", "F08"], "values": [-1.2, 0.8],
         "legend": "Titer change", "unit": "g/L"}
RECT = [44, 76, 510, 258]


def replace_member(blob, name, change):
    revised = BytesIO()
    with ZipFile(BytesIO(blob)) as original, ZipFile(revised, "w") as output:
        if name not in original.namelist():
            raise AssertionError(name)
        for member in original.infolist():
            data = original.read(member.filename)
            output.writestr(member, change(data) if member.filename == name else data)
    return revised.getvalue()


def rewrite_xml(payload, expression, attribute, value):
    root = ET.fromstring(payload)
    target = root.find(expression)
    if target is None:
        raise AssertionError(expression)
    if attribute:
        target.set(attribute, value)
    else:
        target.text = value
    return ET.tostring(root, encoding="utf-8")


class NativeBars(unittest.TestCase):
    def setUp(self):
        folder = workspace(self)
        self.root = folder
        self.deck = self.root / "culture.pptx"

    def build(self, plots):
        if Presentation is None or bars.CategoryChartData is None:
            with self.assertRaisesRegex(ValueError, "python-pptx"):
                bars.draw_bars(None, RECT, TITER)
            return False
        talk = Presentation()
        for page in range(1, max(plots) + 1):
            slide = talk.slides.add_slide(talk.slide_layouts[6])
            if page in plots:
                frame = bars.draw_bars(slide, RECT, plots[page], dark=(page % 2 == 0))
                self.assertTrue(frame.has_chart)
                self.assertFalse(frame.chart.series[0].invert_if_negative)
        talk.save(str(self.deck))
        return True

    def test_signed_worksheet_cache_and_native_columns(self):
        plots = {2: TITER, 4: dict(TITER, legend="Enzyme activity", unit="U/mL", values=[0, 4.25])}
        if not self.build(plots):
            return
        records = bars.audit_bars(self.deck, plots)
        self.assertEqual([row["page"] for row in records], [2, 4])
        row = records[0]
        self.assertTrue(row["worksheet_equal"] and row["cache_equal"])
        self.assertEqual(row["negatives"], 1)
        self.assertFalse(row["inversion"])
        with ZipFile(self.deck) as deck:
            chart = ET.fromstring(deck.read(row["part"]))
            self.assertEqual(chart.find(".//{*}invertIfNegative").get("val"), "0")
            self.assertEqual(chart.find(".//{*}barDir").get("val"), "col")
            self.assertEqual(chart.find(".//{*}catAx/{*}crosses").get("val"), "autoZero")
            step = float(chart.find(".//{*}valAx/{*}majorUnit").get("val"))
            self.assertAlmostEqual(row["axis_bounds"][0] % step, 0)
            self.assertEqual([p.text for p in chart.findall(".//{*}numCache/{*}pt/{*}v")],
                             ["-1.2", "0.8"])
            _, cells = bars.read_cells(deck.read(row["workbook"]))
            self.assertEqual(cells, {"A2": "F07", "A3": "F08", "B1": "Titer change",
                                     "B2": Decimal("-1.2"), "B3": Decimal("0.8")})
        with self.assertRaises(ValueError):
            bars.audit_bars(self.deck, {2: TITER})
        with self.assertRaises(ValueError):
            bars.audit_bars(self.deck, {1: TITER, 4: plots[4]})

    def test_singleton_and_zero_only_ranges(self):
        for observations in ([-1.2], [0], [-7, -2], [0, 0], [0.14, 0.91]):
            with self.subTest(values=observations):
                lo, hi = bars.chart_bounds(observations)
                self.assertLess(lo, hi)
                self.assertLessEqual(lo, min(0, *observations))
                self.assertGreaterEqual(hi, max(0, *observations))
                spec = dict(TITER, categories=TITER["categories"][:len(observations)],
                            values=observations)
                if self.build({1: spec}):
                    stats = bars.audit_bars(self.deck, {1: spec})[0]
                    self.assertEqual(stats["axis_bounds"], [lo, hi])

    def test_chart_corruption_stops_release(self):
        if not self.build({1: TITER}):
            return
        original = self.deck.read_bytes()
        part = bars.audit_bars(self.deck, {1: TITER})[0]["part"]
        for pattern, key, value in (
                (".//{*}invertIfNegative", "val", "1"),
                (".//{*}numCache/{*}pt/{*}v", None, "1.2"),
                (".//{*}strCache/{*}pt/{*}v", None, "Titer gain"),
                (".//{*}valAx/{*}scaling/{*}min", "val", "0"),
                (".//{*}valAx/{*}majorUnit", "val", "0.7"),
                (".//{*}catAx/{*}crosses", "val", "min"),
                (".//{*}val/{*}numRef/{*}f", None, "Sheet1!$B$3:$B$4")):
            with self.subTest(field=pattern):
                bad = replace_member(original, part, lambda xml: rewrite_xml(xml, pattern, key, value))
                self.deck.write_bytes(bad)
                with self.assertRaises(ValueError):
                    bars.audit_bars(self.deck, {1: TITER})

    def test_workbook_only_tampering_fails_with_intact_cache(self):
        if not self.build({1: TITER}):
            return
        info = bars.audit_bars(self.deck, {1: TITER})[0]
        with ZipFile(self.deck) as package:
            chart = package.read(info["part"])

        def switch_value(xml):
            return rewrite_xml(xml, ".//{*}c[@r='B2']/{*}v", None, "1.2")

        def change_sheet(blob):
            return replace_member(blob, "xl/worksheets/sheet1.xml", switch_value)

        self.deck.write_bytes(replace_member(self.deck.read_bytes(), info["workbook"], change_sheet))
        with ZipFile(self.deck) as package:
            self.assertEqual(chart, package.read(info["part"]))
        with self.assertRaisesRegex(ValueError, "Worksheet observations"):
            bars.audit_bars(self.deck, {1: TITER})

    def test_reject_bad_categories_and_inexact_data(self):
        for assignment in ({"categories": ["F07", "F07"]}, {"categories": ["F08"]},
                           {"unit": ""}, {"legend": "=SUM(B2:B3)"},
                           {"values": [True, 0.8]}, {"values": [float("nan"), 0.8]},
                           {"values": [0.8, float("inf")]}, {"values": ["ND", 0.8]}):
            with self.subTest(assignment=assignment), self.assertRaises(ValueError):
                bars.chart_inputs(dict(TITER, **assignment))
        with patch.object(bars, "CategoryChartData", None), self.assertRaisesRegex(
                ValueError, "python-pptx"):
            bars.draw_bars(None, RECT, TITER)
        with self.assertRaises(ValueError):
            bars.audit_bars(self.deck, {0: TITER})

    def test_cli_audits_without_site_packages(self):
        cmd = [sys.executable, "-B", "-S", str(CODE / "empirical_bars.py")]
        usage = subprocess.run(cmd + ["--help"], capture_output=True, timeout=15)
        self.assertEqual(usage.returncode, 0, usage.stderr)
        self.assertIn(b"usage:", usage.stdout)
        if not self.build({1: TITER}):
            return
        plan = self.root / "signed.json"
        plan.write_bytes(json.dumps({"1": TITER}).encode("utf-8"))
        result = subprocess.run(cmd + [str(self.deck), str(plan)], capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)[0]["values"], TITER["values"])


if __name__ == "__main__":
    unittest.main()
