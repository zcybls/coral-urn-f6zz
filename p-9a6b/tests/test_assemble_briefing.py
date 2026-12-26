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

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
try:
    import assemble_briefing as talk
    import source_trace as trace
    import talk_proof as proof
except ImportError:
    raise
finally:
    sys.path.pop(0)


def cues(a, b, c):
    return {"explain": a, "qualify": b, "bridge": c}


def example(root):
    inbox, bench, out = (root / n for n in ("reading", "preparation", "delivery"))
    inbox.mkdir()
    bench.mkdir()
    args = argparse.Namespace(inbox=inbox, bench=bench, release=out, plan=None)
    (inbox / "task.md").write_bytes(b"Prepare a short talk on fermentation results.")
    prior = "Chen et al. reported a baseline titer of 6.4 g/L."
    system = "The schematic links the Feed, Vessel and Sensor in that order."
    chart = "Titer change was -1.2 g/L for F07 and 0.8 g/L for F08."
    (inbox / "paper.txt").write_bytes((prior + "\f" + system + "\f" + chart).encode())
    job = {
        "case_id": "ferment-015", "talk_seconds": 165,
        "output_contract": ["deck", "notes", "evidence", "duration", "previews", "uncertainty"],
        "opening": {"subject": "How fermentation titers differed across strains",
                    "credit": "Batch study · Research seminar",
                    "speech": cues("Introduce the outcome and the strain comparison.",
                                   "Keep the discussion within the reported samples.",
                                   "Begin with the earlier measurement.")},
        "sections": [
            {"assertion": "Chen et al. provide a reference titer of 6.4 g/L",
             "support": {"file": "paper.txt", "page": 1, "quote": prior, "kind": "prior",
                         "attribution": "Chen et al."},
             "beats": ["Historical comparison", "The baseline came from an earlier study"],
             "speech": cues("Read the original authorship alongside the reported concentration.",
                            "Protocols may differ across studies.",
                            "Consider how the experimental diagram represents the system.")},
            {"assertion": "The sensor follows the vessel in the diagram",
             "support": {"file": "paper.txt", "page": 2, "quote": system, "kind": "schematic",
                         "attribution": "Batch study"},
             "beats": ["The diagram describes the order of the components"],
             "diagram": ["Feed", "Vessel", "Sensor"],
             "speech": cues("Trace the drawing from left to right.",
                            "The drawing gives no flow rates.",
                            "Turn to the changes observed in the two strains.")},
            {"assertion": "Titer changes had opposite signs across strains",
             "support": {"file": "paper.txt", "page": 3, "quote": chart, "kind": "measured",
                         "attribution": "Batch study"},
             "plot": {"legend": "Titer change", "categories": ["F07", "F08"],
                      "values": [-1.2, 0.8], "unit": "g/L"},
             "beats": ["F07 declined by the reported amount", "F08 rose above the reference"],
             "speech": cues("Use the horizontal zero line to compare directions.",
                            "The observations alone do not establish a mechanism.",
                            "Close with the distinction between magnitude and direction.")}
        ]}
    if trace.pdf_engine is not None and trace.Image is not None:
        line = "The OD600 trace rises across the displayed interval."
        with contextlib.redirect_stdout(sys.stderr), trace.pdf_engine.open() as document:
            sheet = document.new_page(width=480, height=400)
            sheet.insert_text((36, 33), line, fontsize=13)
            sheet.draw_rect((55, 85, 411, 318), color=(.15, .25, .38), width=1.5)
            sheet.draw_polyline([(57, 309), (134, 271), (205, 265), (301, 132), (410, 95)],
                                color=(.01, .48, .43), width=4)
            sheet.insert_text((69, 114), "OD600", fontsize=13)
            document.save(str(inbox / "growth.pdf"))
        job["sections"].append({
            "assertion": "The OD600 signal increased over the interval",
            "support": {"file": "growth.pdf", "page": 1, "quote": line, "kind": "measured",
                        "attribution": "Growth report"},
            "illustration": {"file": "growth.pdf", "page": 1},
            "beats": ["The trace shows the direction of change"],
            "speech": cues("Follow the curve across the observation window.",
                           "Optical density alone cannot identify the product concentration.",
                           "Invite questions about the measurement boundary.")})
    return args, job


