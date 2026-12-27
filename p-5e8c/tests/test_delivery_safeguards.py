import sys; sys.dont_write_bytecode = True

import argparse
from io import StringIO
from contextlib import redirect_stderr
import json
from pathlib import Path
import subprocess
import unittest

if __package__:
    from .fixture_workspace import workspace
else:
    from fixture_workspace import workspace
from unittest.mock import patch
from xml.etree import ElementTree as ET

from test_cache_pair import series_fixture, pack, unpack, edges, PAGE, EDGES, CHART, WORKBOOK, SHEET
from test_run_surgery import slide, box, grid, run, FORMAT, SLIDE_FIELD

LIB = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(LIB))
try:
    import cache_pair
    import revise_slides as edit
    import revision_room as room
    import slide_pixels
finally:
    sys.path.pop(0)

try:
    from PIL import Image
except ImportError:
    Image = None


def package(raw=None):
    data = series_fixture()
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    data["ppt/presentation.xml"] = (f'<presentation xmlns:r="{rel}"><sldIdLst>'
                                    '<sldId id="256" r:id="rId7"/></sldIdLst></presentation>').encode()
    data["ppt/_rels/presentation.xml.rels"] = edges("slide", "slides/slide7.xml")
    for folder in ("slideMasters", "slideLayouts", "theme"):
        data[f"ppt/{folder}/design.xml"] = b"<design/>"
        data[f"ppt/{folder}/_rels/design.xml.rels"] = b"<Relationships/>"
    if raw is None:
        table = grid("<a:p>" + run("3.125", FORMAT) + "</a:p>")
        body = slide(box("Heading", run("Titer ") + run("by strain", FORMAT)), table)
        raw = data[PAGE].replace(b"</p:sld>", body[body.index(b"<p:cSld>"):-len(b"</p:sld>")] + b"</p:sld>")
        raw = raw.replace(b"<p:sld ", ('<p:sld xmlns:a="' + edit.A[1:-1] + '" ').encode())
    data[PAGE] = raw
    return data


