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
from zipfile import ZipFile

LIB = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(LIB))
try:
    import slide_pixels as compare
except ImportError:
    raise
finally:
    sys.path.pop(0)


def sample_package(path, count):
    with ZipFile(path, "w") as package:
        ids = "".join('<sldId id="%d"/>' % (256 + idx) for idx in range(count))
        package.writestr("ppt/presentation.xml",
                         '<presentation><sldIdLst>' + ids + '</sldIdLst></presentation>')


class SlideChanges(unittest.TestCase):
    def setUp(self):
        temp = workspace(self)
        self.root = temp
        self.first = self.root / "enzyme.pdf"
        self.last = self.root / "revision.pdf"
        self.out = self.root / "proof"

    def draw(self, path, labels, width=420):
        with contextlib.redirect_stdout(sys.stderr), compare.pdf.open() as doc:
            for label in labels:
                page = doc.new_page(width=width, height=240)
                page.insert_text((40, 90), label, fontsize=21, color=(0.05, 0.2, 0.35))
                page.draw_line((40, 112), (300, 112), color=(0.07, 0.5, 0.3), width=3)
            doc.save(str(path))

    def available(self):
        if compare.Image is not None and compare.pdf is not None:
            return True
        self.first.touch()
        self.last.touch()
        result = compare.visual_delta(self.first, self.last, self.out, {1}, "surgical_edit")
        self.assertIsNone(result["renderer"])
        self.assertIn("Pillow", str(result["issues"]))
        self.assertEqual(result["pages"], [])
        return False

    def test_office_session_retains_final_pdf_and_page_preview(self):
        if not self.available():
            return
        before, after = self.root / "old.pptx", self.root / "new.pptx"
        sample_package(before, 1)
        sample_package(after, 1)
        staging = []

        def convert(command, **kwargs):
            self.assertTrue({"--headless", "--norestore", "--nolockcheck"}.issubset(command))
            folder = Path(command[command.index("--outdir") + 1])
            self.assertIn("-env:UserInstallation=" + compare._profile.resolve().as_uri(), command)
            self.assertTrue(compare._profile.name.startswith(f"ferm_lo_{compare.os.getpid()}_"))
            self.assertNotIn(folder, compare._profile.parents)
            self.assertEqual(kwargs["env"]["SAL_DISABLE_OPENCL"], "1")
            staging.append(folder)
            self.draw(folder / "before.pdf", ["Titer 6.1 g/L"])
            self.draw(folder / "after.pdf", ["Titer 7.2 g/L"])
            return subprocess.CompletedProcess(command, 0)

        with patch.object(compare.shutil, "which", return_value="soffice"), patch.object(
                compare.subprocess, "run", side_effect=convert):
            result = compare.visual_delta(before, after, self.out, {1}, "surgical_edit")
            profile = compare._profile
            second = compare.visual_delta(before, after, self.out, {1}, "surgical_edit")
            self.assertEqual(profile, compare._profile)
            self.assertEqual(second["issues"], [])
            self.assertNotEqual(staging[0], staging[1])
            self.assertFalse(staging[1].exists())
        self.assertFalse(staging[0].exists())
        self.assertEqual(result["issues"], [])
        self.assertTrue((self.out / result["pages"][0]["after"]).is_file())
        with compare.pdf.open(str(self.out / result["pdf"])) as final:
            self.assertIn("7.2 g/L", final[0].get_text())

    def test_reordered_and_removed_pages_use_original_positions(self):
        if not self.available():
            return
        self.draw(self.first, ["Km = 2.1 mM", "OD600 = 0.33", "Titer 6.2 g/L"])
        self.draw(self.last, ["Titer 6.2 g/L", "Km = 2.1 mM"])
        result = compare.visual_delta(self.first, self.last, self.out, set(), "surgical_edit", [3, 1])
        self.assertEqual(result["issues"], [])
        self.assertEqual([row["source_page"] for row in result["pages"]], [3, 1])
        self.assertTrue(all(row["changed_pixels"] == 0 for row in result["pages"]))

    def test_exact_boundaries_and_conserved_page(self):
        if not self.available():
            return
        self.draw(self.first, ["Km = 2.1 mM", "OD600 = 0.33"])
        self.draw(self.last, ["Km = 2.7 mM", "OD600 = 0.33"])
        original = self.first.read_bytes()
        result = compare.visual_delta(self.first, self.last, self.out, {1}, "surgical_edit")
        self.assertEqual(result["issues"], [])
        self.assertEqual(result["renderer"], "PyMuPDF")
        changed, same = result["pages"]
        self.assertEqual(changed["before_size"], [840, 480])
        self.assertEqual(changed["total_pixels"], 840*480)
        self.assertTrue(0 < changed["changed_pixels"] < 1000)
        self.assertGreater(changed["bbox"][0], 100)
        self.assertLess(changed["bbox"][3], 210)
        self.assertEqual(same["changed_pixels"], 0)
        self.assertIsNone(same["bbox"])
        self.assertEqual(same["before_rgb_sha256"], same["after_rgb_sha256"])
        for item in result["pages"]:
            for key in ("after", "before", "delta"):
                with compare.Image.open(self.out / item[key]) as image:
                    self.assertEqual(image.size, (840, 480))
                    if key == "delta":
                        self.assertEqual(image.getchannel("G").histogram()[32], item["changed_pixels"])
        self.assertEqual(self.first.read_bytes(), original)
        self.assertTrue(json.dumps(result, allow_nan=False))

    def test_new_overlap_and_clipped_word_are_reported(self):
        if not self.available():
            return
        self.draw(self.first, ["OD600 0.84"])
        with contextlib.redirect_stdout(sys.stderr), compare.pdf.open() as doc:
            page = doc.new_page(width=420, height=240)
            page.insert_text((35, 86), "Titer 8.2 g/L", fontsize=22)
            page.insert_text((37, 89), "Titer 7.6 g/L", fontsize=22)
            page.insert_text((385, 140), "OD600", fontsize=24)
            doc.save(str(self.last))
        result = compare.visual_delta(self.first, self.last, self.out, {1}, "surgical_edit")
        self.assertIn("overlaps", str(result["issues"]))
        self.assertIn("off_canvas", str(result["issues"]))
        self.assertGreater(result["pages"][0]["word_bounds"]["observed"]["overlaps"], 0)

    def test_unexpected_and_invisible_changes(self):
        if not self.available():
            return
        self.draw(self.first, ["F07: 8 g/L", "F08: 7 g/L"])
        self.draw(self.last, ["F07: 8 g/L", "F08: 9 g/L"])
        result = compare.visual_delta(self.first, self.last, self.out, {1, 3}, "surgical_edit")
        self.assertIn("no visible change", str(result["issues"]))
        self.assertIn("Untouched slide 2", str(result["issues"]))
        self.assertIn("slide 3 is absent", str(result["issues"]))

    def test_empty_template_build(self):
        if not self.available():
            return
        empty = self.root / "culture.pptx"
        sample_package(empty, 0)
        self.draw(self.last, ["Titer 7.3 g/L"])
        result = compare.visual_delta(empty, self.last, self.out, {1}, "build")
        self.assertFalse(result["issues"])
        record = result["pages"][0]
        self.assertEqual(record["comparison"], "added")
        self.assertIsNone(record["before"])
        self.assertIsNone(record["delta"])
        self.assertIsNone(record["changed_pixels"])
        self.assertTrue((self.out / record["after"]).exists())
        not_editable = compare.visual_delta(empty, self.last, self.out, {1}, "surgical_edit")
        self.assertIn("empty", str(not_editable["issues"]))

    def test_changed_slide_count_or_aspect(self):
        if not self.available():
            return
        self.draw(self.first, ["F07", "F08"])
        self.draw(self.last, ["F07"], 500)
        result = compare.visual_delta(self.first, self.last, self.out, {1}, "surgical_edit")
        self.assertIn("number of pages", str(result["issues"]))
        self.assertEqual([record["comparison"] for record in result["pages"]], ["resized", "removed"])
        self.assertIn("changed dimensions", str(result["issues"]))
        self.assertIsNone(result["pages"][1]["after"])

    def test_stale_previews_never_certify_an_export(self):
        a, b = self.root / "F07.pptx", self.root / "F08.pptx"
        for src in (a, b):
            sample_package(src, 2)
        self.out.mkdir()
        (self.out / "before-001.png").write_bytes(b"from unrelated job")
        compare._profile_uri()
        former = compare._profile
        for condition in (patch.object(compare, "Image", None),
                          patch.object(compare.shutil, "which", return_value=None),
                          patch.object(compare, "office_executable", return_value="soffice")):
            with condition, patch.object(compare.subprocess, "run",
                                         side_effect=subprocess.TimeoutExpired("soffice", 120)):
                result = compare.visual_delta(a, b, self.out, {2}, "surgical_edit")
                self.assertTrue(result["issues"])
                self.assertIsNone(result["renderer"])
                self.assertEqual(result["pages"], [])
                self.assertEqual(result["source_counts"], {"before": 2, "after": 2})
                self.assertEqual((self.out / "before-001.png").read_bytes(), b"from unrelated job")

        self.assertFalse(former.exists())
        self.assertIsNone(compare._profile)
        compare._profile_uri()
        self.assertNotEqual(compare._profile, former)

    def test_invalid_targets_modes_and_bad_inputs(self):
        for target, route in (({0}, "build"), ({True}, "surgical_edit"), ({1}, "unknown")):
            with self.assertRaises(ValueError):
                compare.visual_delta(self.first, self.last, self.out, target, route)
        result = compare.visual_delta(self.first, self.last, self.out, {1}, "surgical_edit")
        self.assertIn("missing", str(result["issues"]))
        self.assertFalse(self.out.exists())

    def test_help_without_installed_packages(self):
        result = subprocess.run([sys.executable, "-B", "-S", str(LIB / "slide_pixels.py"), "--help"],
                                capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"--edited-pages", result.stdout)


if __name__ == "__main__":
    unittest.main()
