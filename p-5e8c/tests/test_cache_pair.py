import sys; sys.dont_write_bytecode = True

import secrets
import shutil
from io import BytesIO
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from zipfile import ZIP_DEFLATED, ZipFile

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
try:
    import cache_pair as pair
except ImportError:
    raise
finally:
    sys.path.pop(0)

try:
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.util import Pt
except ImportError:
    Presentation = None


PAGE = "ppt/slides/slide7.xml"
EDGES = "ppt/slides/_rels/slide7.xml.rels"
CHART = "ppt/charts/chart4.xml"
LINKS = "ppt/charts/_rels/chart4.xml.rels"
WORKBOOK = "ppt/embeddings/Titer data.xlsx"
SHEET = "xl/worksheets/sheet9.xml"
OP = {"action": "point", "shape": "F07 titer", "series": 1, "point": 2, "old": 3.125, "new": -0.4}


def pack(parts):
    dst = BytesIO()
    with ZipFile(dst, "w", compression=ZIP_DEFLATED) as target:
        for name, blob in parts.items():
            target.writestr(name, blob)
    return dst.getvalue()


def unpack(blob):
    with ZipFile(BytesIO(blob)) as archive:
        return pair.book_contents(archive)


def edges(kind, target):
    value = ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
             '<Relationship Id="rId7" Type="http://schemas.openxmlformats.org/officeDocument/'
             '2006/relationships/' + kind + '" Target="' + target + '"/></Relationships>')
    return value.encode()


def series_fixture():
    binding = pair.LINK[1:pair.LINK.index("}")]
    slide = (f'<p:sld xmlns:p="{pair.SL[1:-1]}" xmlns:r="{binding}" xmlns:c="{pair.CH[1:-1]}">'
             '<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr name="F07 titer" id="3"/>'
             '</p:nvGraphicFramePr><c:chart r:id="rId7"/></p:graphicFrame></p:sld>')
    chart = (f'<c:chartSpace xmlns:c="{pair.CH[1:-1]}" xmlns:r="{binding}">'
             '<c:chart><c:plotArea><c:barChart><c:ser><c:val><c:numRef>'
             "<c:f>'Batch F07'!$AA$7:$AB$7</c:f>"
             '<c:numCache><c:ptCount val="2"/><c:pt idx="1"><c:v>3.125</c:v></c:pt>'
             '<c:pt idx="0"><c:v>2.90</c:v></c:pt></c:numCache></c:numRef></c:val></c:ser>'
             '</c:barChart></c:plotArea></c:chart><c:externalData r:id="rId7"/></c:chartSpace>')
    manuscript = (f'<workbook xmlns="{pair.XL[1:-1]}" xmlns:r="{binding}"><sheets>'
                  '<sheet name="Batch F07" r:id="rId7" sheetId="4"/></sheets></workbook>')
    cells = (f'<worksheet xmlns="{pair.XL[1:-1]}"><sheetData><row r="7">'
             '<c r="AA7"><v>2.90</v></c><c r="AB7" s="2"><v>3.125</v></c>'
             '<c r="AC7"><v>3.125</v></c></row></sheetData></worksheet>')
    book = {"xl/workbook.xml": manuscript.encode(), SHEET: cells.encode(),
            "xl/_rels/workbook.xml.rels": edges("worksheet", "worksheets/sheet9.xml"),
            "xl/styles.xml": b"<styleSheet/>"}
    return {PAGE: slide.encode(), CHART: chart.encode(), WORKBOOK: pack(book),
            EDGES: edges("chart", "../charts/chart4.xml"),
            LINKS: edges("package", "../embeddings/Titer%20data.xlsx")}


