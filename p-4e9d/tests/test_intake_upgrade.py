import sys; sys.dont_write_bytecode = True

import json
from io import BytesIO
from pathlib import Path
import unittest
from zipfile import ZipFile
import xml.etree.ElementTree as ET

if __package__:
    from .fixture_workspace import workspace
else:
    from fixture_workspace import workspace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
try:
    import paper_intake as intake
    import source_trace as trace
    import assemble_briefing as talk
finally:
    sys.path.pop(0)


class IntakeUpgrade(unittest.TestCase):
    def setUp(self):
        self.root = workspace(self)
        self.src = self.root / "input"
        self.src.mkdir()
        self.task = self.src / "task.md"
        self.job = dict(case_id="review-008", opening={}, sections=[{}], talk_seconds=60)

    def write(self, name, content):
        path = self.src / name
        path.write_bytes(content.encode())
        return path

    def test_task_suggestions_are_separate_from_structured_limits(self):
        self.write("paper.txt", "Recorded observations.")
        self.write("task.md", "最多 6 页，汇报时长 1 分 20 秒，目标听众：工程研究生。输出文件名：研究报告.pptx")
        job = dict(self.job, constraints={"slide_count": 2})
        index = intake.inspect_case(job, self.src)
        self.assertEqual(index["limits"]["slide_count"], 2)
        self.assertEqual(index["brief_constraints"], dict(max_slides=6, language="zh",
                         duration_seconds=80, audience="工程研究生", output_filename="研究报告.pptx"))
        self.assertIn("工程研究生", intake.digest_markdown(index))
        resolved = intake.resolve_plan(job, self.src)
        self.assertEqual(resolved["talk_seconds"], 60)
        self.assertEqual(resolved["brief_constraints"], index["brief_constraints"])
        self.assertEqual(resolved, intake.resolve_plan(resolved, self.src))
        self.write("task.md", "请严格使用 3 页，2 分钟。")
        self.assertEqual(intake.resolve_plan(job, self.src)["page_target"], 2)
        self.assertEqual(intake.resolve_plan(job, self.src)["brief_constraints"]["slide_count"], 3)
        with self.assertRaisesRegex(ValueError, "page count"):
            intake.resolve_plan(dict(job, constraints={"slide_count": 3}), self.src)

    def test_english_brief_and_ambiguous_requirements_remain_advisory(self):
        self.write("task.md", "Make a 5-minute, 8-slide talk for graduate students. Save as report.pptx.")
        row = intake.brief_constraints(self.job, self.src)
        self.assertEqual(row, dict(duration_seconds=300, slide_count=8, language="en",
                                   audience="graduate students", output_filename="report.pptx"))
        self.write("task.md", "At most 4 slides. Use 5 minutes or 7 minutes. Output: ../bad.pptx")
        row = intake.resolve_plan(self.job, self.src)["brief_constraints"]
        self.assertEqual(row["max_slides"], 4)
        self.assertNotIn("slide_count", row)
        self.assertNotIn("duration_seconds", row)
        self.assertNotIn("output_filename", row)
        self.assertEqual(row["ambiguous"], ["duration_seconds"])

    def test_language_precedence_and_chinese_starter(self):
        self.write("paper.md", "研究旨在检验处理差异。实验记录了现场测量值。")
        case = dict(case_id="K-932")
        index = intake.inspect_case(case, self.src)
        self.assertEqual(index["language"], "zh")
        plan = intake.starter(case, index)
        self.assertEqual(plan["opening"]["credit"], "学术报告")
        self.assertEqual(plan["sections"][0]["support"]["attribution"], "原论文")
        self.write("task.md", "请用英文讲解这篇论文，演示时长为 2 分钟。")
        resolved = intake.resolve_plan(self.job, self.src)
        self.assertEqual(resolved["language"], "en")
        self.assertEqual(intake.inspect_case(dict(case, language="zh"), self.src)["language"], "zh")
        self.assertEqual(intake.starter(case, intake.inspect_case(case, self.src))["talk_seconds"], 120)

    def test_structured_text_and_tex_preserve_auditable_pages(self):
        self.write("data.csv", 'group,value\n"Active, field",3.5\nControl,2.4\n')
        self.write("source.tsv", "group\tvalue\nWest\t12.1\n")
        self.write("record.json", json.dumps([{"sample": "A1", "reading": 4.5}]))
        self.write("case.json", "{}")
        self.write("paper.tex", r"\begin{document}First \textbf{result}: 91\%.\newpage " +
                   r"\caption{Field \emph{measurements}} \end{document}")
        before = talk.seal_source(self.src)
        data = intake.inspect_case({}, self.src)
        by_name = {row["file"]:row["pages"] for row in data["papers"]}
        self.assertEqual(set(by_name), {"source.tsv", "data.csv", "record.json", "paper.tex"})
        self.assertIn("Active, field\t3.5", by_name["data.csv"][0]["text"])
        self.assertIn("West\t12.1", by_name["source.tsv"][0]["text"])
        self.assertIn('"reading": 4.5', by_name["record.json"][0]["text"])
        self.assertIn("First result: 91%.", by_name["paper.tex"][0]["text"])
        self.assertEqual(by_name["paper.tex"][1]["captions"], ["Field measurements"])
        for name, pages in by_name.items():
            for row in pages:
                self.assertEqual(trace.page_text(self.src/name, row["page"]), row["text"])
        self.assertEqual(talk.seal_source(self.src), before)

    @unittest.skipUnless(trace.Image, "Pillow unavailable")
    def test_independent_images_keep_pixels_and_original_input(self):
        picture = trace.Image.new("RGB", (200,120), "white")
        picture.paste((30,50,80), (40,30,110,80))
        self.write("study.txt", "Measurements were repeated.")
        for ext in ("png","jpg","jpeg"):
            picture.save(self.src/("sample."+ext))
        before = talk.seal_source(self.src)
        index = intake.inspect_case(dict(paper="study.txt"), self.src)
        self.assertEqual(len(index["illustrations"]), 3)
        for row in index["illustrations"]:
            target = self.root/(row["file"]+".png")
            self.assertEqual(row["pages"][0]["figure_candidates"][0]["width"], 200)
            result = trace.capture_figure(self.src/row["file"], target, region=[.1,.1,.9,.9])
            self.assertFalse(result["resampled"])
            self.assertEqual((result["width"], result["height"]), (160,96))
            with trace.Image.open(target) as saved:
                self.assertEqual(saved.size, (160,96))
        self.assertEqual(before, talk.seal_source(self.src))

    @unittest.skipUnless(trace.pdf_engine and trace.Image, "PyMuPDF and Pillow required")
    def test_multicolumn_pdf_raster_vector_and_rotation(self):
        pdf = self.src/"paper.pdf"
        pic = BytesIO()
        image = trace.Image.new("RGB", (120,80), "white")
        image.paste((10,80,60), (25,12,111,72))
        image.save(pic, format="PNG")
        with trace.pdf_engine.open() as doc:
            page = doc.new_page(width=600, height=440)
            for x, y, text in [(330,35,"Right first"), (30,35,"Left first"), (330,65,"Right last"), (30,65,"Left last")]:
                page.insert_text((x,y), text)
            page.draw_rect((30,100,260,290), width=2)
            page.draw_line((48,240), (227,126), width=3)
            page.insert_image((330,100,565,290), stream=pic.getvalue())
            page.insert_text((30,312), "Fig. 1. Vector trace")
            page.insert_text((330,312), "Fig. 2. Raster trace")
            page.set_rotation(90)
            doc.new_page(width=300, height=250).insert_text((40,120), "E = mc^2    (4)")
            doc.save(str(pdf))
        index = intake.inspect_case({}, self.src)
        data = index["papers"][0]["pages"][0]
        math = index["papers"][0]["pages"][1]["figure_candidates"][0]
        self.assertEqual((math["kind"], math["caption"]), ("equation", "(4)"))
        self.assertEqual(trace.capture_figure(pdf, self.root/"math.png", page=2,
                                              region=math["region"])["dpi"], 300)
        self.assertLess(data["text"].index("Left last"), data["text"].index("Right first"))
        self.assertEqual(data["text"], trace.page_text(pdf, 1))
        self.assertEqual({row["caption"] for row in data["figure_candidates"]},
                         {"Fig. 1. Vector trace", "Fig. 2. Raster trace"})
        for i, candidate in enumerate(data["figure_candidates"]):
            region = candidate["region"]
            self.assertTrue(all(0 <= n <= 1 for n in region))
            self.assertIn(json.dumps(region), intake.digest_markdown(index))
            crop = trace.capture_figure(pdf, self.root/f"crop-{i}.png", region=region)
            self.assertEqual(crop["dpi"], 300)

    @unittest.skipUnless(trace.pdf_engine, "PyMuPDF unavailable")
    def test_corrupt_encrypted_blank_and_nonuniform_scans_are_distinguished(self):
        self.write("a.pdf", "corrupt")
        self.write("bad.json", "{")
        self.write("damaged-template.pptx", "not a deck")
        self.write("useful.md", "Available evidence.")
        with trace.pdf_engine.open() as doc:
            doc.new_page()
            doc.new_page().draw_rect((35,50,180,90), color=(0,0,0), fill=(0,0,0))
            doc.new_page().insert_text((35,80), "Readable results.")
            doc.save(str(self.src/"scans.pdf"))
            doc.save(str(self.src/"locked.pdf"), encryption=trace.pdf_engine.PDF_ENCRYPT_AES_256,
                     user_pw="test", owner_pw="owner")
        job = intake.discover_design(dict(case_id="review-117"), self.src)
        index = intake.inspect_case(job, self.src)
        self.assertIn("template", job)
        self.assertNotIn("template", intake.starter(job, index))
        self.assertTrue(any("damaged-template.pptx" in warning for warning in index["warnings"]))
        pages = {r["file"]:r["pages"] for r in index["papers"]}
        self.assertIn("Available evidence.", pages["useful.md"][0]["text"])
        self.assertIn("Readable results.", pages["scans.pdf"][2]["text"])
        warnings = "\n".join(index["warnings"])
        for reason in ("a.pdf page 1", "bad.json page 1", "locked.pdf page 1: Encrypted",
                       "scans.pdf page 1: Blank", "scans.pdf page 2: No extractable text"):
            self.assertIn(reason, warnings)
        self.assertNotIn("scans.pdf page 2: Blank", warnings)

    @unittest.skipUnless(talk.Presentation, "python-pptx unavailable")
    def test_layout_order_master_header_footer_and_theme_mapping(self):
        template = self.src/"native.pptx"
        ppt = talk.Presentation()
        ppt.save(str(template))
        with ZipFile(template) as book:
            store = {name:book.read(name) for name in book.namelist()}
        part = "ppt/slideMasters/slideMaster1.xml"
        master = ET.fromstring(store[part])
        surface = master.find("./{*}cSld/{*}bg")
        surface.clear()
        reference = ET.SubElement(surface, intake.P+"bgRef", idx="1002")
        ET.SubElement(reference, intake.A+"schemeClr", val="bg1")
        fills = intake.theme_fills(ET.fromstring(store["ppt/theme/theme1.xml"]))
        palette = {"_theme_fills":fills, "bg1":"FFFFFF", "lt1":"FFFFFF"}
        self.assertIsNone(intake.background_color(master, palette))
        reference.set("idx", "1001")
        self.assertEqual(intake.background_color(master, palette), "FFFFFF")
        surface.clear()
        props = ET.SubElement(surface, intake.P+"bgPr")
        solid = ET.SubElement(props, intake.A+"solidFill")
        ET.SubElement(solid, intake.A+"schemeClr", val="bg1")
        master.find("./{*}clrMap").set("bg1", "dk1")
        tree = master.find("./{*}cSld/{*}spTree")
        for y in (0, .91):
            shape = ET.SubElement(tree, intake.P+"sp")
            xfrm = ET.SubElement(ET.SubElement(shape, intake.P+"spPr"), intake.A+"xfrm")
            ET.SubElement(xfrm, intake.A+"off", x="0", y=str(round(y*ppt.slide_height)))
            ET.SubElement(xfrm, intake.A+"ext", cx=str(ppt.slide_width), cy=str(round(.09*ppt.slide_height)))
        store[part] = ET.tostring(master)
        with ZipFile(template, "w") as book:
            for name, data in store.items():
                book.writestr(name, data)
        before = trace.digest(template)
        summary = intake.inspect_template(template)
        self.assertTrue(summary["dark_background"])
        self.assertEqual(summary["cover_layout"], 0)
        self.assertEqual(summary["content_layout"], 1)
        self.assertGreater(summary["safe_region"][1], .09)
        self.assertLess(summary["safe_region"][3], .91)
        self.assertEqual(summary["layout_info"][1]["part"], "ppt/slideLayouts/slideLayout2.xml")
        self.assertEqual(before, trace.digest(template))


if __name__ == "__main__":
    unittest.main()
