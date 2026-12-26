import sys; sys.dont_write_bytecode = True

import hashlib
import json
from pathlib import Path
import subprocess
import unittest

if __package__:
    from .fixture_workspace import workspace
else:
    from fixture_workspace import workspace
from zipfile import ZipFile, ZIP_DEFLATED

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "master_map.py"
sys.path.insert(0, str(SCRIPT.parent))
try:
    import master_map as mm
except ImportError:
    raise
finally:
    sys.path.pop(0)


XMLNS = " ".join(f'xmlns:{prefix}="{address}"' for prefix, address in mm.NS.items())
MASTER = "ppt/slideMasters/slideMaster4.xml"
THEME = "ppt/theme/theme8.xml"
LAYOUT = "ppt/slideLayouts/slideLayout12.xml"


def links(entries):
    opening = '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    return opening + "".join(
        f'<Relationship Id="{key}" Type="{mm.NS["r"]}/{kind}" Target="{uri}"/>'
        for key, kind, uri in entries) + "</Relationships>"


def decoration(title, box, ph=False, hide=False, fill=None):
    x, y, w, h = (round(v * 12700) for v in box)
    tone = f'<a:solidFill><a:srgbClr val="{fill}"/></a:solidFill>' if fill else ""
    slot = '<p:ph type="title"/>' if ph else ""
    return (f'<p:sp><p:nvSpPr><p:cNvPr name="{title}" hidden="{int(hide)}"/>'
            f'<p:nvPr>{slot}</p:nvPr></p:nvSpPr><p:spPr><a:xfrm><a:off x="{x}" y="{y}"/>'
            f'<a:ext cx="{w}" cy="{h}"/></a:xfrm>{tone}</p:spPr></p:sp>')


def archive_contents():
    decorations = (decoration("Culture Lab", (0, 0, 960, 52)) +
                   decoration("Bioprocess archive", (0, 510, 960, 30)) +
                   decoration("Strain heading", (180, 90, 225, 60), ph=True) +
                   decoration("Inactive control", (141, 204, 300, 200), hide=True))
    mark = decoration("Reactor F04 badge", (845, 50, 110, 445))
    return {
        "ppt/presentation.xml": (f'<p:presentation {XMLNS}><p:sldMasterIdLst>'
                                 '<p:sldMasterId r:id="green"/></p:sldMasterIdLst>'
                                 '<p:sldSz cx="12192000" cy="6858000"/></p:presentation>'),
        "ppt/_rels/presentation.xml.rels": links([("green", "slideMaster", "slideMasters/slideMaster4.xml")]),
        MASTER: (f'<p:sldMaster {XMLNS}><p:cSld><p:bg><p:bgRef idx="1001">'
                 '<a:schemeClr val="bg1"/></p:bgRef></p:bg>'
                 f'<p:spTree>{decorations}</p:spTree></p:cSld>'
                 '<p:clrMap bg1="dk1" tx1="dk1"/><p:sldLayoutIdLst>'
                 '<p:sldLayoutId r:id="reactor"/><p:sldLayoutId r:id="assay"/>'
                 '</p:sldLayoutIdLst></p:sldMaster>'),
        "ppt/slideMasters/_rels/slideMaster4.xml.rels": links([
            ("assay", "slideLayout", "../slideLayouts/slideLayout1.xml"),
            ("reactor", "slideLayout", "/" + LAYOUT), ("ink", "theme", "../theme/theme8.xml")]),
        THEME: (f'<a:theme {XMLNS}><a:themeElements><a:clrScheme>'
                '<a:dk1><a:sysClr val="windowText" lastClr="14253A"/></a:dk1>'
                '<a:lt1><a:srgbClr val="FCFEFF"/></a:lt1>'
                '<a:accent1><a:srgbClr val="16867D"/></a:accent1></a:clrScheme>'
                '<a:fmtScheme><a:bgFillStyleLst><a:solidFill><a:schemeClr val="phClr"/>'
                '</a:solidFill></a:bgFillStyleLst></a:fmtScheme></a:themeElements></a:theme>'),
        LAYOUT: (f'<p:sldLayout {XMLNS}><p:cSld name="Titer series">'
                 f'<p:spTree>{mark}</p:spTree></p:cSld></p:sldLayout>'),
        "ppt/slideLayouts/slideLayout1.xml": (
            f'<p:sldLayout {XMLNS} showMasterSp="0"><p:cSld name="OD600 assay"><p:spTree/>'
            '</p:cSld><p:clrMapOvr><a:overrideClrMapping bg1="lt1"/></p:clrMapOvr></p:sldLayout>'),
        "ppt/slides/slide1.xml": "<t>Vmax 4 U/mL</t>"}


def pack(path, contents):
    with ZipFile(path, "w", ZIP_DEFLATED) as target:
        for key, xml in contents.items():
            target.writestr(key, xml.encode())


