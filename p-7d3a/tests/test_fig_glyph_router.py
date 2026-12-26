import sys; sys.dont_write_bytecode = True

import argparse
import contextlib
import io
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "proof_labels.py"
sys.path.insert(0, str(SCRIPT.parent))
try:
    import proof_labels as proof
except ImportError:
    raise
finally:
    sys.path.pop(0)

TITER = {"tag": "flask", "zone": [65, 60, 170, 82],
         "was": "Titr 8 g/L", "copy": {"en": "Titer 8 g/L"}, "kind": "typo"}
GROWTH = {"tag": "phase", "zone": [12, 12, 285, 65],
          "was": "Lag phse OD600", "copy": {"en": "Lag phase OD600"}}
PANEL = """<svg xmlns="http://www.w3.org/2000/svg" width="400" height="180">
<rect width="400" height="180" fill="white"/>
<text id="phase" x="18" y="32" font-size="16">Lag phse OD600</text>
<path d="M10 120 L80 90 L170 75" stroke="green" fill="none"/>
<text id="enzyme" x="185" y="130">Vmax 4 ± 1</text></svg>"""

# A local test double draws only the requested glyphs on synthetic white panels.
ADAPTER = '''import sys; sys.dont_write_bytecode = True
import json
from pathlib import Path
try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    sys.exit(9)
intent, base, revised = sys.argv[1:]
image = Image.open(base).convert("RGBA")
draw = ImageDraw.Draw(image)
for row in json.loads(Path(intent).read_text(encoding="utf-8"))["directives"].values():
    x, y, r, b = row["zone"]
    draw.rectangle((x+4, y+4, r-5, b-5), fill="white")
    for i, line in enumerate(row["lines"]):
        draw.text((x+6, y+6+12*i), line, fill="black")
image.save(revised)
'''


