"""Offline public-contract builds, source reuse, structured claims and versioned surgery."""
import sys
sys.dont_write_bytecode = True

from contextlib import redirect_stderr, redirect_stdout, nullcontext
from io import BytesIO, StringIO
from pathlib import Path
import unittest
from unittest.mock import patch

from fixture_workspace import workspace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import revise_slides as revision
import revision_room as room
import slide_pixels as pixels

Presentation, Image = revision.Presentation, pixels.Image

try:
    from pptx.chart.data import CategoryChartData
    from pptx.dml.color import RGBColor
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.enum.shapes import MSO_SHAPE_TYPE, PP_PLACEHOLDER
    from pptx.util import Inches
except ImportError:
    Presentation = None


class AcademicPackage(unittest.TestCase):
    def test_00_source_hygiene(self):
        files = [p for p in ROOT.rglob("*") if p.is_file()]
        self.assertLess(len(files), 50)
        self.assertLess(sum(p.stat().st_size for p in files), 2_000_000)
        self.assertFalse(list(ROOT.rglob("__pycache__")))
        for path in files:
            self.assertIn(path.suffix, (".py", ".md", ".txt"), path)
            content = path.read_bytes().decode("utf-8")
            self.assertNotIn("\r", content, path)
            if path.suffix == ".py":
                self.assertIn("sys.dont_write_bytecode = True", content, path)


