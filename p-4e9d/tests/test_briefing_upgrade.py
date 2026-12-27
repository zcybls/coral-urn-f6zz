"""Cross-module checks for the three CLI phases and the editable slide layer."""
import argparse
import contextlib
from copy import deepcopy
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch
from zipfile import ZipFile

if __package__:
    from .fixture_workspace import workspace
else:
    from fixture_workspace import workspace

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "demo")]
try:
    import assemble_briefing as talk
    import source_trace as trace
    import talk_proof as proof
    from guardrail_probes import decorated_template
    from smoke_demo import example
finally:
    del sys.path[:2]


class BriefingUpgrade(unittest.TestCase):
    def setUp(self):
        self.root = workspace(self)
        self.src, self.work, self.out = (self.root / k for k in ("source", "work", "release"))
        self.src.mkdir()
        self.work.mkdir()
        self.args = argparse.Namespace(inbox=self.src, bench=self.work, release=self.out, plan="talk.json")
        self.job = example()
        self.page = self.job["sections"][0]
        self.paper = self.src / "paper.txt"
        self.paper.write_text("Background.\f" + self.page["support"]["quote"], encoding="utf-8")

    def build(self):
        case = {k: v for k, v in self.job.items() if k in ("case_id", "output_contract", "constraints")}
        plan = {k: v for k, v in self.job.items() if k not in case}
        talk.output_text(self.src / "case.json", case)
        talk.output_text(self.work / "talk.json", plan)
        before = talk.seal_source(self.src)
        with patch.object(proof, "_office_pdf", side_effect=RuntimeError("LibreOffice is unavailable")):
            code = talk.run_talk(self.args)
        result = talk.load_spec(self.out / "result.json")
        self.assertEqual(code, 0, result.get("uncertainty"))
        self.assertEqual(talk.seal_source(self.src), before)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(talk.verify_release(self.args), 0)
        return result

    def test_distinct_cue_explains_a_long_metric_and_rejects_reading_bullets(self):
        metric = "External quantum efficiency"
        self.assertTrue(talk.distinct_cue(metric + " describes how many incident photons generate carriers.", [metric]))
        self.assertTrue(talk.distinct_cue("光电转换效率描述了入射能量中转化为电能的比例。", ["光电转换效率"]))
        self.assertFalse(talk.distinct_cue("F07 declined and F08 rose above the reference.", self.page["beats"]))
        self.page["speech"] = ". ".join([self.page["assertion"], *self.page["beats"]]) + "."
        with self.assertRaisesRegex(ValueError, "repeat"):
            talk.plan_talk(self.job, self.src, self.work, warnings=[])

    def test_identifier_in_chinese_or_cover_speech_is_blocked(self):
        for field in ("credit", "speech"):
            job = deepcopy(self.job)
            job["opening"][field] = "项目" + job["case_id"] + "汇报"
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "internal identifier"):
                talk.plan_talk(job, self.src, self.work)
        self.assertFalse(talk.on_cover("A", ["Academic assay"]))

    @unittest.skipUnless(talk.Presentation, "python-pptx unavailable")
    def test_annotations_optional_task_and_dark_default_cover(self):
        for obj in (self.job, self.job["opening"], self.page, self.page["speech"], self.page["plot"],
                    self.page["support"], self.page["computed"]):
            obj["_comment"] = {"notes": ["review", 3]}
        self.page["beats"] += ["Direction: compare signs; keep batches separate", "Trace both readings to the source"]
        self.page["speech"]["explain"] = "Consider C, m, s, t and A. Check Fig. 1. Now compare the signed readings."
        result = self.build()
        deck = talk.Presentation(str(self.out / result["deck"]))
        self.assertEqual(talk.template_surface(deck.slides[0]), talk.NAVY)
        self.assertGreaterEqual(talk.audit_contrast(deck)["minimum"], 4.5)
        self.assertNotIn("_comment", deck.slides[1].notes_slide.notes_text_frame.text)
        self.assertEqual(len([s for s in deck.slides[1].shapes if s.name.startswith("Observation ")]), 4)

    @unittest.skipUnless(talk.Presentation, "python-pptx unavailable")
    def test_advisory_brief_cannot_change_contract_or_force_free_text_numbers(self):
        (self.src / "task.md").write_text("最多 1 页，汇报时长 3 分钟。输出文件名：讲演.pptx", encoding="utf-8")
        self.job["output_contract"] = {"required_files": ["actual/deck.pptx"]}
        self.job["opening"]["speech"] = "先明确对比指标。再介绍数据来源。最后看变化方向。"
        self.page["speech"] = "对照零线观察读数。证据只涵盖本次比较。最后说明适用条件。"
        self.page["plot"]["legend"] = "滴度变化"
        result = self.build()
        self.assertEqual((result["deck"], result["duration"], result["page_count"]), ("actual/deck.pptx", 60, 2))
        review = talk.load_spec(self.out / "talk_review.json")
        self.assertEqual(review["plan"]["brief_constraints"]["max_slides"], 1)
        self.assertEqual(review["plan"]["language"], "zh")
        notes = (self.out / result["notes"]).read_text(encoding="utf-8")
        for word in ("解读", "适用边界", "过渡衔接", "来源", "时长", "第 2 页"):
            self.assertIn(word, notes)
        for word in ("Time budget", "Interpretation", "Boundary", "Transition", "Source —"):
            self.assertNotIn(word, notes)

    @unittest.skipUnless(talk.Presentation, "python-pptx unavailable")
    def test_chinese_badges_and_paraphrase_label(self):
        rows = [("prior", "Chen et al. reported a stable baseline.", "Chen et al. 报道了稳定的基线"),
                ("schematic", "进样经过检测到达记录。", "示意流程包含三个环节"),
                ("excerpt", "该研究比较了光学涂层的反射强度。", "研究关注反射强度"),
                ("measured", "The samples differed in mass.", "样品质量存在差异")]
        self.job.update(language="zh", sections=[], constraints=dict(slide_count=5, duration_seconds=90))
        self.paper.write_text("\f".join(s for _, s, _ in rows), encoding="utf-8")
        for i, (kind, quote, assertion) in enumerate(rows, 1):
            sec = dict(assertion=assertion, beats=["论文所述条件下的观察"],
                       speech=f"请留意第 {i} 项证据所适用的条件。",
                       support=dict(kind=kind, file=self.paper.name, page=i, quote=quote))
            if i == 1:
                sec["support"]["attribution"] = "Chen et al."
            if i == 2:
                sec["diagram"] = ["进样", "检测", "记录"]
            if i == 3:
                del sec["support"]["quote"]
                sec["support"]["summary"] = "研究比较光学涂层的反射强度。"
            self.job["sections"].append(sec)
        result = self.build()
        saved = talk.Presentation(str(self.out / result["deck"]))
        for i, (kind, _, _) in enumerate(rows, 1):
            text = " ".join(s.text for s in saved.slides[i].shapes if s.has_text_frame)
            self.assertIn(talk.ZH_BADGES[kind], text)
            self.assertNotIn("Source paper", text)
            self.assertIn(f"第 {i} 页", text)
            if i == 3:
                self.assertIn("摘要 — ", text)

    @unittest.skipUnless(talk.Presentation and trace.Image, "Pillow and python-pptx required")
    def test_standalone_png_separate_from_the_cited_text(self):
        from PIL import ImageDraw
        image = trace.Image.new("RGB", (360, 200), "white")
        ImageDraw.Draw(image).line((12, 160, 340, 22), fill="navy", width=5)
        pic = self.src / "signal.png"
        image.save(pic)
        del self.page["plot"]
        self.page["illustration"] = {"file": "signal.png", "region": [.02, .05, .98, .95]}
        result = self.build()
        record = talk.load_spec(self.out / result["evidence"])["pages"][0]
        self.assertEqual(record["file"], "paper.txt")
        self.assertEqual(record["image"]["source_sha256"], talk.hash_content(pic))
        self.assertEqual(record["image"]["method"], "standalone image")
        self.assertFalse(record["image"]["resampled"])

    @unittest.skipUnless(talk.Presentation, "python-pptx unavailable")
    def test_gradient_template_is_inherited_and_content_avoids_decorations(self):
        template = self.src / "designed.pptx"
        decorated_template(template)
        self.job["template"] = template.name
        with patch.object(talk.LecturePage, "fill_surface", side_effect=AssertionError("covered the master")):
            result = self.build()
        ppt = talk.Presentation(str(self.out / result["deck"]))
        design = talk.inspect_template(template)
        for i, slide in enumerate(ppt.slides):
            self.assertIsNone(slide._element.find("./{*}cSld/{*}bg"))
            slot = design["cover_layout" if i == 0 else "content_layout"]
            x0, y0, x1, y1 = design["layout_info"][slot]["safe_region"]
            for shape in slide.shapes:
                self.assertGreaterEqual(shape.top + 1, y0 * ppt.slide_height)
                self.assertLessEqual(shape.top + shape.height, y1 * ppt.slide_height + 1)
                self.assertGreaterEqual(shape.left + 1, x0 * ppt.slide_width)
                self.assertLessEqual(shape.left + shape.width, x1 * ppt.slide_width + 1)
        with ZipFile(template) as source, ZipFile(self.out / result["deck"]) as target:
            self.assertEqual(talk.frozen_parts(source), talk.frozen_parts(target))

    @unittest.skipUnless(talk.Presentation and trace.Image, "Pillow and python-pptx required")
    def test_explicit_image_fill_keeps_its_relationship(self):
        pic = self.src / "texture.png"
        trace.Image.new("RGB", (120, 80), "teal").save(pic)
        sample = talk.Presentation()
        page = sample.slides.add_slide(sample.slide_layouts[6])
        _, rid = page.part.get_or_add_image_part(str(pic))
        bg = talk.OxmlElement("p:bg")
        props = talk.OxmlElement("p:bgPr")
        fill = talk.OxmlElement("a:blipFill")
        blip = talk.OxmlElement("a:blip")
        rel = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed"
        blip.set(rel, rid)
        fill.append(blip)
        stretch = talk.OxmlElement("a:stretch")
        stretch.append(talk.OxmlElement("a:fillRect"))
        fill.append(stretch)
        props.append(fill)
        bg.append(props)
        page._element.find("./{*}cSld").insert(0, bg)
        self.job["template"] = "image-theme.pptx"
        sample.save(str(self.src / self.job["template"]))
        result = self.build()
        ppt = talk.Presentation(str(self.out / result["deck"]))
        for slide in ppt.slides:
            rid = slide._element.find("./{*}cSld/{*}bg//{*}blip").get(rel)
            self.assertEqual(slide.part.rels[rid].target_part.blob, pic.read_bytes())
            self.assertTrue(any(shape.name.startswith("Reading panel") for shape in slide.shapes))

    @unittest.skipUnless(talk.Presentation and (trace.Image or trace.pdf_engine), "PNG backend unavailable")
    def test_restricted_png_previews_and_audits_match(self):
        pngs = ["wireframe-page-001.png", "wireframe-page-002.png"]
        self.job["output_contract"] = dict(allowed_files=["result.json", "talk.pptx", *pngs],
                                           required_files=pngs, required=["previews"])
        result = self.build()
        self.assertEqual(result["previews"], pngs)
        self.assertEqual(result["png_previews"], pngs)
        private = self.work / "evidence"
        self.assertEqual(len(list(private.glob("*.svg"))), 2)
        validation = talk.load_spec(private / "validation.json")
        review = talk.load_spec(private / "talk_review.json")
        for key in ("repair_plan", "pacing_audit", "storyline_audit"):
            self.assertEqual(validation[key], review[key])
        self.assertEqual(review["pacing_audit"]["budget_seconds"], 60)
        self.assertEqual({p["page"] for p in review["repair_plan"]}, {1, 2})

    def test_page_numbers_cannot_supply_missing_computation_operands(self):
        with self.assertRaisesRegex(ValueError, "wrong category"):
            trace.check_bindings("新方法→85%；传统热解→70%。", ["新方法为 70%"])
        for label in ("Fig. 1", "Table 1", "Slide 1", "p. 1", "experiment 1", "1 group"):
            quote = f"See {label}. Active reached 80%."
            with self.subTest(label=label), self.assertRaisesRegex(ValueError, "operand missing"):
                trace.computed_claims(dict(computed=dict(formula="80 - 1", value=79,
                                      unit="percentage points")), {}, quote)
            with self.subTest(label=label), self.assertRaisesRegex(ValueError, "numeric"):
                trace.require_measurements("Control measured 1%.", quote, "Claim")

    def test_bilingual_matrix_survives_plan_build_and_verification(self):
        if talk.Presentation is None:
            self.skipTest("python-pptx unavailable")
        self.job["language"] = "zh"
        quote = "Control: F07 12 g/L and F08 14 g/L. Active: F07 16 g/L and F08 19 g/L."
        self.paper.write_text("Methods.\f" + quote, encoding="utf-8")
        self.page["support"]["quote"] = quote
        del self.page["computed"]
        self.page.update(assertion="处理组与对照组的差异随菌株而变", beats=["两组均以质量浓度报告"],
                         speech="沿两个菌株标签分别读数。比较限于所列两组。接下来讨论差异的可能来源。")
        self.page["plot"] = dict(type="bar", categories=["F07", "F08"], unit="g/L", legend="滴度",
                                 series=[dict(name="对照组", values=[12, 14]), dict(legend="处理组", values=[16, 19])])
        swapped = deepcopy(self.page)
        swapped["plot"]["series"][1]["values"].reverse()
        with self.assertRaisesRegex(ValueError, "category"):
            trace.check_evidence(self.src, swapped)
        result = self.build()
        self.assertTrue(result["chart_checks"][0]["worksheet_equal"])
        self.assertEqual(result["chart_checks"][0]["type"], "bar")

    def test_cli_plan_check_runs_without_site_packages(self):
        talk.output_text(self.src / "case.json", self.job)
        cmd = [sys.executable, "-B", "-S", str(ROOT / "scripts" / "assemble_briefing.py"),
               "--inbox", str(self.src), "--bench", str(self.work), "--release", str(self.out)]
        run = subprocess.run(cmd, capture_output=True, timeout=15)
        self.assertEqual(run.returncode, 2, run.stderr)
        result = talk.load_spec(self.out / "result.json")
        self.assertEqual(result["render_mode"], "evidence_only")
        verified = subprocess.run(cmd + ["--verify"], capture_output=True, timeout=15)
        self.assertEqual(verified.returncode, 2)
        self.assertEqual(json.loads(verified.stdout)["render_mode"], "evidence_only")


if __name__ == "__main__":
    unittest.main()