class PointEdits(unittest.TestCase):
    def test_two_member_patch_honours_sheet_and_reverse_xml_order(self):
        ppt = series_fixture()
        baseline = dict(ppt)
        new = pair.revise_point(ppt, PAGE, OP)
        self.assertEqual(ppt, baseline)
        self.assertEqual(set(new), {CHART, WORKBOOK})
        self.assertEqual(new[CHART], ppt[CHART].replace(b"3.125", b"-0.4"))
        cells = unpack(ppt[WORKBOOK])
        cells[SHEET] = cells[SHEET].replace(b"3.125", b"-0.4", 1)
        self.assertEqual(unpack(new[WORKBOOK]), cells)
        proof = pair.audit_point({**ppt, **new}, PAGE, OP)
        self.assertTrue(proof["synchronized"])
        self.assertEqual((proof["cell"], proof["sheet"], proof["value"]), ("AB7", "Batch F07", "-0.4"))
        self.assertEqual(json.loads(json.dumps(proof)), proof)

    def test_cached_and_embedded_tampering_are_independent(self):
        ppt = series_fixture()
        delta = pair.revise_point(ppt, PAGE, OP)
        for name in delta:
            mixed = {**ppt, name: delta[name]}
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    pair.audit_point(mixed, PAGE, OP)
                with self.assertRaises(ValueError):
                    pair.revise_point(mixed, PAGE, OP)

    def test_refuse_unsafe_bindings_and_aliased_objects(self):
        parts = series_fixture()
        for key, data in [
            ("ppt/slides/_rels/slide8.xml.rels", parts[EDGES]),
            ("ppt/charts/_rels/chart5.xml.rels", parts[LINKS]),
            (LINKS, parts[LINKS].replace(b'Target=', b'TargetMode="External" Target=')),
            (PAGE, parts[PAGE].replace(b"</p:graphicFrame>", b'<c:chart r:id="rId7"/></p:graphicFrame>')),
            (CHART, parts[CHART].replace(b"$AB$7", b"$AB$9")),
            (CHART, parts[CHART].replace(b"$AB$7", b"$AC$7")),
            (CHART, parts[CHART].replace(b'idx="1"', b'idx="0"')),
            (CHART, parts[CHART].replace(b"Batch F07", b"[other.xlsx]Batch F07")),
            (CHART, parts[CHART].replace(b"</c:ser>", b"<c:f>'Batch F07'!$AB$7</c:f></c:ser>")),
            (WORKBOOK, b"invalid")]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                pair.revise_point({**parts, key: data}, PAGE, OP)

    def test_formula_cell_is_never_replaced(self):
        parts = series_fixture()
        cells = unpack(parts[WORKBOOK])
        cells[SHEET] = cells[SHEET].replace(b'<v>3.125', b'<f>AVERAGE(B7:C7)</f><v>3.125', 1)
        parts[WORKBOOK] = pack(cells)
        with self.assertRaisesRegex(ValueError, "formula"):
            pair.revise_point(parts, PAGE, OP)

    def test_address_and_numeric_preconditions(self):
        for change in [{"series": 0}, {"point": 3}, {"point": True}, {"series": 2},
                       {"shape": "Vmax"}, {"old": 8}, {"new": float("nan")}, {"new": "ND"},
                       {"new": True}, {"new": 3.125}]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                pair.revise_point(series_fixture(), PAGE, dict(OP, **change))

    def test_real_two_series_powerpoint_reopens(self):
        if Presentation is None:
            self.assertEqual(pair.read_range("'OD600 data'!$C$2:$C$3"), ("OD600 data", 3, 2, 3, 3))
            return
        deck = Presentation()
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        data = CategoryChartData()
        data.categories = ["F07", "F08"]
        data.add_series("Titer (g/L)", [5.7, 6.1])
        data.add_series("Yield (g/L)", [1.5, 3.125])
        plot = slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED,
                                      Pt(22), Pt(45), Pt(360), Pt(240), data)
        plot.name = OP["shape"]
        memory = BytesIO()
        deck.save(memory)
        parts = unpack(memory.getvalue())
        op = dict(OP, series=2)
        page = "ppt/slides/slide1.xml"
        delta = pair.revise_point(parts, page, op)
        actual = pack({**parts, **delta})
        self.assertEqual(pair.audit_point(unpack(actual), page, op)["cell"], "C3")
        opened = Presentation(BytesIO(actual)).slides[0].shapes[0].chart
        self.assertEqual(list(opened.series[1].values), [1.5, -0.4])
        self.assertEqual(list(opened.series[0].values), [5.7, 6.1])

    def test_standalone_readback(self):
        tmp = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
        tmp.mkdir(parents=True, exist_ok=True)
        try:
            root = Path(tmp)
            ppt, spec = root / "fermentation.pptx", root / "check.json"
            old = series_fixture()
            ppt.write_bytes(pack({**old, **pair.revise_point(old, PAGE, OP)}))
            spec.write_bytes(json.dumps(OP).encode())
            readback = subprocess.run([sys.executable, "-B", "-S", str(SCRIPTS / "cache_pair.py"),
                                       str(ppt), PAGE, str(spec)], capture_output=True, timeout=12)
            self.assertEqual(readback.returncode, 0, readback.stderr)
            self.assertEqual(json.loads(readback.stdout)["cell"], "AB7")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
