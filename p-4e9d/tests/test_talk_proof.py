import sys; sys.dont_write_bytecode = True

import contextlib
import io
import json
from pathlib import Path
import subprocess
import unittest

if __package__:
    from .fixture_workspace import workspace
else:
    from fixture_workspace import workspace
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPT))
try:
    import talk_proof as proof
except ImportError:
    raise
finally:
    sys.path.pop(0)


class TalkProof(unittest.TestCase):
    def setUp(self):
        temporary = workspace(self)
        self.root = temporary.resolve()
        self.work = self.root / "proof"
        self.work.mkdir()

    def make_pdf(self, pages=1):
        if proof.pdf_engine is None:
            return None
        target = self.root / "fermentation.pdf"
        with contextlib.redirect_stdout(io.StringIO()), proof.pdf_engine.open() as book:
            for number in range(pages):
                page = book.new_page(width=720, height=540)
                page.insert_text((48, 72), "Batch F07 fermentation", fontsize=22)
                page.insert_text((48, 114), "Titer 8.20 g/L | OD600 0.84", fontsize=16)
                page.draw_rect((42, 42, 480, 136), color=(0.15, 0.35, 0.55), width=1)
            book.save(str(target))
        return target

    def test_geometry_rejects_overlap_and_bad_frame(self):
        with self.assertRaisesRegex(ValueError, "overlap"):
            proof.inspect_talk(self.root / "absent.pptx", self.work,
                               [{"page": 1, "key": "a", "box": [0, 0, 100, 40],
                                 "text": "OD600", "points": 14},
                                {"page": 1, "key": "b", "box": [50, 20, 100, 40],
                                 "text": "Titer", "points": 14}], 720, 540)
        with self.assertRaises(ValueError):
            proof.inspect_talk(self.root / "absent.pptx", self.work,
                               [{"page": 0, "key": "a", "box": [0, 0, 100, 40],
                                 "text": "OD600", "points": 14}], 720, 540)

    def test_wireframe_is_honest_when_renderer_missing(self):
        frame = {"page": 1, "key": "claim", "box": [30, 30, 250, 90],
                 "text": "Titer reached 8.20 g/L", "points": 18, "kind": "text"}
        with patch.object(proof, "pdf_engine", None):
            report = proof.inspect_talk(self.root / "not-there.pptx", self.work, [frame], 720, 540)
        self.assertEqual(report["mode"], "wireframe")
        self.assertEqual(report["pdf"], None)
        self.assertEqual(len(report["previews"]), 1)
        self.assertTrue((self.work / report["previews"][0]).read_text(encoding="utf-8").startswith("<svg"))
        self.assertIn("renderer", json.dumps(report))

    def test_real_pdf_text_and_preview(self):
        pdf = self.make_pdf()
        frame_a = {"page": 1, "key": "claim", "box": [35, 48, 410, 40],
                   "text": "Batch F07 fermentation", "points": 22, "kind": "text"}
        frame_b = {"page": 1, "key": "metric", "box": [35, 94, 400, 34],
                   "text": "Titer 8.20 g/L | OD600 0.84", "points": 16, "kind": "text"}
        if pdf is None:
            with patch.object(proof, "pdf_engine", None):
                report = proof.inspect_talk(self.root / "missing.pptx", self.work, [frame_a, frame_b], 720, 540)
            self.assertEqual(report["mode"], "wireframe")
            return
        report = proof.inspect_talk(pdf, self.work, [frame_a, frame_b], 720, 540)
        self.assertEqual(report["mode"], "render", report)
        self.assertEqual(report["issues"], [], report)
        self.assertEqual(report["score"], 0)
        self.assertTrue((self.work / report["pdf"]).read_bytes().startswith(b"%PDF"))
        self.assertEqual(len(report["previews"]), 1)
        self.assertTrue((self.work / report["previews"][0]).read_bytes().startswith(b"\x89PNG"))
        self.assertTrue(all("ink" in row for row in report["measurements"]))

    def test_rendered_text_overflow_is_reported(self):
        pdf = self.make_pdf()
        frame = {"page": 1, "key": "too-narrow", "box": [35, 94, 90, 20],
                 "text": "Titer 8.20 g/L | OD600 0.84", "points": 16, "kind": "text"}
        if pdf is None:
            with patch.object(proof, "pdf_engine", None):
                report = proof.inspect_talk(self.root / "missing.pptx", self.work, [frame], 720, 540)
            self.assertEqual(report["mode"], "wireframe")
            return
        report = proof.inspect_talk(pdf, self.work, [frame], 720, 540)
        self.assertEqual(report["mode"], "render")
        self.assertTrue(report["issues"], report)
        self.assertRegex(json.dumps(report), "exceeds|missing")
        self.assertGreater(report["score"], 0)

    def test_page_mismatch_and_picture_frames(self):
        pdf = self.make_pdf(pages=1)
        frames = [{"page": 2, "key": "figure", "box": [40, 40, 280, 160],
                   "text": "", "points": 0, "kind": "picture"}]
        if pdf is None:
            with patch.object(proof, "pdf_engine", None):
                report = proof.inspect_talk(self.root / "missing.pptx", self.work, frames, 720, 540)
            self.assertEqual(report["mode"], "wireframe")
            return
        report = proof.inspect_talk(pdf, self.work, frames, 720, 540)
        self.assertEqual(report["mode"], "render")
        self.assertRegex(json.dumps(report), "page-count|Missing rendered slide")

    def test_cli_help_and_json_input(self):
        run = subprocess.run([sys.executable, "-B", "-S", str(SCRIPT / "talk_proof.py"), "--help"],
                             capture_output=True, timeout=15)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn(b"Render and geometrically inspect", run.stdout)

    def test_long_label_and_out_of_bounds_on_wireframe(self):
        frame = {"page": 1, "key": "culture", "box": [680, 260, 75, 28],
                 "text": "Culture F07 & F08 reached OD600 in the main reactor", "points": 20}
        previous = self.work / "wireframe-page-024.svg"
        previous.write_bytes(b"Previous assay")
        with patch.object(proof, "pdf_engine", None):
            first = proof.inspect_talk(self.root / "growth.pptx", self.work, [frame], 720, 540)
            small = proof.inspect_talk(self.root / "growth.pptx", self.work,
                                       [dict(frame, points=12)], 720, 540)
        self.assertEqual(previous.read_bytes(), b"Previous assay")
        self.assertNotIn(previous.name, first["previews"])
        self.assertLess(small["score"], first["score"])
        self.assertIn("outside the slide", str(first["issues"]))
        self.assertIn("exceeds its frame", str(first["issues"]))
        self.assertGreater(first["measurements"][0]["overhang_pt"], 0)
        preview = (self.work / first["previews"][0]).read_text(encoding="utf-8")
        self.assertIn("&amp;", preview)
        self.assertGreater(preview.count("<text"), 2)

    def test_complete_reading_and_duplicate_assignment(self):
        expected = {"text": "OD600", "box": [340, 100, 125, 35]}
        first = [(70 + n*7, 110, 77 + n*7, 126) for n in range(5)]
        second = [(367 + n*7, 110, 374 + n*7, 126) for n in range(5)]
        claimed = set()
        for wanted, left in ((expected, 367), (dict(expected, box=[60, 100, 120, 35]), 70)):
            box = proof._locate(wanted, "OD600OD600", first + second, claimed)
            self.assertEqual(box[0], left)
        self.assertEqual(claimed, set(range(10)))
        self.assertIsNone(proof._locate(expected, "OD600OD600", first + second, claimed))
        self.assertIsNone(proof._locate(dict(expected, text="OD600 = 0.8"), "OD600", first, set()))
        self.assertEqual(proof._letters("ﬂask F07\nOD600"), "flaskF07OD600")
        self.assertNotEqual(proof._letters("CO₂"), proof._letters("CO2"))

    def test_true_pdf_wrapping_and_partial_token_failure(self):
        frames = [
            {"page": 1, "key": "caption", "box": [370, 270, 290, 80],
             "text": "Fermentation titer 8.2 g/L", "points": 16},
            {"page": 1, "key": "metric", "box": [45, 97, 440, 32],
             "text": "OD600 0.84", "points": 16}]
        if proof.pdf_engine is None:
            report = proof.inspect_talk(self.root / "nowhere.pptx", self.work, frames, 720, 540)
            self.assertTrue(all(row["source"] == "estimate" for row in report["measurements"]))
            self.assertEqual(len(report["measurements"]), 2)
            return
        pdf = self.root / "summary.pdf"
        with contextlib.redirect_stdout(sys.stderr), proof.pdf_engine.open() as book:
            sheet = book.new_page(width=720, height=540)
            sheet.insert_text((48, 120), "OD600", fontsize=16)
            sheet.insert_text((380, 294), "Fermentation", fontsize=16)
            sheet.insert_text((380, 324), "titer 8.2 g/L", fontsize=16)
            book.save(str(pdf))
        result = proof.inspect_talk(pdf, self.work, frames, 720, 540)
        self.assertEqual([i["key"] for i in result["issues"]], ["metric"], result)
        measured = next(e for e in result["measurements"] if e["key"] == "caption")
        self.assertEqual(measured["overhang_pt"], 0)
        self.assertGreater(measured["ink"][3] - measured["ink"][1], 35)

    def test_office_uses_isolated_profiles_and_no_lock_dialogs(self):
        deck = self.root / "talk.pptx"
        profiles = set()
        with patch.object(proof.shutil, "which", return_value="soffice"), patch.object(
                proof.subprocess, "run", side_effect=subprocess.TimeoutExpired("office", 1)) as run:
            for name, configured in (("first", None), ("second", "165")):
                with patch.dict(proof.os.environ), self.assertRaises(subprocess.TimeoutExpired):
                    if configured is None:
                        proof.os.environ.pop("SOFFICE_TIMEOUT", None)
                    else:
                        proof.os.environ["SOFFICE_TIMEOUT"] = configured
                    proof._office_pdf(deck, self.work / name)
                self.assertEqual(run.call_args.kwargs["timeout"], 90 if configured is None else 165)
                args = run.call_args.args[0]
                self.assertTrue({"--headless", "--norestore", "--nolockcheck"}.issubset(args))
                profiles.add(next(x for x in args if x.startswith("-env:UserInstallation=file:")))
        self.assertEqual(len(profiles), 2)

    def test_failed_office_export_does_not_return_an_old_pdf(self):
        key = self.root / "culture.pptx"
        key.write_bytes(b"Synthetic F07 talk for timeout test")
        stale = self.work / "talk-proof.pdf"
        stale.write_bytes(b"old proof")
        sample = [{"page": 1, "key": "label", "box": [100, 100, 180, 44],
                   "text": "Km 2.5 mM", "points": 16}]
        with patch.object(proof, "pdf_engine", object()), patch.object(
                proof, "_office_pdf", side_effect=subprocess.TimeoutExpired("office", 1)):
            result = proof.inspect_talk(key, self.work, sample, 720, 540)
        self.assertEqual(result["mode"], "wireframe")
        self.assertIsNone(result["pdf"])
        self.assertEqual(stale.read_bytes(), b"old proof")
        self.assertEqual([i["key"] for i in result["issues"]], ["renderer"])
        self.assertEqual(len(list(self.work.iterdir())), 2)


if __name__ == "__main__":
    unittest.main()
