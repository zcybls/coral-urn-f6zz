import sys; sys.dont_write_bytecode = True

import argparse
import contextlib
import io
import json
from pathlib import Path
import shutil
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
    import revise_slides as revision
    import revision_room as room
    import slide_pixels as pixels
except ImportError:
    raise
finally:
    sys.path.pop(0)


class RevisionCycle(unittest.TestCase):
    def test_installed_package_identity_and_entry(self):
        package = LIB.parent
        guide = (package / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("\nname: ferment-slide-patch\n", guide)
        self.assertIn('python3 -B "$SKILL_ROOT/scripts/revise_slides.py"', guide)
        self.assertEqual(Path(revision.__file__).resolve(), LIB / "revise_slides.py")

    def setUp(self):
        space = workspace(self)
        root = space.resolve()
        self.source, self.work, self.output = (root / s for s in ("source", "work", "release"))
        self.source.mkdir()
        self.work.mkdir()
        self.args = argparse.Namespace(inbox=self.source, bench=self.work, release=self.output, plan=None)
        (self.source / "task.md").write_bytes(b"Present the F07 titer and preserve the OD600 control.")
        self.base = {"case_id": "vessel-016", "master": "theme.pptx", "pages": [
            {"heading": "Titer by strain", "citation": "Fermentation register",
             "table": [["Strain", "Titer (g/L)"], ["F07", "8.2"], ["F08", "7.6"]],
             "columns": {"groups": ["F07", "F08"], "readings": [8.2, 7.6], "quantity": "Titer (g/L)"}},
            {"heading": "Reference OD600", "remarks": ["Optical density 0.75"],
             "speaker": "Retain the calibration reading."}]}
        self.change = {"case_id": "vessel-017", "starting": "starting.pptx", "edits": [
            {"action": "replace", "page": 1, "shape": "Heading", "old": "Titer", "new": "Final titer"},
            {"action": "reading", "page": 1, "table": "Readings", "chart": "Assay",
             "row": 2, "column": 2, "series": 1, "point": 1, "old": 8.2, "new": 9.1}],
            "output_contract": {"required": ["product", "case_id", "status", "uncertainty"],
                                "expected_files": ["versions/v2/slides.pptx", "reproduce.sh"]},
            "result_keys": {"product": "deck"}}
        if revision.Presentation:
            template = revision.Presentation()
            template.save(str(self.source / "theme.pptx"))
            revision.generate(self.base, self.source / "theme.pptx", self.source / "starting.pptx")

    def execute(self, job):
        room.publish(self.source / "case.json", job)
        before = room.inventory(self.source)
        with contextlib.redirect_stderr(io.StringIO()):
            code = room.transact(self.args, revision.run_pipeline, revision.check_delivery)
        result = room.parse(self.output / "result.json")
        self.assertEqual(before, room.inventory(self.source))
        self.assertEqual(code, 0 if result["status"] == "completed" else 2)
        return result

    def test_read_only_utf16_case_and_supplemental_plan(self):
        case = self.source / "case.json"
        task = self.source / "task.md"
        case.write_bytes(json.dumps({"case_id": "\u53d1\u9175\u590d\u6838"}, ensure_ascii=False).encode("utf-16"))
        task.write_bytes("\u6838\u5bf9\u83cc\u682a\u6ef4\u5ea6\u548c\u5355\u4f4d\u3002".encode("utf-16"))
        self.args.plan = "edits.json"
        plan = {"starting": "starting.pptx", "page_order": [2]}
        (self.work / self.args.plan).write_bytes(json.dumps(plan).encode("utf-16"))
        before = room.inventory(self.source)
        case.chmod(0o444)
        task.chmod(0o444)
        try:
            with patch.object(pixels, "pdf", None), contextlib.redirect_stderr(io.StringIO()):
                room.transact(self.args, revision.run_pipeline, revision.check_delivery)
        finally:
            case.chmod(0o644)
            task.chmod(0o644)
        self.assertEqual(before, room.inventory(self.source))
        result = room.parse(self.output / "result.json")
        self.assertEqual(result["case_id"], "\u53d1\u9175\u590d\u6838")
        self.assertEqual(result["status"], "completed" if revision.Presentation else "partial", result)
        if revision.Presentation is None:
            self.assertIn("attachment", str(result["uncertainty"]))
            return
        self.assertEqual(result["source_pages"], [2], result)
        original = revision.read_archive(self.source / "starting.pptx")
        saved = revision.read_archive(self.output / "revised.pptx")
        self.assertEqual(revision.page_names(saved), ["ppt/slides/slide2.xml"])
        self.assertEqual(saved["ppt/slides/slide2.xml"], original["ppt/slides/slide2.xml"])
        self.assertFalse(any(k.startswith(("ppt/charts/", "ppt/embeddings/")) for k in saved))
        self.assertEqual(revision.protected_design(saved), revision.protected_design(original))
        self.assertEqual(len(revision.Presentation(str(self.output / "revised.pptx")).slides), 1)

    def test_order_after_unqualified_text_edit(self):
        job = {"case_id": "order-F07", "starting": "starting.pptx", "page_order": [2, 1],
               "edits": [{"page": 1, "action": "replace", "old": "Titer by strain",
                          "new": "Reviewed yield"}]}
        result = self.execute(job)
        if revision.Presentation is None:
            self.assertIn("attachment", str(result["uncertainty"]))
            return
        self.assertEqual(result["revised_pages"], [2], result)
        self.assertEqual(result["source_pages"], [2, 1])
        pages = room.parse(self.output / "content_map.json")["slides"]
        self.assertEqual([p["source_page"] for p in pages], [2, 1])
        deck = revision.Presentation(str(self.output / "revised.pptx"))
        self.assertIn("Reviewed yield", [s.text for s in deck.slides[1].shapes if s.has_text_frame])
        if result["renderer"]:
            self.assertEqual(result["status"], "completed", result)

    def test_bad_render_restores_original_and_keeps_the_attempt(self):
        job = {"case_id": "F07", "starting": "starting.pptx", "edits": self.change["edits"][:1]}
        failed = {"renderer": "comparison", "issues": ["Unexpected blank page"], "pages": []}
        with patch.object(revision, "visual_delta", return_value=failed):
            result = self.execute(job)
        self.assertEqual(result["status"], "partial")
        if revision.Presentation is None:
            self.assertIn("attachment", str(result["uncertainty"]))
            return
        self.assertTrue(result["rolled_back"], result)
        saved = (self.output / "revised.pptx").read_bytes()
        self.assertEqual(saved, (self.source / "starting.pptx").read_bytes())
        self.assertNotEqual(saved, (self.output / "versions/v1/slides.pptx").read_bytes())
        self.assertTrue(all(p["equal"] for p in room.parse(self.output / "slide_diff.json")["slides"]))

    def test_surgical_release_and_live_diff(self):
        result = self.execute(self.change)
        if not revision.Presentation:
            self.assertIn("attachment", str(result["uncertainty"]))
            return
        self.assertEqual(result["product"], "revised.pptx", result)
        audit = room.parse(self.output / "slide_diff.json")
        self.assertEqual([item["protected"] for item in audit["slides"]], [False, True])
        self.assertEqual([item["equal"] for item in audit["slides"]], [False, True])
        if pixels.pdf and pixels.Image and (shutil.which("soffice") or shutil.which("libreoffice")):
            self.assertEqual(result["status"], "completed", result)
            pages = audit["visuals"]["pages"]
            self.assertGreater(pages[0]["changed_pixels"], 0)
            self.assertEqual(pages[1]["changed_pixels"], 0)
            self.assertTrue((self.output / "visuals" / pages[0]["delta"]).is_file())
        for file in ("change_log.md", "content_map.json", "reproduce.sh", "replay.json"):
            self.assertTrue((self.output / file).is_file())
        store = self.output / "versions"
        self.assertEqual({p.name for p in store.iterdir()}, {"v0", "v1", "v2"})
        self.assertEqual(room.hashed(store / "v0/slides.pptx"), room.hashed(self.source / "starting.pptx"))
        self.assertEqual(room.hashed(store / "v2/slides.pptx"), room.hashed(self.output / "revised.pptx"))
        chart = room.parse(self.output / "content_map.json")["revisions"][1]["chart_audit"][0]
        self.assertTrue(chart["synchronized"])
        self.assertEqual(chart["value"], "9.1")
        page = revision.Presentation(str(self.output / "revised.pptx")).slides[0]
        self.assertEqual(next(s for s in page.shapes if s.has_table).table.cell(1, 1).text, "9.1")
        self.assertEqual(next(s for s in page.shapes if s.has_chart).chart.series[0].values[0], 9.1)
        self.assertIn("Final titer by strain", [s.text for s in page.shapes if s.has_text_frame])

    def test_build_without_renderer_preserves_design(self):
        with patch.object(pixels, "pdf", None):
            result = self.execute(self.base)
        self.assertEqual(result["status"], "completed" if revision.Presentation else "partial", result)
        if revision.Presentation:
            self.assertEqual(result["mode"], "build", result)
            self.assertEqual(result["versions"], 2)
            with ZipFile(self.source / "theme.pptx") as base, ZipFile(self.output / "revised.pptx") as deck:
                for name in base.namelist():
                    if name.startswith(("ppt/slideMasters/", "ppt/slideLayouts/", "ppt/theme/")):
                        self.assertEqual(base.read(name), deck.read(name))
            self.assertIn("Render", str(result["warnings"]))
        else:
            self.assertTrue(result["uncertainty"])

    def test_invalid_linked_reading_rolls_back_all_versions(self):
        self.change["edits"][1]["point"] = 2
        result = self.execute(self.change)
        self.assertTrue(result["uncertainty"])
        self.assertEqual([p.name for p in self.output.iterdir()], ["result.json"])

    def test_fresh_reopen_detects_replaced_untouched_xml(self):
        if not revision.Presentation:
            self.assertEqual(self.execute(self.base)["status"], "partial")
            return
        source = self.source / "starting.pptx"
        target = self.work / "damaged.pptx"
        part = "ppt/slides/slide2.xml"
        data = revision.read_archive(source)[part].replace(b"0.75", b"0.72")
        revision.write_revision(source, target, {part: data})
        with self.assertRaisesRegex(ValueError, "page 2"):
            revision.verify_xml(source, target, {1}, "surgical_edit")

    def test_router_and_protected_paths(self):
        self.assertEqual(revision.choose(self.base), "build")
        self.assertEqual(revision.choose(self.change), "surgical_edit")
        for invalid in (dict(self.change, pages=self.base["pages"]), dict(self.base, mode="surgical_edit"),
                        dict(self.change, edits=[]), {}):
            with self.assertRaises(ValueError):
                revision.choose(invalid)
        with self.assertRaises(ValueError):
            room.attachment(self.source, "../theme.pptx")
        self.args.release = self.source
        with self.assertRaises(ValueError):
            room.transact(self.args, revision.run_pipeline)


if __name__ == "__main__":
    unittest.main()
