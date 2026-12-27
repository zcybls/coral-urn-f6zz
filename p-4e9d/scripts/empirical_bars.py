import sys; sys.dont_write_bytecode = True

import argparse
from decimal import Decimal, InvalidOperation
from io import BytesIO
import json
import math
from pathlib import Path
import posixpath
import re
import xml.etree.ElementTree as ET
from zipfile import BadZipFile, ZipFile
from talk_proof import _estimated_lines, _width_in_ems

try:
    from pptx.chart.data import CategoryChartData
    from pptx.dml.color import RGBColor
    from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_TICK_LABEL_POSITION
    from pptx.util import Pt
    from pptx.enum.chart import XL_AXIS_CROSSES, XL_LEGEND_POSITION, XL_MARKER_STYLE
    from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
    from pptx.oxml.xmlchemy import OxmlElement
except ImportError:
    CategoryChartData = None


C = "{http://schemas.openxmlformats.org/drawingml/2006/chart}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
X = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def chart_series(plot):
    """Use a single category axis and unit. Keep labels and workbook columns in source order."""
    require(isinstance(plot, dict), "Expected a chart specification")
    require(plot.get("type", "column") in ("column", "bar", "line"), "Unknown chart type")
    labels, unit = plot.get("categories"), plot.get("unit")
    require(isinstance(labels, list) and labels, "Each category needs one value")
    fields = [*labels, unit]
    if "series" in plot:
        raw = plot["series"]
        require(isinstance(raw, list) and 2 <= len(raw) <= 4 and "values" not in plot,
                "Use two to four named series instead of a second list of values")
        if "legend" in plot:
            fields.append(plot["legend"])
    else:
        raw = [plot]
    rows = []
    for data in raw:
        require(isinstance(data, dict) and data.get("unit", unit) == unit,
                "Every series must use the common measurement unit")
        name = data.get("legend", data.get("name"))
        require(data.get("name", name) == name, "Conflicting series names")
        fields.append(name)
        values = data.get("values")
        require(isinstance(values, list) and len(values) == len(labels), "Each category needs one value")
        require(all(type(v) in (int, float) and -1e100 <= v <= 1e100 for v in values),
                "Expected finite numeric observations in the chart range")
        rows.append({"legend": name, "values": values})
    for phrase in fields:
        require(isinstance(phrase, str) and phrase.strip() and phrase == phrase.strip()
                and phrase.isprintable() and not phrase.startswith("="),
                "Use plain, nonempty category names, measurement labels and units")
    require(len(set(labels)) == len(labels), "Duplicate categories would pool distinct observations")
    require(len({row["legend"] for row in rows}) == len(rows), "Use distinct series names")
    return rows


def _chart_data(plot):
    rows = chart_series(plot)
    values = [v for row in rows for v in row["values"]]
    name = rows[0]["legend"] if len(rows) == 1 else plot.get("legend", "")
    return plot["categories"], values, name, plot["unit"], rows, plot.get("type", "column")


def chart_inputs(plot):
    return _chart_data(plot)[:4]


def tick_spacing(values):
    span = max(0, max(values)) - min(0, min(values))
    if not span:
        return 0.2
    require(span >= 1e-95, "Scale tiny measurements to a readable unit")
    target = span / 5
    decade = 10 ** math.floor(math.log10(target))
    return next(step * decade for step in (1, 2, 2.5, 5, 10) if step * decade >= target)


def chart_bounds(values):
    lo, hi = min(0, min(values)), max(0, max(values))
    tick = Decimal(str(tick_spacing(values)))
    def padded(magnitude):
        return float((int(Decimal(str(magnitude)) / tick) + 1) * tick)
    return -padded(-lo) if lo < 0 else 0, padded(hi) if hi > 0 else (0 if lo else 1)


def ink_format(values):
    places = max(0, max(-Decimal(str(v)).normalize().as_tuple().exponent for v in values))
    if places > 6 or any(abs(v) >= 1e7 for v in values):
        return "0.######E+00;-0.######E+00;0"
    positive = "0" + ("." + "#" * places if places else "")
    return positive + ";-" + positive + ";0"


def font_style(font, size, ink):
    font.name = "Arial"
    font.size = Pt(size)
    font.color.rgb = RGBColor.from_string(ink)


def luminance(rgb):
    values = [channel / 255 for channel in bytes.fromhex(rgb.lstrip("#"))]
    require(len(values) == 3, "Use a six-digit sRGB color")
    linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in values]
    return sum(channel * weight for channel, weight in zip(linear, (.2126, .7152, .0722)))


