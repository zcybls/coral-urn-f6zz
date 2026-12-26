import sys
sys.dont_write_bytecode = True

import json
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
try:
    import touchup_pil as tool
finally:
    sys.path.pop(0)


class CleanPlate(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.gettempdir()).resolve() / ("plate-" + secrets.token_hex(6))
        root.mkdir()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        self.inbox, self.work, self.release = (root / leaf for leaf in ("input", "work", "release"))
        self.inbox.mkdir()
        self.work.mkdir()
        self.plate = tool.Image.new("RGBA", (440, 224), "#fdfbf6")
        pen = tool.ImageDraw.Draw(self.plate)
        pen.line((0, 68, 440, 68), fill="#94b9b9", width=2)
        pen.line((16, 200, 330, 200), fill="navy", width=4)
        self.original = self.plate.copy()
        pen = tool.ImageDraw.Draw(self.original)
        pen.text((30, 25), "Titr 8 g/L", fill="#164379")
        pen.text((317, 22), "Draft", fill="#656565")
        # The editor disturbed an unrelated axis outside the declared changes.
        tool.ImageDraw.Draw(self.plate).line((16, 200, 330, 200), fill="red", width=4)
        self.original.save(self.inbox / "culture scan.png")
        self.plate.save(self.work / "plate.png")
        self.rows = {"titer": dict(zone=[20, 10, 273, 77], lines=["Titer 8 g/L"]),
                     "old": dict(zone=[291, 10, 398, 77], lines=[])}
        self.face = tool.choose_font("Titer 8 g/L", {})
        self.rules = {"font_path": str(self.face), "font_size": 19, "minimum_pt": 10, "color": "#132241"}
        self.save(self.inbox / "font_rules.json", self.rules)
        self.save(self.inbox / "case.json", {"case_id": "lab-plate", "artwork": "culture scan.png"})
        (self.inbox / "task.md").write_bytes(b"Correct the spelling in the figure and erase Draft.")
        self.save(self.work / "sheet.json", {
            "edition": "en",
            "patches": [{"tag": "titer", "zone": self.rows["titer"]["zone"], "was": "Titr 8 g/L",
                         "copy": {"en": "Titer 8 g/L"}, "font_size": 44},
                        {"tag": "old", "zone": self.rows["old"]["zone"], "was": "Draft", "drop": True}]})

    @staticmethod
    def save(path, record):
        path.write_bytes(json.dumps(record).encode())

    def invoke(self, aliases, *extra, code=0):
        paths = ("--input", "--work", "--output") if aliases else ("--inbox", "--bench", "--release")
        command = [sys.executable, "-B", str(SCRIPTS / "touchup_pil.py"),
                   paths[0], str(self.inbox), paths[1], str(self.work), paths[2], str(self.release),
                   "--clean", "plate.png", *extra]
        result = subprocess.run(command, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, code, result.stderr)
        self.assertFalse(self.release.exists())
        return json.loads(result.stdout) if not code else result.stderr.decode(errors="replace")

    def test_worksheet_and_both_cli_spellings_produce_identical_work_candidates(self):
        before = {p.name: p.read_bytes() for p in self.inbox.iterdir()}
        one = self.invoke(True, "--worksheet", "sheet.json")
        two = self.invoke(False, "--worksheet", "sheet.json", "--out", "another.png")
        self.assertEqual(one["status"], "completed")
        self.assertFalse(one["visual_verified"])
        self.assertEqual([p["status"] for p in one["patches"]], ["passed", "passed"])
        self.assertEqual([p["actual_text"] for p in one["patches"]], ["Titer 8 g/L", ""])
        self.assertEqual(one["patches"][0]["font_size"], 19)
        self.assertEqual(one["patches"][0]["color"], [19, 34, 65])
        self.assertGreater(one["patches"][0]["ink_pixels"], 20)
        self.assertEqual(one["patches"][1]["ink_pixels"], 0)
        self.assertGreater(one["patches"][1]["changed_pixels"], 0)
        self.assertEqual(Path(one["output"]).read_bytes(), Path(two["output"]).read_bytes())
        with tool.Image.open(one["output"]) as image:
            self.assertEqual(image.getpixel((30, 68)), self.plate.getpixel((30, 68)))
            self.assertEqual(image.getpixel((310, 68)), self.plate.getpixel((310, 68)))
            self.assertEqual(image.crop(self.rows["old"]["zone"]).tobytes(),
                             self.plate.crop(self.rows["old"]["zone"]).tobytes())
            restored = image.copy()
            for row in self.rows.values():
                restored.paste(self.original.crop(row["zone"]), row["zone"])
            self.assertEqual(restored.tobytes(), self.original.tobytes())
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.inbox.iterdir()})

    def test_clean_release_without_terms_resources_or_external_readings(self):
        command = [sys.executable, "-B", str(SCRIPTS / "proof_labels.py"),
                   "--input", str(self.inbox), "--work", str(self.work), "--output", str(self.release),
                   "--worksheet", "sheet.json", "--clean", "plate.png"]
        run = subprocess.run(command, capture_output=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertTrue((self.release / "figure.png").is_file())
        result = json.loads((self.release / "result.json").read_bytes())
        self.assertEqual(result["status"], "completed")
        proof = json.loads((self.release / "labels_check.json").read_bytes())
        self.assertEqual(proof["verified_count"], 2)
        self.assertTrue(proof["all_verified"])
        self.assertFalse(proof["visual_verified"])
        self.assertEqual([row["actual_text"] for row in proof["labels"]], ["Titer 8 g/L", ""])
        for row in proof["labels"]:
            self.assertEqual(row["status"], "passed")
            self.assertEqual(row["verification_method"], "pillow_typeset")

    def test_clean_patch_list_preserves_crossing_line_and_absent_terms(self):
        self.original.save(self.work / "base.png")
        patches = [{"tag": "ghost", "action": "delete", "zone": self.rows["old"]["zone"]},
                   {"tag": "absent", "not_in_figure": True}]
        self.save(self.work / "patches.json", patches)
        result = self.invoke(True, "--base", "base.png", "--patches", "patches.json")
        self.assertEqual([p["tag"] for p in result["patches"]], ["ghost"])
        self.assertEqual(result["patches"][0]["actual_text"], "")
        with tool.Image.open(result["output"]) as image:
            self.assertEqual(image.getpixel((310, 68)), self.plate.getpixel((310, 68)))
            self.assertEqual(image.getpixel((310, 200)), self.original.getpixel((310, 200)))

    def test_rejects_stale_plate_invalid_fonts_and_output_escape(self):
        with self.assertRaisesRegex(ValueError, "dimensions"):
            tool.typeset_clean(self.original, self.plate.crop((0, 0, 410, 220)), self.rows)
        with self.assertRaisesRegex(ValueError, "unchanged"):
            tool.typeset_clean(self.original, self.original, {"old": self.rows["old"]})
        with self.assertRaisesRegex(ValueError, "Overlapping"):
            tool.typeset_clean(self.original, self.plate, dict(self.rows, duplicate=self.rows["titer"]))
        for changes in ({"allowed_fonts": ["Unavailable Face"]}, {"minimum_pt": 30},
                        {"color": "#ffffff"}, {"max_font_px": 6}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                tool.typeset_clean(self.original, self.plate, self.rows, dict(self.rules, **changes))
        self.invoke(True, "--worksheet", "sheet.json", "--out", str(self.inbox / "forbidden.png"), code=2)
        self.assertFalse((self.inbox / "forbidden.png").exists())

    def test_rendered_text_keeps_all_lines_and_scientific_characters(self):
        labels = {"gas": dict(zone=[20, 10, 290, 190],
                              lines=["Gas CO₂", "8 g/L", "Mean ± SD", "n = 6"]),
                  "unused": dict(not_in_figure=True)}
        _, rows = tool.typeset_clean(self.original, self.plate, labels, {"font_size": 19})
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["actual_text"], "\n".join(labels["gas"]["lines"]))
        self.assertGreater(rows[0]["ink_pixels"], 0)


if __name__ == "__main__":
    unittest.main()