@unittest.skipUnless(Presentation and Image, "Academic build scenarios require python-pptx and Pillow")
class AcademicWorkflow(unittest.TestCase):
    def setUp(self):
        root = workspace(self)
        self.src, self.work, self.out = (root / name for name in ("input", "work", "output"))
        self.src.mkdir()
        self.work.mkdir()
        room.publish(self.src / "task.md", "Review an academic presentation.")
        room.publish(self.src / "case.json", {"case_id": "academic-test-071"})

    def cli(self, *args, fail=None):
        argv = ["revise_slides.py", "--inbox", str(self.src), "--bench", str(self.work),
                "--release", str(self.out), *args]
        errors = StringIO()
        with patch.object(sys, "argv", argv), redirect_stdout(StringIO()), redirect_stderr(errors):
            status = room.cli("Test academic workflow", revision.run_pipeline, revision.check_delivery,
                              revision.inspect)
        self.assertEqual(status, 2 if fail else 0, errors.getvalue())
        if fail:
            self.assertIn(fail, errors.getvalue())

    def build(self, plan, contract=None, fail=None, render=False):
        room.publish(self.src / "case.json", {"case_id": "academic-test-071", "output_contract": contract or {}})
        room.publish(self.work / "revision.json", plan)
        before = room.inventory(self.src)
        prior = room.inventory(self.out)
        # Exercise an actual Office export on the public contract. The other cases
        # test the same transaction when the optional Office executable is absent.
        with nullcontext() if render else patch.object(pixels, "office_executable", return_value=None):
            self.cli("--plan", "revision.json", fail=fail)
        self.assertEqual(before, room.inventory(self.src))
        if fail:
            self.assertEqual(prior, room.inventory(self.out))
            return
        self.cli("--verify")
        return room.parse(self.out / "result.json")

    def test_01_public(self):
        rendered = bool(pixels.office_executable() and pixels.pdf and pixels.Image)
        fields = ["editable_source", "slide_plan", "claim_source_map", "change_log", "compliance_checks",
                  "exceptions", "export_artifact" if rendered else "speaker_notes"]
        contract = {"required": fields, "expected_files": ["presentation.pptx"],
                    "properties": {"compliance_checks": {"type": "object"}, "exceptions": {"type": "array"}}}
        chart = {"categories": ["A", "B"], "series": [
                 {"name": "Control", "values": [-1.25, 0.15]}, {"name": "Trial", "values": [1.05, 2.125]}]}
        pages = [{"heading": "The treatment changes the trend", "subtitle": "A paired comparison",
                  "speaker": "The sample is small. The comparison is descriptive."},
                 {"heading": "Reading changes differ by group", "chart": dict(chart, kind="column")},
                 {"heading": "The trend reverses", "chart": dict(chart, kind="line")},
                 {"heading": "Positive changes dominate", "chart": dict(chart, kind="bar")},
                 {"heading": "Identifiers retain their original precision", "zebra": True,
                  "table": [["Sample", "Reading"], ["001", "1.050"], ["002", "2.125"]]}]
        result = self.build({"pages": pages, "target_duration_minutes": 15}, contract, render=True)
        self.assertEqual(result["status"], "completed", result.get("uncertainty"))
        self.assertTrue(result["contract_valid"])
        self.assertEqual(result["exceptions"], [])
        self.assertEqual(result["output_contract_check"]["needs_agent_mapping"], [])
        checks = result["compliance_checks"]
        self.assertTrue(all(checks[k] for k in ("opc_valid", "unchanged_slides_locked",
                                               "design_preserved", "file_integrity_passed", "workorder_passed")))
        self.assertTrue({"renderer", "stale_value_count", "factual_verification_status"} <= checks.keys())
        self.assertEqual(result["claim_source_map"], "evidence_map.json")
        self.assertEqual(result["change_log"], "change_log.md")
        self.assertEqual(result["editable_source"], "presentation.pptx")
        self.assertEqual(result["slide_plan"], "slide_plan.json")
        self.assertIn("sample is small", (self.out / "speaker_notes.md").read_text(encoding="utf-8"))
        self.assertTrue((self.out / "evidence_map.json").is_file())
        plan = room.parse(self.out / "slide_plan.json")
        self.assertEqual(len(plan["pages"]), len(pages))
        self.assertIn(plan["time_budget"]["warning"], result["warnings"])
        if rendered:
            self.assertEqual(result["export_artifact"], "presentation.pdf")
            self.assertEqual((self.out / "presentation.pdf").read_bytes()[:5], b"%PDF-")
            with Image.open(self.out / "overview.png") as overview:
                overview.verify()
        path = self.out / "presentation.pptx"
        book = Presentation(str(path))
        self.assertAlmostEqual(book.slide_width / book.slide_height, 16/9, places=3)
        package = revision.read_archive(path)
        for index, kind in enumerate((XL_CHART_TYPE.COLUMN_CLUSTERED, XL_CHART_TYPE.LINE,
                                      XL_CHART_TYPE.BAR_CLUSTERED), 1):
            shape = next(s for s in book.slides[index].shapes if s.has_chart)
            self.assertEqual(shape.chart.chart_type, kind)
            self.assertEqual(len(shape.chart.series), 2)
            if kind != XL_CHART_TYPE.LINE:
                self.assertFalse(shape.chart.series[0].invert_if_negative)
            for s, row in enumerate(chart["series"], 1):
                for point, value in enumerate(row["values"], 1):
                    audit = revision.audit_point(package, revision.page_names(package)[index],
                                                 dict(action="point", shape=shape.name, series=s,
                                                      point=point, new=value))
                    self.assertTrue(audit["synchronized"])
        table = next(s.table for s in book.slides[4].shapes if s.has_table)
        self.assertEqual((table.cell(1, 0).text, table.cell(1, 1).text), ("001", "1.050"))


    def test_02_template(self):
        from zipfile import ZipFile
        template = Presentation()
        template.slide_width, template.slide_height = Inches(10), Inches(7.5)
        cover = template.slide_layouts[0].background.fill
        cover.solid()
        cover.fore_color.rgb = RGBColor.from_string("122538")
        sample = template.slides.add_slide(template.slide_layouts[6])
        sample.shapes.add_textbox(0, 0, Inches(3), Inches(1)).text = "PRIVATE TEMPLATE EXAMPLE"
        private = BytesIO()
        Image.new("RGB", (200, 113), "#b65321").save(private, "PNG")
        sample.shapes.add_picture(BytesIO(private.getvalue()), Inches(1), Inches(1))
        archive = BytesIO()
        template.save(archive)
        parts = revision.read_archive(archive)
        parts["[Content_Types].xml"] = parts["[Content_Types].xml"].replace(
            b"presentationml.presentation.main+xml", b"presentationml.template.main+xml")
        parts["ppt/theme/theme1.xml"] = parts["ppt/theme/theme1.xml"].replace(
            b'lastClr="000000"', b'lastClr="BDBDBD"')
        template_path = self.src / "lab.potx"
        with ZipFile(template_path, "w") as zipped:
            for name, data in parts.items():
                zipped.writestr(name, data)
        detail = "重复测量有助于识别组间差异，也需要报告不确定性。" * 28
        pages = [
            {"heading": "两组结果呈现不同趋势", "subtitle": "重复测量比较", "layout": 0},
            {"heading": "组间差异仍需独立验证", "remarks": ["**证据：**" + detail], "layout": 6},
            {"heading": "两组变化方向不同", "metrics": [{"label": "甲组", "value": "+2.1"},
                                                         {"label": "乙组", "value": "-1.2"}]},
            {"heading": "研究设计的限制", "two_column": [{"title": "设计", "body": "重复测量"},
                                                       {"title": "局限", "body": "小样本"}],
             "takeaway": "需要更大样本验证。"}]
        result = self.build({"master": "lab.potx", "pages": pages})
        self.assertEqual(result["status"], "completed", result.get("uncertainty"))
        self.assertEqual(result["exceptions"], [])
        self.assertTrue(any("contrast" in msg.lower() and "4.5" in msg for msg in result["warnings"]))
        path = self.out / result["deck"]
        saved = revision.read_archive(path)
        self.assertEqual(revision.protected_design(parts), revision.protected_design(saved))
        self.assertNotIn(private.getvalue(), saved.values())
        self.assertFalse(any(b"PRIVATE TEMPLATE EXAMPLE" in raw for raw in saved.values()))
        book = Presentation(str(path))
        self.assertEqual(len(book.slides), 4)
        self.assertAlmostEqual(book.slide_width/book.slide_height, 4/3)
        for slide in book.slides:
            roles = {s.placeholder_format.type for s in slide.placeholders}
            self.assertTrue({PP_PLACEHOLDER.FOOTER, PP_PLACEHOLDER.SLIDE_NUMBER, PP_PLACEHOLDER.DATE} <= roles)
            for shape in slide.shapes:
                self.assertGreaterEqual(min(shape.left, shape.top), 0, shape.name)
                self.assertLessEqual(shape.left + shape.width, book.slide_width, shape.name)
                self.assertLessEqual(shape.top + shape.height, book.slide_height, shape.name)
        title = next(s for s in book.slides[0].shapes if s.name == "Heading")
        color = str(title.text_frame.paragraphs[0].runs[0].font.color.rgb)
        self.assertGreaterEqual(revision.wcag_contrast(color, "122538"), 4.5)
        body = next(s for s in book.slides[1].shapes if s.name == "Remarks")
        self.assertEqual(body.text, "证据：" + detail)
        runs = body.text_frame.paragraphs[0].runs
        self.assertTrue(runs[0].font.bold)
        self.assertFalse(runs[1].font.bold)
        self.assertGreaterEqual(runs[1].font.size.pt, 10)
        self.assertLess(runs[1].font.size.pt, 16.8)

    @unittest.skipUnless(pixels.pdf, "PyMuPDF is needed to create a paper fixture")
    def test_03_sources(self):
        import hashlib
        pymupdf = pixels.pdf

        room.publish(self.src / "task.md", "Audience: doctoral students\nDuration: 12 min\nConstraints: cite figures")
        room.publish(self.src / "measurements.csv", "sample,value,unit\n001,0.40,ms")
        try:
            from openpyxl import Workbook
        except ImportError:
            Workbook = None
        if Workbook:
            workbook = Workbook()
            workbook.active.append(["cohort", "reading", "unit"])
            workbook.save(self.src / "summary.xlsx")
            workbook.close()
        room.publish(self.src / "counts.tsv", "sample\tcount\t单位\nA\t20\t个")
        portrait = self.src / "portrait.png"
        Image.new("RGB", (180, 360), "#225566").save(portrait)
        original = Presentation()
        slide = original.slides.add_slide(original.slide_layouts[6])
        slide.shapes.add_picture(str(portrait), 0, 0)
        original.save(str(self.src / "prior.pptx"))
        with pymupdf.open() as doc:
            doc.new_page(width=400, height=300).insert_text((15, 22), "Abstract")
            page = doc.new_page(width=400, height=300)
            page.insert_text((15, 22), "Measured accuracy at baseline")
            for size, box in [((320, 160), (15, 40, 335, 200)), ((32, 16), (15, 220, 47, 236))]:
                buf = BytesIO()
                Image.new("RGB", size, "#327DA8").save(buf, format="PNG")
                page.insert_image(pymupdf.Rect(*box), stream=buf.getvalue())
            doc.set_toc([[1, "Results", 2]])
            doc.save(str(self.src / "paper.pdf"))

        before = room.inventory(self.src)
        self.cli("--inspect")
        scan = room.parse(self.work / "deck_inventory.json")
        pdf = scan["pdf_sources"][0]
        self.assertEqual((pdf["page_count"], pdf["toc"][0][1]), (2, "Results"))
        self.assertEqual(len(pdf["pages"][1]["images"]), 2)
        self.assertIn("accuracy", pdf["pages"][1]["summary"])
        self.assertEqual(scan["image_sources"][0]["aspect_ratio"], .5)
        self.assertEqual(scan["workorder"]["audience"], "doctoral students")
        self.assertEqual({h for r in scan["tabular_sources"] for h in r["unit_columns"]}, {"unit", "单位"})
        if Workbook:
            sheet = next(t for t in scan["tabular_sources"] if t["file"] == "summary.xlsx")["sheets"][0]
            self.assertEqual(sheet["headers"], ["cohort", "reading", "unit"])
        self.assertEqual(scan["decks"][0]["layouts"][0]["index"], 0)
        media = scan["decks"][0]["media"][0]
        self.assertEqual(media["pages"], [1])
        md = room.read_text(self.work / "deck_inventory.md")
        for fragment in ("P1", "L2", "Results", "doctoral students", media["file"]):
            self.assertIn(fragment, md)

        self.cli("--extract-figures")
        manifest = self.work / "extracted_figures" / "manifest.json"
        figures = room.parse(manifest)["figures"]
        self.assertEqual(len(figures), 2)  # One bitmap and one deck picture, excluding the small icon.
        deck_image = next(r for r in figures if "part" in r)
        self.assertEqual((self.work / deck_image["file"]).read_bytes(), portrait.read_bytes())
        self.cli("--extract-figures", "paper.pdf", "--page", "2", "--rect", "15", "40", "320", "160")
        crop = next(r for r in room.parse(manifest)["figures"] if "rect" in r)
        self.assertGreater(crop["width"], 320)
        self.assertEqual(before, room.inventory(self.src))
        self.assertFalse((self.out / "manifest.json").exists())
        plan = {"pages": [
            {"heading": "Baseline accuracy is stable", "figure": "/app/work/" + crop["file"],
             "caption": "Source: paper, p. 2."},
            {"heading": "The original field of view is preserved", "image": media["file"]}]}
        result = self.build(plan)
        self.assertEqual(result["status"], "completed")
        book = Presentation(str(self.out / result["deck"]))
        self.assertEqual(len(book.slides), 2)
        for slide, ratio in zip(book.slides, (2, .5)):
            pictures = [s for s in slide.shapes if s.shape_type == MSO_SHAPE_TYPE.PICTURE]
            self.assertEqual(len(pictures), 1)
            self.assertLess(abs(pictures[0].width / pictures[0].height / ratio - 1), .025)
            for s in slide.shapes:
                self.assertGreaterEqual(min(s.left, s.top), 0)
                self.assertLessEqual(s.left + s.width, book.slide_width)
                self.assertLessEqual(s.top + s.height, book.slide_height)
        evidence = room.parse(self.out / result["evidence_map"])["figures"]
        self.assertEqual(next(r for r in evidence if r["source"] == "paper.pdf")["page"], 2)
        self.assertEqual({r["source_sha256"] for r in evidence}, {before["paper.pdf"], before["prior.pptx"]})
        self.assertEqual({r["sha256"] for r in evidence}, {crop["sha256"], hashlib.sha256(portrait.read_bytes()).hexdigest()})

    def test_04_claims(self):
        """Match labels, not just nearby numbers, and keep uncertain evidence reviewable."""
        from revision_anchors import audit_anchors, passage, readings
        from decimal import Decimal

        paper = self.src / "paper.md"
        chinese = "样本甲的回收率为93.6%，产率为85%。"
        room.publish(paper, "# 观察\n" + chinese + "\nAUC = 0.94\nF1 = 0.88\nR2 = 0.96\n# 附录\n数值范围")
        self.assertEqual(passage(paper, "L2"), chinese)
        self.assertNotIn("附录", passage(paper, "# 观察"))
        self.assertEqual(len(passage(paper, "L2-L5").splitlines()), 4)
        for unit in ("% pp ‰ ms s min h nm μm mm cm m km mg/L μg/L g/L mM μM mol/L K °C eV "
                     "Hz MHz GHz W V Pa MPa GB MB x ×").split():
            self.assertEqual(list(readings("测量值为2.50" + unit + "。")), [(Decimal("2.50"), unit)])

        primary = dict(page=1, subject="样本甲", metric="回收率", value="93.6", unit="%",
                       source=paper.name, locator="L2", quote=chinese)
        claims = [primary, dict(page=1, metric="AUC", value=0.94, unit="", source=paper.name,
                                locator="# 观察", quote="AUC = 0.94")]
        english = "93.6% accuracy and 85% precision"
        if pixels.pdf is not None:
            with pixels.pdf.open() as doc:
                doc.new_page().insert_text((50, 70), "93.6% accu-\nracy and 85% precision")
                doc.new_page().insert_text((50, 70), "Validation")
                doc.save(str(self.src / "study.pdf"))
            english_source, locator = "study.pdf", "P1"
            self.assertIn("Validation", passage(self.src / english_source, "P1-P2"))
        else:
            english_source, locator = "study.txt", "L1"
            room.publish(self.src / english_source, english)
        claims.append(dict(page=1, metric="accuracy", value=93.6, unit="%", source=english_source,
                           locator=locator, quote=english))
        plan = dict(pages=[dict(heading="回收率达到 93.6%", remarks=["AUC = 0.94", "93.6% accuracy"],
                                speaker="样本甲的回收率为 93.6%。")], claims=claims, workorder_checks=[
            dict(page=1, shape="Heading", equals="回收率达到 93.6%"),
            dict(page=1, field="notes", contains="样本甲"), dict(page=1, absent="85%")])
        room.publish(self.src / "pair.txt", "93.6% accuracy. A separate survey had 85% participation.")
        other = dict(claims[-1], source="pair.txt", locator="L1", value=85)
        self.assertEqual(audit_anchors({"claims": [other]}, self.src)["claims"][0]["status"], "review_required")
        for link in ("and", "while", "whereas", "vs", "+"):
            room.publish(self.src / "pair.txt", f"93.6% accuracy {link} 85% precision.")
            with self.assertRaisesRegex(ValueError, "metric_mismatch"):
                audit_anchors({"claims": [dict(claims[-1], source="pair.txt", locator="L1", value=85)]}, self.src)
        result = self.build(plan)
        self.assertEqual(result["status"], "completed")
        proof = room.parse(self.out / "evidence_map.json")
        self.assertEqual([r["status"] for r in proof["claims"]], ["verified"] * 3)
        self.assertEqual(proof["claims"][-1]["anchor_status"], "verified")
        self.assertTrue(all(row["passed"] for row in proof["workorder_checks"]))
        self.assertEqual(proof["evidence_sha256"][english_source], room.hashed(self.src / english_source))
        self.build(dict(plan, claims=[dict(primary, value=85)]), fail="metric_mismatch")
        weak = [dict(primary, value=77), dict(primary, source="unavailable.md"),
                dict(primary, quote="样本甲回收率达到93.6%。")]
        result = self.build(dict(plan, claims=weak))
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["exceptions"], [])
        proof = room.parse(self.out / "evidence_map.json")
        self.assertEqual([r["status"] for r in proof["claims"][:2]], ["review_required"] * 2)
        self.assertEqual(proof["claims"][-1]["anchor_status"], "unverified_warning")
        self.assertIn("review_required", str(result["warnings"]))
        self.assertTrue((self.out / "revised.pptx").is_file())

    def test_05_surgery_append_and_stale_values(self):
        Image.new("RGB", (320, 140), "navy").save(self.src / "original.jpg")
        Image.new("RGB", (300, 180), "teal").save(self.src / "replacement.png")
        book = Presentation()
        for text in ("Recovery results", "Methods", "Summary", "Untouched control"):
            page = book.slides.add_slide(book.slide_layouts[6])
            title = page.shapes.add_textbox(Inches(.4), Inches(.3), Inches(8), Inches(.6))
            title.name, title.text = "Heading", text
        first, second, third, fourth = list(book.slides)
        data = CategoryChartData()
        data.categories = ["A", "B"]
        data.add_series("Recovery", (83.2, 90))
        frame = first.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(.6), Inches(1.5),
                                       Inches(5), Inches(3.5), data)
        frame.name = "Response"
        frame.chart.has_title = True
        frame.chart.chart_title.text_frame.text = "Recovery 83.2%"
        paragraph = first.notes_slide.notes_text_frame.paragraphs[0]
        paragraph.add_run().text = "Old esti"
        paragraph.add_run().text = "mate 83.2%."
        second.shapes.add_picture(str(self.src / "original.jpg"), Inches(1), Inches(2)).name = "Sample"
        third.shapes.add_textbox(Inches(.6), Inches(2), Inches(7), Inches(1)).text = "Recovery was 83.2%."
        path = self.src / "draft.pptx"
        book.save(str(path))
        original = revision.read_archive(path)
        locked = revision.page_names(original)[3]
        edits = [
            dict(action="point", page=1, shape="Response", series=1, point=1, old=83.2, new=93.6),
            dict(action="notes", page=1, before="Old estimate", after="Revised estimate"),
            dict(action="notes", page=2, set="Record the calibration."),
            dict(action="notes", page=2, replace_all="Calibration was repeated."),
            dict(action="chart_title", page=1, shape="Response", old="Recovery", new="Observed recovery"),
            dict(action="insert_picture", page=1, file="replacement.png", region=[.6, .3, .32, .48],
                 caption="Specimen A"),
            dict(action="picture", page=2, shape="Sample", file="replacement.png")]
        plan = dict(starting=path.name, edits=edits, append_pages=[
            dict(heading="Limits of the comparison", remarks=["Two independent measurements."],
                 speaker="The comparison is descriptive.")])
        result = self.build(plan)
        findings = room.parse(self.out / "validation.json")["stale_value_findings"]
        self.assertEqual({(item["page"], item["field"]) for item in findings},
                         {(1, "notes"), (1, "chart_title"), (3, "body")})
        self.assertEqual(result["exceptions"], [])
        self.assertEqual(result["compliance_checks"]["stale_value_count"], 3)
        self.assertEqual(result["status"], "completed")
        edits.extend([dict(action="notes", page=1, before="83.2%", after="93.6%"),
                      dict(action="chart_title", page=1, shape="Response", text="Observed recovery 93.6%"),
                      dict(action="replace", page=3, old="83.2%", new="93.6%")])
        plan["workorder_checks"] = [dict(page=1, field="chart_title", equals="Observed recovery 93.6%"),
                                     dict(page=2, field="notes", contains="repeated"),
                                     dict(page=1, shape="Response", series=1, point=1, equals="93.6")]
        result = self.build(plan)
        self.assertEqual(result["compliance_checks"]["stale_value_count"], 0)
        self.assertTrue(result["compliance_checks"]["workorder_passed"])
        self.assertEqual(room.parse(self.out / "validation.json")["stale_value_findings"], [])
        final = self.out / result["deck"]
        saved = revision.read_archive(final)
        self.assertEqual(saved[locked], original[locked])
        self.assertNotIn((self.src / "original.jpg").read_bytes(), saved.values())
        self.assertEqual(revision.protected_design(original), revision.protected_design(saved))
        self.assertEqual(result["versions"], len(edits) + 2)
        self.assertEqual(result["source_pages"], [1, 2, 3, 4, None])
        reopened = Presentation(str(final))
        self.assertEqual(len(reopened.slides), 5)
        self.assertEqual(reopened.slides[0].notes_slide.notes_text_frame.text, "Revised estimate 93.6%.")
        self.assertIn("comparison is descriptive", reopened.slides[-1].notes_slide.notes_text_frame.text)
        for page in list(reopened.slides)[:2]:
            picture = next(s for s in page.shapes if s.shape_type == MSO_SHAPE_TYPE.PICTURE)
            self.assertEqual(picture.image.blob, (self.src / "replacement.png").read_bytes())
        picture = next(s for s in reopened.slides[0].shapes if s.shape_type == MSO_SHAPE_TYPE.PICTURE)
        self.assertLess(abs(picture.width / picture.height / (300/180) - 1), .025)
        self.assertIn("Specimen A", [s.text for s in reopened.slides[0].shapes if s.has_text_frame])

        # Remove and reorder before appending. Slide 2 is retired, so a new page
        # may not reuse its name or turn it into a false "retained" source page.
        plan = dict(starting=path.name, page_order=[4, 1], append_pages=[{"heading": "Conclusion"}])
        contract = {"required": ["notes", "plan", "claim_source", "change_log"],
                    "allowed_files": ["result.json", "talk.pptx"]}
        result = self.build(plan, contract)
        self.assertEqual(result["source_pages"], [4, 1, None])
        self.assertEqual(set(room.inventory(self.out)), {"result.json", "talk.pptx"})
        for key in contract["required"]:
            self.assertTrue(Path(result[key]).is_file())
        parts = revision.read_archive(self.out / "talk.pptx")
        self.assertEqual(parts[locked], original[locked])
        self.assertNotIn(revision.page_names(parts)[-1], revision.page_names(original))


if __name__ == "__main__":
    unittest.main()
