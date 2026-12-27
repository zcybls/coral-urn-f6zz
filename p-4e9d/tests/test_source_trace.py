import sys; sys.dont_write_bytecode = True

import contextlib
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import subprocess
import unittest

if __package__:
    from .fixture_workspace import workspace
else:
    from fixture_workspace import workspace
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
try:
    import source_trace as trace
except ImportError:
    raise
finally:
    sys.path.pop(0)


CHANGES = "Titer change was -1.2 g/L for F07 and 0.8 g/L for F08."
COMPARISON = "Chen et al. reported a baseline titer of 6.4 g/L."
DIAGRAM = "The schematic traces glucose through pyruvate to lactate."
PLOT = {"categories": ["F07", "F08"], "values": [-1.2, 0.8],
        "unit": "g/L", "legend": "Titer change"}


def entry(excerpt=CHANGES, claim="The strains differ in the direction of titer change"):
    return {"assertion": claim, "support": {"file": "assay.md", "page": 1,
                                            "quote": excerpt, "kind": "measured",
                                            "attribution": "Fermentation report"},
            "beats": ["Review the stated measurement context"],
            "speech": {"explain": "Read the comparison in its original setting.",
                       "qualify": "The comparison covers the reported batches.",
                       "bridge": "Next consider the interpretation limits."}}


