import sys; sys.dont_write_bytecode = True

import json
from pathlib import Path
from contextlib import ExitStack
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
try:
    from gallery_case import scratch_directory
    import ink_layers as cones
except ImportError as exc:
    raise RuntimeError("Cannot load the local chart inspection module") from exc


class GrowthInkTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        directory = stack.enter_context(scratch_directory())
        self.path = directory / "strain_titers.png"
        self.box = [10, 10, 290, 160]

    def chart(self, styles, dpi=320, hidden=False, translucent=False):
        if cones.Image is None:
            with self.assertRaisesRegex(ImportError, "Pillow"):
                cones.inspect_png(self.path, styles, self.box)
            return False
        frame = cones.Image.new("RGBA", (320, 180), "white")
        titers_g_l = [4.2, 5.0, 8.5, 9.0, 6.1, 7.4, 2.3]
        for i, style in enumerate(styles):
            rgb = tuple(bytes.fromhex(style["color"][1:]))
            # The last strain can remain visible in the key but vanish from the data.
            frame.paste(rgb + (255,), (300, 10 + 20 * i, 313, 20 + 20 * i))
            if hidden and i == len(styles) - 1:
                continue
            bar = (20 + 40 * i, 150 - round(12 * titers_g_l[i]), 45 + 40 * i, 150)
            frame.paste(rgb + (0 if translucent else 255,), bar)
        frame.save(self.path, **({"dpi": (dpi, dpi)} if dpi else {}))
        return True

    def test_redundant_strain_encodings_and_limits(self):
        for alternate in (False, True):
            styles = cones.palette(7, alternate)
            self.assertEqual(len({s["color"] for s in styles}), 7)
            self.assertEqual(len({s["marker"] for s in styles}), 7)
            self.assertEqual(len({s["hatch"] for s in styles}), 7)
            self.assertEqual(len({s["linestyle"] for s in styles}), 4)
        for count in (0, 8, 2.5, True):
            with self.assertRaises(ValueError):
                cones.palette(count)

    def test_measured_blue_and_vermilion_titer_bars(self):
        styles = cones.palette(2)
        if self.chart(styles, dpi=300):
            report = cones.inspect_png(self.path, styles, self.box)
            self.assertEqual(report["issues"], [])
            self.assertEqual(report["warnings"], [])
            self.assertEqual(report["observed"][0]["deuteranopia_rgb"], [59, 103, 177])
            self.assertEqual(report["observed"][0]["ink_pixels"], 25 * 50)
            self.assertAlmostEqual(report["pairs"][0]["grayscale_gap"], 20.69, places=1)
            self.assertGreater(report["pairs"][0]["deuteranopia_delta_e76"], 100)
            json.dumps(report, allow_nan=False)

    def test_palette_retry_increases_worst_separation(self):
        for n in (3, 4, 5):
            scans = []
            for alt in (False, True):
                styles = cones.palette(n, alt)
                if not self.chart(styles):
                    return
                scans.append(cones.inspect_png(self.path, styles, self.box))
            self.assertTrue(scans[0]["warnings"])
            self.assertFalse(scans[1]["warnings"])
            self.assertGreater(scans[1]["score"], scans[0]["score"])

    def test_crowded_strain_palette_reports_both_modes(self):
        styles = cones.palette(7)
        if self.chart(styles):
            report = cones.inspect_png(self.path, styles, self.box)
            self.assertFalse(report["issues"])
            self.assertEqual(len(report["pairs"]), 21)
            self.assertIn("grayscale", " ".join(report["warnings"]))
            self.assertIn("deuteranopia", " ".join(report["warnings"]))

    def test_legend_cannot_cover_a_missing_strain(self):
        styles = cones.palette(2)
        if self.chart(styles, hidden=True):
            report = cones.inspect_png(self.path, styles, self.box)
            self.assertIn("Series 2", report["issues"][0])
            self.assertEqual(report["observed"][1]["ink_pixels"], 0)
            self.assertFalse(report["pairs"][0]["measured"])
            self.assertEqual(report["score"], 0)

    def test_transparent_titer_bar_is_not_visible_ink(self):
        styles = cones.palette(1)
        if self.chart(styles, translucent=True):
            report = cones.inspect_png(self.path, styles, self.box)
            self.assertIn("visible ink", report["issues"][0])

    def test_inadequate_or_absent_print_density(self):
        styles = cones.palette(1)
        for dpi in (96, 299, None):
            if self.chart(styles, dpi=dpi):
                report = cones.inspect_png(self.path, styles, self.box)
                self.assertIn("300 DPI", report["issues"][0])

    def test_identical_inks_and_shapes_fail(self):
        styles = cones.palette(2)
        styles[1] = styles[0].copy()
        if self.chart(styles):
            report = cones.inspect_png(self.path, styles, self.box)
            self.assertIn("same ink", " ".join(report["issues"]))
            self.assertIn("markers", " ".join(report["issues"]))

    def test_outside_crop_refused(self):
        styles = cones.palette(1)
        if self.chart(styles):
            with self.assertRaisesRegex(ValueError, "inside"):
                cones.inspect_png(self.path, styles, [-1, 20, 100, 140])

    def test_dependency_loss_is_explicit(self):
        with patch.object(cones, "Image", None):
            with self.assertRaisesRegex(ImportError, "Pillow"):
                cones.inspect_png(self.path, cones.palette(1), self.box)


if __name__ == "__main__":
    unittest.main()
