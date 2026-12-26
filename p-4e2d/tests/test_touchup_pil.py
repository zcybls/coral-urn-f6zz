import sys; sys.dont_write_bytecode = True

import json
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
try:
    import touchup_pil as tool
finally:
    sys.path.pop(0)


class LocalTouchup(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.gettempdir()).resolve() / ("local-ink-" + secrets.token_hex(6))
        root.mkdir()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        self.bench = root / "work"
        self.bench.mkdir()
        self.base = self.bench / "native.png"
        self.dest = self.bench / "native_patched.png"
        self.edit = self.bench / "touchup.json"
        self.rules = root / "font_rules.json"
        self.paper = (252, 247, 237, 255)
        self.original = tool.Image.new("RGBA", (360, 160), self.paper)
        pen = tool.ImageDraw.Draw(self.original)
        pen.line((24, 98, 24, 140, 325, 140), fill="navy", width=3)
        pen.rectangle((38, 110, 60, 138), fill="#0f796a")
        pen.text((40, 28), "Titr 8 g/L", fill="black")
        pen.text((237, 34), "Draft", fill=(210, 207, 200, 255))
        self.original.save(self.base)
        self.delete = dict(tag="ghost", action="delete", zone=[222, 20, 315, 67])
        self.replace = dict(tag="yield", action="replace", zone=[22, 10, 214, 84], text="Titer 8 g/L")

    def cli(self, plan, *flags, code=0, destination=None):
        self.edit.write_bytes(json.dumps(plan).encode())
        before = self.base.read_bytes()
        run = subprocess.run([sys.executable, "-B", str(SCRIPTS / "touchup_pil.py"),
                              "--base", str(self.base), "--out", str(destination or self.dest),
                              "--patches", str(self.edit), *flags], capture_output=True, timeout=30)
        self.assertEqual(run.returncode, code, run.stderr)
        self.assertEqual(self.base.read_bytes(), before)
        if code == 0:
            return json.loads(run.stdout)
        return run.stderr.decode(errors="replace")

    def test_deleted_ghost_uses_median_and_changes_no_other_pixels(self):
        expected = self.original.copy()
        expected.paste(self.paper, self.delete["zone"])
        summary = self.cli([self.delete])
        self.assertFalse(summary["visual_verified"])
        with tool.Image.open(self.dest) as saved:
            self.assertEqual(saved.size, self.original.size)
            self.assertEqual(saved.tobytes(), expected.tobytes())

    def test_replacement_and_deletion_honor_font_rules_and_preserve_curves(self):
        face = tool.choose_font(self.replace["text"], {})
        self.rules.write_bytes(json.dumps(dict(font_path=str(face), font_size=19, color="#162334")).encode())
        summary = self.cli({"patches": [self.delete, self.replace]}, "--font-rules", str(self.rules))
        field = summary["patches"][1]
        self.assertEqual(field["lines"], [self.replace["text"]])
        self.assertEqual(field["color"], [22, 35, 52])
        self.assertEqual(field["font_size"], 19)
        self.assertGreaterEqual(field["contrast"], 3.0)
        with tool.Image.open(self.dest) as saved:
            region = saved.crop(self.replace["zone"])
            self.assertGreater(len(region.getcolors(65536)), 1)
            masked = saved.copy()
            for edit in (self.delete, self.replace):
                masked.paste(self.original.crop(edit["zone"]), edit["zone"])
            self.assertEqual(masked.tobytes(), self.original.tobytes())

    def test_scientific_wrapping_keeps_each_quantity_intact(self):
        for term in ("37 °C", "8 g/L", "5 μm", "10⁻³ mol/L", "n = 6", "mean ± SD", "3 μmol/L"):
            with self.subTest(term=term):
                for lines in tool.wraps("Batch " + term):
                    self.assertTrue(any(term in line for line in lines))
        options = dict(font_size=21, min_font_size=21)
        face = tool.ImageFont.truetype(str(tool.choose_font("Titer 8 g/L", options)), 21)
        width = max(face.getbbox(s)[2] for s in ("Titer", "8 g/L")) + 8
        area = tool.Image.new("RGBA", (width, 64), "white")
        reading = tool.replacement(area, "Titer 8 g/L", options, (255,) * 4)
        self.assertEqual(reading["lines"], ["Titer", "8 g/L"])
        with self.assertRaisesRegex(ValueError, "scientific unit"):
            list(tool.wraps("8\ng/L"))

    def test_low_contrast_and_invalid_size_are_not_written(self):
        for kwargs in (dict(color="#f0eeee", min_contrast=1), dict(font_size=50, min_font_size=50),
                       dict(text=""), dict(zone=[-1, 1, 100, 70]), dict(action="erase")):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                tool.touchup(self.base, [dict(self.replace, **kwargs)], self.dest)
            self.assertFalse(self.dest.exists())

    def test_crossing_axis_and_overlap_fail_without_publishing_earlier_edits(self):
        for changed, reason in ((dict(self.delete, zone=[10, 106, 70, 135]), "Nonuniform border"),
                                (dict(self.delete, zone=[70, 20, 230, 65]), "Overlapping")):
            with self.assertRaisesRegex(ValueError, reason):
                tool.touchup(self.base, [self.replace, changed], self.dest)
            self.assertFalse(self.dest.exists())

    def test_no_overwrite_or_escape_into_output(self):
        self.dest.write_bytes(b"previous")
        self.assertIn("overwritten", self.cli([self.delete], code=2))
        self.assertEqual(self.dest.read_bytes(), b"previous")
        self.assertIn("overwritten", self.cli([self.delete], code=2, destination=self.base))
        outside = self.bench.parent / "not-work.png"
        self.assertIn("same work directory", self.cli([self.delete], code=2, destination=outside))
        self.assertFalse(outside.exists())

    def test_symbols_use_a_real_face_or_reject_the_missing_glyph(self):
        path = tool.choose_font("CO₂ 10⁻³ ≤ 4 μm", {})
        self.assertTrue(path.is_file())
        self.assertIn(path.suffix.lower(), {".ttf", ".otf", ".ttc", ".otc"})
        with self.assertRaisesRegex(ValueError, "No suitable font"):
            tool.choose_font("x\U0010ffff", {"font": str(path)})

    def test_mixed_script_fallback_or_explicit_missing_font_diagnostic(self):
        label = "\u4ea7\u91cf CO₂ ≤ 4 μm"
        image = tool.Image.new("RGBA", (370, 65), "white")
        try:
            tool.choose_font("\u4ea7\u91cf", {})
        except ValueError:
            with self.assertRaisesRegex(ValueError, "No suitable font"):
                tool.replacement(image, label, {}, (255,) * 4)
        else:
            result = tool.replacement(image, label, dict(font_size=24), (255,) * 4)
            self.assertEqual(result["lines"], [label])
            self.assertTrue(result["fonts"])
            self.assertGreater(len(image.getcolors(65536)), 1)

    def test_noto_collection_uses_sc_for_family_lookup_glyph_check_and_mixed_run_fitting(self):
        path = self.bench / "NotoSansCJK-Regular.ttc"
        loaded = []
        class Face:
            def getname(self):
                return "Noto Sans CJK SC", "Regular"

            def getmask(self, c, mode="L"):
                return tool.Image.new(mode, (3, 3), 0 if c == "\U0010ffff" else 255).im

            def getbbox(self, text, anchor):
                return 0, -10, len(text) * 8, 2

            def getlength(self, text):
                return len(text) * 8

        def open_face(filename, size, *, index):
            self.assertEqual(filename, str(path))
            loaded.append((size, index))
            return Face()

        with patch.object(tool, "font_catalog", return_value=[path]), \
             patch.object(tool.ImageFont, "truetype", side_effect=open_face):
            area = tool.Image.new("RGBA", (220, 50))
            tool.fit_text("\u4ea7\u91cf 8 g/L", {"font_family": "Noto Sans CJK SC",
                                                "font_size": 19, "min_font_size": 19}, area)
        self.assertEqual({size for size, _ in loaded}, {18, 32, 19})
        self.assertEqual({index for _, index in loaded}, {2})

    def test_noto_index_overrides_and_unrelated_face_defaults(self):
        for filename, text, options, expected in [
            ("NotoSansCJK-Bold.TTC", "\u83cc", {}, 2),
            ("NotoSansCJK-Regular.ttc", "\u83cc", {"font_index": 0}, 0),
            ("NotoSansCJK-Regular.ttc", "\u83cc", {"font_index": 3}, 3),
            ("NotoSansCJK-Regular.ttc", "Yield", {}, 0),
            ("NotoSansCJK-Regular.ttc", "Yield\uff1a", {}, 0),
            ("NotoSerifCJK-Regular.ttc", "\u83cc", {}, 0),
            ("NotoSansCJK-Regular.otf", "\u83cc", {}, 0),
        ]:
            with self.subTest(filename=filename, text=text, options=options), \
                 patch.object(tool.ImageFont, "truetype") as probe:
                tool.font_loader(text, options)(Path(filename), 21)
                probe.assert_called_once_with(filename, 21, index=expected)
        for invalid in (True, -1, "2", 2.5):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "font_index"):
                tool.font_loader("Yield", {"font_index": invalid})

    def test_font_rule_bounds_and_contrast_cannot_be_silently_ignored(self):
        for settings in ({"minimum_pt": 15, "dpi": 96, "font_size": 19},
                         {"min_font_px": 12, "max_font_px": 10},
                         {"color": "#757575", "min_contrast": 7}):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                tool.touchup(self.base, [self.replace], self.dest, settings)
            self.assertFalse(self.dest.exists())

    def test_white_text_on_dark_background_and_alpha_preservation(self):
        image = tool.Image.new("RGBA", (340, 155), (10, 20, 30, 250))
        image.save(self.base)
        result = tool.touchup(self.base, [self.replace], self.dest)
        self.assertEqual(result["patches"][0]["color"], (255, 255, 255))
        with tool.Image.open(self.dest) as saved:
            self.assertEqual(saved.getpixel((4, 4)), image.getpixel((4, 4)))


if __name__ == "__main__":
    unittest.main()