class LabelRules(unittest.TestCase):
    def test_no_translation_or_extra_language(self):
        for copy in ({"en": "\u53d1\u9175 8 g/L"}, {"zh": "\u6ef4\u5ea6 8 g/L"},
                     {"en": "Titer 8 g/L", "zh": "\u6ef4\u5ea6 8 g/L"}):
            with self.subTest(copy=copy), self.assertRaises(ValueError):
                proof.wording(dict(TITER, copy=copy), "en")
        with self.assertRaises(ValueError):
            proof.wording(TITER, "zh-en")

    def test_exact_science(self):
        for marker, wrong in (("37 °C", "37 C"), ("OD600", "OD"),
                              ("n = 6", "n = 5"), ("CO₂", "CO2"), ("μm", "mm"),
                              ("±", "+/-"), ("12.7 g/L", "12.7"), ("pH 6.5", "6.5")):
            row = dict(TITER, was="Titr " + marker, copy={"en": "Titer " + wrong})
            with self.subTest(marker=marker), self.assertRaises(ValueError):
                proof.wording(row, "en")
        with self.assertRaises(ValueError):
            proof.wording(dict(TITER, hold=["Km"]), "en")

    def test_greek_letters_and_superscript_charge_are_not_optional(self):
        for token in ("α", "β", "Δ", "²⁺", "⁻¹"):
            self.assertFalse(proof.conserved("Enzyme " + token, "Enzyme"))
            self.assertTrue(proof.conserved("Enzyem " + token, "Enzyme " + token))

    def test_two_line_units_and_rejection(self):
        for term in ("37 °C", "n = 6", "mean ± SD", "15 g/L", "10 μm", "CO₂",
                     "3 μmol/L", "22 U/mL", "3 μM"):
            label = "Titer " + term
            self.assertEqual(proof.line_pair(label, max(5, len(term)), []), ["Titer", term])
        for phrase in ("n = 6", "37 °C", "mean ± SD", "(Km ± SD)", "OD600"):
            with self.subTest(phrase=phrase), self.assertRaises(ValueError):
                proof.line_pair(phrase, len(phrase) - 1, [])
        with self.assertRaises(ValueError):
            proof.line_pair("strain B12", 6, ["strain B12"])

    def test_qualifiers_next_to_han_and_enzyme_terms(self):
        for was, changed in (("\u83cc\u682an = 6", "Strain 6"), ("\u4ea7\u91cfSD", "Yield"),
                             ("Enzyme Km 3 μM", "Enzyme 3 μM"),
                             ("Vmax 4 U/mL", "Rate 4 U/mL")):
            with self.subTest(was=was), self.assertRaises(ValueError):
                proof.wording(dict(TITER, was=was, copy={"en": changed}), "en")

    def test_supplied_symbol_correction_keeps_the_value(self):
        row = dict(TITER, was="Cell 10 um at 37 C", copy={"en": "Cell 10 μm at 37 °C"})
        self.assertEqual(proof.wording(row, "en"), ["Cell 10 μm at 37 °C"])
        self.assertFalse(proof.conserved("Cell 10 um at 37 C", "Cell 11 μm at 37 °C"))
        self.assertFalse(proof.conserved("Yield 8 g/L", "Yield 8 mg/L"))

    def test_order_and_line_budget(self):
        pair = dict(GROWTH, copy={"zh": "\u8fdf\u6ede\u671f OD600", "en": "Lag phase OD600"})
        self.assertEqual(proof.wording(pair, "zh-en"), ["\u8fdf\u6ede\u671f OD600", "Lag phase OD600"])
        self.assertEqual(proof.wording(pair, "en-zh"), ["Lag phase OD600", "\u8fdf\u6ede\u671f OD600"])
        wrapped = proof.wording(dict(pair, limit=13), "en-zh")
        self.assertEqual(wrapped, ["Lag phase", "OD600", pair["copy"]["zh"]])
        with self.assertRaises(ValueError):
            proof.wording(dict(pair, limit=4), "en-zh")

    def test_route_and_spatial_risk(self):
        def route(*rows, avoid=None, edition="en"):
            return proof.plan_sheet(dict(patches=list(rows), edition=edition, avoid=avoid or []),
                                    (1400, 350), False)[0]
        self.assertEqual(route(TITER), "context")
        positions = [dict(TITER, tag=str(i), zone=[60+200*i, 60, 165+200*i, 82])
                     for i in range(6)]
        self.assertEqual(route(*positions[:5]), "context")
        self.assertEqual(route(*positions), "canvas")
        self.assertEqual(route(TITER, avoid=[[171, 62, 180, 86]]), "canvas")
        self.assertEqual(route(dict(TITER, zone=[1, 5, 90, 25])), "canvas")
        self.assertEqual(route(dict(TITER, kind="title")), "canvas")
        self.assertEqual(route(dict(TITER, copy={"en": "Enzyme activity in reactor B at 8 g/L"})),
                         "canvas")
        self.assertEqual(route(dict(TITER, copy={"zh": "\u6ef4\u5ea6 8 g/L", "en": "Titer 8 g/L"}),
                               edition="zh-en"), "canvas")
        for row in (TITER, dict(TITER, tag="Km"), dict(TITER, zone=[-1, 0, 1, 8])):
            with self.assertRaises(ValueError):
                route(TITER, row)

    def test_unsafe_vector_target(self):
        _, rows, _ = proof.plan_sheet(dict(patches=[GROWTH], edition="en"), (400, 180), True)
        for broken in (PANEL.replace('id="enzyme"', 'id="phase"'),
                       PANEL.replace("Lag phse", "Other"), PANEL.replace('id="phase"', 'id="p"')):
            with self.assertRaises(ValueError):
                proof.revise_vector(broken.encode(), rows)

    def test_reject_empty_or_counterfeit_proof(self):
        rows = {"phase": {"lines": ["CO₂"]}}
        for bad in ({"all_ok": True}, {}, {"phase": {"erased": True}},
                    {"phase": {"observed_text": "CO2"}}, {"phase": {"observed_text": ""}}):
            with self.assertRaises(ValueError):
                proof.examine({"fingerprint": "x", "readings": bad}, "x", rows)
        with self.assertRaises(ValueError):
            proof.examine({"fingerprint": "x", "readings": {"phase": {"erased": 1}}},
                          "x", {"phase": {"lines": []}})


