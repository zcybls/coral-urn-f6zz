import sys; sys.dont_write_bytecode = True

import secrets
import shutil
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET

CODE = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(CODE))
try:
    import revise_slides as edit
except ImportError:
    raise
finally:
    sys.path.pop(0)


HEADER = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
          '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
          'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
          '<p:cSld><p:spTree>')
TAIL = '</p:spTree></p:cSld></p:sld>'
FORMAT = ('<a:rPr lang="zh-CN" b="1" sz="1800"><a:solidFill>'
          '<a:srgbClr val="186F63"/></a:solidFill><a:ea typeface="SimHei"/></a:rPr>')
SLIDE_FIELD = ('<a:fld id="{CEED70D9-F3D1-44ED-8632-890C94589DF6}" type="slidenum">'
               '<a:rPr lang="en-US"/><a:t>17</a:t></a:fld>')


def run(value, styling=""):
    return "<a:r>" + styling + "<a:t>" + value + "</a:t></a:r>"


def box(name, runs):
    return ('<p:sp><p:nvSpPr><p:cNvPr id="4" name="' + name +
            '"/></p:nvSpPr><p:txBody><a:bodyPr/><a:p>' + runs +
            '</a:p></p:txBody></p:sp>')


def slide(*objects):
    return (HEADER + "".join(objects) + TAIL).encode()


def grid(contents):
    def cell(body):
        return '<a:tc><a:txBody><a:bodyPr/>' + body + '</a:txBody><a:tcPr/></a:tc>'
    return ('<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="7" name="Kinetics"/>'
            '</p:nvGraphicFramePr><a:graphic><a:graphicData><a:tbl><a:tr>'
            + cell("<a:p>" + run("Km") + "</a:p>") + cell(contents) +
            '</a:tr></a:tbl></a:graphicData></a:graphic></p:graphicFrame>')


def replace(old, new, **kw):
    return dict(action="replace", old=old, new=new, **kw)


def set_cell(old, new):
    return dict(action="cell", shape="Kinetics", row=1, column=2, old=old, new=new)


