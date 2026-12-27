"""Exercise the read-only inventory and released evidence without a renderer."""
import sys
sys.dont_write_bytecode = True

import argparse
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

if __package__:
    from .fixture_workspace import workspace
else:
    from fixture_workspace import workspace
from test_cache_pair import pack, PAGE, EDGES, WORKBOOK, CHART
from test_delivery_safeguards import package, edit, room, slide_pixels
from test_run_surgery import box, run, slide


LIB = Path(__file__).resolve().parents[1] / "scripts"


class DeckInventory(unittest.TestCase):
    def setUp(self):
        root = workspace(self)
        self.source, self.work, self.out = [root / n for n in ("input", "work", "out")]
        self.source.mkdir()
        self.work.mkdir()
        self.path = self.source / "fermentation.pptx"
        self.path.write_bytes(pack(package()))
        self.options = argparse.Namespace(inbox=self.source, bench=self.work, release=self.out, plan="steps.json")
        room.publish(self.source / "case.json", {"case_id": "RC-05", "output_contract": {
            "allowed_files": ["result.json", "revised.pptx"]}})
        room.publish(self.source / "task.md", "Correct the heading.")
        room.publish(self.work / "steps.json", {"starting": self.path.name, "edits": [
            {"action": "replace", "page": 1, "shape": "Heading", "old": "Titer", "new": "Final titer"}]})

    def invoke(self, action, status=0):
        cmd = [sys.executable, "-B", "-S", str(LIB / "revise_slides.py"), action,
               "--inbox", str(self.source), "--bench", str(self.work), "--release", str(self.out)]
        result = subprocess.run(cmd, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, status, result.stderr)

    def test_read_only_multiple_decks_notes_tables_and_cached_series(self):
        parts = package()
        parts[EDGES] = parts[EDGES].replace(b"</Relationships>",
            b'<Relationship Type="urn:demo/notesSlide" Id="note" Target="../notesSlides/notesSlide1.xml"/>'
            b'</Relationships>')
        parts["ppt/notesSlides/notesSlide1.xml"] = slide(box("Notes", run("First line") +
                                                "</a:p><a:p>" + run("Last line")))
        parts[CHART] = parts[CHART].replace(b"<c:ser>", (
            b"<c:ser><c:tx><c:v>Yield</c:v></c:tx><c:cat><c:strLit>"
            b'<c:pt idx="1"><c:v>F08</c:v></c:pt><c:pt idx="0"><c:v>F07</c:v></c:pt>'
            b"</c:strLit></c:cat>"))
        self.path.write_bytes(pack(parts))
        folder = self.source / "design"
        folder.mkdir()
        (folder / "master.POTX").write_bytes(pack(parts))
        before = room.inventory(self.source)
        self.invoke("--inspect")
        self.assertEqual(before, room.inventory(self.source))
        self.assertFalse(self.out.exists())
        result = room.parse(self.work / "deck_inventory.json")
        self.assertEqual([d["file"] for d in result["decks"]], ["design/master.POTX", "fermentation.pptx"])
        page = result["decks"][0]["slides"][0]
        self.assertEqual((page["page"], page["part"]), (1, PAGE))
        self.assertEqual(page["notes"], "First line\nLast line")
        shapes = {item["name"]: item for item in page["shapes"]}
        self.assertEqual(shapes["Heading"]["text"], "Titer by strain")
        self.assertEqual(shapes["Kinetics"]["table"][0][1], "3.125")
        chart = shapes["F07 titer"]["chart"]
        self.assertEqual(chart["workbook"], WORKBOOK)
        self.assertEqual(chart["series"][0]["name"], "Yield")
        self.assertEqual(chart["series"][0]["values"], [2.9, 3.125])
        self.assertEqual(chart["series"][0]["categories"], ["F07", "F08"])
        md = room.read_text(self.work / "deck_inventory.md")
        for label in ("F07", "F08", "3.125", "Last line", WORKBOOK):
            self.assertIn(label, md)

    def test_starter_is_executable_and_preserves_every_source_page(self):
        self.invoke("--inspect")
        starter = room.parse(self.work / "revision.starter.json")
        self.assertEqual(starter, {"starting": self.path.name, "edits": [], "preserve_all": True})
        self.options.plan = "revision.starter.json"
        with patch.object(slide_pixels, "pdf", None):
            self.assertEqual(room.transact(self.options, edit.run_pipeline, edit.check_delivery), 0)
        self.assertEqual((self.out / "revised.pptx").read_bytes(), self.path.read_bytes())
        self.invoke("--verify")

    def test_prepopulated_edits_with_weak_quote_survive_replay(self):
        job = room.parse(self.source / "case.json")
        changes = room.parse(self.work / "steps.json")["edits"]
        changes[0].update(new="Final titer 3.125 g/L", evidence=[
            {"source": "paper.txt", "page": 2, "quote": "Final titer was 3.125 g/L."},
            {"source": "paper.txt", "page": 2, "quote": "Endpoint: 3.125 g/L."},
            {"source": "paper.txt", "page": 2, "quote": "3.125 g/L."}])
        job["edits"] = changes
        room.publish(self.source / "case.json", job)
        room.publish(self.source / "paper.txt", "Study\fEndpoint:\n3.125 g/L.")
        self.invoke("--inspect")
        self.options.plan = "revision.starter.json"
        self.assertEqual(room.parse(self.work / self.options.plan)["edits"], changes)
        with patch.object(slide_pixels, "pdf", None):
            self.assertEqual(room.transact(self.options, edit.run_pipeline, edit.check_delivery), 0)
        result = room.parse(self.out / "result.json")
        self.assertEqual(result["status"], "completed")
        self.assertIn("unverified_warning", str(result["warnings"]))
        self.assertEqual(result["anchor_status"], "unverified_warning")
        proof = room.parse(Path(result["evidence_map"]))
        self.assertEqual(proof["revisions"][0]["anchor_status"], "unverified_warning")
        self.assertEqual([a["anchor_status"] for a in proof["anchors"]],
                         ["unverified_warning", "unverified_warning", "verified"])
        self.assertIn(b"Final titer 3.125 g/L", edit.read_archive(self.out / "revised.pptx")[PAGE])
        self.invoke("--verify")
        replay = self.out.with_name("replayed")
        run = subprocess.run([sys.executable, "-B", "-S", result["reproduce"], "--inbox", str(self.source),
                              "--release", str(replay)], capture_output=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(room.parse(replay / "result.json")["anchor_status"], "unverified_warning")

    def test_weak_page_anchors_keep_summary_but_block_changed_signs_and_units(self):
        room.publish(self.source / "paper.txt", "F07: -3.125 g/L. F08: 2.9 g/L.")
        page = {"heading": "Final titer", "remarks": ["F07: -3.125 g/L"],
                "evidence": {"source": "paper.txt", "page": 1, "quote": "F07 declined by -3.125 g/L."}}
        proof = edit.audit_anchors({"pages": [page]}, self.source)
        self.assertEqual(proof["anchors"][0]["anchor_status"], "unverified_warning")
        for text in ("F07: 2.9 g/L", "F07: 3.125 g/L", "F07: -3.125 mg/L"):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "conflicts"):
                edit.audit_anchors({"pages": [dict(page, remarks=[text])]}, self.source)
        with self.assertRaisesRegex(ValueError, "conflicts"):
            edit.audit_anchors({"edits": [{"action": "cell", "new": 3.125, "evidence": page["evidence"]}]},
                               self.source)

    def test_starter_prefers_named_template_and_keeps_requested_pages(self):
        design = self.source / "layout"
        design.mkdir()
        template = design / "talk.potx"
        template.write_bytes(self.path.read_bytes())
        job = {"case_id": "RC-05", "pages": [{"heading": "Summary", "remarks": ["Measured endpoint"]}]}
        room.publish(self.source / "case.json", job)
        self.invoke("--inspect")
        view = room.parse(self.work / "revision.starter.json")
        self.assertEqual(view["master"], "layout/talk.potx")
        self.assertEqual(view["pages"], job["pages"])
        self.assertEqual(edit.choose(view), "build")

    def test_timeout_keeps_editable_file_and_verifies_last_plan(self):
        with patch.object(slide_pixels, "pdf", object()), patch.object(slide_pixels, "Image", object()), \
                patch.object(slide_pixels.shutil, "which", return_value="soffice"), \
                patch.object(slide_pixels.subprocess, "run",
                             side_effect=subprocess.TimeoutExpired("soffice", 90)) as run_office, \
                patch.dict(slide_pixels.os.environ):
            slide_pixels.os.environ.pop("SOFFICE_TIMEOUT", None)
            self.assertEqual(room.transact(self.options, edit.run_pipeline, edit.check_delivery), 0)
            self.assertEqual(run_office.call_args.kwargs["timeout"], 90)
            slide_pixels.os.environ["SOFFICE_TIMEOUT"] = "107"
            with self.assertRaises(subprocess.TimeoutExpired):
                slide_pixels._convert({"test": self.path}, self.work)
            self.assertEqual(run_office.call_args.kwargs["timeout"], 107)
        result = room.parse(self.out / "result.json")
        self.assertFalse(result["rolled_back"])
        self.assertIn("TimeoutExpired", str(result["warnings"]))
        self.assertIn(b"Final titer", edit.read_archive(self.out / "revised.pptx")[PAGE])
        proof = Path(result["evidence_map"])
        self.assertEqual(room.parse(proof)["revisions"][0]["selectors"]["shape"], "Heading")
        (self.work / self.options.plan).unlink()
        self.invoke("--verify")
        proof.write_bytes(b"{}")
        self.invoke("--verify", 2)

    def test_low_contrast_and_text_reflow_are_reviewable(self):
        self.assertEqual(edit.wcag_contrast("000000", "FFFFFF"), 21)
        self.assertAlmostEqual(edit.wcag_contrast("#777777", "#ffffff"), 4.478, places=3)
        source = package(slide(box("Heading", run("Titer",
            '<a:rPr><a:solidFill><a:srgbClr val="AAAAAA"/></a:solidFill></a:rPr>'))))
        self.path.write_bytes(pack(source))
        notice = {"renderer": "test", "issues": ["New text overlaps on slide 1"], "pages": []}
        with patch.object(edit, "visual_delta", return_value=notice):
            self.assertEqual(room.transact(self.options, edit.run_pipeline, edit.check_delivery), 0)
        result = room.parse(self.out / "result.json")
        self.assertEqual(result["status"], "completed")
        self.assertIn("overlaps", str(result["warnings"]))
        self.assertIn("contrast", str(result["warnings"]))
        self.assertEqual(room.parse(Path(result["validation"]))["wcag_contrast"]["below_threshold"], 1)


if __name__ == "__main__":
    unittest.main()