def wcag_contrast(foreground, background):
    dark, light = sorted((luminance(foreground), luminance(background)))
    return (light + .05) / (dark + .05)


def readable_ink(preferred, background):
    if wcag_contrast(preferred, background) >= 4.5:
        return preferred
    return max(("FFFFFF", "000000"), key=lambda color: wcag_contrast(color, background))


def _edge(props, side, thickness, ink):
    edge = OxmlElement("a:ln" + side)
    edge.set("w", str(int(Pt(thickness))))
    if thickness:
        fill = OxmlElement("a:solidFill")
        color = OxmlElement("a:srgbClr")
        color.set("val", ink)
        fill.append(color)
        edge.append(fill)
        dash = OxmlElement("a:prstDash")
        dash.set("val", "solid")
        edge.append(dash)
    else:
        edge.append(OxmlElement("a:noFill"))
    props.append(edge)


def draw_table(slide, box, spec, background, scale, reduction):
    """Place a native three-rule table. Allocate columns by longest word and total label width."""
    rows = [spec["headers"], *spec["rows"]]
    x, y, width, height = box
    ncols = len(rows[0])
    pad = min(5 * scale, width / (12 * ncols))
    columns = list(zip(*rows))
    longest = [max(_width_in_ems(word) for value in col for word in value.split()) for col in columns]
    desired = [max(_width_in_ems(value) for value in col) for col in columns]
    weights = [max(3.0, token, math.sqrt(6 * total)) for token, total in zip(longest, desired)]
    widths = [2*pad + (width - 2*pad*ncols)*weight/sum(weights) for weight in weights]
    # Reserve padding and line spacing before writing any shape coordinates.
    size = min(max(11, 17 - reduction) * scale,
               min((w-2*pad) / max(1, token * 1.13) for w, token in zip(widths, longest)))
    while True:
        units = [max(len(_estimated_lines({"points": size * 1.08, "box": [0, 0, w-2*pad, height],
                                          "text": text})) for w, text in zip(widths, row)) for row in rows]
        required = [max(1, lines) * size * 1.35 + 2 * scale for lines in units]
        if sum(required) <= height:
            break
        size *= .93
        require(size >= 1, "Split this table across slides to retain readable cells")
    spare = (height - sum(required)) / len(rows)
    heights = [h + spare for h in required]
    shape = slide.shapes.add_table(len(rows), ncols, *(Pt(n) for n in box))
    shape.name = "Reported measurements"
    table = shape.table
    table.first_row = table.horz_banding = table.vert_banding = False
    for j, value in enumerate(widths):
        table.columns[j].width = Pt(value)
    frames = []
    ink = readable_ink("143752", background)
    rule = readable_ink("087F79", background)
    for i, row in enumerate(rows):
        table.rows[i].height = Pt(heights[i])
        left = x
        for j, value in enumerate(row):
            cell = table.cell(i, j)
            cell.margin_left = cell.margin_right = Pt(pad)
            cell.margin_top = cell.margin_bottom = Pt(scale)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            props = cell._tc.get_or_add_tcPr()
            for side, weight in (("L", 0), ("R", 0), ("T", 1.8 if not i else 0),
                                 ("B", 1.8 if i == len(rows)-1 else .9 if not i else 0)):
                _edge(props, side, weight, rule)
            cell.fill.solid()
            cell.fill.fore_color.rgb = RGBColor.from_string(background)
            frame = cell.text_frame
            frame.auto_size, frame.word_wrap = MSO_AUTO_SIZE.NONE, True
            para = frame.paragraphs[0]
            para.alignment = PP_ALIGN.LEFT if not j else PP_ALIGN.CENTER
            para.space_before = para.space_after = Pt(0)
            run = para.add_run()
            run.text, run.font.bold = value, i == 0
            font_style(run.font, size, ink)
            frames.append((f"Table row {i+1}, column {j+1}",
                           [left+pad, y+scale, widths[j]-2*pad, heights[i]-2*scale], value, size, ink))
            left += widths[j]
        y += heights[i]
    return frames


def audit_table(slide, spec):
    shapes = [shape for shape in slide.shapes if shape.has_table]
    require(len(shapes) == 1, "Expected one editable evidence table")
    table = shapes[0].table
    rows = [spec["headers"], *spec["rows"]]
    require([[cell.text for cell in row.cells] for row in table.rows] == rows, "Table contents changed")
    for i, row in enumerate(table.rows):
        for cell in row.cells:
            props = cell._tc.get_or_add_tcPr()
            for side in ("T", "B", "L", "R"):
                edge = props.find(A + "ln" + side)
                visible = side == "T" and i == 0 or side == "B" and i in (0, len(rows)-1)
                require(edge is not None and (edge.find(A + "solidFill") is not None) == visible,
                        "Table rules changed")
                if visible:
                    target = .9 if side == "B" and i == 0 else 1.8
                    require(int(edge.get("w")) == int(Pt(target)), "Table rule width changed")


