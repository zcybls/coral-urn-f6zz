import sys; sys.dont_write_bytecode = True

import argparse
import contextlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
try:
    import proof_labels as proof
except ImportError as exc:
    raise ImportError("Keep the figure scripts together") from exc
finally:
    sys.path.pop(0)


class NativeReview(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src, self.work, self.out = (self.root / d for d in ("input", "work", "output"))
        self.src.mkdir()
        self.work.mkdir()
        self.args = argparse.Namespace(inbox=self.src, bench=self.work, release=self.out,
                                       native_edit="candidate.png", worksheet=None, edit_tool=None,
                                       inspect=False, attest=None)
        self.case = {
            "case_id": "pilot-07", "artwork": "panel.png",
            "patches": [{"tag": "main", "zone": [40, 20, 300, 70],
                         "was": "Batch yeild (n = 6)", "copy": {"en": "Batch yield (n = 6)"}}]
        }
        (self.src / "task.md").write_text("\u4ec5\u6821\u6b63\u82f1\u6587\u62fc\u5199\u3002", encoding="utf-8")

    def chart(self, revised=False, offset=0, color="#245f86"):
        if proof.Image is None:
            self.fail("The raster verification suite requires Pillow")
        bg = (255, 255, 255, 255) if revised else (0, 0, 0, 0)
        image = proof.Image.new("RGBA", (600, 320), bg)
        ink = proof.ImageDraw.Draw(image)
        label = "Batch yield (n = 6)" if revised else "Batch yeild (n = 6)"
        ink.text((50, 30), label, fill="black")
        ink.line(((40 + offset, 90), (40 + offset, 280), (540 + offset, 280)), fill="black", width=3)
        for x, height in ((60, 45), (160, 125), (260, 80), (360, 149), (460, 175)):
            ink.rectangle((x + offset, 279 - height, x + 60 + offset, 279), fill=color)
        return image.convert("RGB") if revised else image

    def invoke(self, code):
        proof.record(self.src / "case.json", self.case)
        with contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(proof.process(self.args), code, errors.getvalue())
        return errors.getvalue()

    def submit(self, edited=None):
        self.chart().save(self.src / "panel.png")
        (edited if edited is not None else self.chart(True)).save(self.work / self.args.native_edit)
        self.assertIn("3x", self.invoke(2))
        return proof.load_record(self.work / "inspection.json")

    def finish(self, index):
        self.args.native_edit = None
        self.args.attest = "reading.json"
        proof.record(self.work / "reading.json", {"fingerprint": index["fingerprint"],
                     "readings": {"main": {"observed_text": "Batch yield (n = 6)"}}})
        self.invoke(0)
        result = proof.load_record(self.out / "result.json")
        self.assertEqual(result["status"], "completed")
        self.assertFalse(result["uncertainty"])
        return result

    def test_white_composite_three_file_allowlist_and_replay(self):
        self.case["output_contract"] = {"allowed_files": ["/app/output/final.png",
                                             "labels_check.json", "result.json"]}
        result = self.finish(self.submit())
        self.assertEqual(result["pixel_guard"]["outside_changed"], 0)
        self.assertEqual({p.name for p in self.out.iterdir()}, {"final.png", "labels_check.json", "result.json"})
        self.assertTrue(all((self.work / f).is_file() for f in ("report.md", "labels.csv", "reproduce.py")))
        self.replay(self.work)

    def test_positive_five_percent_boundary_and_bilinear_tiles(self):
        edited = self.chart(True).resize((630, 320), proof.Image.Resampling.BILINEAR)
        index = self.submit(edited)
        self.assertEqual(index["tile_proof"]["main"]["revised"]["width"], 3 * 260)
        result = self.finish(index)
        self.assertEqual(result["pixel_guard"]["candidate_size"], [630, 320])
        self.assertTrue(any("Resolution" in s for s in result["warnings"]))
        self.assertEqual((self.out / "figure.png").read_bytes(), (self.work / "candidate.png").read_bytes())

    def test_negative_five_percent_and_larger_resolution(self):
        for dims in ((570, 320), (1200, 640)):
            with self.subTest(dims=dims):
                edited = self.chart(True).resize(dims, proof.Image.Resampling.BILINEAR)
                self.assertGreaterEqual(self.submit(edited)["pixel_guard"]["grid_corr"], 0.88)

    def test_drift_above_five_percent_and_blank_are_blockers(self):
        self.chart().save(self.src / "panel.png")
        for image, problem in ((self.chart(True).resize((631, 320)), "5%"),
                               (proof.Image.new("RGBA", (600, 320)), "blank")):
            image.save(self.work / "candidate.png")
            self.assertIn(problem, self.invoke(2))
            self.assertNotIn("fingerprint", proof.load_record(self.work / "inspection.json"))

    def test_shift_and_tone_pass_then_independent_replay_detects_tampering(self):
        self.case["output_contract"] = {"required_files": ["corrected.png", "labels_check.json"]}
        index = self.submit(self.chart(True, offset=2, color="#28638a"))
        stats = self.finish(index)["pixel_guard"]
        self.assertEqual(stats["grid_size"], [64, 64])
        self.assertEqual(stats["padding_px"], 20)
        self.assertGreaterEqual(stats["grid_corr"], 0.88)
        self.assertGreaterEqual(stats["color_cos"], 0.95)
        self.assertTrue(stats["warnings"])
        self.assertEqual({f.name for f in self.out.iterdir()},
                         {"corrected.png", "result.json", "labels_check.json", "reproduce.py",
                          "labels.csv", "report.md"})
        self.assertIn("| Structural correlation |", (self.out / "report.md").read_text(encoding="utf-8"))
        self.replay(self.out)
        self.chart().save(self.out / "corrected.png")
        self.replay(self.out, 2)

    def replay(self, folder, code=0):
        command = [sys.executable, "-B", str(folder / "reproduce.py"), "--inbox", str(self.src),
                   "--release", str(self.out), "--bench", str(self.work)]
        run = subprocess.run(command, capture_output=True)
        self.assertEqual(run.returncode, code, run.stderr)

    def test_repaint_and_color_swap_fail_the_corresponding_grid_check(self):
        self.chart().save(self.src / "panel.png")
        redraw = self.chart(True)
        proof.ImageDraw.Draw(redraw).rectangle((10, 88, 565, 287), fill="#245f86")
        for edited, metric, minimum in ((redraw, "grid_corr", 0.88),
                                        (self.chart(True, color="#ff0000"), "color_cos", 0.95)):
            edited.save(self.work / "candidate.png")
            self.assertIn("Non-target", self.invoke(2))
            key = proof.load_record(self.work / "inspection.json")["session"]
            self.assertLess(proof.load_record(self.work / key / "delta.json")[metric], minimum)

    def test_indexed_transparency_gray_and_jpeg(self):
        for mode in ("P", "L", "JPEG"):
            with self.subTest(mode=mode):
                image = self.chart()
                edited = self.chart(True)
                name = "panel.jpg" if mode == "JPEG" else "panel.png"
                if mode == "P":
                    image = image.convert("P", palette=proof.Image.Palette.ADAPTIVE)
                elif mode == "L":
                    image = proof.native_view(image, edited)[0].convert("L")
                    edited = edited.convert("L")
                else:
                    image = proof.native_view(image, edited)[0]
                self.case.update(artwork=name)
                self.args.native_edit = "candidate.jpg" if mode == "JPEG" else "candidate.png"
                image.save(self.src / name)
                edited.save(self.work / self.args.native_edit)
                self.assertIn("3x", self.invoke(2))
                index = proof.load_record(self.work / "inspection.json")
                self.assertTrue((self.work / index["session"] / "draft.png").read_bytes().startswith(b"\x89PNG"))

    def test_inspection_locks_source_language_and_supplied_glossary(self):
        self.chart().save(self.src / "panel.png")
        self.args.native_edit = None
        self.args.inspect = True
        self.invoke(0)
        prompt = proof.load_record(self.work / "prompt.json")
        self.assertEqual(prompt["edition"], "en")
        self.assertIn("Language lock: English.", prompt["prompt"])
        self.assertFalse(any(self.out.iterdir()))
        patch = self.case["patches"][0]
        patch.pop("copy")
        self.case.update(edition="zh-en", glossary={patch["was"]:
                         {"zh": "\u6279\u6b21\u4ea7\u91cf (n = 6)", "en": "Batch yield (n = 6)"}})
        self.invoke(0)
        prompt = proof.load_record(self.work / "prompt.json")
        self.assertEqual(prompt["directives"]["main"]["lines"], ["\u6279\u6b21\u4ea7\u91cf (n = 6)", "Batch yield (n = 6)"])
        self.case["glossary"][patch["was"]]["zh"] = "\u6279\u6b21\u4ea7\u91cf"
        self.assertIn("qualifier", self.invoke(2))

    def test_scientific_symbols_are_folded_only_when_semantically_equivalent(self):
        rows = {"gas": {"lines": ["CO₂ ≤ 2 μm ± 1 at −5 °C"]}}
        for text, ok in (("CO₂ ≤ 2 µm ± 1 at -5 ℃", True),
                         ("CO2 ≤ 2 µm ± 1 at -5 ℃", False),
                         ("CO₂ 2 µm ± 1 at -5 ℃", False)):
            reading = {"fingerprint": "a", "readings": {"gas": {"observed_text": text}}}
            if ok:
                self.assertEqual(proof.examine(reading, "a", rows), reading["readings"])
            else:
                with self.assertRaises(ValueError):
                    proof.examine(reading, "a", rows)
        for original, changed in (("CO₂ ≤ 5 μm", "CO₂ 5 μm"), ("m²", "m2"), ("n = 12", "n = 2"),
                                  ("yield ± SD", "yield"), ("10 mW", "10 MW")):
            self.assertFalse(proof.conserved(original, changed))

    def test_glossary_translation_preserves_qualifiers_in_both_directions(self):
        source, translated = "Mean yield ± SD (n = 6)", "\u5e73\u5747\u503c ± \u6807\u51c6\u5dee (n=6)"
        for old, new, language in ((source, translated, "zh"), (translated, source, "en")):
            job = {"patches": [{"tag": "main", "zone": [1, 1, 100, 100], "was": old}],
                   "edition": language, "glossary": {old: new}}
            resolved = proof.resolve_copy(job)
            self.assertEqual(proof.wording(resolved["patches"][0], language), [new])
        self.assertFalse(proof.conserved("Mean yield ± SD", "Yield ± SD"))
        self.assertFalse(proof.conserved("Mean yield ± SD", "\u5e73\u5747\u503c"))

    def test_wrap_and_erase_prompt_contains_no_invented_text(self):
        job = {"edition": "en", "patches": [
            {"was": "Pilot batch yeild over time", "copy": {"en": "Pilot batch yield over time"},
             "tag": "a", "zone": [10, 10, 380, 84], "limit": 16},
            {"was": "Draft", "drop": True, "tag": "b", "zone": [420, 230, 510, 270]}]}
        _, rows, _ = proof.plan_sheet(job, (600, 320), False)
        self.assertEqual(rows["a"]["lines"], ["Pilot batch", "yield over time"])
        self.assertEqual(rows["b"]["lines"], [])
        prompt = proof.locked_prompt(job, rows, (600, 320))
        self.assertIn("Erase this annotation cleanly", prompt)
        self.assertIn("two balanced lines", prompt)

    def cli(self, *flags, expected=0):
        cmd = [sys.executable, "-B", str(ROOT / "scripts" / "proof_labels.py"),
               "--inbox", str(self.src), "--bench", str(self.work), "--release", str(self.out), *flags]
        result = subprocess.run(cmd, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, expected, result.stderr)
        return result.stderr.decode(errors="replace")

    def unboxed(self):
        self.chart().save(self.src / "panel.png")
        self.chart(True).save(self.work / "native.png")
        self.case["patches"][0].pop("zone")
        proof.record(self.src / "case.json", self.case)

    def test_zero_box_inspection_and_edited_starter_work_in_one_pass(self):
        self.unboxed()
        (self.src / "environment").mkdir()
        (self.src / "environment/resources.yaml").write_text(
            "image_edit: canvas_editor\nocr: label_reader\n", encoding="utf-8")
        proof.record(self.src / "terms.json", {"Pilot": "\u4e2d\u8bd5"})
        (self.src / "terms.csv").write_text("source,target\nTank,Vessel\n", encoding="utf-8")
        proof.record(self.src / "font_rules.json", {"family": "Arial"})
        case = dict(case_id="P09", output_contract={"required": ["edited_figure", "visual_verified"],
                                                    "required_files": ["approved.png"]})
        proof.record(self.src / "case.json", case)
        original = proof.inventory(self.src)
        self.cli("--inspect")
        digest = (self.work / "inspect_digest.md").read_text(encoding="utf-8")
        for phrase in ("600 x 320", "PNG", "canvas_editor", "label_reader", "Pilot", "Tank",
                       "approved.png", "visual_verified", "Arial"):
            self.assertIn(phrase, digest)
        starter = proof.load_record(self.work / "worksheet.starter.json")
        self.assertEqual(starter["artwork"], "panel.png")
        self.assertEqual(starter["edition"], "keep")
        self.assertEqual(starter["patches"], [])
        prompt = proof.load_record(self.work / "prompt.json")
        self.assertEqual(prompt["target_language"], "keep")
        self.assertIn("full canvas", (self.work / "locked_prompt.txt").read_text(encoding="utf-8"))
        self.assertFalse(list(self.out.iterdir()))
        starter["patches"] = self.case["patches"]
        proof.record(self.work / "worksheet.json", starter)
        self.cli("--worksheet", "worksheet.json", "--native-edit", "native.png", "--text-only")
        self.assertEqual(proof.inventory(self.src), original)
        self.assertTrue((self.out / "approved.png").is_file())

    def test_unboxed_text_only_retains_actual_bytes_and_honest_replay(self):
        self.unboxed()
        self.cli("--native-edit", "native.png", "--text-only")
        result = proof.load_record(self.out / "result.json")
        self.assertEqual(result["status"], "completed")
        self.assertFalse(result["visual_verified"])
        self.assertIn("UNVERIFIABLE_BITMAP_OCR", result["warnings"])
        self.assertEqual(result["readings"], {})
        self.assertEqual(result["edited_figure"], "figure.png")
        self.assertEqual((self.out / "figure.png").read_bytes(), (self.work / "native.png").read_bytes())
        self.assertIn("Unverified", (self.out / "report.md").read_text(encoding="utf-8"))
        self.assertEqual(result["pixel_guard"]["scope"], "full_canvas")
        self.assertEqual(result["pixel_guard"]["grid_samples"], 64 * 64)
        self.assertGreaterEqual(result["pixel_guard"]["grid_corr"], 0.88)
        self.assertGreaterEqual(result["pixel_guard"]["color_cos"], 0.95)
        pairs = proof.inspect_index(self.work)["tiles"]
        self.assertEqual(set(pairs), {"canvas-overview", "canvas-top-left", "canvas-top-right",
                                      "canvas-bottom-left", "canvas-bottom-right"})
        self.replay(self.out)

    def test_missing_vision_tool_allows_boxed_delivery_without_visual_claim(self):
        self.chart().save(self.src / "panel.png")
        self.chart(True).save(self.work / self.args.native_edit)
        proof.record(self.src / "capability_scope.json", {"tools": ["image_edit"]})
        self.invoke(0)
        audit = proof.load_record(self.out / "labels_check.json")
        self.assertFalse(audit["visual_verified"])
        self.assertIn("UNVERIFIABLE_BITMAP_OCR", audit["warnings"])
        self.assertEqual(audit["tile_proof"]["main"]["revised"]["width"], 780)

    def test_single_pass_checks_session_tags_symbols_and_breaks_even_in_text_only_mode(self):
        self.unboxed()
        row = self.case["patches"][0]
        row.update(was="Batch yeild CO₂", copy={"en": "Batch yield CO₂"}, limit=11)
        for edited, path in ((False, self.src / "panel.png"), (True, self.work / "native.png")):
            image = self.chart(edited)
            pen = proof.ImageDraw.Draw(image)
            pen.rectangle((40, 20, 300, 75), fill="white")
            pen.multiline_text((50, 30), "Batch\nyield CO₂" if edited else row["was"], fill="black")
            image.save(path)
        proof.record(self.src / "case.json", self.case)
        self.cli("--inspect")
        prompt = proof.load_record(self.work / "prompt.json")
        self.assertEqual(prompt["directives"]["main"]["lines"], ["Batch", "yield CO₂"])
        seal = proof.digest(prompt["session"].encode() + (self.work / "native.png").read_bytes())
        good = {"main": {"observed_text": "Batch\nyield CO₂"}}
        flags = ("--native-edit", "native.png", "--attest", "reading.json", "--text-only")
        for key, readings, reason in (("stale", good, "stale"), (seal, {}, "Missing or extra"),
                                      (seal, dict(good, other={}), "Missing or extra"),
                                      (seal, {"main": {"observed_text": "Batch yield CO₂"}}, "Incorrect"),
                                      (seal, {"main": {"observed_text": "Batch\nyield CO2"}}, "Incorrect")):
            proof.record(self.work / "reading.json", {"fingerprint": key, "readings": readings})
            self.assertIn(reason, self.cli(*flags, expected=2))
            self.assertFalse((self.out / "figure.png").exists())
        proof.record(self.work / "reading.json", {"fingerprint": seal, "readings": good})
        self.cli(*flags)
        result = proof.load_record(self.out / "result.json")
        self.assertTrue(result["visual_verified"])
        self.assertEqual(result["readings"], good)
        self.assertNotIn("UNVERIFIABLE_BITMAP_OCR", result["warnings"])
        self.replay(self.out)

    def test_unboxed_checks_cannot_be_bypassed_by_text_only(self):
        self.unboxed()
        self.args.text_only = True
        for image, error in ((self.chart(), "unchanged"), (self.chart(True).resize((631, 320)), "5%"),
                             (self.chart(True, color="#ff4400"), "Non-target"),
                             (self.chart(True, offset=90), "Non-target")):
            image.save(self.work / self.args.native_edit)
            self.assertIn(error, self.invoke(2))
        self.chart(True).save(self.work / self.args.native_edit)
        self.case["output_contract"] = {"required": ["unknown_field"]}
        self.assertIn("contract", self.invoke(2))
        self.case.pop("output_contract")
        self.case["patches"][0]["copy"]["en"] = "Batch yield"
        self.assertIn("qualifier", self.invoke(2))

    def test_unboxed_review_detects_changed_overview_before_recreating_it(self):
        self.case["patches"][0].pop("zone")
        index = self.submit()
        view = index["tile_proof"]["canvas-overview"]["revised"]
        (self.work / index["session"] / view["file"]).write_bytes(b"changed")
        self.args.native_edit = None
        self.args.attest = "readings.json"
        self.assertIn("tile has changed", self.invoke(2))

    def test_translation_conserves_notation_but_allows_new_qualifier_wording(self):
        original = "Estimated yield CO₂ ≤ 8 g/L (n = 6)"
        translated = "\u63a8\u7b97\u4ea7\u91cf CO₂ ≤ 8 g/L (n = 6)"
        for language, old, new in (("zh", original, translated), ("en", translated, original)):
            self.assertEqual(proof.wording({"was": old, "copy": {language: new}}, language), [new])
        for old, new in (("CO₂", "CO2"), ("CO₂", "NO₂"), ("≤", "≥"), ("8", "9"), ("g/L", "mg/L"),
                         ("n = 6", "6"), ("n = 6", "n = 8"), ("CO₂", "CO₂ + 5")):
            with self.subTest(old=old, new=new), self.assertRaisesRegex(ValueError, "qualifier"):
                proof.wording({"was": original, "copy": {"zh": translated.replace(old, new)}}, "zh")
        with self.assertRaisesRegex(ValueError, "qualifier"):
            proof.wording({"was": original, "copy": {"en": original.replace("Estimated ", "")}}, "en")
        with self.assertRaisesRegex(ValueError, "glossary"):
            proof.resolve_copy({"edition": "zh", "glossary": {"yield": "\u4ea7\u91cf"},
                                "patches": [{"was": original, "copy": {"zh": translated.replace(
                                    "\u4ea7\u91cf", "\u8bfb\u6570")}}]})

    def test_bilingual_title_fits_two_lines_per_language(self):
        old = "Batch yield by site"
        title = {"kind": "title", "was": old, "copy": {
            "en": old, "zh": "\u5404\u5730\u70b9\u6279\u6b21\u4ea7\u91cf\u5bf9\u6bd4"}, "limit": 11}
        lines = proof.wording(title, "en-zh")
        self.assertEqual(len(lines), 4)
        self.assertEqual(" ".join(lines[:2]), old)
        self.assertEqual("".join(lines[2:]), title["copy"]["zh"])
        self.assertTrue(all(proof.columns(line) <= 11 for line in lines))

    def test_svg_inspection_needs_no_boxes_and_uses_figure_default(self):
        (self.src / "pilot.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" '
                                            'viewBox="0 0 300 100"><text id="a">Yield</text></svg>',
                                            encoding="utf-8")
        proof.record(self.src / "case.json", {"case_id": "P01"})
        self.cli("--inspect")
        self.assertEqual(proof.load_record(self.work / "worksheet.starter.json")["deliver_as"], "figure.svg")
        self.assertFalse((self.out / "result.json").exists())

    def test_exclude_proof_and_keep_contract_enforced(self):
        self.case["output_contract"] = {"allowed_files": ["corrected.png", "result.json"]}
        result = self.finish(self.submit())
        self.assertEqual(set(f.name for f in self.out.iterdir()), {"corrected.png", "result.json"})
        self.assertEqual(Path(result["proof_sheet"]), (self.work / "labels_check.json").resolve())
        self.replay(self.work)


if __name__ == "__main__":
    unittest.main()
