import sys; sys.dont_write_bytecode = True

import argparse
import contextlib
import io
from pathlib import Path
import unittest

if __package__:
    from .fixture_workspace import workspace
else:
    from fixture_workspace import workspace
from unittest.mock import patch
from zipfile import ZipFile
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "demo")]
try:
    import assemble_briefing as talk
    import empirical_bars as bars
    import paper_intake as intake
    import source_trace as trace
    import talk_proof as proof
    from smoke_demo import example
finally:
    del sys.path[:2]


def rewrite(path, replacements):
    with ZipFile(path) as book:
        data = {name: book.read(name) for name in book.namelist()}
    data.update(replacements)
    with ZipFile(path, "w") as book:
        for name, payload in data.items():
            book.writestr(name, payload)


class IntakeAndRelease(unittest.TestCase):
    def setUp(self):
        folder = workspace(self)
        root = folder.resolve()
        self.inbox, self.work, self.out = (root / name for name in ("input", "work", "out"))
        self.inbox.mkdir()
        self.work.mkdir()
        self.args = argparse.Namespace(inbox=self.inbox, bench=self.work, release=self.out, plan=None)
        self.case = example()
        self.section = self.case["sections"][0]
        self.paper = self.inbox / "paper.txt"
        self.paper.write_bytes(("Study design\fFig. 1. Titer comparison\n" +
                               self.section["support"]["quote"]).encode("utf-16"))
        (self.inbox / "task.md").write_bytes(b"Present the recorded comparison.")

    def assemble(self, expected=0):
        talk.output_text(self.inbox / "case.json", self.case)
        before = talk.seal_source(self.inbox)
        with contextlib.redirect_stderr(io.StringIO()), patch.object(proof, "pdf_engine", None):
            code = talk.run_talk(self.args)
        self.assertEqual(talk.seal_source(self.inbox), before)
        result = talk.load_spec(self.out / "result.json")
        self.assertEqual(code, expected, result)
        return result

    def source_deck(self, path, count=1):
        deck = talk.Presentation()
        for i in range(count):
            page = deck.slides.add_slide(deck.slide_layouts[6])
            shape = page.shapes.add_textbox(150000, 200000, 2000000, 300000)
            shape.text = "Original page " + str(i+1)
            page.notes_slide.notes_text_frame.text = "Old presenter notes"
            background = page.background.fill
            background.solid()
            background.fore_color.rgb = talk.to_rgb("0A1622")
        deck.save(str(path))

    def test_integer_counts_and_durations_at_all_levels(self):
        for location in (None, "constraints", "output_contract"):
            for count in ("slide_count", "num_slides", "page_count", "max_slides"):
                for time in ("duration_seconds", "talk_seconds", "duration_minutes"):
                    job = dict(self.case)
                    job.pop("constraints")
                    block = {count:2, time:1 if time == "duration_minutes" else 60}
                    job.update({location:block} if location else block)
                    with self.subTest(location=location, count=count, duration=time):
                        self.assertEqual(sum(talk.plan_talk(job, self.inbox, self.work)[-1]), 60)
                        self.assertEqual(intake.resolve_plan(job)["page_target"], 2)

    def test_cover_already_counts_and_conflicts_block(self):
        for constraints in ({"max_slides":1}, {"page_count":3}, {"duration_seconds":61}, {"slide_count":True}):
            with self.subTest(values=constraints), self.assertRaises(ValueError):
                intake.resolve_plan(dict(self.case, output_contract=constraints))
        self.case["constraints"]["slide_count"] = 1
        self.assertEqual(self.assemble(2)["status"], "partial")
        self.assertFalse((self.out / "paper-talk.pptx").exists())

    def test_physical_pages_and_caption_digest(self):
        talk.output_text(self.inbox / "case.json", self.case)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(talk.intake(self.inbox, self.work), 0)
        data = talk.load_spec(self.work / "paper_index.json")
        self.assertEqual(data["limits"]["duration_seconds"], 60)
        pages = data["papers"][0]["pages"]
        self.assertEqual([p["page"] for p in pages], [1,2])
        self.assertEqual(pages[1]["captions"], ["Fig. 1. Titer comparison"])
        digest = (self.work / "paper_digest.md").read_text(encoding="utf-8")
        self.assertIn("Titer comparison", digest)
        self.assertFalse(self.out.exists())

    def test_inspect_starter_uses_real_relative_paths_and_reopens_the_built_talk(self):
        folder = self.inbox / "attachments"
        folder.mkdir()
        paper = folder / "observations.txt"
        self.paper.rename(paper)
        self.case = {"case_id": "N-725", "sections": [], "constraints": {"slide_count": 3, "duration_seconds": 85}}
        if talk.Presentation:
            self.source_deck(folder / "blue-template.pptx")
        talk.output_text(self.inbox / "case.json", self.case)
        before = talk.seal_source(self.inbox)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(talk.intake(self.inbox, self.work), 0)
        self.assertEqual(before, talk.seal_source(self.inbox))
        self.args.plan = "talk.starter.json"
        plan = talk.load_spec(self.work / self.args.plan)
        self.assertNotIn("case_id", plan)
        self.assertEqual(plan["paper"], "attachments/observations.txt")
        self.assertEqual(len(plan["sections"]), 2)
        for section in plan["sections"]:
            evidence = section["support"]
            self.assertEqual(evidence["file"], plan["paper"])
            self.assertIn(evidence["quote"], trace.page_text(paper, evidence["page"]))
        if not talk.Presentation:
            self.assertEqual(self.assemble(2)["render_mode"], "evidence_only")
            return
        self.assertEqual(plan["template"], "attachments/blue-template.pptx")
        receipt = self.assemble()
        self.assertEqual((receipt["status"], receipt["page_count"], receipt["duration"]), ("completed", 3, 85))
        self.args.plan = None
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(talk.verify_release(self.args), 0)

    def test_summary_warning_keeps_slide_and_native_data(self):
        del self.section["support"]["quote"]
        self.section["support"]["summary"] = "F07 declined by -1.2 g/L while F08 rose by 0.8 g/L."
        if not talk.Presentation:
            self.assertEqual(self.assemble(2)["render_mode"], "evidence_only")
            return
        result = self.assemble()
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["page_count"], 2)
        self.assertTrue(any("not verbatim" in item for item in result["warnings"]))
        self.assertEqual(result["anchor_status"], "unverified_warning")
        for name in ("validation.json", "evidence_map.json"):
            self.assertEqual(talk.load_spec(self.out / name)["anchor_status"], "unverified_warning")
        evidence = talk.load_spec(self.out / "evidence_map.json")["pages"][0]
        self.assertEqual(evidence["anchor_status"], "unverified_warning")
        self.assertEqual(evidence["plot"]["values"], [-1.2, .8])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(talk.verify_release(self.args), 0)

    def test_pdf_page_index_and_missing_fonts(self):
        if trace.pdf_engine is None:
            with self.assertRaises(ValueError):
                intake.page_index(self.inbox / "paper.pdf")
        else:
            pdf = self.inbox / "paper.pdf"
            with trace.pdf_engine.open() as doc:
                for line in ("Abstract", "Table 2. Recorded measurements"):
                    doc.new_page().insert_text((20, 30), line)
                doc.save(str(pdf))
            self.assertEqual(intake.page_index(pdf)[1]["captions"], ["Table 2. Recorded measurements"])
        with patch.object(intake.shutil, "which", return_value="fc-match"), patch.object(
                intake.subprocess, "run", return_value=argparse.Namespace(returncode=0, stdout=b"Fallback Sans")):
            self.assertEqual(intake.font_check(["Absent family"])["missing"], ["Absent family"])
        with patch.object(intake.shutil, "which", return_value=None):
            self.assertFalse(intake.font_check(["Calibri"])["available"])

    def test_verified_calculation_and_untrusted_expressions(self):
        self.section["computed"] = dict(value=2.0, formula="late - early", inputs={"late":0.8, "early":-1.2})
        checked = trace.check_evidence(self.inbox, self.section)
        self.assertEqual(checked["computed_claims"][0]["value"], "2.0")
        absolute = dict(self.section, computed=dict(value=2, unit="g/L", formula="abs(-1.2) + 0.8"))
        self.assertEqual(trace.check_evidence(self.inbox, absolute)["computed_claims"][0]["recomputed"], "2.0")
        for bad in ("4 - 2", "abs(-1.2, 2) + 0.8", "0.8.__class__", "1/0", "0.8**100", "x[1]", "0.8+0.8"):
            with self.subTest(expression=bad), self.assertRaises(ValueError):
                trace.check_evidence(self.inbox, dict(self.section, computed=dict(value=2, formula=bad)))

    def test_notes_cannot_clone_multiple_bullets(self):
        self.section["speech"]["explain"] = "F07 declined and F08 rose above the reference."
        with self.assertRaisesRegex(ValueError, "repeat"):
            talk.plan_talk(self.case, self.inbox, self.work)

    def test_schematic_separation_and_prior_baseline(self):
        self.section["support"]["kind"] = "schematic"
        with self.assertRaisesRegex(ValueError, "schematic"):
            trace.check_evidence(self.inbox, self.section)
        self.section["support"]["kind"] = "prior"
        with self.assertRaisesRegex(ValueError, "attribution"):
            trace.check_evidence(self.inbox, self.section)

    def test_utf8_package_name_and_plus(self):
        self.assertEqual(bars.decode_target("work%20book%2B%CE%BC+1.xlsx"), "work book+\u03bc+1.xlsx")
        with self.assertRaises(UnicodeDecodeError):
            bars.decode_target("bad%FE")

    def test_potx_dark_background_and_relationship_lock(self):
        if talk.Presentation is None:
            self.assertEqual(self.assemble(2)["render_mode"], "evidence_only")
            return
        template = self.inbox / "theme.potx"
        self.source_deck(template)
        with ZipFile(template) as pkg:
            types = pkg.read("[Content_Types].xml").replace(b"presentationml.presentation.main+xml",
                                                           b"presentationml.template.main+xml")
            rel = "ppt/slideMasters/_rels/slideMaster1.xml.rels"
            rel_bytes = pkg.read(rel) + b"\n"
        rewrite(template, {"[Content_Types].xml":types, rel:rel_bytes})
        self.case["template"] = template.name
        self.assertTrue(intake.inspect_template(template)["dark_background"])
        result = self.assemble()
        deck = self.out / result["deck"]
        with ZipFile(template) as pkg:
            expected = intake.frozen_parts(pkg)
        self.assertIn(rel, intake.audit_design(deck, expected))
        self.assertTrue(any(name.startswith("ppt/slideLayouts/") and name.endswith(".rels") for name in expected))
        rewrite(deck, {rel:rel_bytes + b" "})
        with self.assertRaisesRegex(ValueError, "design changed"):
            intake.audit_design(deck, expected)

    def test_first_notes_preserve_exact_design_inventory(self):
        if talk.Presentation is None:
            self.assertEqual(self.assemble(2)["render_mode"], "evidence_only")
            return
        template = self.inbox / "empty.pptx"
        talk.Presentation().save(str(template))
        self.case["template"] = template.name
        result = self.assemble()
        deck = self.out / result["deck"]
        with ZipFile(template) as pkg:
            expected = intake.frozen_parts(pkg)
        with ZipFile(deck) as pkg:
            self.assertEqual(intake.frozen_parts(pkg), expected)
            notes = ET.fromstring(pkg.read("ppt/notesMasters/_rels/notesMaster1.xml.rels"))
            self.assertTrue(any(e.get("Target") == "../theme/theme1.xml" for e in notes))
            self.assertNotIn(b"/ppt/theme/theme2.xml", pkg.read("[Content_Types].xml"))
        rewrite(deck, {"ppt/theme/theme99.xml": expected["ppt/theme/theme1.xml"]})
        with self.assertRaisesRegex(ValueError, "design changed"):
            intake.audit_design(deck, expected)

    def test_autofit_conflict_and_east_asian_font(self):
        xml = ('<a:txBody xmlns:a="' + intake.A[1:-1] + '"><a:bodyPr><a:normAutofit/><a:spAutoFit/>'
               '</a:bodyPr><a:p><a:r><a:t>\u53d1\u9175</a:t></a:r></a:p></a:txBody>').encode()
        normalized = ET.fromstring(intake.normalize_text(xml, "Example CJK"))
        self.assertIsNone(normalized.find(".//{*}normAutofit"))
        self.assertIsNone(normalized.find(".//{*}spAutoFit"))
        self.assertEqual(normalized.find(".//{*}ea").get("typeface"), "Example CJK")
        self.assertEqual(intake.autofit_conflicts({"master.xml":xml}), ["master.xml"])
        if talk.Presentation:
            self.case["opening"]["subject"] = "Titer \u53d1\u9175"
            result = self.assemble()
            with ZipFile(self.out / result["deck"]) as deck:
                root = ET.fromstring(deck.read("ppt/slides/slide1.xml"))
            self.assertEqual(root.find(".//{*}ea").get("typeface"), "Microsoft YaHei")

    def test_starting_deck_change_log_and_nested_name(self):
        if talk.Presentation is None:
            self.assertEqual(self.assemble(2)["render_mode"], "evidence_only")
            return
        self.source_deck(self.inbox / "old.pptx", 3)
        self.case.update(starting_deck="old.pptx", output_contract={"required_files":["slides/seminar.pptx"]})
        result = self.assemble()
        changes = talk.load_spec(self.out / result["slide_changes"])
        self.assertEqual([p["action"] for p in changes], ["rebuilt", "rebuilt", "removed"])
        self.assertIn("Original page 1", changes[0]["before"]["visible_text"])
        self.assertNotIn("Original page 1", changes[0]["after"]["visible_text"])
        self.assertEqual(result["deck"], "slides/seminar.pptx")
        self.assertEqual(result["page_count"], 2)
        self.assertTrue((self.out / "reproduce.py").exists())

    def test_optional_renderer_and_explicit_allowlist(self):
        self.case["output_contract"] = dict(allowed_files=["result.json", "seminar.pptx", "report.md"],
                                             slide_count=2, duration_seconds=60)
        if talk.Presentation is None:
            self.assertEqual(self.assemble(2)["render_mode"], "evidence_only")
            return
        result = self.assemble()
        self.assertEqual(result["render_mode"], "wireframe")
        self.assertTrue(result["warnings"])
        self.assertEqual(set(talk.seal_source(self.out)), {"result.json", "seminar.pptx", "report.md"})
        for key in ("reproduce", "evidence", "notes"):
            self.assertTrue(Path(result[key]).is_file())

    def test_missing_mandatory_proof_blocks(self):
        self.case["output_contract"] = {"required_files":["talk-proof.pdf", "paper-talk.pptx"]}
        result = self.assemble(2)
        self.assertIn("talk-proof.pdf", result["missing_files"])


if __name__ == "__main__":
    unittest.main()