def draw_bars(slide, box, plot, dark=False, background=None):
    """Embed signed measurements in an editable native chart and worksheet."""
    labels, values, name, unit, rows, kind = _chart_data(plot)
    require(CategoryChartData is not None, "Native charts require python-pptx")
    require(len(box) == 4 and all(type(v) in (int, float) and math.isfinite(v) for v in box)
            and min(box[2:]) > 0, "Provide a valid chart box in points")
    palette = (("65E4C2", "FFBF70", "98C7FF", "ECB6F1") if dark else
               ("087F79", "B14D14", "3059A3", "854682"))
    ink, grid = ("F6FBFF", "4B6578") if dark else ("143752", "D0DEE5")
    background = background or ("143752" if dark else "FFFFFF")
    ink = readable_ink(ink, background)
    data = CategoryChartData()
    data.categories = labels
    for row in rows:
        data.add_series(row["legend"], row["values"], number_format=ink_format(row["values"]))
    native = {"column": XL_CHART_TYPE.COLUMN_CLUSTERED, "bar": XL_CHART_TYPE.BAR_CLUSTERED,
              "line": XL_CHART_TYPE.LINE_MARKERS}
    shape = slide.shapes.add_chart(native[kind], *[Pt(n) for n in box], data)
    shape.name = "Measured series - " + (name or unit)
    chart = shape.chart
    surface = OxmlElement("c:spPr")
    fill = OxmlElement("a:solidFill")
    color = OxmlElement("a:srgbClr")
    color.set("val", background)
    fill.append(color)
    surface.append(fill)
    chart._chartSpace.insert_element_before(surface, "c:txPr", "c:externalData", "c:printSettings", "c:extLst")
    chart.has_title = False
    chart.has_legend = len(rows) > 1
    if chart.has_legend:
        chart.legend.position = XL_LEGEND_POSITION.BOTTOM
        chart.legend.include_in_layout = False
        font_style(chart.legend.font, 11, ink)
    markers = (XL_MARKER_STYLE.CIRCLE, XL_MARKER_STYLE.DIAMOND,
               XL_MARKER_STYLE.SQUARE, XL_MARKER_STYLE.TRIANGLE)
    for i, series in enumerate(chart.series):
        color = RGBColor.from_string(palette[i])
        if kind == "line":
            # OOXML line series have no invertIfNegative element.
            series.smooth = False
            series.format.line.color.rgb = color
            series.format.line.width = Pt(2.3)
            series.marker.style = markers[i]
            series.marker.size = 7
            series.marker.format.fill.solid()
            series.marker.format.fill.fore_color.rgb = color
            series.marker.format.line.color.rgb = color
        else:
            series.invert_if_negative = False
            series.format.fill.solid()
            series.format.fill.fore_color.rgb = color
            series.format.line.fill.background()
    pane = chart.plots[0]
    if kind != "line":
        pane.gap_width = 85
    # Avoid colliding labels when traces cross or columns are densely grouped.
    if len(values) <= 12 and (kind != "line" or len(rows) == 1):
        pane.has_data_labels = True
        display = pane.data_labels
        display.show_value = True
        display.position = XL_LABEL_POSITION.ABOVE if kind == "line" else XL_LABEL_POSITION.OUTSIDE_END
        display.number_format = ink_format(values)
        display.number_format_is_linked = False
        font_style(display.font, 12 if len(rows) == 1 else 10, ink)
        display.font.bold = True
    horizon, axis = chart.category_axis, chart.value_axis
    horizon.tick_label_position = XL_TICK_LABEL_POSITION.LOW
    horizon.format.line.color.rgb = RGBColor.from_string(ink)
    horizon.format.line.width = Pt(1.1)
    font_style(horizon.tick_labels.font, 12, ink)
    axis.minimum_scale, axis.maximum_scale = chart_bounds(values)
    axis.major_unit = tick_spacing(values)
    axis.crosses = XL_AXIS_CROSSES.AUTOMATIC
    axis.has_major_gridlines = True
    axis.major_gridlines.format.line.color.rgb = RGBColor.from_string(grid)
    axis.major_gridlines.format.line.width = Pt(0.65)
    axis.tick_labels.number_format = "General"
    font_style(axis.tick_labels.font, 10, ink)
    axis.has_title = True
    axis.axis_title.text_frame.text = f"{name} ({unit})" if name else unit
    font_style(axis.axis_title.text_frame.paragraphs[0].font, 12, ink)
    return shape


