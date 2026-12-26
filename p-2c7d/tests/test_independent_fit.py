import sys; sys.dont_write_bytecode = True

import argparse
from contextlib import redirect_stderr
import io
from pathlib import Path
import shutil
import subprocess
import unittest

if __package__:
    from .fixture_workspace import workspace
else:
    from fixture_workspace import workspace
from unittest.mock import patch
from zipfile import ZipFile, ZIP_DEFLATED

LIB = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(LIB))
try:
    import fit_master as fit
    import fit_room as room
    import master_map as template
    import migration
    import review
    import slide_metrology as meter
finally:
    sys.path.pop(0)

try:
    from pptx.chart.data import ChartData
    from pptx.enum.chart import XL_CHART_TYPE
except ImportError:
    ChartData = None


def rewrite(path, name, apply):
    entries = migration.contents(path)
    entries[name] = apply(entries[name])
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        for part, data in entries.items():
            archive.writestr(part, data)


class IndependentFit(unittest.TestCase):
    def setUp(self):
        tmp = workspace(self)
        self.home = tmp.resolve()
        self.raw, self.work, self.out = [self.home / p for p in ("input", "work", "output")]
        self.raw.mkdir()
        self.work.mkdir()
        self.opts = argparse.Namespace(inbox=self.raw, bench=self.work, release=self.out, worksheet=None)
        self.design = self.raw / "theme.pptx"
        self.source = self.raw / "prior.pptx"
        self.quote = "Figure 4. The archive lists 6 batches at 8.20 g/L."
        self.article = self.raw / "report.txt"
        self.article.write_bytes(("Abstract\f" + self.quote).encode())
        self.evidence = {"source": "report.txt", "page": 2, "quote": self.quote}
        self.leaf = dict(form="briefing", headline="Archive comparison", points=["Figure 4", "6 batches"],
                         notes="The archive lists 8.20 g/L.", evidence=[self.evidence])
        self.job = {"canvas": self.design.name, "case_id": "archive-837", "leaves": [self.leaf]}
        (self.raw / "task.md").write_bytes(b"Review synthetic fermentation archive records.")
        if fit.Presentation:
            deck = fit.Presentation()
            deck.slide_width, deck.slide_height = fit.Pt(960), fit.Pt(540)
            deck.save(str(self.design))

    def run_job(self, live=False):
        room.store(self.raw / "case.json", self.job)
        if not fit.Presentation:
            self.assertEqual(room.execute(self.opts, fit.adapt), 2)
            return None
        with redirect_stderr(io.StringIO()):
            if live:
                exit_code = room.execute(self.opts, fit.adapt)
            else:
                with patch.object(meter, "pdf_engine", None):
                    exit_code = room.execute(self.opts, fit.adapt)
        result = room.read(self.out / "result.json")
        self.assertEqual(exit_code, 0 if result["status"] == "completed" else 2)
        return result

    def prior_job(self):
        deck = fit.Presentation()
        first = deck.slides.add_slide(deck.slide_layouts[5])
        first.shapes.title.text = "Archive results"
        first.notes_slide.notes_text_frame.text = "Review every batch with its source label."
        if ChartData is not None:
            data = ChartData()
            data.categories = ["Initial", "Final"]
            data.add_series("Observed titer", (3.2, 8.2))
            first.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, fit.Pt(40), fit.Pt(145),
                                   fit.Pt(340), fit.Pt(260), data)
        if fit.Image:
            picture = self.raw / "archive.png"
            im = fit.Image.new("RGB", (300, 180), "white")
            im.paste((12, 80, 107), (20, 20, 180, 140))
            im.save(picture)
            first.shapes.add_picture(str(picture), fit.Pt(405), fit.Pt(170), fit.Pt(245), fit.Pt(147))
        second = deck.slides.add_slide(deck.slide_layouts[1])
        second.shapes.title.text = "Prior heading"
        second.placeholders[1].text = "Six archived runs"
        second.notes_slide.notes_text_frame.text = "Keep this note exactly."
        deck.save(str(self.source))
        self.job.pop("leaves")
        self.job.update(prior_deck=self.source.name, slides=[
            {"page": 1, "mode": "keep"},
            {"page": 2, "mode": "edit", "updates": [{"placeholder": "title", "old": "Prior heading",
                                                    "text": "Revised heading"}]}])

    def test_inspect_discovers_design_draft_and_papers_without_output(self):
        if not fit.Presentation:
            return self.assertIsNone(self.run_job())
        self.prior_job()
        self.job.pop("canvas")
        self.job.pop("prior_deck")
        room.store(self.raw / "case.json", self.job)
        before = room.inventory(self.raw)
        command = [sys.executable, "-B", str(LIB / "fit_master.py"), "--inspect",
                   "--inbox", str(self.raw), "--bench", str(self.work), "--release", str(self.out)]
        inspection = subprocess.run(command, capture_output=True, timeout=25)
        self.assertEqual(inspection.returncode, 0, inspection.stderr)
        found = room.read(self.work / "input_inventory.json")
        self.assertEqual(found["canvas"], "theme.pptx")
        self.assertEqual(found["prior_deck"], "prior.pptx")
        self.assertEqual(found["papers"], ["report.txt"])
        self.assertEqual(found["prior_slides"][1]["title"], "Prior heading")
        self.assertIn("8.20 g/L", found["paper_index"][0]["pages"][1]["preview"])
        self.assertIn("Prior heading", room.read_text(self.work / "input_inventory.md"))
        self.assertEqual(room.inventory(self.raw), before)
        self.assertFalse(self.out.exists())
        self.assertEqual(self.run_job()["status"], "completed")
        self.assertIn("Keep this note exactly.", room.read_text(self.out / "speaker_notes.md"))
        self.assertEqual(room.read(self.out / "evidence_map.json")["pages"][0]["evidence"][0]["sha256"],
                         before["prior.pptx"])
        self.assertTrue(review.review(self.opts)["object_hashes_verified"])

    def test_signed_native_columns_notes_and_retained_plan_review(self):
        if not fit.Presentation:
            return self.assertIsNone(self.run_job())
        quote = "Titer change (g/L) was -1.20 in Early and 2.40 in Late."
        self.article.write_bytes(quote.encode())
        leaf = dict(form="chart", headline="Archived titer change", notes="Review Early and Late.",
                    chart={"categories": ["Early", "Late"],
                           "series": [{"name": "Titer change (g/L)", "values": [-1.2, 2.4]}]},
                    evidence=[dict(source=self.article.name, page=1, quote=quote)])
        self.job.pop("leaves")
        self.opts.worksheet = "chart.json"
        room.store(self.work / self.opts.worksheet, {"leaves": [leaf]})
        result = self.run_job()
        self.assertEqual(result["status"], "completed", result)
        page = fit.Presentation(str(self.out / result["deck"])).slides[0]
        chart = next(s.chart for s in page.shapes if s.has_chart)
        self.assertEqual(chart.category_axis.tick_label_position, fit.XL_TICK_LABEL_POSITION.LOW)
        self.assertEqual(chart.series[0].values, (-1.2, 2.4))
        evidence = room.read(self.out / "evidence_map.json")["pages"][0]
        self.assertTrue(evidence["chart"]["workbook"].endswith(".xlsx"))
        self.assertIn(leaf["notes"], room.read_text(self.out / result["speaker_notes"]))
        self.assertEqual(room.read(self.out / "validation.json")["warnings"], result["warnings"])
        (self.work / self.opts.worksheet).unlink()
        self.opts.worksheet = None
        self.assertTrue(review.review(self.opts)["object_hashes_verified"])
        deck = self.out / result["deck"]
        rewrite(deck, "ppt/charts/chart1.xml", lambda raw: raw.replace(b">2.4<", b">6.4<"))
        with self.assertRaisesRegex(ValueError, "worksheet changed"):
            review.review(self.opts)

    def test_chart_source_keeps_signs_and_category_bindings(self):
        quote = "Early: -1.2 g/L, Late: 2.4 g/L"
        self.article.write_bytes(quote.encode())
        leaf = dict(form="chart", headline="Titer change", categories=["Early", "Late"],
                    name="Change (g/L)", values=[-1.2, 2.4],
                    evidence=[dict(source=self.article.name, page=1, quote=quote)])
        review.citations(leaf, self.raw, 1)
        with self.assertRaisesRegex(ValueError, "quoted row"):
            review.citations(dict(leaf, values=[2.4, -1.2]), self.raw, 1)
        self.assertFalse(review.quote_match("1.2 g/L", quote))
        self.assertFalse(review.quote_match("Late: 2", quote))

    def test_quote_wrap_and_ligature_preserve_units_and_page_boundaries(self):
        fragment = "The \ufb01nal \ufb02ow at fer-\nmentation was 8.20 g/L\uff0c\nas recorded."
        quote = "The final flow at fermentation was 8.20 g/L, as recorded."
        leaf = dict(form="briefing", headline="Archive", points=["8.20 g/L"],
                    evidence=[dict(source="study.pdf", quote=quote, page=2)])
        with patch.object(review, "source_page", return_value=fragment):
            (self.raw / "study.pdf").write_bytes(b"Test extraction fixture")
            result = review.citations(leaf, self.raw, 1)
            self.assertEqual(result["evidence"][0]["page"], 2)
            leaf["evidence"][0]["quote"] = quote.replace("g/L", "mg/L")
            with self.assertRaisesRegex(ValueError, "quotation"):
                review.citations(leaf, self.raw, 1)

    def test_renderer_timeout_is_advisory_and_missing_pdf_is_not(self):
        if not fit.Presentation:
            return self.assertIsNone(self.run_job())
        with patch.object(meter, "pdf_engine", object()), patch.object(
                meter.shutil, "which", return_value="soffice"), patch.object(
                meter.subprocess, "run", side_effect=subprocess.TimeoutExpired("soffice", 30)) as run:
            result = self.run_job(live=True)
            self.assertEqual(run.call_args.kwargs["timeout"], 30)
            self.assertEqual(result["status"], "completed", result)
            self.assertIn("TimeoutExpired", str(result["warnings"]))
            self.assertTrue((self.out / result["deck"]).is_file())
            self.assertTrue(review.review(self.opts)["template_verified"])
            self.job["output_contract"] = {"required_files": ["proof.pdf"]}
            self.assertEqual(self.run_job(live=True)["status"], "partial")

    def test_template_detection_and_explicit_design_precedence(self):
        self.job.pop("canvas")
        self.design.touch()
        for name in ("a_source.pptx", "b_draft.pptx", "c_prior.pptx"):
            (self.raw / name).touch()
        room.store(self.raw / "case.json", self.job)
        self.assertEqual(room.resolve_job(self.opts)["canvas"], self.design.name)
        self.job["template"] = "c_prior.pptx"
        room.store(self.raw / "case.json", self.job)
        self.assertEqual(room.resolve_job(self.opts)["canvas"], "c_prior.pptx")
        with self.assertRaisesRegex(ValueError, "relative"):
            template.discover_template(self.raw, {"template": "../escape.pptx"})

    def test_real_potx_design_is_loaded_without_changing_source(self):
        if not fit.Presentation:
            return self.assertIsNone(self.run_job())
        self.job.pop("canvas")
        (self.raw / "a_source.pptx").touch()
        design = self.design.rename(self.raw / "z_design.potx")
        rewrite(design, "[Content_Types].xml", lambda data: data.replace(
            b"presentationml.presentation.main+xml", b"presentationml.template.main+xml"))
        snapshot = room.fingerprint(design)
        result = self.run_job()
        self.assertEqual(result["status"], "completed", result)
        self.assertTrue(result["warnings"])
        self.assertEqual(room.fingerprint(design), snapshot)
        self.assertTrue(review.review(self.opts)["template_verified"])
        self.assertEqual(len(fit.Presentation(str(self.out / "adapted.pptx")).slides), 1)

    def test_keep_edit_chart_workbook_media_and_notes_exact(self):
        if not fit.Presentation:
            return self.assertIsNone(self.run_job())
        self.prior_job()
        result = self.run_job(live=True)
        self.assertEqual(result["status"], "completed", result)
        pages = room.read(self.out / "page_diff.json")
        self.assertEqual([p["mode"] for p in pages], ["keep", "edit"])
        self.assertTrue(pages[0]["unchanged_verified"])
        self.assertEqual(pages[1]["changes"][0]["new"], "Revised heading")
        keys = " ".join(pages[0]["payload_sha256"])
        self.assertIn("notesSlide", keys)
        if fit.Image:
            self.assertIn("image", keys)
        if ChartData:
            self.assertIn("chart", keys)
            self.assertIn("package", keys)
        verified = review.review(self.opts)
        if meter.pdf_engine and (shutil.which("soffice") or shutil.which("libreoffice")):
            self.assertTrue(verified["rendered_pdf_verified"])
        self.assertTrue(verified["object_hashes_verified"])
        target = self.out / "adapted.pptx"
        files = migration.contents(target)
        note = next(p for p in files if "/notesSlides/" in p and p.endswith(".xml"))
        rewrite(target, note, lambda raw: raw.replace(b"</p:notes>", b" </p:notes>"))
        with self.assertRaisesRegex(ValueError, "payload"):
            review.review(self.opts)

    def test_keep_rejects_mutations_and_edit_rejects_stale_old(self):
        if not fit.Presentation:
            return self.assertIsNone(self.run_job())
        self.prior_job()
        prior = fit.Presentation(str(self.source))
        for spec in (dict(mode="keep", updates={"title":"New"}),
                     dict(mode="edit", updates={"title":{"old":"Unrelated", "new":"Changed"}}),
                     dict(mode="edit", placeholders={"56":"Invalid"})):
            with self.assertRaises(ValueError):
                migration._changes(prior.slides[0], spec)

    def test_paper_slots_write_explicit_bounds_and_inherit_short_title_size(self):
        if not fit.Presentation:
            return self.assertIsNone(self.run_job())
        self.leaf["layout_index"] = 1
        result = self.run_job()
        self.assertEqual(result["status"], "completed", result)
        page = fit.Presentation(str(self.out / "adapted.pptx")).slides[0]
        frames = room.read(self.out / "slide_frames.json")["frames"]
        slots = list(page.placeholders)
        self.assertEqual([s.text for s in slots], [self.leaf["headline"], "\n".join(self.leaf["points"])])
        for shape in slots:
            xfrm = shape._element.find(fit.P + "spPr/" + fit.A + "xfrm")
            box = next(f["box"] for f in frames if f["text"] == shape.text)
            self.assertEqual([int(xfrm.find(fit.A + tag).get(attr)) for tag, attr in
                              (("off", "x"), ("off", "y"), ("ext", "cx"), ("ext", "cy"))], fit.ptbox(box))
        self.assertTrue(slots[0].text_frame.word_wrap)
        self.assertIsNone(slots[0].text_frame.paragraphs[0].runs[0].font.size)
        self.assertEqual(len(slots[1]._element.findall(".//" + fit.A + "buNone")), len(self.leaf["points"]))
        self.assertEqual(frames[0]["points"], template.probe(self.design, 1)["title_points"])

    def test_overflowing_title_wraps_at_a_measured_intermediate_size(self):
        if not fit.Presentation:
            return self.assertIsNone(self.run_job())
        deck = fit.Presentation(str(self.design))
        profile = template.probe(self.design, 1)
        composer = fit.Composer(deck, profile, 1, 0)
        title = ("Comparison of the recorded changes across the archived batches and sampling intervals "
                 "after accounting for differences in the original measurement schedules")
        composer.compose(dict(self.leaf, headline=title), None)
        saved = self.work / "wrapped.pptx"
        deck.save(str(saved))
        shape = fit.Presentation(str(saved)).slides[0].shapes.title
        frame = shape.text_frame
        size = frame.paragraphs[0].runs[0].font.size.pt
        self.assertTrue(frame.word_wrap)
        self.assertEqual(frame.vertical_anchor, fit.MSO_ANCHOR.MIDDLE)
        self.assertTrue(14 < size < 28, size)
        record = composer.frames[0]
        self.assertAlmostEqual(record["points"], size, places=1)
        self.assertLessEqual(meter.estimate_ink(record)[3], shape.top.pt + shape.height.pt + .01)
        shape.height = fit.Pt(5)
        self.assertEqual(migration.fit_title(shape, profile["title_points"]), 14)

    def test_migration_drops_ghost_title_and_keeps_explicitly_filled_empty_slots(self):
        if not fit.Presentation:
            return self.assertIsNone(self.run_job())
        prior = fit.Presentation()
        first = prior.slides.add_slide(prior.slide_layouts[1])
        first.placeholders[1].text = "Archived readings"
        second = prior.slides.add_slide(prior.slide_layouts[1])
        self.assertEqual(first.shapes.title.name, "Title 1")
        prior.save(str(self.source))
        self.job.pop("leaves")
        self.job.update(prior_deck=self.source.name, slides=[
            {"mode": "keep"}, {"mode": "edit", "updates": {"title": "Revised heading"}}])
        result = self.run_job()
        self.assertEqual(result["status"], "completed", result)
        saved = self.out / "adapted.pptx"
        deck = fit.Presentation(str(saved))
        self.assertIsNone(deck.slides[0].shapes.title)
        self.assertEqual([s.text for s in deck.slides[0].placeholders], ["Archived readings"])
        self.assertEqual([s.text for s in deck.slides[1].placeholders], ["Revised heading"])
        title = deck.slides[1].shapes.title
        self.assertTrue(title.text_frame.word_wrap)
        self.assertIsNone(title.text_frame.paragraphs[0].runs[0].font.size)
        for page in deck.slides:
            migration.validate_placeholders(page)
        xfrm = title._element.find(fit.P + "spPr/" + fit.A + "xfrm")
        xfrm.getparent().remove(xfrm)
        with self.assertRaisesRegex(ValueError, "explicit placeholder bounds"):
            migration.validate_placeholders(deck.slides[1])

    def test_reopen_rejects_changed_embedded_workbook(self):
        if not fit.Presentation or not ChartData:
            return self.assertIsNone(self.run_job())
        self.prior_job()
        self.assertEqual(self.run_job()["status"], "completed")
        deck = self.out / "adapted.pptx"
        part = next(p for p in migration.contents(deck) if p.endswith(".xlsx"))
        rewrite(deck, part, lambda data: data + b"edited")
        with self.assertRaisesRegex(ValueError, "payload"):
            review.review(self.opts)

    def test_physical_quote_unit_figure_and_spoken_claims(self):
        self.assertIn("8.20 g/L", review.citations(self.leaf, self.raw, 1)["checked_tokens"])
        self.assertEqual(review.scientific("\u56fe3\u6d53\u5ea68.2 mg/L"), ["\u56fe3", "8.2 mg/L"])
        for leaf in (dict(self.leaf, notes="The archive lists 8.20 mg/L."),
                     dict(self.leaf, points=["Figure 40"]), dict(self.leaf, notes="There were 9 batches."),
                     dict(self.leaf, evidence=[]), dict(self.leaf, evidence=[dict(self.evidence, page=1)]),
                     dict(self.leaf, evidence=[dict(self.evidence, quote="Figure 4. 6 batches at 8.21 g/L.")])):
            with self.assertRaises(ValueError):
                review.citations(leaf, self.raw, 1)

    def test_summary_does_not_need_to_be_a_verbatim_quote(self):
        summary = dict(self.evidence, quote="Figure 4. 6 batches at 8.20 g/L.")
        leaf = dict(self.leaf, evidence=[summary])
        record = review.citations(leaf, self.raw, 1)
        self.assertEqual(record["anchor_status"], "unverified_warning")
        self.assertEqual(record["evidence"][0]["anchor_status"], "unverified_warning")
        self.assertIn("unverified_warning", str(record["warnings"]))

    def test_starter_uses_real_paper_paths_and_builds_without_a_page_plan(self):
        if fit.Presentation is None:
            return self.assertIsNone(self.run_job())
        self.job = {"case_id": "paper-demo", "template": self.design.name}
        room.store(self.raw / "case.json", self.job)
        found = fit.inspect_inputs(self.opts)
        self.assertEqual(found["starter"], "pages.starter.json")
        starter = room.read(self.work / "pages.starter.json")
        self.assertEqual(starter["canvas"], self.design.name)
        self.assertEqual(starter["leaves"][1]["evidence"][0]["source"], "report.txt")
        self.opts.worksheet = found["starter"]
        result = self.run_job()
        self.assertEqual(result["status"], "completed", result)
        self.opts.worksheet = None
        self.assertEqual(review.review(self.opts)["pages"], 2)

    def test_starter_aliases_retain_the_entire_deck_and_notes(self):
        if fit.Presentation is None:
            return self.assertIsNone(self.run_job())
        self.prior_job()
        self.source.rename(self.raw / "archive-2024.pptx")
        self.job = dict(case_id="archive-837", template=self.design.name, starting_deck="archive-2024.pptx")
        room.store(self.raw / "case.json", self.job)
        before = room.inventory(self.raw)
        info = fit.inspect_inputs(self.opts)
        self.opts.worksheet = info["starter"]
        starter = room.read(self.work / self.opts.worksheet)
        self.assertEqual(starter, dict(canvas="theme.pptx", prior_deck="archive-2024.pptx", slides=[]))
        result = self.run_job()
        self.assertEqual(result["status"], "completed", result)
        self.assertEqual(room.inventory(self.raw), before)
        self.assertEqual(result["page_count"], 2)
        self.opts.worksheet = None
        self.assertEqual(review.review(self.opts)["pages"], 2)
        self.assertIn("Keep this note exactly.", room.read_text(self.out / "speaker_notes.md"))
        self.assertEqual(self.run_job()["status"], "completed")

    def test_weak_anchors_survive_build_and_reopen_without_changing_notes(self):
        if fit.Presentation is None:
            return self.assertIsNone(self.run_job())
        self.leaf["evidence"] = [dict(self.evidence, quote="Figure 4 reports 6 batches, each at 8.20 g/L!")]
        result = self.run_job()
        self.assertEqual(result["status"], "completed", result)
        self.assertTrue(result["contract_valid"])
        self.assertIn("unverified_warning", str(result["warnings"]))
        self.assertIn("unverified_warning", str(room.read(self.out / "validation.json")["warnings"]))
        self.assertEqual(result["anchor_status"], "unverified_warning")
        for name in ("validation.json", "evidence_map.json"):
            self.assertEqual(room.read(self.out / name)["anchor_status"], "unverified_warning")
        pages = room.read(self.out / "evidence_map.json")["pages"]
        self.assertEqual(pages[0]["anchor_status"], "unverified_warning")
        self.assertEqual(pages[0]["evidence"][0]["quote"], self.leaf["evidence"][0]["quote"])
        self.assertEqual(review.review(self.opts)["pages"], 1)
        self.assertIn(self.leaf["notes"], room.read_text(self.out / "speaker_notes.md"))

    def test_migration_source_page_is_independent_of_the_edited_slide(self):
        self.article.write_bytes(b"Archived titer was 8.20 g/L.")
        spec = {"page": 2, "evidence": {"source": "report.txt", "quote": "Titer reached 8.2 g/L."}}
        record = review.migration_evidence(spec, self.raw, 2, self.source.name)
        self.assertEqual(record["evidence"][0]["page"], 1)
        self.assertEqual(record["anchor_status"], "unverified_warning")
        if fit.Presentation is not None:
            self.prior_job()
            spec["evidence"] = {"source": self.source.name, "quote": "Prior heading"}
            prior = review.migration_evidence(spec, self.raw, 2, self.source.name)
            self.assertEqual(prior["evidence"][0]["page"], 2)
            self.assertEqual(prior["anchor_status"], "verified")
            if ChartData is not None:
                chart = {"page": 1, "evidence": {"source": self.source.name, "summary": "Final value 8.2"}}
                actual = review.migration_evidence(chart, self.raw, 1, self.source.name)
                self.assertEqual(actual["anchor_status"], "unverified_warning")

    def test_summary_cannot_hide_a_conflicting_revision(self):
        spec = {"evidence": [dict(self.evidence, quote="The archive reports a titer.")]}
        good = [{"old": "Archive", "new": "Archive titer 8.2 g/L"}]
        record = review.migration_evidence(spec, self.raw, 2, "prior.pptx", good)
        self.assertEqual(record["anchor_status"], "unverified_warning")
        for reading in ("8.21 g/L", "-8.20 g/L", "8.20 mg/L"):
            with self.subTest(reading=reading), self.assertRaisesRegex(ValueError, "Unsupported revision"):
                review.migration_evidence(spec, self.raw, 2, "prior.pptx", [{"old": "Archive", "new": reading}])

    def test_weak_anchor_on_migration_preserves_the_requested_revision(self):
        if fit.Presentation is None:
            return self.assertIsNone(self.run_job())
        self.prior_job()
        self.job["slides"][1]["evidence"] = [dict(self.evidence, quote="The study describes 6 batches.")]
        result = self.run_job()
        self.assertEqual(result["status"], "completed", result)
        self.assertEqual(result["page_count"], 2)
        pages = room.read(self.out / "evidence_map.json")["pages"]
        self.assertEqual(pages[1]["anchor_status"], "unverified_warning")
        self.assertEqual(pages[1]["evidence"][1]["source"], "report.txt")
        self.assertEqual(pages[1]["changes"][0]["new"], "Revised heading")
        self.assertIn("unverified_warning", str(result["warnings"]))
        self.assertEqual(review.review(self.opts)["pages"], 2)

    def test_space_wrap_punctuation_and_summary_keep_values_strict(self):
        for summary in ("Figure 4. The archive lists 6\nbatches at 8.20 g/L.",
                        "Figure 4.  The archive lists 6 batches at 8.20 g/L.",
                        "Figure 4: The archive lists 6 batches at 8.20 g/L!",
                        "A summary of the recorded results."):
            leaf = dict(self.leaf, evidence=[dict(self.evidence, quote=summary)])
            self.assertEqual(review.citations(leaf, self.raw, 1)["anchor_status"], "unverified_warning")
        for incorrect in ("-8.20 g/L", "8.20 mg/L", "8.21 g/L", "Figure 40"):
            conflict = dict(self.leaf, evidence=[dict(self.evidence, quote="A summary with " + incorrect)])
            with self.assertRaisesRegex(ValueError, "quotation"):
                review.citations(conflict, self.raw, 1)

    def test_pdf_quote_contiguity_and_physical_page(self):
        if review.pdf_engine is None:
            with self.assertRaisesRegex(ValueError, "requires"):
                review.source_page(self.raw / "archive.pdf", 2)
            return
        filename = self.raw / "archive.pdf"
        with review.pdf_engine.open() as pdf:
            pdf.new_page()
            page = pdf.new_page()
            page.insert_text((40, 70), self.quote)
            pdf.save(filename)
        evidence = dict(self.evidence, source=filename.name)
        leaf = dict(self.leaf, evidence=[evidence])
        self.assertEqual(review.citations(leaf, self.raw, 1)["evidence"][0]["page"], 2)
        evidence["page"] = 1
        with self.assertRaisesRegex(ValueError, "quotation"):
            review.citations(leaf, self.raw, 1)

    def test_repetition_across_title_card_and_footer(self):
        for leaf in [dict(self.leaf, foot="Archive COMPARISON."),
                     dict(form="stages", headline="Review", steps=["Survey", "Review.", "Report"]),
                     dict(form="triple", headline="Groups", items=[{"group":"A", "points":["Same note."]},
                          {"group":"B", "points":["Same note."]}, {"group":"C", "points":["New note."]}])]:
            with self.assertRaisesRegex(ValueError, "Repeated"):
                review.guard_repetition(leaf)

    def test_horizontal_flow_three_columns_three_line_table_and_ea_font(self):
        self.job["leaves"] = [
            {"form": "stages", "headline": "Review sequence", "steps": ["Archive", "Read", "Compare", "Check", "Report"]},
            {"form": "triple", "headline": "Three groups",
             "items": [{"group": group, "points": [label]} for group, label in
                       zip(["Early", "Middle", "Late"], ["Source log", "Observation", "Summary"])]},
            {"form": "grid", "headline": "Source categories",
             "matrix": [["Batch", "Status"], ["Original", "Reference"], ["Revised", "\u5df2\u6838\u5bf9"]],
             "reference_rows":[1], "emphasized_rows":[2]}]
        result = self.run_job()
        if result is None:
            return
        self.assertEqual(result["status"], "completed", result)
        deck = fit.Presentation(str(self.out / "adapted.pptx"))
        first = deck.slides[0]
        boxes = [s for s in first.shapes if s.name.endswith("-title")]
        self.assertEqual(len(boxes), 5)
        self.assertEqual([s.left for s in boxes], sorted(s.left for s in boxes))
        self.assertEqual(len({s.top for s in boxes}), 1)
        self.assertEqual(len([s for s in deck.slides[1].shapes if s.name.endswith("-group")]), 3)
        self.assertEqual(len([s for s in deck.slides[2].shapes if s.name.startswith("rule-")]), 3)
        table = next(s.table for s in deck.slides[2].shapes if s.has_table)
        self.assertTrue(table.cell(1, 0).text_frame.paragraphs[0].runs[0].font.italic)
        self.assertTrue(table.cell(2, 0).text_frame.paragraphs[0].runs[0].font.bold)
        self.assertIn(b"<a:ea", deck.slides[2].part.blob)
        self.assertIn("Frozen template AutoFit", str(result["warnings"]))
        self.assertTrue(review.review(self.opts)["template_verified"])

    def test_clean_pages_and_four_one_point_attempts(self):
        if not fit.Presentation:
            return self.assertIsNone(self.run_job())
        self.job["leaves"].insert(0, dict(form="opening", headline="Archive report"))
        attempts = [dict(renderer="test", issues=[dict(page=2,key="summary",reason="spill")] if i else [],
                         score=i,pdf=None,previews=[]) for i in (4,3,2,1,0)]
        with patch.object(fit, "inspect_deck", side_effect=attempts) as inspect:
            self.assertEqual(self.run_job()["status"], "completed")
        self.assertEqual(inspect.call_count, 5)
        audit = room.read(self.out / "fit_audit.json")
        self.assertEqual([p["reduction_pt"] for p in audit["pages"]], [0,4])
        frames = room.read(self.out / "slide_frames.json")["frames"]
        self.assertEqual(next(f["points"] for f in frames if f["key"]=="cover"), 34)
        self.assertTrue(all(f["points"] >= fit.FLOOR[f["kind"]] for f in frames))

    def test_equal_score_and_new_fault_preserve_original_bytes(self):
        if not fit.Presentation:
            return self.assertIsNone(self.run_job())
        self.job["leaves"].insert(0, dict(form="opening", headline="Archive report"))
        for score, page in ((8,2), (1,1)):
            self.out = self.opts.release = self.home / ("case-" + str(score))
            trials = [dict(renderer="fixture", issues=[dict(page=p, key="summary")], score=s, pdf=None, previews=[])
                      for p, s in ((2,8), (page,score))]
            with patch.object(fit, "inspect_deck", side_effect=trials):
                result = self.run_job()
                self.assertEqual(result["status"], "completed")
                self.assertIn("geometry", str(result["warnings"]))
            audit = room.read(self.out / "fit_audit.json")
            self.assertFalse(audit["attempts"][1]["kept"])
            self.assertEqual(audit["attempts"][0]["sha256"], room.fingerprint(self.out / "adapted.pptx"))

    def test_template_relationship_lock_and_utf8_mapping(self):
        self.assertEqual(template.unquote("a%20b/%CE%BC%2Exml"), "a b/\u03bc.xml")
        if not fit.Presentation:
            return self.assertIsNone(self.run_job())
        result = self.run_job()
        self.assertEqual(result["status"], "completed", result)
        target = self.out / "adapted.pptx"
        lock = template.probe(self.design)["hashes"]
        rels = [p for p in lock if p.endswith(".rels")]
        self.assertTrue(rels)
        rewrite(target, rels[0], lambda data: data+b"\n")
        with self.assertRaisesRegex(ValueError, "Protected template"):
            review.review(self.opts)
        template.preserve(self.design, target)
        self.assertEqual(template.probe(target)["hashes"], lock)

    def test_allowlist_review_and_source_tamper(self):
        self.job["output_contract"] = {"required":["deck"], "properties":{"deck": {}, "pdf": {}},
                                       "allowed_files":["result.json","slides/seminar.pptx"]}
        result = self.run_job()
        if result is None:
            return
        self.assertEqual(result["status"], "completed", result)
        self.assertEqual(set(room.inventory(self.out)), {"result.json","slides/seminar.pptx"})
        self.assertTrue(Path(result["reproduce"]).is_file())
        self.assertFalse(review.review(self.opts)["rendered_pdf_verified"])
        self.article.write_bytes(b"removed")
        with self.assertRaisesRegex(ValueError, "Source files changed"):
            review.review(self.opts)

    def test_required_pdf_is_a_real_blocker(self):
        self.job["output_contract"] = {"required_files":["proof.pdf","adapted.pptx"]}
        result = self.run_job()
        if result is None:
            return
        self.assertEqual(result["status"], "partial")
        self.assertIn("proof.pdf", result["missing_files"])

    def test_reopen_pdf_wrong_count_and_substituted_text(self):
        if not fit.Presentation:
            return self.assertIsNone(self.run_job())
        if not meter.pdf_engine or not (shutil.which("soffice") or shutil.which("libreoffice")):
            self.assertFalse(self.run_job()["renderer"])
            return
        result = self.run_job(live=True)
        self.assertEqual(result["status"],"completed", result)
        self.assertTrue(review.review(self.opts)["rendered_pdf_verified"])
        path = self.out / "proof.pdf"
        for count, reason in ((2, "page count"), (1, "Visible text")):
            with meter.pdf_engine.open() as document:
                for i in range(count):
                    page = document.new_page(width=960,height=540)
                    page.insert_text((72,82),"Substituted text")
                path.write_bytes(document.tobytes())
            with self.assertRaisesRegex(ValueError, reason):
                review.review(self.opts)


if __name__ == "__main__":
    unittest.main()