class ReleaseSafeguards(unittest.TestCase):
    def setUp(self):
        tmp = workspace(self)
        self.root = tmp
        self.raw, self.work, self.output = [self.root / s for s in ("input", "work", "output")]
        self.raw.mkdir()
        self.work.mkdir()
        self.opts = argparse.Namespace(inbox=self.raw, bench=self.work, release=self.output, plan=None)
        self.initial = self.raw / "slides.pptx"
        self.initial.write_bytes(pack(package()))
        self.job = dict(case_id="review-042", starting="slides.pptx", edits=[
            dict(page=1, action="replace", shape="Heading", old="Titer by strain", new="Final titer"),
            dict(page=1, action="reading", table="Kinetics", chart="F07 titer", row=1,
                 column=2, series=1, point=2, old="3.125", new="-0.4")])
        room.publish(self.raw / "task.md", "Review recorded F07 values.")

    def execute(self, expected=0):
        room.publish(self.raw / "case.json", self.job)
        with patch.object(slide_pixels, "pdf", None), redirect_stderr(StringIO()):
            status = room.transact(self.opts, edit.run_pipeline, edit.check_delivery)
        result = room.parse(self.output / "result.json")
        self.assertEqual(status, expected, result)
        self.assertEqual(result["status"], "completed" if status == 0 else "partial")
        return result

    def test_utf8_relationship_decoder_is_single_pass(self):
        self.assertEqual(cache_pair.unquote("A%20B%2B%25%C2%B5%E6%B5%8B"), "A B+%\u00b5\u6d4b")
        self.assertEqual(cache_pair.unquote("a%2520b+c"), "a%20b+c")
        with self.assertRaises(ValueError):
            cache_pair.unquote("%ff")

    def test_styled_cross_run_change_ignores_dynamic_number(self):
        properties = FORMAT.replace("</a:rPr>", '<a:hlinkClick xmlns:r="urn:test" r:id="rId5"/></a:rPr>')
        raw = slide(box("Label", run("Batch ", properties) + run("17", FORMAT) + SLIDE_FIELD))
        result = edit.revise_part(raw, dict(action="replace", old="Batch 17", new="Group 25"))
        self.assertIn(properties.encode(), result)
        self.assertIn(FORMAT.encode(), result)
        self.assertIn(SLIDE_FIELD.encode(), result)
        self.assertEqual(edit.joined(ET.fromstring(result).iter(edit.T)), "Group 2517")

    def test_paragraph_expansion_respects_run_and_field_boundaries(self):
        raw = slide(box("Title", run("First", FORMAT) + "</a:p><a:p>" + run("Second")))
        op = dict(action="paragraph", shape="Title", paragraph=2, new="Second observation with units")
        self.assertEqual(edit.revise_part(raw, op), raw.replace(b"Second", op["new"].encode()))
        with self.assertRaisesRegex(ValueError, "differs"):
            edit.revise_part(raw, dict(op, old="First"))
        with self.assertRaisesRegex(ValueError, "Field"):
            edit.revise_part(slide(box("Title", run("First") + SLIDE_FIELD)), dict(op, paragraph=1))
        with self.assertRaisesRegex(ValueError, "Select a paragraph"):
            edit.revise_part(raw, dict(action="replace", shape="Title", new="Short"))

    def test_auto_fit_ghost_and_cjk_repair_preserves_fields(self):
        empty = box("Ghost", run(" ")).replace("</p:nvSpPr>", "<p:nvPr><p:ph/></p:nvPr></p:nvSpPr>")
        number = box("Slide number", SLIDE_FIELD).replace("</p:nvSpPr>", "<p:nvPr><p:ph/></p:nvPr></p:nvSpPr>")
        raw = slide(empty, number, box("Heading", run("\u6d4b\u8bd5") + run("\u8bfb", '<a:rPr b="1"/>')))
        raw = raw.replace(b"<a:bodyPr/>", b"<a:bodyPr><a:normAutofit/><a:spAutoFit/></a:bodyPr>")
        fixed = edit.fixed_frames(raw)
        edit.assert_frames(fixed)
        self.assertNotIn(b"Ghost", fixed)
        self.assertIn(SLIDE_FIELD.encode(), fixed)
        self.assertEqual(fixed.count(b"<a:ea "), 2)
        self.assertEqual(fixed.count(b"<a:noAutofit/>"), 2)
        self.assertEqual(edit.fixed_frames(fixed), fixed)

    def test_every_template_xml_and_relationship_is_locked(self):
        original = package()
        self.assertEqual(len(edit.protected_design(original)), 6)
        for part in edit.protected_design(original):
            altered = self.work / "changed.pptx"
            altered.write_bytes(pack({**original, part: original[part]+b" "}))
            with self.subTest(part=part), self.assertRaisesRegex(ValueError, "Master"):
                edit.verify_xml(self.initial, altered, {1}, "surgical_edit")

    def test_template_autofit_conflict_is_recorded_without_mutation(self):
        data = package()
        part = "ppt/slideMasters/design.xml"
        data[part] = ('<a:bodyPr xmlns:a="' + edit.A[1:-1] + '"><a:normAutofit/></a:bodyPr>').encode()
        self.initial.write_bytes(pack(data))
        result = self.execute()
        self.assertEqual(result["template_autofit_conflicts"], [part])
        self.assertEqual(edit.read_archive(self.output / "revised.pptx")[part], data[part])
        self.assertTrue(result["warnings"])

    def test_no_op_edits_and_identity_order_keep_original_bytes(self):
        self.job["edits"][0]["new"] = "Titer by strain"
        self.job["edits"][1]["new"] = "3.125"
        self.job["page_order"] = [1]
        result = self.execute()
        self.assertTrue(result["unchanged_verified"])
        self.assertEqual(result["revised_pages"], [])
        self.assertEqual(self.initial.read_bytes(), (self.output / "revised.pptx").read_bytes())
        events = room.parse(self.output / "content_map.json")["revisions"]
        self.assertTrue(all(e["unchanged_verified"] for e in events))
        # A native workbook may store 8.2 as 8.199999999999999.
        parts = package()
        parts[CHART] = parts[CHART].replace(b"3.125", b"8.2")
        book = unpack(parts[WORKBOOK])
        book[SHEET] = book[SHEET].replace(b"3.125", b"8.199999999999999")
        parts[WORKBOOK] = pack(book)
        op = dict(action="point", page=1, shape="F07 titer", series=1, point=2, old="8.2", new="8.2")
        self.assertTrue(edit.verify_step(parts, parts, op, self.raw)["unchanged_verified"])
        book[SHEET] = book[SHEET].replace(b"8.199999999999999", b"8.19999999999999")
        parts[WORKBOOK] = pack(book)
        with self.assertRaisesRegex(ValueError, "disagrees"):
            edit.verify_step(parts, parts, op, self.raw)

    def test_reopen_detects_text_table_chart_and_workbook_substitution(self):
        self.execute()
        version = self.output / "versions/v2/slides.pptx"
        final = self.output / "revised.pptx"
        data = edit.read_archive(version)
        book = unpack(data[WORKBOOK])
        book[SHEET] = book[SHEET].replace(b"-0.4", b"-0.5")
        for part, changed in ((PAGE, data[PAGE].replace(b"Final", b"Faked")),
                              (PAGE, data[PAGE].replace(b"-0.4", b"-0.5")),
                              (CHART, data[CHART].replace(b"-0.4", b"-0.5")),
                              (WORKBOOK, pack(book))):
            self.assertNotEqual(changed, data[part])
            # Alter both copies to defeat a comparison between the two output files.
            payload = pack({**data, part: changed})
            version.write_bytes(payload)
            final.write_bytes(payload)
            with self.subTest(part=part), self.assertRaisesRegex(ValueError, "Reopened part"):
                edit.check_delivery(self.job, self.raw, self.output)

    def test_picture_replacement_resets_crop_and_preserves_unrelated_text(self):
        rel = edit.RID[1:edit.RID.index("}")]
        pic = ('<p:pic><p:nvPicPr><p:cNvPr name="Panel" id="10"/></p:nvPicPr>'
               f'<p:blipFill><a:blip xmlns:r="{rel}" r:embed="rId7"/>'
               '<a:srcRect l="15000" b="2000"/></p:blipFill></p:pic>')
        baseline = package(slide(box("Label", run("Unchanged", FORMAT)), pic))
        image = "ppt/media/panel.png"
        baseline[image] = b"original"
        baseline[EDGES] = edges("image","../media/panel.png")
        self.initial.write_bytes(pack(baseline))
        op = dict(action="reset_crop", shape="Panel", page=1)
        if Image is not None:
            Image.new("RGB", (16, 12), "blue").save(self.raw / "revised.png")
            op.update(action="picture", file="revised.png")
        self.job["edits"] = [op]
        self.execute()
        actual = edit.read_archive(self.output / "revised.pptx")
        self.assertNotIn(b"srcRect", actual[PAGE])
        self.assertIn(run("Unchanged", FORMAT).encode(), actual[PAGE])
        if Image is not None:
            self.assertEqual(actual[image], (self.raw / "revised.png").read_bytes())

    def test_missing_required_render_is_an_unresolved_requirement(self):
        self.job["output_contract"] = {"required_files": ["visuals/after-001.png"]}
        result = self.execute(2)
        self.assertIn("visuals/after-001.png", result["missing_files"])
        self.assertFalse(result["rolled_back"])

    def test_requested_pdf_and_previews_are_handed_off_and_verified(self):
        self.job["output_contract"] = {"required_files": ["exports/talk.pdf", "exports/deck.pptx", "versions/v0/slides.pptx"], "allowed_files": []}

        def fake_render(before, after, images, *args, **kwargs):
            (images / "revised.pdf").write_bytes(b"%PDF-1.7 synthetic proof")
            (images / "after-001.png").write_bytes(b"synthetic preview")
            return {"renderer": "test renderer", "issues": [], "pdf": "revised.pdf",
                    "pages": [{"after": "after-001.png"}]}

        with patch.object(edit, "visual_delta", side_effect=fake_render):
            result = self.execute()
        self.assertEqual(result["pdf"], "exports/talk.pdf")
        self.assertEqual(result["deck"], "exports/deck.pptx")
        self.assertEqual(result["previews"], ["visuals/after-001.png"])
        self.assertTrue((self.output / result["previews"][0]).is_file())
        (self.output / result["pdf"]).write_bytes(b"altered")
        with self.assertRaisesRegex(ValueError, "Rendered PDF changed"):
            edit.check_delivery(self.job, self.raw, self.output)

    def test_missing_pdf_keeps_the_verified_editable_deck(self):
        self.job["output_contract"] = {"required_files": ["exports/talk.pdf"]}
        result = self.execute(2)
        self.assertIn("exports/talk.pdf", result["missing_files"])
        self.assertTrue(result["warnings"])
        self.assertTrue((self.output / "revised.pptx").is_file())
        self.assertFalse(result["rolled_back"])

    def test_optional_renderer_and_allowlist_keep_evidence(self):
        self.job["output_contract"] = {"allowed_files": ["result.json", "revised.pptx"]}
        result = self.execute()
        self.assertTrue(result["warnings"])
        self.assertEqual(set(room.inventory(self.output)), {"result.json", "revised.pptx"})
        evidence = Path(result["evidence_directory"])
        self.assertTrue((evidence / "versions/v0/slides.pptx").exists())
        self.assertTrue((evidence / "reproduce.py").exists())
        self.assertNotIn("{'", (evidence / "report.md").read_text(encoding="utf-8"))

    def test_standalone_replay_and_rejection_of_changed_snapshot(self):
        self.execute()
        script = self.output / "reproduce.py"
        shell = (self.output / "reproduce.sh").read_text(encoding="utf-8")
        self.assertIn(script.read_text(encoding="utf-8"), shell)
        cmd = [sys.executable, "-B", "-S", str(script), "--release"]
        target = self.root / "replayed"
        run_result = subprocess.run([*cmd, str(target)], capture_output=True, timeout=40)
        self.assertEqual(run_result.returncode, 0, run_result.stderr)
        self.assertEqual((self.output / "revised.pptx").read_bytes(), (target / "revised.pptx").read_bytes())
        (self.output / "versions/v0/slides.pptx").write_bytes(b"altered")
        rejected = subprocess.run([*cmd, str(self.root / "bad")], capture_output=True, timeout=20)
        self.assertEqual(rejected.returncode, 2)
        self.assertIn(b"altered source", rejected.stderr)

    def test_new_cover_identifier_is_rejected(self):
        self.job["edits"][0]["new"] = self.job["case_id"]
        result = self.execute(2)
        self.assertIn("cover", str(result["uncertainty"]))
        self.assertEqual(set(room.inventory(self.output)), {"result.json"})

    def test_final_workbook_keeps_distinct_points_and_last_write_per_point(self):
        first = dict(page=1, action="point", shape_id=3, series=1, point=1, old=2.9, new=4)
        self.job["edits"] = [first, dict(first, point=2, old=3.125, new=0),
                             dict(first, old=4, new=4.25)]
        self.execute()
        parts = edit.read_archive(self.output / "revised.pptx")
        events = room.parse(self.output / "content_map.json")["revisions"]
        self.assertEqual([e["after"] for e in events], ["4", "0", "4.25"])
        edit.audit_final_points(parts, self.job, events)
        for token in (b"<v>4.25</v>", b"<v>0</v>"):
            book = unpack(parts[WORKBOOK])
            self.assertIn(token, book[SHEET])
            book[SHEET] = book[SHEET].replace(token, b"<v>99</v>")
            with self.subTest(token=token), self.assertRaisesRegex(ValueError, "disagrees"):
                edit.audit_final_points({**parts, WORKBOOK: pack(book)}, self.job, events)
        with self.assertRaisesRegex(ValueError, "matching graphic frame"):
            edit.planned_parts(package(), dict(first, shape="Wrong chart"), self.raw)

    def test_numeric_text_is_checked_without_losing_zero(self):
        cell = dict(action="cell", shape="Kinetics", row=1, column=2, old=3.125, new=0)
        changed = edit.revise_part(package()[PAGE], cell)
        self.assertIn(b"<a:t>0</a:t>", changed)
        self.assertIn(b"<a:t>1.2</a:t>", edit.revise_part(changed, dict(cell, old=0, new=1.2)))
        for invalid in (False, None, float("inf"), float("nan")):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                edit.revise_part(package()[PAGE], dict(cell, new=invalid))

    def test_only_changed_slides_lose_active_autofit(self):
        raw = slide(box("Label", run("Titer")), box("Unit", run("g/L")))
        raw = raw.replace(b"<a:bodyPr/>", b"<a:bodyPr><a:normAutofit/></a:bodyPr>", 1)
        raw = raw.replace(b"<a:bodyPr/>", b"<a:bodyPr><a:spAutoFit/></a:bodyPr>")
        parts = package(raw)
        second = "ppt/slides/slide8.xml"
        parts[second] = raw
        parts[edit.MAIN] = parts[edit.MAIN].replace(
            b"</sldIdLst>", b'<sldId id="257" r:id="rId8"/></sldIdLst>')
        rels = "ppt/_rels/presentation.xml.rels"
        parts[rels] = parts[rels].replace(b"</Relationships>",
            b'<Relationship Id="rId8" Type="urn:sample/slide" Target="slides/slide8.xml"/></Relationships>')
        self.initial.write_bytes(pack(parts))
        op = dict(page=1, action="replace", shape="Label", old="Titer", new="Yield")
        self.job["edits"] = [op, dict(op, page=2, new="Titer")]
        self.execute()
        saved = edit.read_archive(self.output / "revised.pptx")
        self.assertEqual(saved[second], raw)
        self.assertEqual(saved[PAGE].count(b"<a:noAutofit/>"), 2)
        self.assertEqual(edit.revise_part(raw, op), saved[PAGE])
        self.assertEqual(edit.revise_part(raw, dict(op, new="Titer")), raw)

    def test_missing_notes_page_and_missing_body_are_created_on_demand(self):
        if edit.Presentation is None:
            with self.assertRaisesRegex(ValueError, "Empty"):
                edit.put_notes(None, "")
            return
        deck = edit.Presentation()
        page = deck.slides.add_slide(deck.slide_layouts[6])
        self.assertFalse(page.has_notes_slide)
        edit.put_notes(page, "First note")
        self.assertEqual(page.notes_slide.notes_text_frame.text, "First note")
        body = page.notes_slide.notes_placeholder._element
        body.getparent().remove(body)
        self.assertIsNone(page.notes_slide.notes_text_frame)
        edit.put_notes(page, "Restored note")
        saved = self.work / "notes.pptx"
        deck.save(str(saved))
        reopened = edit.Presentation(str(saved)).slides[0]
        self.assertEqual(reopened.notes_slide.notes_text_frame.text, "Restored note")


if __name__ == "__main__":
    unittest.main()