class EvidenceTrace(unittest.TestCase):
    def test_caption_selects_same_column_on_rotated_page(self):
        source, target = self.src / "strains.pdf", self.root / "right.png"
        if trace.pdf_engine is None or trace.Image is None:
            with self.assertRaisesRegex(ValueError, "PyMuPDF"):
                trace.capture_figure(source, target, caption="Fig. 2")
            return
        with contextlib.redirect_stdout(sys.stderr), trace.pdf_engine.open() as book:
            page = book.new_page(width=600, height=410)
            for left, label in ((30, "Fig. 20. OD600"), (330, "Fig. 2. Titer (g/L)")):
                page.draw_rect((left, 50, left+230, 280), width=2)
                page.draw_line((left+10, 250), (left+200, 100), width=4)
                page.insert_text((left, 302), label, fontsize=12)
            page.set_rotation(90)
            book.save(str(source))
        with self.assertRaisesRegex(ValueError, "isolate"):
            trace.capture_figure(source, target)
        with self.assertRaisesRegex(ValueError, "unique"):
            trace.capture_figure(source, target, caption="Fig. 3")
        proof = trace.capture_figure(source, target, caption="Fig. 2")
        self.assertEqual(proof["method"], "same-column caption")
        self.assertGreater(proof["crop"][1], .5)
        self.assertTrue(target.read_bytes().startswith(b"\x89PNG"))

    def setUp(self):
        fixture = workspace(self)
        self.root = fixture.resolve()
        self.src = self.root / "article"
        self.src.mkdir()
        self.paper = self.src / "assay.md"
        self.paper.write_bytes((CHANGES + "\n" + DIAGRAM + "\f" + COMPARISON).encode())
        self.chart = dict(entry(), plot=deepcopy(PLOT))

    def verify(self, plan):
        before = self.paper.read_bytes()
        checked = trace.check_evidence(self.src, plan)
        self.assertEqual(before, self.paper.read_bytes())
        self.assertEqual(checked["digest"], hashlib.sha256(before).hexdigest())
        return checked

    def test_pairing_signs_and_reverse_order(self):
        output = self.verify(self.chart)
        self.assertEqual(output["plot"], PLOT)
        reverse = deepcopy(self.chart)
        reverse["plot"]["categories"].reverse()
        reverse["plot"]["values"].reverse()
        self.assertEqual(self.verify(reverse)["plot"]["values"], [0.8, -1.2])
        for values in ([0.8, -1.2], [1.2, 0.8], [True, 0.8], [-1.2], [-1.2, -1.2]):
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.verify(dict(self.chart, plot=dict(PLOT, values=values)))

    def test_signed_readings_cannot_move_to_another_strain(self):
        bad = dict(self.chart, beats=["F08 changed by -1.2 g/L"])
        with self.assertRaisesRegex(ValueError, "wrong category"):
            self.verify(bad)
        self.verify(dict(self.chart, beats=["F07 changed by -1.2 g/L"]))

    def test_respectively_and_explicitly_labeled_units(self):
        statement = "Titer change for F07 and F08 was −1.2 and 0.8 g/L, respectively."
        self.paper.write_bytes(statement.encode())
        self.chart["support"]["quote"] = statement
        self.assertEqual(self.verify(self.chart)["plot"]["values"], PLOT["values"])
        for wrong in (dict(PLOT, unit="mg/L"), dict(PLOT, unit="mmol"),
                      dict(PLOT, legend="Vmax"), dict(PLOT, categories=["F07", "F09"])):
            with self.subTest(plot=wrong), self.assertRaises(ValueError):
                self.verify(dict(self.chart, plot=wrong))

    def test_exact_unicode_and_physical_page(self):
        report = "OD600 was measured for F07 with CO₂ at 37 °C."
        self.paper.write_bytes(report.replace("measured for", "measured\n  for").encode())
        self.assertEqual(self.verify(entry(report))["quote"], report)
        for phrase in (report.replace("CO₂", "CO2"), report.replace("OD600", "OD610"),
                       report.replace("37", "38")):
            with self.subTest(phrase=phrase), self.assertRaisesRegex(ValueError, "cited physical page"):
                self.verify(entry(phrase))
        for changed in ("OD620 was used", "The measurement was taken for F09"):
            with self.subTest(claim=changed), self.assertRaisesRegex(ValueError, "identifier"):
                self.verify(entry(report, changed))
        missing = entry(report)
        missing["support"]["page"] = 2
        with self.assertRaisesRegex(ValueError, "page"):
            self.verify(missing)

    def test_physical_pdf_typography_preserves_numbers_and_symbols(self):
        section = entry("The final flask produced 6.4 g/L (F07).")
        section["support"]["file"] = "source.pdf"
        (self.src / "source.pdf").write_bytes(b"source fixture")
        for text in ("The \ufb01nal   \ufb02ask pro-\nduced 6.4 g/L \uff08F07\uff09\u3002",
                     "The final fla\nsk produced 6.4 g/L (F07)."):
            with patch.object(trace, "page_text", return_value=text):
                result = trace.check_evidence(self.src, section)
                self.assertTrue(result["warnings"])
        for text in ("The final flask produced -6.4 g/L (F07).",
                     "The final flask produced 6.4 mg/L (F07).",
                     "The final flask produced 6.4 g/L (F08).",
                     "The final flask did not produce 6.4 g/L (F07)."):
            with patch.object(trace, "page_text", return_value=text), self.assertRaises(ValueError):
                trace.check_evidence(self.src, section)

    def test_native_table_rejects_transposed_or_invented_readings(self):
        table = {"headers": ["Strain", "Titer change (g/L)"], "rows": [["F07", -1.2], ["F08", 0.8]]}
        self.assertEqual(self.verify(dict(entry(), table=table))["table"]["rows"][0][1], "-1.2")
        for rows in ([["F07", .8], ["F08", -1.2]], [["F07", 0]], [["F07", True]], [["F07"]]):
            with self.assertRaises(ValueError):
                self.verify(dict(entry(), table=dict(table, rows=rows)))

    def test_weak_anchor_keeps_signed_readings_and_checks_the_actual_page(self):
        summary = "F07 declined by -1.2 g/L while F08 rose by 0.8 g/L."
        for quote in (summary, "Titer change was -1.2 g/L for F07, and 0.8 g/L for F08!",
                      "The strains moved in different directions."):
            with self.subTest(quote=quote), self.assertRaisesRegex(ValueError, "^Quote is not present on the cited physical page$"):
                self.verify(dict(entry(quote), plot=deepcopy(PLOT)))
        for quote in (CHANGES.replace(" g/L", "g/L"), CHANGES.replace("change was", "change\n was")):
            with self.subTest(quote=quote):
                result = self.verify(dict(entry(quote), plot=deepcopy(PLOT)))
                self.assertEqual(result["anchor_status"], "unverified_warning")
                self.assertTrue(result["warnings"])
                self.assertEqual(result["plot"], PLOT)
        self.assertEqual(self.verify(self.chart)["anchor_status"], "verified")
        trial = deepcopy(self.chart)
        del trial["support"]["quote"]
        trial["support"]["summary"] = summary
        checked = self.verify(trial)
        self.assertEqual(checked["anchor_status"], "unverified_warning")
        self.assertTrue(checked["paraphrase"])
        with self.assertRaisesRegex(ValueError, "category"):
            self.verify(dict(trial, plot=dict(PLOT, values=[0.8, -1.2])))
        for text in ("F07 changed by 0.8 g/L and F08 by -1.2 g/L.",
                     "F07 declined by -1.3 g/L and F08 rose by 0.8 g/L.",
                     "The strains moved in different directions."):
            trial["support"]["summary"] = text
            with self.subTest(summary=text), self.assertRaises(ValueError):
                self.verify(trial)

    def test_prior_attribution(self):
        record = entry(COMPARISON, "Chen et al. reported a 6.4 g/L baseline.")
        record["support"].update(page=2, kind="prior", attribution="Chen et al.")
        self.assertEqual(self.verify(record)["kind"], "prior")
        with self.assertRaisesRegex(ValueError, "attribution"):
            self.verify(dict(record, assertion="The earlier baseline was 6.4 g/L"))
        record["support"]["kind"] = "measured"
        with self.assertRaisesRegex(ValueError, "prior baseline"):
            self.verify(record)

    def test_schematic_stages_are_supplied(self):
        flow = entry(DIAGRAM, "The pathway links glucose to lactate")
        flow["support"]["kind"] = "schematic"
        flow["diagram"] = ["Glucose", "Pyruvate", "Lactate"]
        self.assertEqual(self.verify(flow)["diagram"], flow["diagram"])
        with self.assertRaisesRegex(ValueError, "Schematic label"):
            self.verify(dict(flow, diagram=["Glucose", "Acetate"]))
        with self.assertRaisesRegex(ValueError, "schematic"):
            self.verify(dict(flow, plot=PLOT))

    def test_notes_and_claim_fidelity(self):
        for value in ("Two phases. Both change.", "Titer rose by 1.2 g/L", "Strain F09 differed"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.verify(dict(self.chart, assertion=value))
        bad = deepcopy(self.chart)
        bad["speech"]["qualify"] = "This result covers 20 batches."
        self.verify(bad)  # Spoken counts do not assert a measured quantity.
        bad["speech"]["qualify"] = "The extract weighed 20 mg."
        with self.assertRaisesRegex(ValueError, "numeric"):
            self.verify(bad)
        with self.assertRaisesRegex(ValueError, "unit"):
            self.verify(dict(self.chart, beats=["A shift of 0.8 mg/L"]))

    def test_reject_path_escape_and_unsupported_reference(self):
        for filename in ("../draft.md", "..\\outside.md", "untested.csv", "absent.txt"):
            plan = entry()
            plan["support"]["file"] = filename
            with self.subTest(file=filename), self.assertRaises(ValueError):
                self.verify(plan)

    def test_standalone_cli_and_dependency_gaps(self):
        path = self.root / "support.json"
        path.write_bytes(json.dumps(self.chart).encode())
        cmd = [sys.executable, "-B", "-S", str(SCRIPTS / "source_trace.py")]
        result = subprocess.run(cmd + [str(self.src), str(path)], capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["quote"], CHANGES)
        with patch.object(trace, "pdf_engine", None):
            with self.assertRaisesRegex(ValueError, "PyMuPDF"):
                trace.page_text(self.root / "page.pdf", 1)
            with self.assertRaisesRegex(ValueError, "PyMuPDF"):
                trace.capture_figure(self.src / "page.pdf", self.root / "x.png")
        self.assertFalse((self.root / "x.png").exists())

    def test_figure_regions(self):
        for invalid in ((0, 1, 1, 0), [-1, 0, 1, 1], [0, 0, True, 1], [0, .6, 1, 1.5]):
            with self.subTest(area=invalid), self.assertRaises(ValueError):
                trace.capture_figure(self.src / "panel.pdf", self.root / "area.png", region=invalid)
        self.assertEqual(trace._fractions(None), [0.0, 0.0, 1.0, 1.0])

    def test_300_dpi_pdf_and_automatic_crop(self):
        src = self.src / "panel.pdf"
        dest = self.root / "crop.png"
        if trace.pdf_engine is None or trace.Image is None:
            with self.assertRaisesRegex(ValueError, "PyMuPDF and Pillow"):
                trace.capture_figure(src, dest)
            self.assertFalse(dest.exists())
            return
        with contextlib.redirect_stdout(sys.stderr), trace.pdf_engine.open() as doc:
            page = doc.new_page(width=260, height=190)
            page.insert_text((15, 22), CHANGES, fontsize=8)
            page.draw_rect((45, 60, 209, 120), color=(0.1, 0.3, 0.6))
            page.draw_line((52, 115), (205, 68), color=(0.1, 0.4, 0.2), width=2)
            page.insert_text((76, 138), "OD600", fontsize=9)
            page.insert_text((20, 176), "Fig. 1 Culture trace", fontsize=8)
            doc.save(str(src))
        original = src.read_bytes()
        plan = deepcopy(self.chart)
        plan["support"]["file"] = src.name
        self.assertEqual(trace.check_evidence(self.src, plan)["quote"], CHANGES)
        result = trace.capture_figure(src, dest)
        self.assertEqual(result["dpi"], 300)
        self.assertGreater(result["crop"][1], .15)
        self.assertLess(result["crop"][3], .89)
        self.assertGreater(result["crop"][3], .71)
        with trace.Image.open(dest) as image:
            self.assertAlmostEqual(image.info["dpi"][0], 300, delta=.1)
            self.assertEqual(image.size, (result["width"], result["height"]))
        selection = trace.capture_figure(src, self.root / "selector.png", region=[.1, .2, .85, .82])
        self.assertEqual(selection["method"], "explicit region")
        with self.assertRaises(ValueError):
            trace.capture_figure(src, self.root / "blank.png", region=[.01, .4, .12, .6])
        self.assertFalse((self.root / "blank.png").exists())
        self.assertEqual(src.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
