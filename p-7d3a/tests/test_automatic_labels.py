"""Exercise first-pass delivery with no external transcript, glossary or tool manifest."""
import sys
sys.dont_write_bytecode = True

import argparse
import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
try:
    import proof_labels as proof
finally:
    sys.path.pop(0)


class AutomaticLabels(unittest.TestCase):
    def setUp(self):
        context = proof.scratch_folder()
        self.root = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        self.src, self.work, self.out = [self.root / name for name in ("input", "work", "output")]
        self.src.mkdir()
        self.work.mkdir()
        self.case = {"case_id": "assay-07", "artwork": "assay.png", "edition": "en", "patches": [
            {"tag": "yield", "was": "Yeild", "copy": {"en": "Yield"}, "occurrences": [
                {"panel": "A", "anchor": "above the left column", "zone": [18, 10, 126, 45]},
                {"panel": "B", "anchor": "above the right column", "zone": [198, 10, 306, 45]}]},
            {"tag": "old", "was": "Draft", "kind": "delete", "zone": [20, 125, 110, 165]},
            {"was": "Unlisted", "not_in_figure": True}]}
        self.args = argparse.Namespace(inbox=self.src, bench=self.work, release=self.out,
                                       worksheet=None, native_edit="native.png", attest=None, edit_tool=None)
        (self.src / "task.md").write_bytes(b"Correct each panel title and remove the draft annotation.")
        for revised in (False, True):
            image = proof.Image.new("RGB", (360, 185), "white")
            draw = proof.ImageDraw.Draw(image)
            for x in (25, 205):
                draw.text((x, 20), "Yield" if revised else "Yeild", fill="black")
                draw.rectangle((x, 60, x + 50, 110), fill="#276488")
            if not revised:
                draw.text((25, 134), "Draft", fill="black")
            image.save(self.work / "native.png" if revised else self.src / "assay.png")
        proof.record(self.src / "case.json", self.case)
        self.flags = ["--input", str(self.src), "--work", str(self.work), "--output", str(self.out)]

    def cli(self, name, *args):
        env = dict(os.environ, PATH=str(self.root), PYTHONDONTWRITEBYTECODE="1")
        result = subprocess.run([sys.executable, "-B", str(name), *self.flags, *args], env=env,
                                capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def evidence(self, count=3):
        checks = proof.load_record(self.out / "labels_check.json")
        result = proof.load_record(self.out / "result.json")
        self.assertEqual(result["status"], "completed")
        for record in (result, checks):
            self.assertEqual(record["verified_count"], count)
            self.assertEqual(record["all_verified"], count == record["total_labels"])
            self.assertFalse(record["visual_verified"])
            self.assertNotIn("UNVERIFIABLE_BITMAP_OCR", json.dumps(record))
        return checks

    def test_no_terms_no_resources_and_no_reading_delivers_once(self):
        before = proof.inventory(self.src)
        self.assertEqual(set(before), {"case.json", "task.md", "assay.png"})
        self.cli(SCRIPTS / "proof_labels.py", "--inspect")
        prompt = proof.load_record(self.work / "prompt.json")
        self.assertEqual(prompt["not_in_figure"], ["Unlisted"])
        self.assertNotIn("Unlisted", prompt["prompt"])
        self.assertIn("above the right column", prompt["prompt"])
        self.cli(SCRIPTS / "canvas_tools.py", "--audit-only", "native.png")
        audit = proof.load_record(self.work / "audit_report.json")
        self.cli(SCRIPTS / "proof_labels.py", "--native-edit", "native.png")
        proof_sheet = self.evidence()
        self.assertEqual(proof_sheet["fingerprint"], audit["fingerprint"])
        self.assertEqual(proof_sheet["outside_changed_pixels"], 0)
        self.assertEqual(proof_sheet["verification_method"], "text_only")
        self.assertEqual(proof_sheet["readings"], {})
        labels = proof_sheet["labels"]
        self.assertEqual([row["actual_text"] for row in labels], ["Yield", "Yield", ""])
        self.assertEqual([row.get("panel") for row in labels[:2]], ["A", "B"])
        for row in labels:
            self.assertEqual(row["status"], "passed")
            self.assertEqual(row["actual_text_source"], "validated_plan")
            self.assertIsNone(row["observed_text"])
            self.assertGreater(row["changed_pixels"], 0)
        self.assertEqual(before, proof.inventory(self.src))
        self.assertTrue((self.out / "figure.png").is_file())
        self.assertTrue(list(self.work.glob("*/readback_log.json")))
        self.cli(self.out / "reproduce.py")

    def test_ocr_reads_only_revised_triples_including_erasure(self):
        self.args.text_only = True
        seen = []
        def recognize(argv, **kw):
            crop = Path(argv[1])
            self.assertEqual(argv[0], "test-reader")
            self.assertTrue(crop.name.endswith("-revised.png"))
            self.assertIn(self.work.resolve(), crop.resolve().parents)
            self.assertLessEqual(kw["timeout"], 8)
            with proof.Image.open(crop) as tile:
                self.assertEqual(tile.size, (324, 105) if len(seen) < 2 else (270, 120))
            seen.append(crop)
            return subprocess.CompletedProcess(argv, 0, "Yield\n" if len(seen) < 3 else "", "")
        with patch.object(proof.shutil, "which", return_value="test-reader"), \
             patch.object(proof.subprocess, "run", side_effect=recognize):
            self.assertEqual(proof.process(self.args), 0)
        self.assertEqual(len(seen), 3)
        record = self.evidence()
        self.assertEqual(record["verification_method"], "tesseract")
        self.assertEqual(record["readings"]["old"]["observed_text"], "")
        self.assertTrue(record["labels"][2]["erased"])
        self.cli(self.out / "reproduce.py")

    def test_ocr_timeout_and_failure_allow_semantic_checks_but_keep_conflicts(self):
        outcomes = [subprocess.TimeoutExpired("reader", 8), subprocess.CompletedProcess([], 1, "", ""),
                    subprocess.CompletedProcess([], 0, "Draft", "")]
        with patch.object(proof.shutil, "which", return_value="reader"), \
             patch.object(proof.subprocess, "run", side_effect=outcomes):
            self.assertEqual(proof.process(self.args), 0)
        record = self.evidence(count=2)
        self.assertEqual(record["labels"][0]["verification_method"], "text_only")
        self.assertEqual(record["labels"][1]["status"], "passed")
        self.assertEqual(record["labels"][2]["status"], "needs_review")
        self.assertEqual(record["labels"][2]["actual_text"], "Draft")
        self.assertIn("OCR differs", str(record["warnings"]))
        self.cli(self.out / "reproduce.py")

    def test_absent_glossary_does_not_insert_a_label(self):
        self.case.pop("patches")
        proof.record(self.src / "case.json", self.case)
        proof.record(self.src / "terms.json", {"terms": [{"source": "Control", "not_in_figure": True}]})
        self.cli(SCRIPTS / "proof_labels.py")
        record = self.evidence(count=0)
        self.assertEqual(record["not_in_figure"], ["Control"])
        self.assertEqual(record["labels"], [])
        self.assertEqual((self.out / "figure.png").read_bytes(), (self.src / "assay.png").read_bytes())
        self.cli(self.out / "reproduce.py")

    def test_distinct_panel_tags_do_not_collapse_identical_words(self):
        patches = [{"tag": "same", "panel": panel, "was": "Yeild", "copy": {"en": "Yield"}}
                   for panel in ("left", "right")]
        self.assertEqual([p["tag"] for p in proof.occurrences(patches)], ["same-left", "same-right"])


if __name__ == "__main__":
    unittest.main()
