"""Adversarial checks for chart relationships, fallback proofs and rehearsal reports."""
import sys
sys.dont_write_bytecode = True

from io import BytesIO
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET
from zipfile import ZipFile

if __package__:
    from .fixture_workspace import workspace
    from .test_empirical_bars import replace_member, rewrite_xml
else:
    from fixture_workspace import workspace
    from test_empirical_bars import replace_member, rewrite_xml

CODE = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(CODE))
try:
    import empirical_bars as bars
    import talk_proof as proof
finally:
    sys.path.pop(0)

try:
    from pptx import Presentation
except ImportError:
    Presentation = None


def comparison(kind="column", n=2):
    return {"type": kind, "categories": ["A", "B"], "unit": "%", "comment": "Control first",
            "series": [{"name": "Control", "values": [-1.2, 1.8], "note": "Mean"},
                       {"legend": "Active", "values": [-3.2, 4.5]},
                       {"legend": "C", "values": [0.1, 0]},
                       {"legend": "D", "values": [2, 3]}][:n]}


@unittest.skipUnless(Presentation, "PowerPoint writer unavailable")
class EditableCharts(unittest.TestCase):
    def build(self, plots):
        deck, payload = Presentation(), BytesIO()
        for i, spec in plots.items():
            page = deck.slides.add_slide(deck.slide_layouts[6])
            bars.draw_bars(page, [45, 50, 490, 265], spec, dark=(i % 2 == 0))
        deck.save(payload)
        return payload.getvalue()

    def test_three_chart_types_and_signed_two_to_four_series(self):
        plots = {1: comparison(), 2: comparison("line", 3), 3: comparison("bar", 4)}
        payload = self.build(plots)
        checks = bars.audit_bars(BytesIO(payload), plots)
        with ZipFile(BytesIO(payload)) as archive:
            for check in checks:
                spec = plots[check["page"]]
                self.assertEqual(check["type"], spec["type"])
                self.assertEqual(check["series"], bars.chart_series(spec))
                self.assertTrue(check["worksheet_equal"] and check["cache_equal"])
                self.assertEqual(check["negatives"], 2)
                self.assertLess(check["axis_bounds"][0], -3.2)
                self.assertGreater(check["axis_bounds"][1], 4.5)
                root = ET.fromstring(archive.read(check["part"]))
                self.assertEqual(root.find(".//{*}catAx/{*}crosses").get("val"), "autoZero")
                self.assertIsNotNone(root.find(".//{*}legend"))
                if spec["type"] == "line":
                    self.assertIsNotNone(root.find(".//{*}lineChart"))
                else:
                    self.assertEqual([n.get("val") for n in root.iter(bars.C + "invertIfNegative")],
                                     ["0"] * len(spec["series"]))
                _, cells = bars.read_cells(archive.read(check["workbook"]))
                self.assertEqual((cells["A2"], cells["B1"], cells["C1"]), ("A", "Control", "Active"))
                self.assertEqual(len(cells), 2 + len(spec["series"])*3)

    def test_single_series_line_bar_and_single_category(self):
        plots = {i: {"legend": "Count", "categories": ["A"], "values": [-2], "unit": "g",
                     "type": kind} for i, kind in enumerate(("line", "bar"), 1)}
        for check in bars.audit_bars(BytesIO(self.build(plots)), plots):
            self.assertEqual(check["values"], [-2])
            self.assertLess(check["axis_bounds"][0], -2)

    def test_multiseries_workbook_cache_order_and_type_tampering(self):
        plots = {1: comparison("bar", 4)}
        payload = self.build(plots)
        row = bars.audit_bars(BytesIO(payload), plots)[0]

        def alter_sheet(data):
            return replace_member(data, "xl/worksheets/sheet1.xml", lambda sheet:
                                  rewrite_xml(sheet, ".//{*}c[@r='E3']/{*}v", None, "78"))

        changed = replace_member(payload, row["workbook"], alter_sheet)
        with self.assertRaisesRegex(ValueError, "Worksheet observations"):
            bars.audit_bars(BytesIO(changed), plots)
        for path, attr, value in ((".//{*}ser[2]/{*}val/{*}numRef/{*}f", None, "Sheet1!$B$2:$B$3"),
                                  (".//{*}ser[3]//{*}numCache/{*}pt/{*}v", None, "999"),
                                  (".//{*}ser[4]/{*}order", "val", "0"),
                                  (".//{*}barDir", "val", "col")):
            with self.subTest(field=path), self.assertRaises(ValueError):
                changed = replace_member(payload, row["part"], lambda data:
                                         rewrite_xml(data, path, attr, value))
                bars.audit_bars(BytesIO(changed), plots)

    def test_multiseries_reopens_with_standard_library_only(self):
        root = workspace(self)
        plan, deck = root / "plan.json", root / "chart.pptx"
        plots = {1: comparison("line")}
        plan.write_text(json.dumps(plots), encoding="utf-8")
        deck.write_bytes(self.build(plots))
        run = subprocess.run([sys.executable, "-B", "-S", str(CODE / "empirical_bars.py"),
                              str(deck), str(plan)], capture_output=True, timeout=15)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(run.stdout)[0]["series"][1]["values"], [-3.2, 4.5])

    def test_bad_series_are_rejected_before_writing(self):
        spec = comparison()
        first, last = spec["series"]
        for edit in ({"series": [first]}, {"series": [last] * 5}, {"series": [last, last]},
                     {"series": [first, dict(last, values=[1])]},
                     {"series": [first, dict(last, unit="kg")]}, {"values": [1, 2]},
                     {"series": [first, dict(last, values=[True, 0])]}, {"type": "pie"}):
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                bars.chart_series(dict(spec, **edit))


