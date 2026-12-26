"""Verify full-deck migration from actual native slides and an independently reopened archive."""
import sys
sys.dont_write_bytecode = True

import argparse
import io
import unittest
from pathlib import Path
from unittest.mock import patch

if __package__:
    from .fixture_workspace import workspace
else:
    from fixture_workspace import workspace

LIB = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(LIB))
try:
    import fit_master as fit
    import fit_room as room
    import master_map
    import migration
    import review
    import slide_metrology as meter
finally:
    sys.path.pop(0)

try:
    from pptx import Presentation
    from pptx.chart.data import ChartData
    from pptx.dml.color import RGBColor
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.util import Pt
except ImportError:
    Presentation = None


def backdrop(holder, rgb):
    fill = holder.background.fill
    fill.solid()
    fill.fore_color.rgb = RGBColor.from_string(rgb)


class WholeDeck(unittest.TestCase):
    def setUp(self):
        home = workspace(self)
        self.raw, self.work, self.out = (home / name for name in ("input", "work", "output"))
        self.raw.mkdir()
        self.work.mkdir()
        self.options = argparse.Namespace(inbox=self.raw, bench=self.work, release=self.out, worksheet=None)
        self.design = self.raw / "seminar-template.pptx"
        self.prior = self.raw / "draft.pptx"
        self.case = {"case_id": "archive-1289", "template": self.design.name, "starting_deck": self.prior.name}
        (self.raw / "task.md").write_bytes(b"Move the complete prior talk to the target design.")
        if Presentation is None:
            return
        target = Presentation()
        target.slide_width = Pt(960)
        for layout in target.slide_layouts:
            backdrop(layout, "101521")
        sample = target.slides.add_slide(target.slide_layouts[5])
        sample.shapes.title.text = "Template sample content"
        target.save(str(self.design))
        draft = Presentation()
        cover = draft.slides.add_slide(draft.slide_layouts[0])
        cover.shapes.title.text = "Archived observations"
        cover.shapes.title.text_frame.paragraphs[0].runs[0].font.color.rgb = RGBColor.from_string("101521")
        cover.placeholders[1].text = "Recorded measurements"
        backdrop(cover, "FFFFFF")
        table_page = draft.slides.add_slide(draft.slide_layouts[5])
        table_page.shapes.title.text = "Recorded values"
        table = table_page.shapes.add_table(3, 2, Pt(40), Pt(130), Pt(410), Pt(180)).table
        table.cell(0, 0).merge(table.cell(0, 1))
        table.cell(0, 0).text = "Titer (g/L)"
        for i, pair in enumerate((("Early", "3.2"), ("Late", "7.4")), 1):
            for j, value in enumerate(pair):
                table.cell(i, j).text = value
        chart_page = draft.slides.add_slide(draft.slide_layouts[5])
        chart_page.shapes.title.text = "Native chart"
        data = ChartData()
        data.categories = ["Early", "Late"]
        data.add_series("Change", [-1.2, 3.0])
        chart_page.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Pt(55), Pt(130), Pt(400), Pt(210), data)
        if fit.Image:
            picture_page = draft.slides.add_slide(draft.slide_layouts[1])
            picture_page.shapes.title.text = "Reference image"
            stream = io.BytesIO()
            fit.Image.new("RGB", (124, 88), "#3A9B8B").save(stream, format="PNG")
            picture = picture_page.shapes.add_picture(stream, Pt(72), Pt(150), Pt(360), Pt(198))
            picture.crop_top = .10
        for i, page in enumerate(draft.slides, 1):
            page.notes_slide.notes_text_frame.text = f"Archive note for page {i}."
        draft.save(str(self.prior))

    def test_whole_deck_uses_design_and_preserves_native_content(self):
        if Presentation is None:
            return self.assertIsNone(fit.Presentation)
        room.store(self.raw / "case.json", self.case)
        before = room.inventory(self.raw)
        with patch.object(meter, "pdf_engine", None):
            code = room.execute(self.options, fit.adapt)
        record = room.read(self.out / "result.json")
        self.assertEqual(code, 0, record.get("uncertainty"))
        self.assertEqual(before, room.inventory(self.raw))
        self.assertEqual(record["status"], "completed")
        plan = room.read(self.out / "fit_audit.json")
        pages = plan["pages"]
        src = Presentation(str(self.prior))
        saved = self.out / record["deck"]
        dest = Presentation(str(saved))
        self.assertEqual(len(dest.slides), len(src.slides))
        self.assertEqual([p.shapes.title.text for p in dest.slides], [p.shapes.title.text for p in src.slides])
        self.assertEqual(dest.slides[0].slide_layout._element.get("type"), "title")
        self.assertEqual([b["role"] for b in pages[0]["slot_matches"]], ["ctrTitle", "subTitle"])
        self.assertTrue(all(test["ratio"] >= 4.5 for page in pages for test in page["contrasts"]))
        self.assertTrue(any(test["changed"] for test in pages[0]["contrasts"]))
        self.assertIsNone(dest.slides[0]._element.find(migration.P + "cSld/" + migration.P + "bg"))
        self.assertTrue(next(s for s in dest.slides[1].shapes if s.has_table).table.cell(0, 0).is_merge_origin)
        self.assertEqual(list(next(s for s in dest.slides[2].shapes if s.has_chart).chart.series[0].values),
                         [-1.2, 3.0])
        raw, final = migration.contents(self.prior), migration.contents(saved)
        for page, (old, new) in enumerate(zip(src.slides, dest.slides), 1):
            self.assertEqual(new.notes_slide.notes_text_frame.text, f"Archive note for page {page}.")
            self.assertEqual(migration.payloads(raw, str(old.part.partname).lstrip("/")),
                             migration.payloads(final, str(new.part.partname).lstrip("/")))
            migration.validate_placeholders(new)
        self.assertTrue(any(name.endswith(".xlsx") for name in final))
        if fit.Image:
            self.assertEqual(dest.slides[3].slide_layout._element.get("type"), "picTx")
            self.assertEqual(len(dest.slides[3].placeholders), 1)
            self.assertAlmostEqual(next(s for s in dest.slides[3].shapes if hasattr(s, "image")).crop_top, .10)
        self.assertEqual(master_map.probe(self.design)["hashes"], master_map.probe(saved)["hashes"])
        self.assertTrue(review.review(self.options)["object_hashes_verified"])

    def test_empty_plan_and_partial_overrides_cover_every_page(self):
        if Presentation is None:
            return self.assertIsNone(fit.Presentation)
        draft = Presentation(str(self.prior))
        target = Presentation(str(self.design))
        expected = list(range(1, len(draft.slides) + 1))
        for value in (None, [], {}, "", "   "):
            specs = migration.page_specs(dict(self.case, slides=value), draft, target)
            self.assertEqual([s["page"] for s in specs], expected)
            self.assertTrue(all(s["mode"] == "keep" for s in specs))
        entry = {"page": 2, "mode": "edit", "layout_index": 5, "updates": {"title": "Archive"},
                 "evidence": {"source": "study.txt", "quote": "Archive"}}
        specs = migration.page_specs(dict(self.case, slides=[entry]), draft, target)
        self.assertEqual([s["page"] for s in specs], expected)
        self.assertEqual(specs[1]["evidence"], entry["evidence"])
        self.assertEqual(specs[1]["layout_index"], 5)
        self.assertTrue(all(s["mode"] == "keep" for s in specs if s["page"] != 2))


if __name__ == "__main__":
    unittest.main()
