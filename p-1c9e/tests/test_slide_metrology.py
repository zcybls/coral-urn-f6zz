import sys; sys.dont_write_bytecode = True

import contextlib
import json
from pathlib import Path
import subprocess
import unittest

if __package__:
    from .fixture_workspace import workspace
else:
    from fixture_workspace import workspace
from unittest.mock import patch
import zipfile

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
try:
    import slide_metrology as gauge
except ImportError:
    raise
finally:
    sys.path.pop(0)


def reading(label="Yield 6.7 g/L", left=32, top=32, width=215, height=48, points=16):
    return {"key": "ferment", "page": 1, "text": label,
            "box": [left, top, width, height], "points": points, "kind": "body"}


class SlideFeedback(unittest.TestCase):
    def setUp(self):
        sandbox = workspace(self)
        self.root = sandbox.resolve()
        self.deck = self.root / "culture.pptx"
        self.out = self.root / "proofs"
        xml = ('<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
               '<p:sldIdLst><p:sldId id="256"/></p:sldIdLst></p:presentation>')
        with zipfile.ZipFile(self.deck, "w") as archive:
            archive.writestr("ppt/presentation.xml", xml)

    def check(self, frames):
        return gauge.inspect_deck(self.deck, self.out, frames, 720, 405)

    def write_pdf(self, papers):
        path = self.root / "culture.pdf"
        with contextlib.redirect_stdout(sys.stderr), gauge.pdf_engine.open() as pdf:
            for items in papers:
                page = pdf.new_page(width=720, height=405)
                for x, y, text, size in items:
                    page.insert_text((x, y), text, fontsize=size)
            pdf.save(str(path))
        return path

    def test_missing_renderer_scores_manual_font_reduction(self):
        sentence = "Strain B OD600"
        with patch.object(gauge, "pdf_engine", None):
            big = self.check([reading(sentence, width=130, height=28, points=29)])
            small = self.check([reading(sentence, width=130, height=28, points=14)])
        self.assertGreater(big["score"], small["score"])
        self.assertEqual(small["score"], 0)
        self.assertIsNone(small["renderer"])
        self.assertIn("unavailable", small["reason"])
        self.assertIsNone(small["pdf"])
        self.assertEqual(small["previews"], [])
        self.assertEqual(small["measurements"][0]["source"], "estimate")

    def test_invalid_dimensions_and_frame_bounds(self):
        for frame in (reading(width=0), reading(points=float("nan")), reading(height=-2),
                      dict(reading(), page=0)):
            with self.subTest(frame=frame), self.assertRaises(ValueError):
                self.check([frame])
        with patch.object(gauge, "pdf_engine", None):
            status = self.check([dict(reading(left=675), kind="picture", text="")])
            self.assertIn("beyond", status["issues"][0]["reason"])

    def test_duplicate_table_values_match_separate_cells(self):
        chars = "6.76.7"
        boxes = [(i * 8 + x, 45, i * 8 + x + 8, 61)
                 for x in (35, 380) for i in range(3)]
        claimed = set()
        first = gauge.find_ink(reading("6.7", left=372, width=60), chars, boxes, claimed)
        second = gauge.find_ink(reading("6.7", width=60), chars, boxes, claimed)
        self.assertEqual(first[0], 380)
        self.assertEqual(second[0], 35)
        self.assertIsNone(gauge.find_ink(reading("6.7"), chars, boxes, claimed))

    def test_no_office_binary_or_timeout_does_not_reuse_stale_proofs(self):
        self.out.mkdir()
        (self.out / "proof.pdf").write_bytes(b"prior proof")
        with patch.object(gauge, "pdf_engine", object()), patch.object(gauge.shutil, "which", return_value=None):
            unavailable = self.check([reading()])
        self.assertIn("LibreOffice", unavailable["reason"])
        self.assertFalse(unavailable["renderer"])
        self.assertFalse(unavailable["pdf"])
        with patch.object(gauge, "pdf_engine", object()), patch.object(
                gauge.shutil, "which", return_value="soffice"), patch.object(
                    gauge.subprocess, "run", side_effect=subprocess.TimeoutExpired("soffice", 75)) as run:
            timeout = self.check([reading()])
        self.assertIn("TimeoutExpired", timeout["reason"])
        self.assertIsNone(timeout["renderer"])
        self.assertFalse(timeout["previews"])
        command = run.call_args.args[0]
        self.assertTrue({"--headless", "--norestore", "--nolockcheck"}.issubset(command))
        self.assertTrue(any(arg.startswith("-env:UserInstallation=file:") for arg in command))
        self.assertGreater(run.call_args.kwargs["timeout"], 0)

    def test_real_pdf_measurements_missing_and_clipped_text(self):
        rows = [reading(), dict(reading("Km 8.4 mM", top=122, width=45), key="kinetics"),
                dict(reading("OD600", top=228), key="density")]
        if gauge.pdf_engine is None:
            fallback = self.check(rows)
            self.assertTrue(fallback["reason"])
            self.assertEqual(len(fallback["measurements"]), 3)
            return
        actual = self.write_pdf([[(36, 58, "Yield 6.7 g/L", 16), (36, 148, "Km 8.4 mM", 16)]])
        original = actual.read_bytes()
        report = gauge.inspect_deck(actual, self.out, rows, 720, 405)
        self.assertEqual(report["renderer"], "PyMuPDF")
        self.assertGreater(report["score"], 0)
        self.assertEqual({issue["key"] for issue in report["issues"]}, {"kinetics", "density"})
        self.assertEqual((self.out / report["pdf"]).read_bytes(), original)
        self.assertTrue((self.out / report["previews"][0]).read_bytes().startswith(b"\x89PNG\r\n"))
        self.assertEqual(actual.read_bytes(), original)

    def test_rendered_multiline_and_page_count_mismatch(self):
        row = reading("Lag phase\nOD600", height=72)
        if gauge.pdf_engine is None:
            estimate = self.check([row])
            self.assertIsNone(estimate["renderer"])
            self.assertEqual(estimate["score"], 0)
            return
        actual = self.write_pdf([[(36, 58, "Lag phase", 16), (36, 82, "OD600", 16)],
                                 [(36, 58, "Titer 8 g/L", 16)]])
        with patch.object(gauge, "office_export", return_value=actual):
            report = self.check([row])
        self.assertEqual([item["key"] for item in report["issues"]], ["page-count"])
        self.assertEqual(len(report["previews"]), 2)
        self.assertLess(report["measurements"][0]["overhang_pt"], 0.1)

    def test_cli_works_without_site_packages(self):
        program = str(SCRIPTS / "slide_metrology.py")
        command = [sys.executable, "-B", "-S", program]
        help_result = subprocess.run(command + ["--help"], capture_output=True, timeout=15)
        self.assertEqual(help_result.returncode, 0)
        dims = self.root / "reactor.json"
        dims.write_bytes(json.dumps({"width": 720, "height": 405, "frames": [reading()]}).encode())
        result = subprocess.run(command + [str(self.deck), str(dims), str(self.out)],
                                capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 2)
        self.assertIn("PyMuPDF", json.loads(result.stdout)["reason"])


if __name__ == "__main__":
    unittest.main()