class PaperTalk(unittest.TestCase):
    def setUp(self):
        sandbox = workspace(self)
        self.args, self.job = example(sandbox.resolve())
        self.release = self.args.release

    def execute(self):
        talk.output_text(self.args.inbox / "case.json", self.job)
        before = talk.seal_source(self.args.inbox)
        with contextlib.redirect_stderr(io.StringIO()):
            code = talk.run_talk(self.args)
        self.assertEqual(before, talk.seal_source(self.args.inbox))
        state = talk.load_spec(self.release / "result.json")
        self.assertEqual(state["case_id"], self.job["case_id"])
        self.assertEqual(code, 0 if state["status"] == "completed" else 2)
        return state

    def test_utf16_readonly_paper_and_notes_without_powerpoint(self):
        case = self.args.inbox / "case.json"
        self.job["case_id"] = "\u83cc\u682a\u6bd4\u8f83"
        case.write_bytes(json.dumps(self.job, ensure_ascii=False).encode("utf-16"))
        task = self.args.inbox / "task.md"
        task.write_bytes("\u5bf9\u7167\u8bba\u6587\u5ba1\u67e5\u6ef4\u5ea6\u3002".encode("utf-16"))
        paper = self.args.inbox / "paper.txt"
        paper.write_bytes(paper.read_text(encoding="utf-8").encode("utf-16"))
        before = talk.seal_source(self.args.inbox)
        for file in (case, task, paper):
            file.chmod(0o444)
        try:
            with patch.object(talk, "Presentation", None):
                self.assertEqual(talk.run_talk(self.args), 2)
        finally:
            for file in (case, task, paper):
                file.chmod(0o644)
        self.assertEqual(talk.seal_source(self.args.inbox), before)
        metadata = talk.load_spec(self.release / "result.json")
        self.assertEqual(metadata["case_id"], "\u83cc\u682a\u6bd4\u8f83")
        self.assertEqual(metadata["render_mode"], "evidence_only", metadata)
        self.assertIn("Chen et al.", (self.release / metadata["notes"]).read_text(encoding="utf-8"))
        self.assertTrue((self.release / metadata["evidence"]).is_file())

    def test_template_xml_roundtrip_and_no_autofit(self):
        if talk.Presentation is None:
            self.assertEqual(self.execute()["render_mode"], "evidence_only")
            return
        source = self.args.inbox / "theme.pptx"
        talk.Presentation().save(str(source))
        with ZipFile(source) as book:
            raw = {name: book.read(name) for name in book.namelist()}
        raw["ppt/theme/theme1.xml"] += b"\n\n"
        with ZipFile(source, "w") as book:
            for name, data in raw.items():
                book.writestr(name, data)
        self.job["template"] = source.name
        with patch.object(proof, "pdf_engine", None):
            result = self.execute()
        self.assertTrue(result.get("deck"), result)
        audit = talk.load_spec(self.release / "talk_review.json")
        self.assertIn("ppt/theme/theme1.xml", audit["protected_design"])
        with ZipFile(self.release / result["deck"]) as deck:
            for name in audit["protected_design"]:
                self.assertEqual(deck.read(name), raw[name])
            for name in deck.namelist():
                if name.startswith("ppt/slides/slide") and name.endswith(".xml"):
                    self.assertNotIn(b"spAutoFit", deck.read(name))
                    self.assertNotIn(b"normAutofit", deck.read(name))

    def test_render_reopen_and_delivery(self):
        result = self.execute()
        if talk.Presentation is None:
            self.assertIn("python-pptx", str(result["uncertainty"]))
            return
        self.assertTrue(result["deck"], result)
        if proof.pdf_engine and (shutil.which("soffice") or shutil.which("libreoffice")):
            self.assertEqual(result["status"], "completed", result["uncertainty"])
            self.assertEqual(result["render_mode"], "render")
            self.assertTrue((self.release / result["pdf"]).read_bytes().startswith(b"%PDF"))
        else:
            self.assertEqual(result["status"], "completed")
            self.assertTrue(result["warnings"])
            self.assertEqual(result["render_mode"], "wireframe")
        records = talk.load_spec(self.release / result["evidence"])
        self.assertEqual(records["charts"][0]["values"], [-1.2, 0.8])
        self.assertTrue(records["charts"][0]["worksheet_equal"])
        self.assertEqual(result["duration"], 165)
        self.assertEqual(sum(p["seconds"] for p in result["schedule"]), 165)
        self.assertEqual(len(result["previews"]), len(self.job["sections"])+1)
        with ZipFile(self.release / result["deck"]) as archive:
            self.assertNotIn(self.job["case_id"].encode(), archive.read("ppt/slides/slide1.xml"))
            self.assertIn(b"[Prior baseline]", archive.read("ppt/slides/slide2.xml"))
            self.assertIn(b"[Schematic]", archive.read("ppt/slides/slide3.xml"))
            self.assertIn(b"[Empirical]", archive.read("ppt/slides/slide4.xml"))
            self.assertIn(b'invertIfNegative val="0"', archive.read("ppt/charts/chart1.xml"))
        deck = talk.Presentation(str(self.release / result["deck"]))
        md = (self.release / result["notes"]).read_text(encoding="utf-8")
        for slide in deck.slides:
            actual = slide.notes_slide.notes_text_frame.text
            self.assertIn(actual, md)
            for heading in ("Interpretation", "Boundary", "Transition"):
                self.assertIn(heading, actual)
        if len(deck.slides) == 5:
            image = records["pages"][-1]["image"]
            self.assertGreaterEqual(image["dpi"], 220)
            self.assertEqual(talk.hash_content(self.release / image["file"]), image["sha256"])

    def test_editable_table_and_contrast_on_dark_template(self):
        self.assertAlmostEqual(talk.wcag_contrast("000000", "FFFFFF"), 21)
        if talk.Presentation is None:
            self.assertIsNone(talk.Presentation)
            return
        deck = talk.Presentation()
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        slide.background.fill.solid()
        slide.background.fill.fore_color.rgb = talk.to_rgb("242050")
        deck.save(str(self.args.inbox / "design.pptx"))
        self.job["template"] = "design.pptx"
        section = self.job["sections"][2]
        del section["plot"]
        section["table"] = {"headers": ["Strain", "Titer change (g/L)"],
                            "rows": [["F07", -1.2], ["F08", 0.8]]}
        self.job["sections"] = [section]
        self.args.plan = "plan.json"
        talk.output_text(self.args.bench / self.args.plan, {"sections": self.job.pop("sections")})
        with patch.object(proof, "pdf_engine", None):
            result = self.execute()
        self.assertEqual(result["status"], "completed", result)
        validation = talk.load_spec(self.release / "validation.json")
        contrast = validation["wcag_contrast"]
        self.assertGreaterEqual(contrast["minimum"], 4.5)
        self.assertTrue(any(row["background"] == "242050" and row["foreground"] == "FFFFFF"
                            for row in contrast["checks"]))
        saved = talk.Presentation(str(self.release / result["deck"]))
        tables = [shape for shape in saved.slides[1].shapes if shape.has_table]
        self.assertEqual(len(tables), 1)
        table = tables[0].table
        self.assertEqual(table.cell(1, 1).text, "-1.2")
        self.assertGreater(table.columns[1].width, table.columns[0].width)
        self.assertTrue(validation["warnings"])
        self.args.plan = None
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(talk.verify_release(self.args), 0)
        table.cell(1, 1).text = "1.2"
        saved.save(str(self.release / result["deck"]))
        with self.assertRaises(ValueError):
            talk.verify_release(self.args)

    def test_optional_timeout_and_repeated_cue_are_warnings(self):
        if talk.Presentation is None:
            self.assertIsNone(talk.Presentation)
            return
        self.job["sections"][0]["speech"]["bridge"] = self.job["sections"][0]["beats"][0]
        with patch.object(proof, "pdf_engine", object()), patch.object(
                proof, "_office_pdf", side_effect=subprocess.TimeoutExpired("office", 90)) as export:
            result = self.execute()
        self.assertEqual(result["status"], "completed", result)
        self.assertEqual(export.call_count, 1)
        self.assertIn("TimeoutExpired", str(result["warnings"]))
        self.assertIn("Speaker notes repeat", str(result["warnings"]))
        self.assertEqual(result["warnings"], talk.load_spec(self.release / "validation.json")["warnings"])

    def test_worksheet_and_wireframe_do_not_publish_scratch(self):
        self.args.plan = "outline.json"
        talk.output_text(self.args.bench / self.args.plan,
                         {"sections": self.job.pop("sections"), "aliases": {"slides": "deck"}})
        self.job["output_contract"] = {"required": ["slides", "case_id", "uncertainty", "status"],
                                       "additionalProperties": False}
        with patch.object(proof, "pdf_engine", None):
            result = self.execute()
        self.assertEqual(result["status"], "completed" if talk.Presentation else "partial")
        self.assertTrue({"slides", "status", "uncertainty", "case_id", "sources", "change_record",
                         "artifacts", "report", "fields", "contract_valid", "output_contract_check"} <= set(result))
        self.assertFalse((self.release / "outline.json").exists())
        if talk.Presentation:
            self.assertTrue(result["slides"], result)
            self.assertTrue(list(self.release.glob("wireframe-page-*.svg")))
            self.assertFalse(list(self.release.glob("*.pdf")))

    def test_repeated_notes_and_unverified_claims_refused(self):
        for mode in ("echo", "recycle", "unsupported", "identifier", "duration", "second_claim"):
            args, job = self.args, self.job
            import copy
            data = copy.deepcopy(job)
            sec = data["sections"][0]
            if mode == "echo":
                sec["speech"]["bridge"] = sec["beats"][0]
            if mode == "recycle":
                sec["speech"]["explain"] = data["opening"]["speech"]["explain"]
            if mode == "unsupported":
                sec["assertion"] = "Chen et al. report a titer of 27.2 g/L"
            if mode == "identifier":
                data["opening"]["credit"] = job["case_id"]
            if mode == "duration":
                data["opening"]["seconds"] = 150
            if mode == "second_claim":
                sec["assertion"] += ". The enzyme doubled."
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                talk.plan_talk(data, args.inbox, args.bench)

    def test_wrong_sign_or_swapped_groups_stops_publication(self):
        self.job["sections"][2]["plot"]["values"].reverse()
        result = self.execute()
        self.assertTrue(result["uncertainty"])
        self.assertEqual(result["status"], "partial")
        self.assertEqual([p.name for p in self.release.iterdir()], ["result.json"])

    def test_time_weights_and_fixed_schedule(self):
        self.assertEqual(talk.allocate(100, [10, 30, 60], [1, 3, 4]), [10, 30, 60])
        for total in (36, 97, 279, 600):
            times = talk.allocate(total, [None]*4, [1, 3, 4, 4])
            self.assertEqual(sum(times), total)
            self.assertTrue(all(t >= 5 for t in times))
            self.assertLessEqual(times[0], times[1])
        for bad in ([1, 5, 2], [0, 30, 70], [None, 90, 10]):
            with self.assertRaises(ValueError):
                talk.allocate(100, bad, [1, 3, 4])

    def test_rollback_keeps_the_best_proof(self):
        def sample(job, incoming, proofs, images, pacing, notes, reductions, trial):
            cost = (12, 3, 5)[len(attempts)]
            attempts.append(dict(reductions))
            return {"render": {"mode": "render", "score": cost, "issues": [
                {"page": 3, "key": "Assertion", "reason": "overflow"}]}}
        attempts = []
        with patch.object(talk, "compose_attempt", side_effect=sample):
            winner, steps = talk.fit_talk({}, None, [], {}, [], [], self.args.bench)
        self.assertEqual(attempts, [{}, {3: 1.5}, {3: 3.0}])
        self.assertEqual([s["retained"] for s in steps], [True, True, False])
        self.assertEqual(winner["render"]["score"], 3)

    def test_early_contract_and_immutable_case(self):
        def intake(path):
            state = talk.load_spec(self.release / "result.json")
            self.assertEqual(state["status"], "partial")
            self.assertTrue(set(self.job["output_contract"]) <= state.keys())
            raise ValueError("stop at checkpoint")
        talk.output_text(self.args.inbox / "case.json", self.job)
        with patch.object(talk, "seal_source", side_effect=intake), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(talk.run_talk(self.args), 2)
        self.assertIn("stop at checkpoint", str(talk.load_spec(self.release / "result.json")))
        self.args.release = self.args.inbox
        with self.assertRaises(ValueError):
            talk.run_talk(self.args)

    def test_cli_help_without_optional_libraries(self):
        for script in SCRIPTS.glob("*.py"):
            result = subprocess.run([sys.executable, "-B", "-S", str(script), "--help"],
                                    capture_output=True, timeout=12)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(b"usage:", result.stdout)