class Sandbox(unittest.TestCase):
    def setUp(self):
        tmp = proof.scratch_folder()
        self.root = tmp.__enter__()
        self.addCleanup(tmp.__exit__, None, None, None)
        self.src, self.work, self.out = [self.root / n for n in ("src", "work", "out")]
        self.src.mkdir()
        self.work.mkdir()
        (self.src / "task.md").write_text("\u8bf7\u4ec5\u4fee\u6b63\u82f1\u6587\u6807\u7b7e", encoding="utf-8")
        (self.src / "growth.svg").write_text(PANEL, encoding="utf-8")
        self.case = dict(case_id="B-003/\u53cd\u5e94\u5668", artwork="growth.svg", patches=[GROWTH], edition="en",
                         output_contract=["channel", "edited_figure", "proof_sheet", "uncertainty"])
        self.args = argparse.Namespace(inbox=self.src, bench=self.work, release=self.out,
                                       edit_tool=None, worksheet=None, attest=None)

    def stage(self):
        self.args.prepare_only = True
        try:
            return self.invoke(0)
        finally:
            self.args.prepare_only = False

    def invoke(self, expected=2):
        proof.record(self.src / "case.json", self.case)
        old = proof.inventory(self.src)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            code = proof.process(self.args)
        self.assertEqual(code, expected, err.getvalue())
        self.assertEqual(old, proof.inventory(self.src))
        result = proof.load_record(self.out / "result.json")
        self.assertEqual(result["case_id"], self.case["case_id"])
        staged = getattr(self.args, "prepare_only", False)
        self.assertEqual(result["status"], "partial" if expected or staged else "completed")
        if expected or staged:
            self.assertEqual([p.name for p in self.out.iterdir()], ["result.json"])
            self.assertTrue(result["uncertainty"])
        return result

    def attest(self, observations, seal=None):
        index = proof.load_record(self.work / "inspection.json")
        self.args.edit_tool = None
        self.args.attest = "reading.json"
        proof.record(self.work / self.args.attest, {
            "fingerprint": seal or index["fingerprint"], "readings": observations})
        return self.work / index["session"]

    def raster(self, adapter=ADAPTER):
        if proof.Image is None:
            self.assertIn("Pillow", self.invoke()["uncertainty"][0])
            return False
        self.case.update(artwork="titer.png", patches=[TITER])
        figure = proof.Image.new("RGBA", (500, 220), "white")
        proof.ImageDraw.Draw(figure).text((73, 64), TITER["was"], fill="black")
        figure.save(self.src / "titer.png")
        self.args.edit_tool = self.root / "simulator.py"
        self.args.edit_tool.write_text(adapter, encoding="utf-8")
        return True

    def test_help_without_site_packages(self):
        done = subprocess.run([sys.executable, "-B", "-S", str(SCRIPT), "--help"],
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("--attest", done.stdout)

    def test_checkpoint_precedes_render_and_missing_renderer(self):
        def check_initial(data, vector):
            initial = proof.load_record(self.out / "result.json")
            self.assertEqual(initial["status"], "partial")
            self.assertTrue(set(self.case["output_contract"]) <= set(initial))
            raise ValueError("probe")
        with patch.object(proof, "read_pixels", check_initial):
            self.assertEqual(self.invoke()["uncertainty"][0], "probe")
        with patch.object(proof, "mupdf", None):
            self.assertIn("3x", self.stage()["uncertainty"][0])
            self.assertTrue(proof.load_record(self.work / "inspection.json")["svg_only"])
        with patch.object(proof, "Image", None):
            self.assertIn("3x", self.stage()["uncertainty"][0])
            self.attest({"phase": {"observed_text": "Lag phase OD600"}})
            release = self.invoke(0)
            self.assertIn("unavailable", release["warnings"][0])
            self.assertEqual(release["pixel_guard"]["policy"], "svg_source")

    def test_svg_release(self):
        self.case.update(output_contract={"required": ["panel", "channel", "uncertainty"],
                                         "expected_files": ["figure.svg", "labels_check.json"],
                                         "allowed_files": ["figure.svg", "labels_check.json", "result.json"],
                                         "additionalProperties": False},
                         bindings={"panel": "edited_figure"})
        result = self.stage()
        if not (proof.Image and proof.mupdf):
            self.assertIn("unavailable", result["uncertainty"][0])
            return
        self.assertEqual(result["channel"], "vector")
        self.attest({"phase": {"observed_text": "Lag phase OD600"}}, seal="old")
        self.invoke()
        folder = self.attest({"phase": {"observed_text": "Lag phase OD600"}})
        result = self.invoke(0)
        self.assertEqual(result["panel"], "figure.svg")
        self.assertEqual(set(result), {"channel", "case_id", "panel", "status", "uncertainty"})
        edited = ET.parse(self.out / "figure.svg")
        self.assertEqual(edited.find(".//*[@id='phase']").text, "Lag phase OD600")
        self.assertEqual(edited.find(".//*[@id='enzyme']").text, "Vmax 4 ± 1")
        self.assertEqual({p.name for p in self.out.iterdir()},
                         {"figure.svg", "result.json", "labels_check.json"})
        check = proof.load_record(self.out / "labels_check.json")
        self.assertEqual(check["pixel_guard"]["outside_changed"], 0)
        self.assertGreater(check["pixel_guard"]["outside_count"], 0)
        self.assertGreater(check["pixel_guard"]["inside_changed"]["phase"], 0)
        with proof.Image.open(folder / "00-revised.png") as tile:
            self.assertEqual(tile.size, (819, 159))

    def test_bilingual_vector_layout(self):
        pair = dict(GROWTH, copy={"en": "Lag phase OD600", "zh": "\u8fdf\u6ede\u671f OD600"})
        self.case.update(patches=[pair], edition="bilingual", sequence="zh-en")
        route, rows, _ = proof.plan_sheet(self.case, (400, 180), True)
        self.assertEqual(route, "vector")
        doc = ET.fromstring(proof.revise_vector(PANEL.encode(), rows))
        spans = doc.find(".//*[@id='phase']")
        self.assertEqual([e.text for e in spans], ["\u8fdf\u6ede\u671f OD600", "Lag phase OD600"])
        self.assertEqual(spans[1].get("dy"), "1.2em")

    def test_worksheet_and_paths(self):
        self.args.worksheet = "manual.json"
        proof.record(self.work / "manual.json", {"edition": "zh"})
        self.assertIn("conflicts", self.invoke()["uncertainty"][0])
        self.args.worksheet = None
        self.case["deliver_as"] = "../escape.svg"
        self.invoke()
        self.assertFalse((self.root / "escape.svg").exists())
        self.args.release = self.src / "subdirectory"
        with self.assertRaises(ValueError):
            proof.process(self.args)
        self.assertFalse(self.args.release.exists())

    def test_no_editor(self):
        if self.raster():
            self.args.edit_tool = None
            result = self.invoke()
            self.assertEqual(result["channel"], "context")
            self.assertIn("backend", result["uncertainty"][0])

    def test_padded_context_and_actual_reading(self):
        if self.raster():
            self.assertEqual(self.stage()["channel"], "context")
            self.attest({"all_ok": True})
            self.invoke()
            self.attest({"flask": {"observed_text": "Titer 8 g/L"}})
            self.invoke(0)
            evidence = proof.load_record(self.out / "labels_check.json")
            self.assertEqual(evidence["pixel_guard"]["peak_delta"], 0)
            self.assertEqual(evidence["readings"]["flask"]["observed_text"], "Titer 8 g/L")

    def test_context_seam_is_blocked(self):
        if self.raster(ADAPTER.replace("image.save(revised)",
                                       'image.putpixel((1, 1), (0, 0, 0, 255))\nimage.save(revised)')):
            self.assertIn("seam", self.invoke()["uncertainty"][0])

    def test_canvas_deletion_no_tile_compositing(self):
        if self.raster():
            self.case["patches"] = [{"tag": "flask", "zone": TITER["zone"],
                                     "was": TITER["was"], "drop": True}]
            with patch.object(proof.Image.Image, "paste", side_effect=AssertionError("box paste")):
                original = proof.read_pixels((self.src / "titer.png").read_bytes())
                _, rows, pads = proof.plan_sheet(self.case, original.size, False)
                edited = proof.revise_pixels(self.args.edit_tool, self.work, original,
                                             "canvas", rows, pads)
                self.assertEqual(edited.crop(TITER["zone"]).getextrema(), ((255, 255),) * 4)
            self.assertEqual(self.stage()["channel"], "canvas")
            self.attest({"flask": {"erased": True}})
            self.invoke(0)

    def test_alpha_drift_is_visible(self):
        if self.raster(ADAPTER.replace("image.save(revised)",
                                       'image.putpixel((0,0), (255,255,255,254))\nimage.save(revised)')):
            self.case["patches"] = [dict(TITER, kind="title")]
            self.assertIn("Non-target", self.invoke()["uncertainty"][0])
            folder = self.work / proof.load_record(self.work / "inspection.json")["session"]
            self.assertEqual(proof.load_record(folder / "delta.json")["outside_changed"], 1)

    def test_unchanged_and_tampered_candidate(self):
        if self.raster(ADAPTER.replace("image.save(revised)", "Image.open(base).save(revised)")):
            self.case["patches"] = [dict(TITER, kind="title")]
            self.assertIn("unchanged", self.invoke()["uncertainty"][0])
            self.args.edit_tool.write_text(ADAPTER, encoding="utf-8")
            self.stage()
            folder = self.attest({"flask": {"observed_text": "Titer 8 g/L"}})
            (folder / "draft.png").write_bytes(b"stale")
            self.assertIn("changed", self.invoke()["uncertainty"][0])

    def test_unmapped_field_remains_partial(self):
        self.case["output_contract"] = {"batch_figure": "string", "uncertainty": "array"}
        result = proof.result_for(self.case, "vector", None, {"edited_figure": "OD.svg"})
        self.assertIsNone(result["batch_figure"])
        self.assertEqual(result["status"], "partial")
        self.assertTrue(result["uncertainty"])

    def test_native_canvas_uses_whole_image_and_reopens_zoom_pair(self):
        if not self.raster():
            return
        self.args.edit_tool = None
        self.args.native_edit = "edited.png"
        with proof.Image.open(self.src / "titer.png") as image:
            draw = proof.ImageDraw.Draw(image)
            draw.rectangle((69, 64, 164, 79), fill="white")
            draw.text((73, 64), "Titer 8 g/L", fill="black")
            image.save(self.work / self.args.native_edit)
        submitted = (self.work / self.args.native_edit).read_bytes()
        with patch.object(proof, "revise_pixels", side_effect=AssertionError("unexpected compositing")):
            self.assertEqual(self.stage()["channel"], "canvas")
        audit = proof.inspect_index(self.work)
        self.assertEqual(audit["tiles"]["flask"]["revised"]["width"], 315)
        self.args.native_edit = None
        self.attest({"flask": {"observed_text": "Titer 8 g/L"}})
        self.assertEqual(self.invoke(0)["channel"], "canvas")
        self.assertEqual((self.out / "figure.png").read_bytes(), submitted)
        self.assertEqual(proof.load_record(self.out / "labels_check.json")["tile_proof"], audit["tiles"])

    def native_plot(self, noise=0, correct=True, curve=True):
        self.args.edit_tool = None
        self.args.native_edit = "native.png"
        base = proof.Image.new("RGBA", (500, 220), (238, 240, 242, 255))
        draw = proof.ImageDraw.Draw(base)
        if curve:
            draw.line([(30, 120), (30, 200), (470, 200)], fill="black", width=2)
            draw.line((80, 166, 400, 166), fill="green")
        candidate = base.copy()
        draw.text((73, 64), TITER["was"], fill="black")
        base.save(self.src / "titer.png")
        label = "Titer 8 g/L" if correct else TITER["was"]
        proof.ImageDraw.Draw(candidate).text((73, 64), label, fill="black")
        if noise:
            data = bytearray(candidate.tobytes())
            for i, value in enumerate(data):
                if i % 4 != 3:
                    shift = noise if (i // 4 + i // 2000 + i % 4) % 2 else -noise
                    data[i] = min(255, max(0, value + shift))
            candidate = proof.Image.frombytes("RGBA", base.size, bytes(data))
        candidate.save(self.work / self.args.native_edit)
        return candidate

    def test_native_rgb_jitter_survives_independent_attestation(self):
        if not self.raster():
            return
        self.native_plot(noise=3)
        submitted = (self.work / self.args.native_edit).read_bytes()
        self.assertIn("3x", self.stage()["uncertainty"][0])
        index = proof.load_record(self.work / "inspection.json")
        first = index["pixel_guard"]
        self.assertGreater(index["local_restore"]["strong_pixels"], 0)
        self.assertEqual(index["local_restore"]["alignment_offset"], [0, 0])
        self.assertLess(first["outside_changed"], first["outside_count"] // 100)
        self.assertLessEqual(first["peak_delta"], 3)
        self.assertLess(first["outside_mean_delta"], 0.03)
        self.assertGreaterEqual(first["grid_pearson"], 0.90)
        self.assertGreaterEqual(first["channel_cosine"], 0.95)
        self.assertEqual(first["high_delta_fraction"], 0)
        self.args.native_edit = None
        self.attest({"flask": {"observed_text": "Titer 8 g/L"}})
        result = self.invoke(0)
        self.assertTrue(result["all_present"])
        self.assertFalse(result["uncertainty"])
        self.assertEqual(result["pixel_guard"], first)
        evidence = proof.load_record(self.out / "labels_check.json")
        self.assertEqual(evidence["warnings"], result["warnings"])
        self.assertIn("RGB drift", " ".join(result["warnings"]))
        self.assertEqual((self.work / "native.png").read_bytes(), submitted)
        published = (self.out / "figure.png").read_bytes()
        self.assertEqual(published, (self.work / index["session"] / "draft.png").read_bytes())
        original = proof.read_pixels((self.src / "titer.png").read_bytes())
        final = proof.read_pixels(published)
        changed = proof.difference(original, final)
        self.assertIsNotNone(changed.getbbox())
        x, y, r, b = TITER["zone"]
        changed.paste(0, (x - 10, y - 10, r + 10, b + 10))
        self.assertIsNone(changed.getbbox())

    def test_native_large_outside_repaint_blocks_review(self):
        if not self.raster():
            return
        image = self.native_plot(noise=3)
        proof.ImageDraw.Draw(image).rectangle((250, 12, 460, 180), fill="navy")
        image.save(self.work / self.args.native_edit)
        self.assertIn("Non-target", self.invoke()["uncertainty"][0])
        index = proof.load_record(self.work / "inspection.json")
        self.assertNotIn("fingerprint", index)
        stats = proof.load_record(self.work / index["session"] / "delta.json")
        self.assertGreater(stats["high_delta_fraction"], 0.02)
        self.assertGreater(stats["outside_mean_delta"], 12)

    def test_native_thin_curve_erasure_is_not_hidden_by_canvas_size(self):
        if not self.raster():
            return
        image = self.native_plot()
        proof.ImageDraw.Draw(image).line((80, 166, 400, 166), fill=(238, 240, 242, 255))
        image.save(self.work / self.args.native_edit)
        self.assertIn("Non-target", self.invoke()["uncertainty"][0])
        session = proof.load_record(self.work / "inspection.json")["session"]
        stats = proof.load_record(self.work / session / "delta.json")
        self.assertLess(stats["high_delta_fraction"], 0.02)
        self.assertTrue(stats["color_signal_lost"])

    def test_native_flat_field_and_noise_only_label(self):
        if not self.raster():
            return
        self.native_plot(noise=3, correct=False, curve=False)
        self.assertIn("unchanged", self.invoke()["uncertainty"][0])
        self.native_plot(noise=12, curve=False)
        self.assertIn("3x", self.stage()["uncertainty"][0])
        stats = proof.load_record(self.work / "inspection.json")["pixel_guard"]
        self.assertIsNone(stats["grid_pearson"])
        self.assertLessEqual(stats["peak_delta"], 12)
        self.assertLess(stats["outside_mean_delta"], 0.12)

    def test_native_alpha_and_minor_resolution_changes_are_advisory(self):
        if not self.raster():
            return
        image = self.native_plot()
        image.putpixel((0, 0), (238, 240, 242, 254))
        image.save(self.work / self.args.native_edit)
        self.assertIn("3x", self.stage()["uncertainty"][0])
        image.crop((0, 0, 499, 220)).save(self.work / self.args.native_edit)
        self.assertIn("3x", self.stage()["uncertainty"][0])
        self.args.native_edit = None
        self.attest({"flask": {"observed_text": "Titer 8 g/L"}})
        result = self.invoke(0)
        self.assertTrue(any("Resolution" in advisory for advisory in result["warnings"]))

    def test_adapter_canvas_keeps_exact_rgb_rule(self):
        if self.raster(ADAPTER.replace("image.save(revised)",
                                       'image.putpixel((0,0), (254,255,255,255))\nimage.save(revised)')):
            self.case["patches"] = [dict(TITER, kind="title")]
            self.assertIn("Non-target", self.invoke()["uncertainty"][0])

    def test_tampered_zoom_cannot_be_overwritten_during_attestation(self):
        if self.raster():
            self.stage()
            folder = self.attest({"flask": {"observed_text": "Titer 8 g/L"}})
            old = (folder / "00-revised.png").read_bytes()
            (folder / "00-revised.png").write_bytes((folder / "00-prior.png").read_bytes())
            self.assertIn("tile", self.invoke()["uncertainty"][0])
            self.assertNotEqual((folder / "00-revised.png").read_bytes(), old)

    def test_small_visible_edit_is_advisory_after_readback(self):
        if not self.raster():
            return
        self.case["patches"] = [dict(TITER, was="Titer 8 g/L.", copy={"en": "Titer 8 g/L"})]
        image = proof.Image.new("RGBA", (500, 220), "white")
        proof.ImageDraw.Draw(image).text((73, 64), "Titer 8 g/L", fill="black")
        image.save(self.work / "point.png")
        image.putpixel((130, 73), (0, 0, 0, 255))
        image.save(self.src / "titer.png")
        self.args.edit_tool = None
        self.args.native_edit = "point.png"
        self.case["output_contract"].append("warnings")
        self.stage()
        self.args.native_edit = None
        self.attest({"flask": {"observed_text": "Titer 8 g/L"}})
        result = self.invoke(0)
        self.assertTrue(result["warnings"])
        self.assertFalse(result["uncertainty"])

    def test_utf16_read_only_inputs_and_chinese_task(self):
        path = self.src / "case.json"
        path.write_bytes(json.dumps(self.case, ensure_ascii=False).encode("utf-16"))
        (self.src / "task.md").write_bytes("\u4ec5\u6539\u82f1\u6587\u6807\u7b7e\uff0c\u4fdd\u7559 OD600\u3002".encode("utf-16"))
        (self.src / "growth.svg").write_bytes(PANEL.encode("utf-16"))
        for file in self.src.iterdir():
            file.chmod(0o444)
            self.addCleanup(file.chmod, 0o644)
        before = proof.inventory(self.src)
        with contextlib.redirect_stderr(io.StringIO()):
            self.args.prepare_only = True
            self.assertEqual(proof.process(self.args), 0)
            self.args.prepare_only = False
            if proof.Image and proof.mupdf:
                self.attest({"phase": {"observed_text": "Lag phase OD600"}})
                self.assertEqual(proof.process(self.args), 0)
                self.assertNotIn("\u8fdf\u6ede", (self.out / "figure.svg").read_text(encoding="utf-8"))
            else:
                self.assertIn("unavailable", str(proof.load_record(self.out / "result.json")["uncertainty"]))
        self.assertEqual(proof.inventory(self.src), before)

    def test_map_custom_fields_without_editing_input(self):
        self.case["output_contract"] = ["kinetics_panel", "uncertainty"]
        self.args.worksheet = "mapping.json"
        proof.record(self.work / "mapping.json", {"bindings": {"kinetics_panel": "edited_figure"}})
        result = self.stage()
        if not (proof.Image and proof.mupdf):
            self.assertIn("unavailable", result["uncertainty"][0])
            return
        self.attest({"phase": {"observed_text": "Lag phase OD600"}})
        self.assertEqual(self.invoke(0)["kinetics_panel"], "figure.svg")


if __name__ == "__main__":
    unittest.main()
