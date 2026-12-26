import sys; sys.dont_write_bytecode = True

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

ENTRY = Path(__file__).resolve().parents[1] / "scripts" / "fit_master.py"
sys.path.insert(0, str(ENTRY.parent))
try:
    import fit_master as window
except ImportError:
    raise
finally:
    sys.path.pop(0)


class CultureFigures(unittest.TestCase):
    def setUp(self):
        scratch = workspace(self)
        self.folder = scratch
        self.paper = self.folder / "culture.pdf"
        self.still = self.folder / "titer.png"
        self.target = self.folder / "region.png"

    def has_dependencies(self, requires_pdf=False):
        if window.Image is None or (requires_pdf and window.pdf is None):
            with self.assertRaisesRegex(ValueError, "requires"):
                window.extract_figure(self.paper if requires_pdf else self.still, self.target)
            self.assertFalse(self.target.exists())
            return False
        return True

    def make_paper(self, angle=0, busy=False):
        with window.pdf.open() as doc:
            doc.new_page(width=500, height=400)
            report = doc.new_page(width=500, height=400)
            if busy:
                prose = "Growth of strain F07 was recorded as OD600 during the lag phase. "
                report.insert_textbox((20, 12, 475, 111), prose * 5, fontsize=10)
                report.insert_text((40, 311), "Figure 3. Observed titer (g/L) and strain.", fontsize=9)
                report.insert_textbox((20, 334, 470, 393), prose * 3, fontsize=10)
            report.draw_rect((50, 145, 450, 260), color=(0.15, 0.25, 0.4), width=1)
            report.draw_polyline([(54, 240), (170, 216), (265, 167), (442, 158)],
                                 color=(0, .45, .35), width=2)
            report.insert_text((80, 164), "OD600", fontsize=10)
            report.set_rotation(angle)
            doc.save(self.paper)

    def make_raster(self, backdrop):
        im = window.Image.new("RGBA", (600, 180), backdrop)
        im.paste((0, 143, 100, 255), (50, 40, 200, 120))
        im.save(self.still)

    def test_native_pixels_and_white_tray_detection(self):
        if self.has_dependencies():
            for backdrop, expected in [("white", True), ("#143144", False), ((0, 0, 0, 0), False)]:
                self.make_raster(backdrop)
                digest = hashlib.sha256(self.still.read_bytes()).digest()
                info = window.extract_figure(self.still, self.target)
                self.assertEqual((info["width"], info["height"]), (600, 180))
                self.assertEqual(info["white"], expected)
                self.assertEqual(digest, hashlib.sha256(self.still.read_bytes()).digest())
                self.assertIsNone(info["dpi"])
                with window.Image.open(self.target) as result, window.Image.open(self.still) as raw:
                    self.assertEqual(raw.tobytes(), result.tobytes())

    def test_explicit_fractional_window(self):
        if self.has_dependencies():
            self.make_raster("white")
            info = window.extract_figure(self.still, self.target, region=[0, .1, .5, .9])
            self.assertEqual([info["width"], info["height"]], [300, 144])
            self.assertLess(info["aspect"], 2.35)
            with self.assertRaisesRegex(ValueError, "no distinguishable"):
                window.extract_figure(self.still, self.target, region=[.6, 0, .9, 1])

    def test_pdf_ink_trim_and_resolution(self):
        if self.has_dependencies(True):
            self.make_paper()
            original = self.paper.read_bytes()
            info = window.extract_figure(self.paper, self.target, page=2)
            self.assertEqual(info["dpi"], 300)
            self.assertEqual(info["method"], "page ink")
            self.assertGreater(info["aspect"], 2.35)
            self.assertAlmostEqual(info["width"], 400 * 300 / 72, delta=16)
            self.assertAlmostEqual(info["height"], 115 * 300 / 72, delta=16)
            with window.Image.open(self.target) as png:
                self.assertAlmostEqual(png.info["dpi"][0], 300, delta=.1)
            self.assertEqual(original, self.paper.read_bytes())
            with self.assertRaisesRegex(ValueError, "No visible"):
                window.extract_figure(self.paper, self.folder / "empty.png", page=1)
            with self.assertRaisesRegex(ValueError, "unavailable"):
                window.extract_figure(self.paper, self.folder / "bad.png", page=3)

    def test_auto_isolate_chart_from_paper_prose(self):
        if self.has_dependencies(True):
            self.make_paper(busy=True)
            info = window.extract_figure(self.paper, self.target, page=2)
            self.assertEqual(info["method"], "dominant illustration")
            self.assertGreater(info["crop"][1], .32)
            self.assertLess(info["crop"][3], .7)
            self.assertGreater(info["aspect"], 3.2)
            self.assertTrue(info["white"])

    def test_rotated_display_coordinates(self):
        if self.has_dependencies(True):
            self.make_paper(angle=90, busy=True)
            automatic = window.extract_figure(self.paper, self.target, page=2)
            manual = window.extract_figure(self.paper, self.folder / "upright.png", 2,
                                           [.31, .08, .68, .92])
            self.assertLess(automatic["aspect"], .35)
            self.assertEqual(automatic["width"], manual["width"])
            self.assertEqual(automatic["height"], manual["height"])
            self.assertEqual(manual["method"], "selected illustration")

    def test_bounds_and_source_protection(self):
        for region in ([.5, .2, .5, .4], [-1, 0, 1, 1], [0, 0, 1], [0, 0, 1, 1.1],
                       [0, 0, float("nan"), 1]):
            with self.assertRaises(ValueError):
                window.extract_figure(self.still, self.target, region=region)
        with self.assertRaisesRegex(ValueError, "separate"):
            window.extract_figure(self.still, self.still)
        with self.assertRaisesRegex(ValueError, "smaller"):
            window.dimensions(50000, 5000)
        with self.assertRaisesRegex(ValueError, "numbered"):
            window.extract_figure(self.paper, self.target, 0)
        self.assertFalse(self.target.exists())

    def test_missing_optional_dependencies(self):
        with patch.object(window, "Image", None), self.assertRaisesRegex(ValueError, "Pillow"):
            window.extract_figure(self.still, self.target)
        with patch.object(window, "Image", object()), patch.object(window, "pdf", None):
            with self.assertRaisesRegex(ValueError, "PyMuPDF"):
                window.extract_figure(self.paper, self.target)

    def test_cli_without_dependencies_and_real_png(self):
        result = subprocess.run([sys.executable, "-B", "-S", str(ENTRY), "--crop", "--help"],
                                capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"--window", result.stdout)
        if self.has_dependencies():
            self.make_raster("white")
            command = [sys.executable, "-B", str(ENTRY), "--crop", str(self.still), str(self.target)]
            result = subprocess.run(command, capture_output=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["width"], 600)


if __name__ == "__main__":
    unittest.main()
