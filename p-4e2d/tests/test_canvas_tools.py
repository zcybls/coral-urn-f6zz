import sys; sys.dont_write_bytecode = True

import json
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile
import unittest

try:
    from PIL import Image, ImageDraw, ImageChops
except ImportError:
    Image = None


RUNNER = Path(__file__).resolve().parents[1] / "scripts" / "proof_labels.py"


class CanvasTools(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.gettempdir()).resolve() / ("canvas-test-" + secrets.token_hex(6))
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.inbox, self.work, self.release = (self.root / k for k in ("input", "work", "output"))
        self.inbox.mkdir()
        self.work.mkdir()
        self.job = dict(case_id="pilot-F07", artwork="source.png", edition="en", patches=[
            dict(tag="yield", kind="typo", zone=[40, 20, 180, 55], was="Yeild", copy={"en": "Yield"})])
        self.write(self.inbox / "case.json", self.job)
        (self.inbox / "task.md").write_bytes(b"Fix the spelling on the pilot panel.")
        self.source = self.chart("Yeild")
        self.source.save(self.inbox / "source.png")
        self.corrected = self.chart("Yield")
        self.corrected.save(self.work / "native.png")
        self.command = [sys.executable, "-B", str(RUNNER), "--inbox", str(self.inbox),
                        "--bench", str(self.work), "--release", str(self.release)]

    @staticmethod
    def chart(label):
        canvas = Image.new("RGB", (400, 200), "white")
        ink = ImageDraw.Draw(canvas)
        ink.text((53, 29), label, fill="#102433")
        ink.line((30, 70, 30, 175, 360, 175), width=3, fill="#102433")
        for n, amount in enumerate((23, 80, 62, 40)):
            left = 50 + n * 70
            ink.rectangle((left, 173 - amount, left + 42, 173), fill="#237e9f")
        return canvas

    @staticmethod
    def write(path, obj):
        path.write_bytes(json.dumps(obj).encode())

    @staticmethod
    def contents(folder):
        return {p.relative_to(folder): p.read_bytes() for p in folder.rglob("*") if p.is_file()}

    def invoke(self, *args, code=0):
        original = self.contents(self.inbox)
        released = self.contents(self.release) if self.release.exists() else None
        proc = subprocess.run([*self.command, *args], capture_output=True, timeout=30)
        self.assertEqual(proc.returncode, code, proc.stderr)
        self.assertEqual(original, self.contents(self.inbox))
        self.assertEqual(released, self.contents(self.release) if self.release.exists() else None)
        self.assertFalse(list(self.work.glob("audit-*")))
        return json.loads(proc.stdout) if not code else proc.stderr.decode(errors="replace")

    def test_grid_lookup_and_boxed_audit_leave_release_untouched(self):
        self.release.mkdir()
        (self.release / "result.json").write_bytes(b'{"status":"completed"}')
        result = self.invoke("--grid")
        self.assertIn("0-1000", result["units"])
        with Image.open(self.work / "grid_reference.png") as overlay:
            self.assertEqual(overlay.size, self.source.size)
            self.assertTrue(ImageChops.difference(overlay, self.source).getbbox())
        candidate = self.work / "native.png"
        original = candidate.read_bytes()
        audit = self.invoke("--audit-only", str(candidate))
        self.assertTrue(audit["passed"], audit)
        self.assertEqual(audit, json.loads((self.work / "audit_report.json").read_bytes()))
        self.assertEqual((audit["grid_size"], audit["aspect_delta"]), ([64, 64], 0))
        self.assertGreaterEqual(audit["grid_corr"], 0.88)
        self.assertGreaterEqual(audit["color_cos"], 0.92)
        self.assertEqual(audit["pixel_guard"]["min_color_cos"], 0.92)
        self.assertTrue(0 < audit["changed_ratio"] < 0.1)
        self.assertFalse(audit["border_clipping"])
        self.assertEqual(len(audit["tiles"]), 4)
        for leaf in audit["tiles"]:
            with Image.open(self.work / leaf) as tile:
                self.assertGreater(tile.width, self.source.width // 2)
                self.assertGreater(tile.height, self.source.height // 2)
        with Image.open(self.work / "diff_heatmap.png") as heat:
            self.assertEqual(heat.size, self.source.size)
            self.assertEqual(heat.getpixel((0, 0)), (0, 0, 0))
            self.assertIsNotNone(heat.getbbox())
        with Image.open(self.work / audit["strips"]["yield"]) as strip:
            self.assertEqual(strip.size, (3 * 3 * 140, 3 * 35 + 22))
        self.assertEqual(original, candidate.read_bytes())

    def test_unboxed_tile_pairs_and_fingerprint_match_submission(self):
        self.job["patches"][0].pop("zone")
        self.write(self.inbox / "case.json", self.job)
        audit = self.invoke("--tiles", "native.png")
        self.assertTrue(audit["passed"], audit)
        self.assertEqual(len(audit["strips"]), 5)
        self.assertTrue(all((self.work / f).exists() for f in audit["strips"].values()))
        self.write(self.work / "reading.json", dict(fingerprint=audit["fingerprint"],
                   readings={"yield": {"observed_text": "Yield"}}))
        run = subprocess.run([*self.command, "--native-edit", "native.png", "--attest", "reading.json"],
                             capture_output=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        result = json.loads((self.release / "result.json").read_bytes())
        self.assertEqual(result["fingerprint"], audit["fingerprint"])
        self.assertEqual(result["pixel_guard"]["grid_corr"], audit["grid_corr"])

    def test_new_ink_on_second_edge_pixel_and_wrong_aspect_are_audit_findings(self):
        image = self.corrected.copy()
        ImageDraw.Draw(image).line((240, 1, 254, 1), fill="black")
        image.save(self.work / "clip.png")
        report = self.invoke("--audit-only", "clip.png")
        self.assertTrue(report["border_clipping"])
        self.assertTrue(report["passed"], report["issues"])
        warning = "New ink touches a previously clean two-pixel border"
        self.assertEqual(report["warnings"].count(warning), 1)
        self.assertEqual(report["issues"], [])
        self.write(self.work / "reading.json", dict(fingerprint=report["fingerprint"],
                   readings={"yield": {"observed_text": "Yield"}}))
        run = subprocess.run([*self.command, "--native-edit", "clip.png", "--attest", "reading.json"],
                             capture_output=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        result = json.loads((self.release / "result.json").read_bytes())
        self.assertTrue(result["pixel_guard"]["border_clipping"])
        self.assertEqual(result["warnings"].count(warning), 1)
        self.assertEqual(result["pixel_guard"], report["pixel_guard"])
        self.assertEqual((self.release / "figure.png").read_bytes(), (self.work / "clip.png").read_bytes())
        self.corrected.resize((421, 200)).save(self.work / "ratio.png")
        report = self.invoke("--audit-only", "ratio.png")
        self.assertGreater(report["aspect_delta"], .05)
        self.assertIsInstance(report["grid_corr"], float)
        self.assertIsInstance(report["color_cos"], float)
        self.assertFalse(report["passed"])
        self.source.save(self.work / "same.png")
        report = self.invoke("--audit-only", "same.png")
        self.assertEqual(report["changed_ratio"], 0)
        self.assertFalse(report["passed"])

    def test_optional_crop_and_feather_preserve_every_neighboring_pixel(self):
        self.invoke("--crop", "yield")
        meta = json.loads((self.work / "crop_yield.meta.json").read_bytes())
        with Image.open(self.work / "crop_yield.png") as image:
            self.assertEqual(image.width, image.height)
            self.assertGreater(image.width, 140 * 2)
            x, y, right, bottom = meta["edit_zone"]
            pen = ImageDraw.Draw(image)
            pen.rectangle((x + 10, y + 10, right - 10, bottom - 10), fill="white")
            pen.text((x + 40, y + 32), "Yield", fill="black")
            image.save(self.work / "fixed.png")
        result = self.invoke("--composite", "yield", "fixed.png", "--out", "trial.png")
        self.assertFalse(result["seam_warning"])
        with Image.open(self.work / result["output"]) as revised:
            self.assertEqual(revised.size, self.source.size)
            change = ImageChops.difference(self.source, revised.convert("RGB"))
            self.assertTrue(change.getbbox())
            change.paste((0, 0, 0), meta["zone"])
            self.assertFalse(change.getbbox())
        self.assertIn("new PNG", self.invoke("--composite", "yield", "fixed.png",
                                              "--out", "trial.png", code=2))

    def test_pass_two_registers_and_tone_matches_only_the_failed_box(self):
        self.job["patches"].append(dict(tag="axis", zone=[220, 22, 350, 54],
                                        was="Batch numer", copy={"en": "Batch number"}))
        self.write(self.inbox / "case.json", self.job)
        base = self.source.copy()
        draw = ImageDraw.Draw(base)
        draw.text((226, 26), "Batch number", fill="navy")
        draw.rectangle((5, 6, 23, 20), fill="#826865")
        draw.line((14, 8, 112, 8), fill="black", width=3)
        base.save(self.work / "pass1.png")
        self.invoke("--base", "pass1.png", "--crop", "yield")
        meta = json.loads((self.work / "crop_yield.meta.json").read_bytes())
        scale = meta["scale"]
        with Image.open(self.work / "crop_yield.png") as source:
            edited = source.convert("RGB")
        box = meta["edit_zone"]
        draw = ImageDraw.Draw(edited)
        draw.rectangle(box, fill="white")
        draw.rectangle((box[0]+40, box[1]+30, box[0]+90, box[1]+60), fill="navy")
        tinted = ImageChops.subtract(edited, Image.new("RGB", edited.size, (6, 8, 10)))
        shifted = Image.new("RGB", tinted.size, "white")
        shifted.paste(tinted, (3 * scale, -2 * scale))
        shifted.save(self.work / "repaired.png")
        info = self.invoke("--base", "pass1.png", "--composite", "yield", "repaired.png", "--out", "pass2.png")
        self.assertEqual(info["alignment_offset"], [3, -2])
        self.assertEqual(info["tone_match"]["rgb_offset"], [6, 8, 10])
        self.assertEqual(info["outside_changed_pixels"], 0)
        with Image.open(self.work / "pass2.png") as final:
            delta = ImageChops.difference(base, final.convert("RGB"))
            self.assertIsNotNone(delta.crop(meta["zone"]).getbbox())
            self.assertEqual(final.getpixel((155, 44))[:3], (255, 255, 255))
            delta.paste((0, 0, 0), meta["zone"])
            self.assertIsNone(delta.getbbox())

    def test_seam_warning_and_stale_metadata_with_a_prior_work_image(self):
        self.invoke("--crop", "--base", "native.png")
        with Image.open(self.work / "crop_yield.png") as image:
            Image.new("RGB", image.size, "orange").save(self.work / "redrawn.png")
        reply = self.invoke("--composite", "yield", "redrawn.png", "--base", "native.png")
        self.assertTrue(reply["seam_warning"])
        fault = self.invoke("--composite", "yield", "redrawn.png", "--out", "wrong.png", code=2)
        self.assertIn("metadata", fault)
        self.assertFalse((self.work / "wrong.png").exists())

    def test_glossary_repair_keeps_passing_nodes_locked_for_one_to_three_failures(self):
        pairs = {"Yield": "\u4ea7\u91cf", "Tank": "\u7f50", "Batch": "\u6279\u6b21", "Time": "\u65f6\u95f4"}
        self.job.update(edition="zh", patches=[
            dict(tag=word, was=word, zone=[10 + i*90, 18, 80 + i*90, 45]) for i, word in enumerate(pairs)])
        self.write(self.inbox / "case.json", self.job)
        self.write(self.inbox / "terms.json", {"confirmed_translations": pairs, "keep_as_english": ["ReLU"]})
        for count in (1, 3, 4):
            with self.subTest(failures=count):
                failures = [{"tag": tag, "observed": tag, "defect": "Untranslated"} for tag in list(pairs)[:count]]
                self.write(self.work / "defects.json", {"defects": failures})
                info = self.invoke("--repair-prompt", "defects.json")
                prompt = (self.work / info["prompt"]).read_text("utf8")
                self.assertEqual(info["locked"], list(pairs)[count:])
                self.assertIn("ReLU", prompt)
                self.assertEqual("Pass 2" in prompt, count <= 3)
                self.assertEqual("Return one full canvas" in prompt, count > 3)

    def test_repair_instructions_lock_passed_copy_and_reject_unknown_tags(self):
        self.job["patches"].append(dict(tag="axis", was="Batch numer", zone=[220, 22, 350, 54],
                                        copy={"en": "Batch number"}))
        self.write(self.inbox / "case.json", self.job)
        item = {"tag": "yield", "observed": "Yeld", "defect": "Missing i"}
        self.write(self.work / "defects.json", {"defects": [item]})
        result = self.invoke("--repair-prompt", "defects.json")
        self.assertEqual(result["locked"], ["axis"])
        prompt = (self.work / "repair_prompt.txt").read_text(encoding="utf-8")
        self.assertIn("Repair ONLY", prompt)
        self.assertIn("Batch number", prompt.partition("REPAIR ONLY:")[0])
        self.assertIn("Missing i", prompt.partition("REPAIR ONLY:")[2])
        self.assertIn("Yield", prompt.partition("REPAIR ONLY:")[2])
        self.write(self.work / "defects.json", {"defects": [dict(item, tag="missing")]})
        self.assertIn("Unknown", self.invoke("--repair-prompt", "defects.json", code=2))

    def test_reject_paths_outside_work_and_overlapping_roots(self):
        self.assertIn("outside", self.invoke("--audit-only", str(self.inbox / "source.png"), code=2))
        self.assertIn("disjoint", self.invoke("--bench", str(self.release / "work"), "--grid", code=2))


if __name__ == "__main__":
    unittest.main()