def xml_file(package, part):
    require(package.namelist().count(part) == 1, "Missing or repeated package member " + part)
    return ET.fromstring(package.read(part))


def decode_target(value):
    """Decode contiguous percent bytes as UTF-8. Plus signs are literal in part paths."""
    return re.sub(r"(?:%[0-9A-Fa-f]{2})+",
                  lambda m: bytes.fromhex(m[0].replace("%", "")).decode("utf-8"), value)


def related(package, source, rid, kind):
    folder, base = posixpath.split(source)
    edges = xml_file(package, posixpath.join(folder, "_rels", base + ".rels"))
    targets = [edge for edge in edges if edge.get("Id") == rid]
    require(len(targets) == 1 and targets[0].get("Type", "").endswith("/" + kind)
            and targets[0].get("TargetMode", "Internal") == "Internal",
            "Missing or external " + kind + " relationship")
    target = decode_target(targets[0].attrib["Target"])
    path = posixpath.normpath(posixpath.join(folder, target)).lstrip("/")
    require(not path.startswith("../"), "Invalid chart package path")
    return path


def cache_points(folder, number):
    count = folder.find(C + "ptCount")
    require(count is not None and int(count.get("val")) == number, "Wrong cache point count")
    marks = folder.findall(C + "pt")
    points = {int(n.get("idx")): n.findtext(C + "v") for n in marks}
    require(len(marks) == number and set(points) == set(range(number)),
            "Missing or duplicate point index")
    return [points[i] for i in range(number)]


def read_cells(payload):
    with ZipFile(BytesIO(payload)) as book:
        manifest = xml_file(book, "xl/workbook.xml")
        tabs = manifest.findall(X + "sheets/" + X + "sheet")
        require(len(tabs) == 1, "Expected one source worksheet")
        sheet = related(book, "xl/workbook.xml", tabs[0].attrib[R], "worksheet")
        grid = xml_file(book, sheet)
        pool = xml_file(book, "xl/sharedStrings.xml")
        phrases = ["".join(token.text or "" for token in entry.iter(X + "t"))
                   for entry in pool.findall(X + "si")]
        cells = {}
        for cell in grid.iter(X + "c"):
            addr = cell.attrib["r"]
            require(addr not in cells and cell.find(X + "f") is None,
                    "Duplicate or formula-backed chart cell")
            val = cell.findtext(X + "v")
            mode = cell.get("t", "n")
            require(val is not None and mode in ("n", "s"), "Unsupported data cell type")
            if mode == "s":
                require(0 <= int(val) < len(phrases), "Invalid shared string")
                cells[addr] = phrases[int(val)]
            else:
                cells[addr] = Decimal(val)
        return tabs[0].attrib["name"], cells


def check_links(ser, worksheet, labels, expected, name, column="B"):
    length = len(labels)
    def column_range(letter):
        start = f"${letter}$2"
        return start if length == 1 else f"{start}:${letter}${length+1}"
    specs = [("tx", "str", f"${column}$1", [name]),
             ("cat", "str", column_range("A"), labels), ("val", "num", column_range(column), expected)]
    for role, dtype, address, exact in specs:
        link = ser.find(C + role + "/" + C + dtype + "Ref")
        require(link is not None, "Chart must link to its workbook")
        reference = link.findtext(C + "f")
        valid = {worksheet + "!" + address}
        if length == 1 and role != "tx":
            valid.add(worksheet + "!" + address + ":" + address)
        require(reference in valid, "Chart data references a different worksheet range")
        cache = link.find(C + dtype + "Cache")
        require(cache is not None, "Chart cache missing")
        values = cache_points(cache, len(exact))
        if role == "val":
            values = [Decimal(n) for n in values]
        require(values == exact, "Chart cache disagrees with the evidence for " + role)


