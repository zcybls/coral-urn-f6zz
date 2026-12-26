import sys; sys.dont_write_bytecode = True

import json
from pathlib import Path
from contextlib import ExitStack
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
try:
    from analysis_plan import scratch_directory
    import estimate_plate as plate
except ImportError:
    raise
finally:
    sys.path.pop(0)


class TiterPlate(unittest.TestCase):
    def setUp(self):
        contexts = ExitStack()
        self.addCleanup(contexts.close)
        self.folder = contexts.enter_context(scratch_directory())
        self.rows = [
            dict(group="F07", analysis="primary", n=5, mean="3.800", median="3.000", sd="3.114"),
            dict(group="F07", analysis="sensitivity", n=4, mean="2.500", median="2.500", sd="1.291"),
            dict(group="F09", analysis="primary", n=1, mean="-0.500", median="-0.500", sd=None),
            dict(group="F09", analysis="sensitivity", n=1, mean="-0.500", median="-0.500", sd=None)]
        self.options = (self.rows, "Change in final titer", "g/L", self.folder)
        self.png, self.svg = (self.folder / ("comparison." + suffix) for suffix in ("png", "svg"))

    def generate(self):
        try:
            plate._libraries()
        except ImportError:
            with self.assertRaisesRegex(ImportError, "Pillow|DejaVu"):
                plate.render(*self.options)
            self.assertFalse(self.png.exists())
            return None
        return plate.render(*self.options)

    def test_saved_point_positions_color_ink_and_values(self):
        info = self.generate()
        if info is None:
            return
        self.assertEqual(info["issues"], [])
        summary = info["attempts"][info["chosen"]]
        self.assertGreaterEqual(min(summary["dpi"]), 300)
        self.assertEqual(len(summary["ink_pixels"]), len(self.rows))
        self.assertGreaterEqual(min(summary["ink_pixels"]), 400)
        svg = ET.parse(self.svg).getroot()
        text = {node.get("id"): node.text for node in svg.iter(plate.NS + "text")}
        self.assertEqual(text["sd-3"], "—")
        self.assertEqual(text["mean-0"], "3.800")
        self.assertEqual(text["n-1"], "4")
        x = [int(p.get("cx")) for p in svg.iter(plate.NS + "circle")]
        self.assertGreater(x[0], x[1])
        self.assertNotIn(b"\r", self.svg.read_bytes())
        self.assertTrue(plate.verify_plate(*self.options))

    def test_repair_expands_group_column(self):
        for r in self.rows[:2]:
            r["group"] = "Fermentation series F07 with replicate batches"
        result = self.generate()
        if result is None:
            return
        self.assertEqual(result["chosen"], 1)
        self.assertTrue(result["attempts"][0]["issues"])
        self.assertFalse(result["issues"])
        self.assertTrue(plate.verify_plate(*self.options))

    def test_unchanged_scale_and_missing_glyph_are_explicit(self):
        self.rows[:] = self.rows[2:]
        self.assertEqual(len(set(plate._scale(self.rows)[0])), 3)
        for row in self.rows:
            row["group"] = "F09 " + chr(0x4E00)
        result = self.generate()
        if result is None:
            return
        self.assertIn("Missing font glyph", str(result["issues"]))
        self.assertEqual(result["chosen"], 0)

    def test_saved_pixels_are_checked_even_with_intact_metadata(self):
        if self.generate() is None:
            return
        image, _, _, metadata, _, _ = plate._libraries()
        with image.open(self.png) as source:
            changed = source.copy()
            proof = source.info["estimates"]
        changed.putpixel((2, 2), (0, 0, 0))
        info = metadata.PngInfo()
        info.add_itxt("estimates", proof)
        changed.save(self.png, dpi=(320, 320), pnginfo=info)
        with self.assertRaisesRegex(ValueError, "pixels"):
            plate.verify_plate(*self.options)

    def test_metadata_change_and_lower_dpi_are_detected(self):
        if self.generate() is None:
            return
        image, _, _, metadata, _, _ = plate._libraries()
        with image.open(self.png) as source:
            copy = source.copy()
            data = json.loads(source.info["estimates"])
        for dpi in (96, 320):
            if dpi == 320:
                data["rows"][0]["mean"] = "8.300"
            details = metadata.PngInfo()
            details.add_itxt("estimates", json.dumps(data))
            copy.save(self.png, dpi=(dpi, dpi), pnginfo=details)
            with self.assertRaises(ValueError):
                plate.verify_plate(*self.options)

    def test_vector_label_and_marker_drift(self):
        if self.generate() is None:
            return
        pristine = self.svg.read_bytes()
        for original, wrong in ((b">3.800<", b">8.300<"), (b'r="18"', b'r="10"')):
            self.assertIn(original, pristine)
            self.svg.write_bytes(pristine.replace(original, wrong))
            with self.assertRaisesRegex(ValueError, "SVG"):
                plate.verify_plate(*self.options)

    def test_invalid_statistics_and_missing_fonts(self):
        for key, bad in (("sd", "-1.0"), ("mean", "1e2"), ("n", 1), ("analysis", "sensitivity")):
            modified = [dict(self.rows[0], **{key: bad})] + self.rows[1:]
            with self.assertRaises(ValueError):
                plate.render(modified, *self.options[1:])
        with patch.object(plate, "_libraries", side_effect=ImportError("Missing fonts")):
            with self.assertRaisesRegex(ImportError, "fonts"):
                plate.render(*self.options)


if __name__ == "__main__":
    unittest.main()