class ProofAndRehearsal(unittest.TestCase):
    def test_office_lookup_includes_windows_console_entry(self):
        root = workspace(self)
        for program in ("soffice.com", "soffice", "libreoffice"):
            with self.subTest(program=program), patch.object(
                proof.shutil, "which", side_effect=lambda name: name if name == program else None
            ), patch.object(proof.subprocess, "run", side_effect=subprocess.TimeoutExpired(program, 1)) as run:
                with self.assertRaises(subprocess.TimeoutExpired):
                    proof._office_pdf(root / "demo.pptx", root)
                self.assertEqual(run.call_args.args[0][0], program)

    def test_wireframes_have_svg_and_marked_png_per_page(self):
        root = workspace(self)
        deck = root / "demo.pptx"
        deck.write_bytes(b"Offline fixture")
        frames = [{"page": page, "key": "Assertion", "box": [32, 46, 460, 90],
                   "text": "Fig. 1 显著增加", "points": 19} for page in (1, 2)]
        with patch.object(proof.shutil, "which", return_value=None):
            report = proof.inspect_talk(deck, root, frames, 720, 405)
        self.assertEqual(report["mode"], "wireframe")
        self.assertEqual(len(report["previews"]), 2)
        self.assertEqual(len(report["png_previews"]), 2)
        for index, (svg, raster) in enumerate(zip(report["previews"], report["png_previews"]), 1):
            markup = (root / svg).read_text(encoding="utf-8")
            self.assertIn(f"WIREFRAME ONLY  |  PAGE {index:03d}", markup)
            png = (root / raster).read_bytes()
            self.assertTrue(png.startswith(b"\x89PNG"))
            self.assertGreaterEqual(int.from_bytes(png[16:20], "big"), 1280)

    @unittest.skipUnless(proof.pdf_engine, "PDF renderer unavailable")
    def test_blank_detection_distinguishes_black_text_from_empty_page(self):
        root = workspace(self)
        deck = root / "demo.pdf"
        with proof.pdf_engine.open() as document:
            document.new_page(width=720, height=405).insert_text((54, 90), "Evidence", fontsize=22)
            document.new_page(width=720, height=405)
            document.save(str(deck))
        frames = [{"page": n, "key": "proof", "kind": "picture", "box": [30, 30, 200, 90]}
                  for n in (1, 2)]
        report = proof.inspect_talk(deck, root, frames, 720, 405)
        self.assertEqual([i["page"] for i in report["issues"] if i["key"] == "blank"], [2])

    def test_rehearsal_flags_only_affected_pages_and_preserves_titles(self):
        job = {"opening": {"subject": "Growth", "speech": "A brief introduction here."},
               "sections": [{"assertion": "Results", "speech": "测量方法" * 20},
                            {"assertion": "Results", "speech": {"explain": "Explain the trend.", "_comment": ["x"]}}]}
        timings = [{"seconds": value} for value in (5, 5, 55)]
        render = {"issues": [{"page": 2, "key": "Title", "reason": "Text exceeds its frame"}]}
        contrast = {"checks": [{"page": 3, "key": "Citation", "passed": False, "ratio": 3.1}]}
        audits = proof.rehearsal_audits(job, timings, render, contrast,
                                        ["Slide 3. Repeated visible claim"],
                                        [{"slide": 2, "warnings": ["Check the summary"]}])
        self.assertEqual(audits["storyline_audit"]["titles"], ["Growth", "Results", "Results"])
        self.assertFalse(audits["storyline_audit"]["passed"])
        self.assertEqual([page["status"] for page in audits["pacing_audit"]["pages"]],
                         ["ok", "rushed", "sparse"])
        self.assertEqual(audits["pacing_audit"]["budget_seconds"], 65)
        fixes = audits["repair_plan"]
        self.assertTrue(all(set(row) == {"page", "severity", "category", "detail", "suggested_action"}
                            for row in fixes))
        self.assertEqual({row["page"] for row in fixes}, {2, 3})
        self.assertTrue({"storyline", "layout", "contrast", "pacing", "narration", "evidence",
                         "boundary"} <= {row["category"] for row in fixes})


if __name__ == "__main__":
    unittest.main()
