import sys; sys.dont_write_bytecode = True

import secrets
import argparse
import contextlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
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
    import fit_master as fit
    import fit_room as room
    import slide_metrology as metrology
except ImportError:
    raise
finally:
    sys.path.pop(0)

try:
    from PIL import Image, ImageDraw
except ImportError:
    Image = None


def trial_case(root):
    source, work, finish = (root / name for name in ("inputs", "drafts", "delivery"))
    source.mkdir()
    work.mkdir()
    (source / "task.md").write_bytes(b"Adapt the fermentation seminar to the supplied master.")
    options = argparse.Namespace(inbox=source, bench=work, release=finish, worksheet=None)
    job = {"case_id": "culture-series-A49", "canvas": "seminar.pptx",
           "output_contract": ["presentation", "page_count", "uncertainty", "protected_exact"],
           "bindings": {"presentation": "deck"},
           "leaves": [
               {"form": "opening", "headline": "Batch fermentation", "byline": "Strain F07"},
               {"form": "scores", "headline": "Run F07 measurements",
                "items": [{"measure": "Titer", "reading": "8.20 g/L", "detail": "Mean of 6 runs"},
                          {"measure": "OD600", "reading": "0.84", "detail": "Final reading"}]},
               {"form": "versus", "headline": "Two strains at the same time point",
                "items": [{"group": "F07", "points": ["OD600 0.84", "Titer 8.20 g/L"]},
                          {"group": "F08", "points": ["OD600 0.79", "Titer 7.75 g/L"]}]},
               {"form": "grid", "headline": "Enzyme measurements", "cell_ink": "121622",
                "matrix": [["Strain", "Km (mM)", "Vmax (U/mL)"], ["F07", "2.5", "6.9"],
                           ["F08", "3.4", "6.4"]], "foot": "Assay report, table 1"}]}
    if fit.Presentation is not None:
        deck = fit.Presentation()
        deck.slide_width, deck.slide_height = fit.Pt(960), fit.Pt(540)
        layout = deck.slide_layouts[6]
        layout.background.fill.solid()
        layout.background.fill.fore_color.rgb = fit.RGBColor.from_string("121622")
        seed = deck.slides.add_slide(deck.slide_layouts[0])
        seed.shapes.title.text = "Old sample page"
        deck.save(str(source / job["canvas"]))
        if Image:
            for tag, width in (("wide", 880), ("square", 240)):
                image = Image.new("RGB", (width, 200), "white")
                pen = ImageDraw.Draw(image)
                pen.line((14, 12, 14, 184, width-12, 184), fill="#273b50", width=3)
                pen.line((15, 173, width//3, 145, width//2, 43, width-20, 20),
                         fill="#257360", width=5)
                image.save(source / (tag + ".png"))
                job["leaves"].append({"form": "exhibit", "headline": "OD600 over time",
                                      "art": tag + ".png", "points": ["Growth trace for F07"],
                                      "foot": "Figure in the fermentation report"})
    # Physical-page evidence for every slide, created independently of the candidate.
    quote = ("Strain F07 F08 OD600 8.20 g/L 6 runs 0.84 0.79 7.75 g/L Km (mM) Vmax (U/mL) "
             "2.5 6.9 3.4 6.4 table 1")
    room.store(source / "measurements.txt", quote.encode())
    for leaf in job["leaves"]:
        leaf["evidence"] = [{"source": "measurements.txt", "page": 1, "quote": quote}]
    return options, job


class MasterWorkflow(unittest.TestCase):
    def setUp(self):
        folder = workspace(self)
        self.options, self.job = trial_case(folder.resolve())
        self.output = self.options.release

    def invoke(self):
        room.store(self.options.inbox / "case.json", self.job)
        before = room.inventory(self.options.inbox)
        with contextlib.redirect_stderr(io.StringIO()):
            status = room.execute(self.options, fit.adapt)
        self.assertEqual(before, room.inventory(self.options.inbox))
        result = room.read(self.output / "result.json")
        self.assertEqual(result["case_id"], self.job["case_id"])
        self.assertEqual(status, 0 if result["status"] == "completed" else 2)
        return result

    def absent(self):
        if fit.Presentation is not None:
            return False
        result = self.invoke()
        self.assertEqual(result["status"], "partial")
        self.assertIn("python-pptx", str(result["uncertainty"]))
        return True

    def test_full_deck_and_live_render(self):
        result = self.invoke()
        if not fit.Presentation:
            self.assertIn("python-pptx", str(result["uncertainty"]))
            return
        self.assertTrue(result["protected_exact"], result)
        self.assertEqual(result["page_count"], len(self.job["leaves"]))
        report = room.read(self.output / "fit_audit.json")
        render = report["render"]
        if metrology.pdf_engine and (shutil.which("soffice") or shutil.which("libreoffice")):
            self.assertEqual(result["status"], "completed", report["render"]["issues"] or result)
            self.assertEqual(len(render["previews"]), result["page_count"])
            self.assertTrue((self.output / render["pdf"]).read_bytes().startswith(b"%PDF"))
        else:
            self.assertEqual(result["status"], "completed")
            self.assertTrue(result["warnings"])
            self.assertFalse(render["renderer"])
        self.assertTrue(all(c["ratio"] >= 4.5 for c in report["pages"][3]["contrasts"]))
        self.assertTrue(room.read(self.output / "template_probe.json")["6"]["dark"])
        with ZipFile(self.output / result["presentation"]) as deck, ZipFile(
                self.options.inbox / "seminar.pptx") as original:
            for key in report["protected_sha256"]:
                self.assertEqual(deck.read(key), original.read(key))
            for i in range(1, result["page_count"] + 1):
                slide = deck.read("ppt/slides/slide%d.xml" % i)
                for token in (b"normAutofit", b"spAutoFit", b"<p:ph", b"Old sample page"):
                    self.assertNotIn(token, slide)
            self.assertNotIn(self.job["case_id"].encode(), deck.read("ppt/slides/slide1.xml"))
            if Image:
                self.assertIn(b"roundRect", deck.read("ppt/slides/slide5.xml"))
                self.assertEqual([p["pictures"][0]["placement"] for p in report["pages"][4:]],
                                 ["wide-top", "beside"])
                self.assertTrue(all(check["distortion"] <= .02 for check in report["picture_checks"]))

    def test_baseline_and_bounded_refit_rollback(self):
        if self.absent():
            return
        results = []
        for penalty in (14, 4, 8):
            results.append({"renderer": "fixture", "issues": [{"page": 2, "key": "measure0-value",
                            "reason": "spill"}], "score": penalty, "pdf": None, "previews": []})
        with patch.object(fit, "inspect_deck", side_effect=results) as called:
            result = self.invoke()
        self.assertEqual(result["status"], "completed", result)
        self.assertIn("geometry", str(result["warnings"]))
        self.assertEqual(called.call_count, 3)
        audit = room.read(self.output / "fit_audit.json")
        self.assertEqual([a["kept"] for a in audit["attempts"]], [True, True, False])
        self.assertEqual(audit["render"]["score"], 4)
        self.assertEqual(audit["pages"][1]["reduction_pt"], 1)
        self.assertEqual(audit["pages"][0]["reduction_pt"], 0)
        slide = fit.Presentation(str(self.output / "adapted.pptx")).slides[1]
        shape = next(s for s in slide.shapes if s.name == "measure0-value")
        self.assertEqual(shape.text_frame.paragraphs[0].runs[0].font.size.pt, 25)

    def test_utf16_readonly_case_and_inspection_without_authoring_backend(self):
        case, task = self.options.inbox / "case.json", self.options.inbox / "task.md"
        case.write_bytes(json.dumps({"case_id": "\u83cc\u682a\u5bf9\u7167"}, ensure_ascii=False).encode("utf-16"))
        task.write_bytes("\u68c0\u67e5\u53d1\u9175\u62a5\u544a\u6a21\u677f\u3002".encode("utf-16"))
        self.options.worksheet = "pages.json"
        (self.options.bench / self.options.worksheet).write_bytes(
            json.dumps({"canvas": self.job["canvas"]}).encode("utf-16"))
        before = room.inventory(self.options.inbox)
        for file in (case, task):
            file.chmod(0o444)
        try:
            with patch.object(fit, "Presentation", None), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(room.execute(self.options, fit.adapt), 2)
        finally:
            for file in (case, task):
                file.chmod(0o644)
        result = room.read(self.output / "result.json")
        self.assertEqual(result["case_id"], "\u83cc\u682a\u5bf9\u7167")
        self.assertIn("python-pptx", str(result["uncertainty"]))
        self.assertEqual(before, room.inventory(self.options.inbox))
        if fit.Presentation is not None:
            self.assertTrue(room.read(self.output / result["layout_probe"])["0"]["hashes"])

    def test_no_implicit_nan_infinite_or_boolean_measurements(self):
        for value in (True, False, None, float("inf"), float("-inf"), float("nan"), "  "):
            with self.assertRaises(ValueError):
                fit.text(value)
        self.assertEqual(fit.text(0), "0")

    def test_migrate_wide_deck_into_smaller_template_with_picture(self):
        if self.absent():
            return
        template = fit.Presentation()
        template.save(str(self.options.inbox / self.job["canvas"]))
        start = fit.Presentation()
        start.slide_width = fit.Pt(960)
        page = start.slides.add_slide(start.slide_layouts[5])
        page.shapes.title.text = "OD600 for strain F07"
        if Image:
            page.shapes.add_picture(str(self.options.inbox / "wide.png"), fit.Pt(30), fit.Pt(120))
        start.save(str(self.options.inbox / "base.pptx"))
        self.job.pop("leaves")
        self.job["prior_deck"] = "base.pptx"
        with patch.object(metrology, "pdf_engine", None):
            result = self.invoke()
        self.assertTrue(result["numeric_coverage"], result)
        audit = room.read(self.output / "fit_audit.json")
        self.assertEqual(audit["source_size_pt"], [960, 540])
        self.assertEqual(audit["target_size_pt"], [720, 540])
        if Image:
            self.assertLess(audit["picture_checks"][0]["distortion"], .0001)
            picture = audit["pages"][0]["pictures"][0]
            self.assertEqual(picture["placement"], "standalone")
            self.assertEqual(picture["crop"]["source_page"], 1)

    def test_failed_second_render_keeps_original_bytes(self):
        if self.absent():
            return
        report = {"renderer": "fixture", "issues": [{"page": 2, "reason": "outside"}],
                  "score": 7, "pdf": None, "previews": []}
        with patch.object(fit, "inspect_deck", side_effect=[report, RuntimeError("broken renderer")]):
            result = self.invoke()
        self.assertEqual(result["status"], "completed")
        self.assertIn("earlier proof", str(result["warnings"]))
        audit = room.read(self.output / "fit_audit.json")
        self.assertEqual([r["kept"] for r in audit["attempts"]], [True, False])
        self.assertEqual(audit["attempts"][0]["sha256"], room.fingerprint(self.output / "adapted.pptx"))

    def test_actual_migration_numbers_and_fallback(self):
        if self.absent():
            return
        start = fit.Presentation()
        slide = start.slides.add_slide(start.slide_layouts[1])
        slide.shapes.title.text = "Fermentation batch F07"
        slide.placeholders[1].text = "Titer 8.20 g/L at 37 °C\n8.20 g/L, n = 6"
        start.save(str(self.options.inbox / "base.pptx"))
        self.job.pop("leaves")
        self.job["prior_deck"] = "base.pptx"
        with patch.object(metrology, "pdf_engine", None):
            result = self.invoke()
        self.assertEqual(result["status"], "completed")
        self.assertTrue(result["warnings"])
        self.assertTrue(result["numeric_coverage"], result)
        ledger = room.read(self.output / "fit_audit.json")
        self.assertEqual(ledger["source_size_pt"], [720, 540])
        self.assertEqual(ledger["target_size_pt"], [960, 540])
        self.assertEqual(ledger["migration_inventory"]["8.20"], 2)
        self.assertEqual(ledger["omitted_numbers"], {})
        self.assertFalse(result["previews"])

    def test_missing_migration_value_withheld(self):
        if self.absent():
            return
        start = fit.Presentation()
        slide = start.slides.add_slide(start.slide_layouts[0])
        slide.shapes.title.text = "Vmax 12.45 U/mL"
        start.save(str(self.options.inbox / "base.pptx"))
        self.job["prior_deck"] = "base.pptx"
        with patch.object(metrology, "pdf_engine", None):
            result = self.invoke()
        self.assertIn("12.45", str(result["uncertainty"]))
        self.assertFalse((self.output / "adapted.pptx").exists())

    def test_identifier_rejected_and_inputs_separate(self):
        self.job["leaves"][0]["headline"] = self.job["case_id"]
        self.assertEqual(self.invoke()["status"], "partial")
        self.assertFalse((self.output / "adapted.pptx").exists())
        self.options.release = self.options.inbox
        with self.assertRaises(ValueError):
            room.execute(self.options, fit.adapt)

    def test_contract_checkpoint_and_path_constraints(self):
        self.job["canvas"] = "../not-a-template.pptx"
        result = self.invoke()
        self.assertTrue(set(self.job["output_contract"]) <= result.keys())
        self.assertTrue(result["uncertainty"])

    def test_help_in_minimal_runtime(self):
        for script in LIB.glob("*.py"):
            checked = subprocess.run([sys.executable, "-B", "-S", str(script), "--help"],
                                     capture_output=True, timeout=15)
            self.assertEqual(checked.returncode, 0, checked.stderr)
            self.assertIn(b"usage:", checked.stdout)


class OutputChecks(unittest.TestCase):
    def test_presence_tracks_real_files_and_does_not_override_review(self):
        case = {"case_id": "F07", "output_contract": {"required": ["all_present", "record"],
                "required_files": [{"path": "/app/output/assay/result.csv"}, "result.json"]}}
        facts = {"table": "assay/result.csv"}
        aliases = {"record": "table"}
        pending = room.delivery_result(case, {}, ["Inspecting"], aliases)
        self.assertFalse(pending["all_present"])
        name = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
        name.mkdir(parents=True, exist_ok=True)
        try:
            root = Path(name)
            path = root / "assay" / "result.csv"
            path.parent.mkdir()
            for empty in (False, True):
                if empty:
                    path.touch()
                state = room.delivery_result(case, facts, [], aliases, root)
                self.assertEqual(state["status"], "partial")
                self.assertFalse(state["all_present"])
                self.assertEqual(state["missing_files"], ["assay/result.csv"])
            path.write_bytes(b"strain,titer\nF07,0\n")
            state = room.delivery_result(case, facts, [], aliases, root)
            self.assertTrue(state["all_present"])
            self.assertEqual(state["status"], "completed")
            review = room.delivery_result(case, facts, ["Review OD600"], aliases, root)
            self.assertTrue(review["all_present"])
            self.assertEqual(review["status"], "partial")
        finally:
            shutil.rmtree(name, ignore_errors=True)

    def test_closed_schema_rejects_escape_and_missing_fields(self):
        name = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
        name.mkdir(parents=True, exist_ok=True)
        try:
            root = Path(name)
            (root / "counts.csv").write_bytes(b"strain,OD600\nF07,0.6\n")
            spec = {"required": ["all_present", "report"], "additionalProperties": False,
                    "expected_files": ["../counts.csv"]}
            case = {"case_id": "F08", "output_contract": spec}
            facts = {"report": "counts.csv"}
            state = room.delivery_result(case, facts, [], {}, root)
            self.assertFalse(state["all_present"])
            self.assertEqual(set(state), {"report", "status", "case_id", "all_present"})
            spec["expected_files"] = ["counts.csv"]
            spec["required"].append("unknown")
            self.assertFalse(room.delivery_result(case, facts, [], {}, root)["all_present"])
        finally:
            shutil.rmtree(name, ignore_errors=True)

    def test_named_artifacts_and_optional_schema_fields(self):
        name = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
        name.mkdir(parents=True, exist_ok=True)
        try:
            root = Path(name)
            (root / "strain.csv").write_bytes(b"strain,titer\nF07,0\n")
            contract = {"required": ["all_present", "n"], "properties": {"optional": {"type": "string"}},
                        "files": [{"filename": "strain.csv"}, {"path": "fit.svg", "required": False}]}
            case = {"case_id": "F07", "output_contract": contract}
            good = room.delivery_result(case, {"n": 1}, [], {}, root)
            self.assertEqual(good["status"], "completed")
            self.assertTrue(good["all_present"])
            contract["required_artifacts"] = {"plot": "fit.svg"}
            bad = room.delivery_result(case, {"n": 1}, [], {}, root)
            self.assertFalse(bad["all_present"])
            self.assertEqual(bad["missing_files"], ["fit.svg"])
        finally:
            shutil.rmtree(name, ignore_errors=True)

    def test_bad_contract_data_never_confirms_an_empty_delivery(self):
        for malformed in (None, 8, {"required": [None]}, {"properties": None}):
            case = {"case_id": "F08", "output_contract": malformed}
            name = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
            name.mkdir(parents=True, exist_ok=True)
            try:
                state = room.delivery_result(case, {"n": 0}, [], {}, Path(name))
                self.assertFalse(state["all_present"])
                self.assertEqual(state["status"], "partial")
            finally:
                shutil.rmtree(name, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