class ScientificRunEdits(unittest.TestCase):
    def test_fixed_frames_protect_runs_fields_and_hyperlinks(self):
        link = FORMAT.replace("</a:rPr>", '<a:hlinkClick xmlns:r="urn:links" r:id="rId3"/></a:rPr>')
        for automatic in ('<a:normAutofit fontScale="81000"/>', '<a:spAutoFit></a:spAutoFit>'):
            original = slide(box("Titer", run("F07 ", link) + run("8.20 g/L", FORMAT) + SLIDE_FIELD))
            original = original.replace(b"<a:bodyPr/>", ("<a:bodyPr>" + automatic + "</a:bodyPr>").encode())
            fixed = edit.fixed_frames(original)
            self.assertEqual(fixed, original.replace(automatic.encode(), b"<a:noAutofit/>"))
            self.assertEqual(edit.fixed_frames(fixed), fixed)

    def test_repeated_digits_cannot_shift_the_bold_titer_boundary(self):
        raw = slide(box("Reading", run("F07 ") + run("8.20 g/L", FORMAT)))
        revised = edit.revise_part(raw, replace("F07 8.20", "F08 7.32"))
        self.assertEqual(revised, raw.replace(b"F07 ", b"F08 ").replace(b"8.20", b"7.32"))

    def test_split_run_keeps_all_format_bytes_and_adjacent_text(self):
        prefix = run("F07 \u6ef4", FORMAT)
        quantity = run("\u5ea6 8.20", '<a:rPr i="1" sz="2100"/>')
        unit = run(" g/L", FORMAT)
        original = slide(box("Yield", prefix + quantity + unit + SLIDE_FIELD))
        result = edit.revise_part(original, replace("\u6ef4\u5ea6 8.20 g/L", "\u6ef4\u5ea6 10.26 g/L"))
        self.assertEqual(result, original.replace(b"8.20", b"10.26"))
        self.assertEqual(result.count(FORMAT.encode()), 2)
        self.assertIn(SLIDE_FIELD.encode(), result)

    def test_escaped_content_custom_prefix_and_bold_runs(self):
        payload = slide(box("Phase", run("Lag &amp; ") + run("log", FORMAT) + run(" phase")))
        payload = payload.replace(b"xmlns:a=", b"xmlns:t=").replace(b"<a:", b"<t:").replace(
            b"</a:", b"</t:")
        result = edit.revise_part(payload, replace("Lag & log", "OD600 < 2 & rising", shape="Phase"))
        text = "".join(n.text or "" for n in ET.fromstring(result).iter(edit.A+"t"))
        self.assertEqual(text, "OD600 < 2 & rising phase")
        self.assertIn(b"&lt;", result)
        self.assertIn(b"<t:ea ", result)

    def test_replacement_is_local_even_with_repeated_word_elsewhere(self):
        original = slide(box("First", run("Culture")), box("Second", run("Culture")))
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            edit.revise_part(original, replace("Culture", "Batch"))
        self.assertEqual(edit.revise_part(original, replace("Culture", "Batch", shape="First")),
                         original.replace(b"Culture", b"Batch", 1))
        for body in (box("First", run("AAA")), box("First", run("AA") + run("AA"))):
            with self.assertRaises(ValueError):
                edit.revise_part(slide(body), replace("AA", "AB"))

    def test_no_search_inside_or_across_fields_breaks_or_paragraphs(self):
        for divider in (SLIDE_FIELD, "<a:br/>", "</a:p><a:p>"):
            with self.subTest(divider=divider):
                original = slide(box("Run", run("OD") + divider + run("600")))
                for term in ("OD600", "17", "OD17600"):
                    with self.assertRaises(ValueError):
                        edit.revise_part(original, replace(term, "Km"))
        same = slide(box("Run", run("17") + SLIDE_FIELD))
        self.assertEqual(edit.revise_part(same, replace("17", "18")), same.replace(
            b"<a:t>17</a:t>", b"<a:t>18</a:t>", 1))

    def test_table_exact_whole_cell_value_and_ordinary_shape_isolation(self):
        table = grid("<a:p>" + run("2.5", FORMAT) + run(" mM") + "</a:p>")
        raw = slide(box("Annotation", run("2.5 mM")), table)
        changed = edit.revise_part(raw, set_cell("2.5 mM", "2.9 mM"))
        self.assertEqual(changed, raw.replace(b"2.5</a:t>", b"2.9</a:t>"))
        self.assertEqual(edit.revise_part(raw, replace("2.5 mM", "3.2 mM")),
                         raw.replace(b"2.5 mM", b"3.2 mM"))
        for op in [set_cell("2.5", "3"), dict(set_cell("2.5 mM", "3"), row=0),
                   dict(set_cell("2.5 mM", "3"), column=True),
                   dict(set_cell("2.5 mM", "3"), column=3), replace("Km", "Vmax")]:
            with self.subTest(op=op), self.assertRaises(ValueError):
                edit.revise_part(raw, op)

    def test_fill_empty_table_cells_and_keep_paragraph_properties(self):
        for blank in ("<a:p/>", '<a:p><a:pPr algn="ctr"/><a:endParaRPr sz="1200"/></a:p>',
                      "<a:p><a:r>" + FORMAT + "<a:t/></a:r></a:p>"):
            revised = edit.revise_part(slide(grid(blank)), set_cell("", "± 0.03 mM"))
            row = ET.fromstring(revised).find(".//" + edit.A + "tr")
            self.assertEqual("".join(row[1].itertext()), "± 0.03 mM")
            if FORMAT in blank:
                self.assertIn(FORMAT.encode(), revised)
            if "endParaRPr" in blank:
                self.assertLess(revised.index("±".encode()), revised.index(b"endParaRPr"))

    def test_refuse_fields_inside_target_cell_and_merged_continuation(self):
        for body in (grid("<a:p>" + SLIDE_FIELD + "</a:p>"),
                     grid("<a:p/>" * 2), grid("<a:p/>").replace("<a:tc>", '<a:tc vMerge="1">')):
            with self.assertRaises(ValueError):
                edit.revise_part(slide(body), set_cell("", "8.3"))

    def test_invalid_requests_and_ambiguous_xml_are_blocked(self):
        raw = slide(box("Titer", run("8 g/L")))
        self.assertEqual(edit.revise_part(raw, replace("8", "8")), raw)
        for op in (replace("", "a"), replace("8", "6\n5"),
                   replace("8", None), {"action": "unknown"}):
            with self.assertRaises(ValueError):
                edit.revise_part(raw, op)
        for broken in (raw[:-8], b"<!DOCTYPE p:sld>" + raw, b"<html/>"):
            with self.assertRaises(ValueError):
                edit.revise_part(broken, replace("8", "7"))

    def test_cli_never_overwrites_the_source(self):
        tmp = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
        tmp.mkdir(parents=True, exist_ok=True)
        try:
            root = Path(tmp)
            original, op, output = root / "page.xml", root / "plan.json", root / "delta.xml"
            raw = slide(box("Growth", run("OD600 0.77")))
            original.write_bytes(raw)
            op.write_bytes(json.dumps(replace("0.77", "0.80")).encode())
            cmd = [sys.executable, "-B", "-S", str(CODE / "revise_slides.py"), "--edit-xml"]
            self.assertEqual(subprocess.run(cmd + ["--help"], capture_output=True).returncode, 0)
            result = subprocess.run(cmd + [original, op, output], capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(output.read_bytes(), raw.replace(b"0.77", b"0.80"))
            refused = subprocess.run(cmd + [original, op, original], capture_output=True)
            self.assertNotEqual(refused.returncode, 0)
            self.assertEqual(original.read_bytes(), raw)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
