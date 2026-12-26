import sys; sys.dont_write_bytecode = True

import argparse
import contextlib
import io
import json
from pathlib import Path
import subprocess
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
        tmp = proof.scratch_folder()
        self.root = tmp.__enter__()
        self.addCleanup(tmp.__exit__, None, None, None)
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

    def stage(self):
        self.args.prepare_only = True
        try:
            self.invoke(0)
        finally:
            self.args.prepare_only = False
        self.assertFalse((self.out / "figure.png").exists())

    def submit(self, edited=None):
        self.chart().save(self.src / "panel.png")
        (edited if edited is not None else self.chart(True)).save(self.work / self.args.native_edit)
        self.stage()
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
        saved = (self.out / "figure.png").read_bytes()
        self.assertEqual(saved, (self.work / index["session"] / "draft.png").read_bytes())
        aligned = self.chart().resize(edited.size, proof.Image.Resampling.BILINEAR)
        restored = proof.read_pixels(saved)
        self.assertEqual(restored.size, edited.size)
        self.assertEqual(restored.crop((0, 0, 25, 320)).tobytes(), aligned.crop((0, 0, 25, 320)).tobytes())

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
        self.assertGreaterEqual(stats["color_cos"], 0.92)
        self.assertEqual(index["local_restore"]["alignment_offset"], [2, 0])
        self.assertEqual(stats["outside_changed"], 0)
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
                                        (self.chart(True, color="#ff0000"), "color_cos", 0.92)):
            edited.save(self.work / "candidate.png")
            self.assertIn("Non-target", self.invoke(2))
            key = proof.load_record(self.work / "inspection.json")["session"]
            self.assertLess(proof.load_record(self.work / key / "delta.json")[metric], minimum)

    def test_scenario_thresholds_distinguish_layout_color_and_lost_palette(self):
        rows = {"main": {"zone": self.case["patches"][0]["zone"]}}
        scenarios = [("glossary_translate", 0.78, 0.85), ("long_title_and_delete", 0.84, 0.90),
                     ("targeted_typo", 0.88, 0.92), ("formula_fix", 0.88, 0.92), (None, 0.88, 0.92)]
        for candidate, passing in ((self.chart(True, offset=17), 1), (self.chart(True, offset=15), 2),
                                   (self.chart(True, color="#ca0011"), 1),
                                   (self.chart(True, color="#c01525"), 2),
                                   (self.chart(True, color="#bc6923"), 5),
                                   (self.chart(True, offset=30), 0), (self.chart(True, color="#525252"), 0)):
            before, after = proof.native_view(self.chart(), candidate)
            for i, (scenario, grid, color) in enumerate(scenarios):
                with self.subTest(scenario=scenario, passing=passing):
                    stats = {"outside_count": 600*320 - 260*50, "warnings": []}
                    ok = proof.native_guard(before, after, rows, proof.difference(before, after),
                                            stats, scenario=scenario)
                    self.assertEqual((stats["min_grid_corr"], stats["min_color_cos"]), (grid, color))
                    self.assertEqual(ok, i < passing, stats)
                    if not passing and stats["grid_corr"] >= grid and stats["color_cos"] >= color:
                        self.assertTrue(stats["color_signal_lost"])

    def test_glossary_audit_release_and_replay_use_identical_limits(self):
        self.case["patches"][0]["kind"] = "translate"
        proof.record(self.src / "case.json", self.case)
        self.chart().save(self.src / "panel.png")
        self.chart(True, offset=17).save(self.work / "candidate.png")
        self.cli("--audit-only", "candidate.png")
        audit = proof.load_record(self.work / "audit_report.json")
        self.assertTrue(audit["passed"], audit["issues"])
        self.assertEqual(audit["scenario"], "glossary_translate")
        self.assertLess(audit["grid_corr"], .84)
        self.assertGreaterEqual(audit["grid_corr"], .78)
        result = self.finish(self.submit(self.chart(True, offset=17)))
        self.assertEqual(result["pixel_guard"], audit["pixel_guard"])
        self.assertEqual((self.out / "figure.png").read_bytes(), (self.work / "candidate.png").read_bytes())
        self.assertNotIn("local_restore", audit)
        report = (self.out / "report.md").read_text(encoding="utf-8")
        self.assertIn("| 0.78 |", report)
        self.assertIn("| 0.85 |", report)
        self.replay(self.out)

    def test_local_masks_keep_two_distant_labels_and_original_gap(self):
        original = proof.Image.new("RGBA", (193, 103), (220, 220, 220, 255))
        edited = proof.Image.new("RGBA", original.size, (232, 220, 220, 255))
        # Exactly 12 levels of background encoding drift. Each mark differs by 13 or more.
        edited.paste((207, 220, 220, 255), (30, 30, 51, 51))
        edited.paste((20, 20, 20, 255), (165, 77, 193, 103))
        initial = original.tobytes(), edited.tobytes()
        for scenario in ("targeted_typo", "formula_fix", "long_title_and_delete"):
            with self.subTest(scenario=scenario):
                result, info = proof.canvas_tools.restore_local_edits(original, edited, scenario)
                self.assertEqual(info["clusters"], 2)
                self.assertEqual(info["strong_pixels"], 21 * 21 + 28 * 26)
                self.assertEqual((info["padding_px"], info["feather_px"]), (10, 3))
                for box in ((30, 30, 51, 51), (165, 77, 193, 103)):
                    self.assertEqual(result.crop(box).tobytes(), edited.crop(box).tobytes())
                delta = proof.difference(original, result)
                seam = [delta.getpixel((x, 40)) for x in range(19, 30)]
                self.assertEqual(seam, [0] * len(seam))
                self.assertEqual(info["tone_match"][0]["rgb_offset"], [-12, 0, 0])
                self.assertEqual(delta.getpixel((30, 40)), 13)
                delta.paste(0, (20, 20, 61, 61))
                delta.paste(0, (155, 67, 193, 103))
                self.assertIsNone(delta.getbbox())
        self.assertEqual(initial, (original.tobytes(), edited.tobytes()))

    def test_local_threshold_includes_exactly_45_percent_and_excludes_translation(self):
        before = proof.Image.new("RGBA", (200, 100), "white")
        after = proof.Image.new("RGBA", before.size, (250, 250, 250, 255))
        after.paste((0, 0, 0, 255), (0, 0, 90, 100))
        restored, info = proof.canvas_tools.restore_local_edits(before, after, "formula_fix")
        self.assertEqual(info["changed_ratio"], 0.45)
        self.assertEqual(restored.getpixel((199, 99)), before.getpixel((199, 99)))
        self.assertEqual(restored.getpixel((0, 0)), after.getpixel((0, 0)))
        for scenario in ("glossary_translate", "targeted_typo"):
            if scenario == "targeted_typo":
                after.putpixel((90, 5), (0, 0, 0, 255))
            kept, diagnostics = proof.canvas_tools.restore_local_edits(before, after, scenario)
            self.assertIsNone(diagnostics)
            self.assertIs(kept, after)

    def test_transparent_seam_does_not_create_a_dark_halo(self):
        original = proof.Image.new("RGBA", (120, 64), (13, 31, 27, 0))
        response = proof.Image.new("RGBA", original.size, (245, 245, 245, 255))
        response.paste((12, 80, 120, 255), (40, 20, 90, 45))
        final, _ = proof.canvas_tools.restore_local_edits(original, response, "targeted_typo")
        self.assertEqual(final.getpixel((29, 32)), original.getpixel((29, 32)))
        self.assertEqual(final.getpixel((40, 32)), response.getpixel((40, 32)))
        visible = proof.canvas_tools.white_rgb(final)
        for x in range(30, 40):
            self.assertGreaterEqual(min(visible.getpixel((x, 32))), 244)

    def test_native_audit_binds_restored_preview_and_rejects_raw_fingerprint(self):
        self.unboxed()
        path = self.work / "native.png"
        edited = self.chart(True).point(lambda v: max(0, v - 4))
        edited.save(path)
        response = path.read_bytes()
        source = proof.inventory(self.src)
        self.cli("--inspect")
        session = proof.load_record(self.work / "prompt.json")["session"]
        self.cli("--audit-only", path.name)
        report = proof.load_record(self.work / "audit_report.json")
        self.assertTrue(report["passed"], report["issues"])
        reviewed = (self.work / report["preview"]).read_bytes()
        self.assertEqual(report["fingerprint"], proof.digest(session.encode() + reviewed))
        self.assertNotEqual(reviewed, response)
        reading = dict(fingerprint=proof.digest(session.encode() + response),
                       readings={"main": {"observed_text": "Batch yield (n = 6)"}})
        proof.record(self.work / "reading.json", reading)
        flags = ("--native-edit", path.name, "--attest", "reading.json")
        self.assertIn("stale", self.cli(*flags, expected=2))
        reading["fingerprint"] = report["fingerprint"]
        proof.record(self.work / "reading.json", reading)
        self.cli(*flags)
        self.assertEqual((self.out / "figure.png").read_bytes(), reviewed)
        self.assertEqual(response, path.read_bytes())
        self.assertEqual(proof.inventory(self.src), source)
        labels = proof.load_record(self.out / "labels_check.json")
        self.assertNotIn("local_restore", labels)
        self.assertEqual(labels["outside_changed_pixels"], 0)
        self.assertEqual(labels["pixel_guard"], report["pixel_guard"])
        self.assertTrue(labels["all_verified"])
        self.replay(self.out)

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
                self.stage()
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

    def test_readback_preserves_scientific_glyphs_without_compatibility_folding(self):
        expected = "CO₂ ≤ 2 μm ± 1 at −5 °C"
        rows = {"gas": {"lines": [expected]}}
        for old, new in (("₂", "2"), ("≤", "<"), ("μ", "µ"), ("−", "-"), ("°C", "℃"),
                         ("2 μm", "3 μm"), ("μm", "mm"), ("CO", "Co"), ("±", "+")):
            reading = {"fingerprint": "a", "readings": {"gas": {"observed_text": expected.replace(old, new)}}}
            with self.subTest(old=old, new=new), self.assertRaisesRegex(ValueError, "Incorrect"):
                proof.examine(reading, "a", rows)
        for original, changed in (("CO₂ ≤ 5 μm", "CO₂ 5 μm"), ("m²", "m2"), ("n = 12", "n = 2"),
                                  ("yield ± SD", "yield"), ("10 mW", "10 MW")):
            self.assertFalse(proof.conserved(original, changed))

    def test_prompt_and_readback_keep_each_approved_code_point(self):
        marks = "µm μm −5 -5 3′ 3' 2 × 4 2 x 4 ℃ °C"
        patch = {"tag": "scale", "kind": "formula", "was": "Scael " + marks,
                 "copy": {"en": "Scale " + marks}}
        job = {"patches": [patch], "edition": "en"}
        _, rows, _ = proof.plan_sheet(job, (640, 320), False)
        target = patch["copy"]["en"]
        prompt = proof.locked_prompt(job, rows, (640, 320))
        self.assertIn(target, prompt)
        self.assertEqual(proof.fold_symbols(target), target)
        self.assertEqual(proof.reading_text(" \tScale\r\n" + marks + " "), target)
        for glyph in "µμ−-′'×x℃":
            self.assertIn(f"{glyph} (U+{ord(glyph):04X}", prompt)
        for left, right in (("µ", "μ"), ("−", "-"), ("′", "'"), ("×", "x"), ("℃", "°C")):
            for actual, substitute in ((left, right), (right, left)):
                with self.subTest(actual=actual, substitute=substitute):
                    wrong = target.replace(actual, substitute, 1)
                    self.assertNotEqual(proof.reading_text(wrong), proof.reading_text(target))
                    with self.assertRaisesRegex(ValueError, "Incorrect"):
                        proof.examine({"fingerprint": "f", "readings": {"scale": {"observed_text": wrong}}},
                                      "f", rows)

    def test_protected_notation_and_glossary_reject_lookalikes(self):
        for original, other in (("3 µm", "3 μm"), ("−5 °C", "-5 °C"), ("3′", "3'"),
                                ("2 × 4", "2 x 4"), ("37 ℃", "37 °C")):
            with self.subTest(original=original):
                self.assertFalse(proof.conserved(original, other))
                self.assertFalse(proof.conserved(other, original))
                self.assertNotEqual(proof.translation_tokens(original), proof.translation_tokens(other))
                with self.assertRaisesRegex(ValueError, "glossary"):
                    proof.resolve_copy({"edition": "en", "glossary": {"sample": original},
                                        "patches": [{"was": "Scale sample", "copy": {"en": "Scale " + other}}]})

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
        # Keep fallback fixtures independent of locally installed OCR language packs.
        env = dict(proof.os.environ, PATH=str(self.root)) if "--text-only" in flags else None
        result = subprocess.run(cmd, capture_output=True, timeout=30, env=env)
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

    def test_unboxed_text_only_restores_transparency_and_replays(self):
        self.unboxed()
        response = (self.work / "native.png").read_bytes()
        self.cli("--audit-only", "native.png")
        report = proof.load_record(self.work / "audit_report.json")
        self.cli("--native-edit", "native.png", "--text-only")
        result = proof.load_record(self.out / "result.json")
        self.assertEqual(result["status"], "completed")
        self.assertFalse(result["visual_verified"])
        self.assertNotIn("UNVERIFIABLE_BITMAP_OCR", result["warnings"])
        self.assertEqual(result["readings"], {})
        self.assertEqual(result["edited_figure"], "figure.png")
        self.assertEqual((self.work / "native.png").read_bytes(), response)
        final = (self.out / "figure.png").read_bytes()
        self.assertEqual(final, (self.work / report["preview"]).read_bytes())
        self.assertEqual(result["fingerprint"], report["fingerprint"])
        self.assertEqual(proof.read_pixels(final).getpixel((0, 0)), (0, 0, 0, 0))
        self.assertIn("Unverified", (self.out / "report.md").read_text(encoding="utf-8"))
        self.assertEqual(result["pixel_guard"]["scope"], "full_canvas")
        self.assertEqual(result["pixel_guard"]["grid_samples"], 64 * 64)
        self.assertGreaterEqual(result["pixel_guard"]["grid_corr"], 0.88)
        self.assertGreaterEqual(result["pixel_guard"]["color_cos"], 0.92)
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
        self.assertNotIn("UNVERIFIABLE_BITMAP_OCR", audit["warnings"])
        self.assertEqual(audit["tile_proof"]["main"]["revised"]["width"], 780)

    def test_single_pass_checks_session_tags_symbols_and_accepts_reflow_in_text_only_mode(self):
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
        self.cli("--audit-only", "native.png")
        audit = proof.load_record(self.work / "audit_report.json")
        seal = proof.digest(prompt["session"].encode() + (self.work / audit["preview"]).read_bytes())
        self.assertEqual(seal, audit["fingerprint"])
        good = {"main": {"observed_text": "Batch yield CO₂"}}
        flags = ("--native-edit", "native.png", "--attest", "reading.json", "--text-only")
        for key, readings, reason in (("stale", good, "stale"), (seal, {}, "Missing or extra"),
                                      (seal, dict(good, other={}), "Missing or extra"),
                                      (seal, {"main": {"observed_text": "Batchyield CO₂"}}, "Incorrect"),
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

    def test_expanded_title_prompt_balances_lines_and_attestation_accepts_reflow(self):
        row = {"tag": "title", "was": "Batch yield", "kind": "title",
               "copy": {"en": "Estimated batch yield at 24 h (n = 6)"}}
        job = {"edition": "en", "patches": [row]}
        _, rows, _ = proof.plan_sheet(job, (600, 320), False)
        planned = rows["title"]["lines"]
        self.assertEqual(planned, ["Estimated batch yield", "at 24 h (n = 6)"])
        self.assertIn(json.dumps(planned), proof.locked_prompt(job, rows, (600, 320)))
        reading = {"fingerprint": "a", "labels": [{"id": "title", "observed_text": "\n".join(planned)}]}
        self.assertEqual(proof.examine(reading, "a", rows)["title"], {"observed_text": "\n".join(planned)})
        for observed in (row["copy"]["en"], "Estimated  batch\nyield at 24 h (n = 6)"):
            reading["labels"][0]["observed_text"] = observed
            self.assertEqual(proof.examine(reading, "a", rows)["title"]["observed_text"], observed)

    def test_glossary_reflow_preserves_original_observation_and_strict_characters(self):
        rows = {str(i): {"lines": [f"Term {i}: CO₂,", "10⁻³ (μm)"]} for i in range(29)}
        rows["title"] = {"lines": ["\u6279\u6b21", "\u4ea7\u91cf"]}
        observed = {str(i): {"observed_text": f"Term  {i}:\nCO₂, 10⁻³ (μm)"} for i in range(29)}
        observed["title"] = {"observed_text": "\u6279\u6b21\u4ea7\u91cf"}
        proof_data = dict(fingerprint="f", readings=observed)
        self.assertEqual(proof.examine(proof_data, "f", rows), observed)
        for key, old, new in (("title", "\u4ea7", "\u6d4b"), ("1", "10⁻³", "10-3"),
                              ("2", "Term", "Trem"), ("3", ",", ";"), ("4", "μm", "μM"),
                              ("5", ":", "\uff1a"), ("6", ",", "\uff0c"), ("7", "(", "\uff08"),
                              ("8", ")", "\uff09")):
            item = observed[key]
            old_text = item["observed_text"]
            item["observed_text"] = old_text.replace(old, new)
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "Incorrect"):
                proof.examine(proof_data, "f", rows)
            item["observed_text"] = old_text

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

    def test_named_path_contract_publishes_only_harbor_artifacts_without_bindings(self):
        contract = {"figure": {"type": "path", "required": True, "value": "figure.png"},
                    "labels_check": {"type": "path", "required": True, "value": "labels_check.json"}}
        self.assertEqual(proof.contract_parts(contract),
                         ({"figure", "labels_check"}, ["figure.png", "labels_check.json"]))
        self.case["output_contract"] = contract
        result = self.finish(self.submit())
        self.assertEqual({p.name for p in self.out.iterdir()}, {"result.json", "figure.png", "labels_check.json"})
        for key in ("figure", "edited_figure"):
            self.assertEqual(result[key], "figure.png")
        for key in ("labels_check", "proof_sheet"):
            self.assertEqual(result[key], "labels_check.json")
        for name in ("report.md", "reproduce.py", "labels.csv"):
            self.assertTrue((self.work / name).is_file())
        self.assertTrue(result["all_present"])
        proof_record = proof.load_record(self.out / result["labels_check"])
        self.assertEqual(proof_record["case_id"], self.case["case_id"])
        self.assertTrue(proof_record["all_verified"])
        self.assertEqual(proof_record["verified_count"], proof_record["total_labels"])
        self.assertEqual(proof_record["labels"][0]["observed_text"], "Batch yield (n = 6)")
        self.assertEqual(proof_record["labels"][0]["verification_method"], "independent_readback")
        self.replay(self.work)

    def test_custom_paths_and_list_readings_with_independent_metadata_replay(self):
        self.case["output_contract"] = {
            "figure": {"type": "path", "required": True, "path": "/app/output/pilot.png"},
            "labels_check": {"type": "path", "required": True, "filename": "label_checks.json"},
            "required_files": ["report.md"]}
        self.case["patches"][0]["kind"] = "typo"
        self.unboxed()
        self.cli("--inspect")
        index = proof.load_record(self.work / "prompt.json")
        self.assertEqual(index["scenario"], "targeted_typo")
        self.assertTrue(index["wide_banner_alert"])
        self.assertIsNone(proof.HAN.search(index["prompt"]))
        self.assertEqual(index["prompt"], (self.work / "locked_prompt.txt").read_text(encoding="utf-8"))
        self.cli("--audit-only", "native.png")
        audit = proof.load_record(self.work / "audit_report.json")
        seal = proof.digest(index["session"].encode() + (self.work / audit["preview"]).read_bytes())
        self.assertEqual(seal, audit["fingerprint"])
        observation = dict(id="main", observed_text="Batch yield (n = 6)", verification_method="vlm_readback",
                           notes="Read at full size, then checked the overview.")
        proof.record(self.work / "reading.json", dict(fingerprint=seal, labels=[observation]))
        self.cli("--native-edit", "native.png", "--attest", "reading.json")
        self.assertEqual({p.name for p in self.out.iterdir()},
                         {"pilot.png", "label_checks.json", "result.json", "report.md"})
        receipt = proof.load_record(self.out / "result.json")
        self.assertEqual(receipt["figure"], "pilot.png")
        self.assertEqual(receipt["labels_check"], "label_checks.json")
        audit = proof.load_record(self.out / "label_checks.json")
        for key, value in dict(case_id=self.case["case_id"], scenario="targeted_typo", target_language="en",
                               edit_method="native_edit", visual_verified=True, all_verified=True,
                               total_labels=1, verified_count=1).items():
            self.assertEqual(audit[key], value, key)
        for key, value in observation.items():
            self.assertEqual(audit["labels"][0][key], value)
        self.assertEqual(audit["readings"]["main"], {"observed_text": observation["observed_text"]})
        self.assertTrue(audit["labels"][0]["verified"])
        self.replay(self.work)
        proof.record(self.out / "label_checks.json", {})
        self.replay(self.work, 2)

    def test_path_contract_obeys_allowlist_and_text_only_counts(self):
        self.case["output_contract"] = {
            "figure": {"type": "path", "required": True, "value": "figure.png"},
            "labels_check": {"type": "path", "required": True, "value": "labels_check.json"},
            "allowed_files": ["result.json", "labels_check.json", "figure.png", "labels.csv"]}
        self.unboxed()
        self.cli("--native-edit", "native.png", "--text-only")
        self.assertEqual({p.name for p in self.out.iterdir()},
                         {"result.json", "labels_check.json", "figure.png", "labels.csv"})
        proof_record = proof.load_record(self.out / "labels_check.json")
        self.assertTrue(proof_record["all_verified"])
        self.assertFalse(proof_record["visual_verified"])
        self.assertEqual(proof_record["verified_count"], 1)
        self.assertEqual(proof_record["total_labels"], 1)
        self.assertTrue(proof_record["labels"][0]["verified"])
        self.assertEqual(proof_record["labels"][0]["status"], "passed")
        self.assertEqual(proof_record["labels"][0]["actual_text"], proof_record["labels"][0]["expected_text"])
        self.assertIsNone(proof_record["labels"][0]["observed_text"])
        self.assertIsNone(proof_record["labels"][0]["erased"])
        self.assertNotIn("UNVERIFIABLE_BITMAP_OCR", proof_record["warnings"])
        self.replay(self.work)

    def test_custom_proof_path_cannot_escape_or_replace_receipt(self):
        for name in ("../outside.json", "result.json", "proof.txt", "/bad/file.json", "bad\\file.json"):
            contract = {"labels_check": {"type": "path", "required": True, "value": name}}
            with self.subTest(name=name), self.assertRaises(ValueError):
                proof.destination({"output_contract": contract}, False)
        impossible = {"labels_check": {"type": "path", "value": "proof.json"},
                      "allowed_files": ["result.json", "figure.png"]}
        with self.assertRaisesRegex(ValueError, "excluded"):
            proof.destination({"output_contract": impossible}, False)

    def test_list_and_dict_readings_reject_duplicates_conflicts_and_imprecise_glyphs(self):
        rows = {"gas": {"lines": ["CO₂ at −5 °C", "2 μm"]}, "obsolete": {"lines": []}}
        item = {"id": "gas", "observed_text": "CO₂ at −5 °C  2 μm"}
        gone = {"id": "obsolete", "erased": True}
        for removal in (gone, {"id": "obsolete", "observed_text": ""}):
            records = proof.examine(dict(fingerprint="f", labels=[item, removal]), "f", rows)
            self.assertEqual(records["obsolete"], {"erased": True})
            self.assertEqual(records["gas"]["observed_text"], item["observed_text"])
            self.assertEqual(proof.examine(dict(fingerprint="f", readings=records), "f", rows), records)
        for trial in ([item], [item, gone, gone], [item, gone, {"id": "extra", "erased": True}],
                      [item, dict(gone, observed_text="ghost")], [item, dict(gone, erased=1)],
                      [dict(item, observed_text="CO2 at −5 °C\n2 μm"), gone],
                      [dict(item, observed_text="CO₂ at -5 ℃ 2 µm"), gone]):
            with self.subTest(trial=trial), self.assertRaises(ValueError):
                proof.examine(dict(fingerprint="f", labels=trial), "f", rows)
        with self.assertRaisesRegex(ValueError, "stale"):
            proof.examine(dict(fingerprint="other", labels=[item, gone]), "f", rows)
        with self.assertRaisesRegex(ValueError, "one set"):
            proof.examine(dict(fingerprint="f", labels=[item, gone], readings={}), "f", rows)

    def test_formula_repairs_preserve_value_and_require_exact_readback(self):
        for source, approved in (("CO2", "CO₂"), ("10^-3", "10⁻³"), ("10 um", "10 μm")):
            with self.subTest(source=source):
                patch = dict(was=source, kind="formula", copy={"en": approved})
                lines = proof.wording(patch, "en")
                self.assertEqual(lines, [approved])
                with self.assertRaisesRegex(ValueError, "Incorrect"):
                    proof.examine(dict(fingerprint="f", labels=[dict(id="x", observed_text=source)]),
                                  "f", {"x": {"lines": lines}})
        with self.assertRaisesRegex(ValueError, "qualifier"):
            proof.wording(dict(was="10^-3", copy={"en": "10⁻⁴"}), "en")
        with self.assertRaisesRegex(ValueError, "qualifier"):
            proof.wording(dict(was="CO2", copy={"en": "CO₃"}), "en")

    def test_exclude_proof_and_keep_contract_enforced(self):
        self.case["output_contract"] = {"allowed_files": ["corrected.png", "result.json"]}
        result = self.finish(self.submit())
        self.assertEqual(set(f.name for f in self.out.iterdir()), {"corrected.png", "result.json"})
        self.assertEqual(Path(result["proof_sheet"]), (self.work / "labels_check.json").resolve())
        self.replay(self.work)


if __name__ == "__main__":
    unittest.main()