def review_plot(package, part, index, plot):
    labels, values, name, unit, rows, kind = _chart_data(plot)
    root = xml_file(package, part)
    pane = root.find(".//" + C + ("lineChart" if kind == "line" else "barChart"))
    area = root.find(".//" + C + "plotArea")
    require(pane is not None and sum(child.tag.endswith("Chart") for child in area) == 1,
            "Unexpected native chart type")
    if kind != "line":
        require(pane.find(C + "barDir").get("val") == ("col" if kind == "column" else "bar"),
                "Native chart orientation changed")
    require(pane.find(C + "grouping").get("val") == ("standard" if kind == "line" else "clustered"),
            "Chart grouping changed")
    series = pane.findall(C + "ser")
    require(len(root.findall(".//" + C + "ser")) == len(series) == len(rows),
            "Chart series count changed")
    if len(rows) > 1:
        require(root.find(".//" + C + "legend") is not None, "Missing chart legend")
    for i, item in enumerate(series):
        require(all(item.find(C + key).get("val") == str(i) for key in ("idx", "order")),
                "Chart series order changed")
        invert = item.findall(C + "invertIfNegative")
        if kind == "line":
            require(not invert and not any(node.get("val") != "0" for node in item.findall(C + "smooth")),
                    "Line style changed")
        else:
            require(len(invert) == 1 and invert[0].get("val") == "0", "Negative inversion must be off")
    axis = root.find(".//" + C + "valAx")
    visible = "".join(t.text or "" for t in axis.find(C + "title").iter(A + "t"))
    require(visible == (f"{name} ({unit})" if name else unit), "Measurement or unit title changed")
    scale = axis.find(C + "scaling")
    lo, hi = [float(scale.find(C + item).get("val")) for item in ("min", "max")]
    require(math.isfinite(lo) and math.isfinite(hi) and lo < hi and
            lo <= min(0, min(values)) and hi >= max(0, max(values)), "Axis clips zero or observations")
    interval = float(axis.find(C + "majorUnit").get("val"))
    require(math.isfinite(interval) and interval > 0 and abs(lo / interval - round(lo / interval)) < 1e-6,
            "The major ticks do not include zero")
    category = root.find(".//" + C + "catAx")
    cross = category.find(C + "crosses")
    require(cross is not None and cross.get("val") == "autoZero" and category.find(C + "crossesAt") is None,
            "Chart baseline moved from zero")
    require(all(n.get("val") == "minMax" for n in root.iter(C + "orientation")),
            "Axis direction is reversed")
    rid = root.find(C + "externalData").attrib[R]
    path = related(package, part, rid, "package")
    require(path.endswith(".xlsx") and package.namelist().count(path) == 1, "Missing embedded workbook")
    worksheet, cells = read_cells(package.read(path))
    required = {f"A{row}": label for row, label in enumerate(labels, 2)}
    for i, (item, row) in enumerate(zip(series, rows)):
        column = chr(ord("B") + i)
        expected = [Decimal(str(n)) for n in row["values"]]
        check_links(item, worksheet, labels, expected, row["legend"], column)
        required[column + "1"] = row["legend"]
        for n, number in enumerate(expected, 2):
            required[column + str(n)] = number
    require(required == cells, "Worksheet observations disagree with the evidence")
    result = {"page": index, "part": part, "workbook": path, "categories": labels,
              "type": kind, "unit": unit, "legend": name, "axis_bounds": [lo, hi],
              "negatives": sum(n < 0 for n in values), "inversion": False,
              "worksheet_equal": True, "cache_equal": True}
    if len(rows) == 1:
        result["values"] = values
    else:
        result["series"] = rows
    return result


def audit_bars(deck: Path, plots: dict):
    """Reopen and follow slide → chart → workbook relationships in presentation order."""
    require(isinstance(plots, dict) and all(type(i) is int and i > 0 for i in plots),
            "Use one-based page numbers for the expected charts")
    checked = []
    try:
        with ZipFile(deck) as archive:
            main = "ppt/presentation.xml"
            presentation = xml_file(archive, main)
            sequence = presentation.findall("./{*}sldIdLst/{*}sldId")
            require(not plots or max(plots) <= len(sequence), "Chart slide is missing")
            for i, identifier in enumerate(sequence, 1):
                page = related(archive, main, identifier.attrib[R], "slide")
                links = list(xml_file(archive, page).iter(C + "chart"))
                require(len(links) == int(i in plots), f"Unexpected or missing chart on slide {i}")
                if links:
                    part = related(archive, page, links[0].attrib[R], "chart")
                    checked.append(review_plot(archive, part, i, plots[i]))
    except (KeyError, AttributeError, TypeError, IndexError, BadZipFile, OSError, InvalidOperation,
            ET.ParseError, OverflowError) as error:
        raise ValueError("Invalid presentation, chart XML or workbook data") from error
    return checked


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Audit signed PowerPoint charts against evidence JSON.")
    parser.add_argument("presentation", type=Path)
    parser.add_argument("measurements", type=Path, help="JSON mapping one-based page numbers to plot data")
    opts = parser.parse_args()
    try:
        raw = json.loads(opts.measurements.read_text(encoding="utf-8-sig"))
        result = audit_bars(opts.presentation, {int(i): spec for i, spec in raw.items()})
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))