class OutputChecks(unittest.TestCase):
    def test_presence_tracks_real_files_and_does_not_override_review(self):
        case = {"case_id": "F07", "output_contract": {"required": ["all_present", "record"],
                "required_files": [{"path": "/app/output/assay/result.csv"}, "result.json"]}}
        facts = {"table": "assay/result.csv"}
        aliases = {"record": "table"}
        pending = talk.delivery_result(case, {}, ["Inspecting"], aliases)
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
                state = talk.delivery_result(case, facts, [], aliases, root)
                self.assertEqual(state["status"], "partial")
                self.assertFalse(state["all_present"])
                self.assertEqual(state["missing_files"], ["assay/result.csv"])
            path.write_bytes(b"strain,titer\nF07,0\n")
            state = talk.delivery_result(case, facts, [], aliases, root)
            self.assertTrue(state["all_present"])
            self.assertEqual(state["status"], "completed")
            review = talk.delivery_result(case, facts, ["Review OD600"], aliases, root)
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
            state = talk.delivery_result(case, facts, [], {}, root)
            self.assertFalse(state["all_present"])
            self.assertEqual(set(state), {"report", "status", "case_id", "all_present"})
            spec["expected_files"] = ["counts.csv"]
            spec["required"].append("unknown")
            self.assertFalse(talk.delivery_result(case, facts, [], {}, root)["all_present"])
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
            good = talk.delivery_result(case, {"n": 1}, [], {}, root)
            self.assertEqual(good["status"], "completed")
            self.assertTrue(good["all_present"])
            contract["required_artifacts"] = {"plot": "fit.svg"}
            bad = talk.delivery_result(case, {"n": 1}, [], {}, root)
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
                state = talk.delivery_result(case, {"n": 0}, [], {}, Path(name))
                self.assertFalse(state["all_present"])
                self.assertEqual(state["status"], "partial")
            finally:
                shutil.rmtree(name, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