class BackgroundStudy(unittest.TestCase):
    def setUp(self):
        directory = workspace(self)
        self.template = directory / "fermentation.pptx"
        self.drawn = self.template.with_name("measurements.pptx")
        self.parts = archive_contents()
        pack(self.template, self.parts)

    def test_master_palette_keepouts_and_relationship_order(self):
        report = mm.probe(self.template)
        self.assertEqual((report["width"], report["height"]), (960, 540))
        self.assertEqual(report["layout_name"], "Titer series")
        self.assertEqual(report["background"], "14253A")
        self.assertEqual(report["accent"], "16867D")
        self.assertTrue(report["dark"])
        self.assertEqual(report["text_ink"], "FFFFFF")
        self.assertEqual(report["obstacles"], [[0, 0, 960, 52], [0, 510, 960, 30], [845, 50, 110, 445]])
        x, y, width, height = report["safe_box"]
        self.assertGreater(y, 52)
        self.assertLess(y + height, 510)
        self.assertLess(x + width, 845)
        self.assertGreater(width, 780)
        self.assertGreater(height, 420)

    def test_hidden_master_and_layout_colour_mapping(self):
        report = mm.probe(self.template, 1)
        self.assertEqual(report["layout_name"], "OD600 assay")
        self.assertFalse(report["dark"])
        self.assertEqual(report["background"], "FCFEFF")
        self.assertFalse(report["obstacles"])
        for i in (-1, 2):
            with self.assertRaises(ValueError):
                mm.probe(self.template, i)

    def test_solid_layout_override_and_full_background_artwork(self):
        bg = ('<p:bg><p:bgPr><a:solidFill><a:srgbClr val="FFFFFF"/>'
              '</a:solidFill></p:bgPr></p:bg>')
        self.parts[LAYOUT] = self.parts[LAYOUT].replace("<p:spTree>", bg + "<p:spTree>")
        pack(self.drawn, self.parts)
        self.assertFalse(mm.probe(self.drawn)["dark"])
        art = decoration("OD600 dark backdrop", (0, 0, 960, 540), fill="092442")
        self.parts[LAYOUT] = self.parts[LAYOUT].replace("<p:spTree>", "<p:spTree>" + art)
        pack(self.drawn, self.parts)
        report = mm.probe(self.drawn)
        self.assertTrue(report["dark"])
        self.assertEqual(report["background"], "092442")
        self.assertEqual(len(report["obstacles"]), 3)

    def test_original_bytes_return_without_reverting_titer_data(self):
        source_bytes = self.template.read_bytes()
        self.parts[THEME] = self.parts[THEME].replace("16867D", "A27DFA")
        self.parts[MASTER] += "\n"
        self.parts[LAYOUT] = self.parts[LAYOUT].replace("Titer series", "Changed")
        self.parts["ppt/slides/slide1.xml"] = "<t>Titer 7.04 g/L</t>"
        pack(self.drawn, self.parts)
        self.assertNotEqual(mm.probe(self.template)["hashes"], mm.probe(self.drawn)["hashes"])
        self.assertTrue(mm.preserve(self.template, self.drawn))
        self.assertEqual(source_bytes, self.template.read_bytes())
        expected = {name: hashlib.sha256(raw.encode()).hexdigest()
                    for name, raw in archive_contents().items()
                    if name.endswith((".xml", ".rels")) and name.startswith(mm.FROZEN)}
        self.assertEqual(mm.probe(self.drawn)["hashes"], expected)
        with ZipFile(self.drawn) as check:
            self.assertEqual(check.read("ppt/slides/slide1.xml"), b"<t>Titer 7.04 g/L</t>")

    def test_missing_part_cannot_receive_a_clean_hash_report(self):
        del self.parts[THEME]
        pack(self.drawn, self.parts)
        previous = self.drawn.read_bytes()
        with self.assertRaises(ValueError):
            mm.preserve(self.template, self.drawn)
        self.assertEqual(previous, self.drawn.read_bytes())
        with self.assertRaises(ValueError):
            mm.preserve(self.template, self.template)

    def test_true_2d_column_and_row_options(self):
        right = mm.safe_box(960, 540, [[60, 36, 175, 440], [235, 505, 695, 30]])
        self.assertGreater(right[0], 235)
        self.assertGreater(right[2] * right[3], 318000)
        bottom = mm.safe_box(960, 540, [[100, 4, 780, 68]])
        self.assertGreater(bottom[1], 72)
        self.assertGreater(bottom[2], 900)
        with self.assertRaises(ValueError):
            mm.safe_box(960, 540, [[0, 0, 960, 540]])

    def test_wcag_branch_on_dark_transparent_table(self):
        self.assertEqual(mm.ratio("FFFFFF", "000000"), 21)
        self.assertEqual(mm.choose_ink("182D34", "101E2A"), "FFFFFF")
        self.assertEqual(mm.choose_ink("23374A", "FCFEFF"), "23374A")
        for i in range(256):
            bg = f"{i:02X}" * 3
            self.assertGreaterEqual(mm.ratio(mm.choose_ink("888888", bg), bg), 4.5)

    def test_cli_without_optional_packages(self):
        for args in (["--help"], [str(self.template), "--layout-index", "1"]):
            result = subprocess.run([sys.executable, "-B", "-S", str(SCRIPT)] + args,
                                    capture_output=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            if args[0] != "--help":
                self.assertEqual(json.loads(result.stdout)["layout_name"], "OD600 assay")


if __name__ == "__main__":
    unittest.main()
