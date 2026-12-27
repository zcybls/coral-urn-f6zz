"""Editable academic page layouts shared by template builds and appended slides."""
import sys
sys.dont_write_bytecode = True

from collections import ChainMap
from copy import deepcopy
from io import BytesIO
import math
import re
import unicodedata
from xml.etree import ElementTree as ET

from cache_pair import decimal_value
from deck_inventory import backdrop, wcag_contrast
from revision_room import ensure

try:
    from PIL import Image
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.dml.color import RGBColor
    from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION, XL_TICK_LABEL_POSITION
    from pptx.enum.shapes import MSO_SHAPE, PP_PLACEHOLDER
    from pptx.enum.text import MSO_AUTO_SIZE, MSO_ANCHOR, PP_ALIGN
    from pptx.oxml.ns import qn
    from pptx.oxml.xmlchemy import OxmlElement
    from pptx.util import Inches, Pt
except ImportError:
    Presentation = None  # Inspection, byte patches and verification still work without python-pptx.


def new_book():
    ensure(Presentation is not None, "Generation needs python-pptx and Pillow")
    book = Presentation()
    book.slide_width, book.slide_height = Inches(40/3), Inches(7.5)
    return book


def _lines(value):
    return "\n".join(map(str, value)) if isinstance(value, (list, tuple)) else str(value)


BOLD = re.compile(r"\*\*([^*\n]+)\*\*")


def plain(text):
    return BOLD.sub(r"\1", _lines(text))


def _width(text):
    # Approximate glyph advances in em, with a separate allowance for font substitution.
    return sum(1 if unicodedata.east_asian_width(c) in "WF" else
               .31 if c in " fjiltI1.,:;!|'" else .86 if c in "MW@%&" else
               .68 if c.isupper() else .55 for c in text)


def _fit(text, width, height, preferred, gap):
    lines = plain(text).split("\n")
    lengths = [_width(s) for s in lines]
    size = max(10, round(preferred * 2) / 2)
    while True:
        rows = sum(max(1, math.ceil(n * size / max(1, .85 * width))) for n in lengths)
        if rows * 1.32 * size + (len(lines) - 1) * gap <= height:
            return size, False
        if size <= 10:
            return 10, True
        size = max(10, size - .5)


def _rgb(value):
    return RGBColor.from_string(value)


def _fill(fill, color):
    fill.solid()
    fill.fore_color.rgb = _rgb(color)


def _ink(dark, canvas=None):
    colors = (("F6FAFE", "CFDFED", "7AE4DD", "193C52") if dark else
              ("103451", "415B70", "006B72", "ECF4F6"))
    if not canvas:
        return colors
    fallback = "FFFFFF" if dark else "000000"
    return tuple(c if wcag_contrast(c, canvas) >= 4.5 else fallback for c in colors[:3]) + colors[3:]


def _style(frame, text, width, height, size, color, bold=False, align=None, gap=0):
    size, dense = _fit(text, width, height, size, gap)
    frame.clear()
    frame.auto_size = MSO_AUTO_SIZE.NONE
    frame.word_wrap = True
    frame.vertical_anchor = MSO_ANCHOR.MIDDLE
    frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = Pt(0)
    for i, line in enumerate(_lines(text).split("\n")):
        p = frame.add_paragraph() if i else frame.paragraphs[0]
        p.alignment = align or PP_ALIGN.LEFT
        p.space_before = Pt(gap if i else 0)
        p.space_after = Pt(0)
        p.line_spacing = 1.08
        for j, fragment in enumerate(BOLD.split(line)):
            if not fragment:
                continue
            r = p.add_run()
            r.text = fragment
            r.font.name = "Calibri"
            r.font.size = Pt(size)
            r.font.bold = bold or bool(j % 2)
            r.font.color.rgb = _rgb(color)
    return dense


def _text(slide, name, box, value, size, color, bold=False, align=None,
          gap=0, bg=None, inset=0, warnings=None):
    shape = slide.shapes.add_textbox(*(Pt(x) for x in box))
    shape.name = name
    if bg:
        _fill(shape.fill, bg)
    frame = shape.text_frame
    dense = _style(frame, value, box[2] - 2*inset, box[3], size, color, bold, align, gap)
    frame.margin_left = frame.margin_right = Pt(inset)
    if dense and warnings is not None:
        warnings.append(f"{name} reached 10 pt. Check wrapping and overflow in the rendered page.")
    return shape


def _bar(slide, name, box, color):
    shape = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, *(Pt(x) for x in box))
    shape.name = name
    _fill(shape.fill, color)
    shape.line.fill.background()
    shape.shadow.inherit = False


def add_picture(slide, box, content, caption=None, name="Figure", dark=False):
    """Contain the unmodified pixel rectangle, even when JPEG X and Y DPI differ."""
    x, y, w, h = box
    ensure(w > 0 and h > 0, "The picture needs a nonempty rectangle")
    if caption:
        caption_h = min(.32*h, max(19, min(42, .12*h)))
        _text(slide, "Caption", (x, y+h-caption_h, w, caption_h), caption,
              13, _ink(dark)[1], align=PP_ALIGN.CENTER)
        h -= caption_h + min(4, .03*h)
    with Image.open(BytesIO(content)) as image:
        iw, ih = image.size
    ratio = min(w / iw, h / ih)
    pw, ph = iw * ratio, ih * ratio
    shape = slide.shapes.add_picture(BytesIO(content), Pt(x+(w-pw)/2), Pt(y+(h-ph)/2), Pt(pw), Pt(ph))
    shape.name = name
    return shape


def chart_spec(entry):
    if "chart" in entry:
        spec = dict(entry["chart"])
    else:
        legacy = entry["columns"]
        spec = {"kind": "column", "categories": legacy["groups"], "axis_title": legacy["quantity"],
                "series": [{"name": legacy["quantity"], "values": legacy["readings"]}]}
    spec.setdefault("kind", "column")
    spec.setdefault("name", spec.get("shape") or "Assay")
    return spec


def _chart(slide, spec, box, scale, dark):
    kinds = {"column": XL_CHART_TYPE.COLUMN_CLUSTERED, "bar": XL_CHART_TYPE.BAR_CLUSTERED,
             "line": XL_CHART_TYPE.LINE}
    categories, series = spec["categories"], spec["series"]
    ensure(spec["kind"] in kinds and categories and series, "Chart requires a kind, categories and series")
    data = CategoryChartData()
    data.categories = [str(label) for label in categories]
    readings = []
    for row in series:
        values = [decimal_value(v) for v in row["values"]]
        ensure(len(values) == len(categories), "One chart value is required per category")
        data.add_series(str(row["name"]), values)
        readings.extend(values)
    frame = slide.shapes.add_chart(kinds[spec["kind"]], *(Pt(v) for v in box), data)
    frame.name = spec["name"]
    chart = frame.chart
    palette = (("8CBFFF", "5EDED6", "FFC981", "D7B4EE") if dark else
               ("1C5481", "098580", "C77A2C", "7857A5"))
    for i, item in enumerate(chart.series):
        color = palette[i % len(palette)]
        if spec["kind"] == "line":
            item.format.line.color.rgb = _rgb(color)
            item.format.line.width = Pt(2.6)
            item.smooth = False
        else:
            item.invert_if_negative = False
            _fill(item.format.fill, color)
    chart.font.size = Pt(max(10, 14 * scale))
    chart.font.color.rgb = _rgb(_ink(dark)[0])
    if min(readings) < 0:
        # Keep the category names at the plot edge, away from bars crossing zero.
        chart.category_axis.tick_label_position = XL_TICK_LABEL_POSITION.LOW
    chart.has_legend = len(series) > 1
    if chart.has_legend:
        chart.legend.position = XL_LEGEND_POSITION.BOTTOM
        chart.legend.include_in_layout = False
    if spec.get("title"):
        chart.has_title = True
        chart.chart_title.text_frame.text = str(spec["title"])
        for paragraph in chart.chart_title.text_frame.paragraphs:
            paragraph.font.size = Pt(max(10, 17 * scale))
            paragraph.font.bold = True
            paragraph.font.color.rgb = _rgb(_ink(dark)[0])
    if spec.get("axis_title"):
        chart.value_axis.has_title = True
        chart.value_axis.axis_title.text_frame.text = str(spec["axis_title"])
    if min(readings) >= 0:
        chart.value_axis.minimum_scale = 0
    elif max(readings) <= 0:
        chart.value_axis.maximum_scale = 0


def table_rows(entry):
    table = entry["table"]
    if isinstance(table, dict):
        header = table.get("header", table.get("headers"))
        table = ([header] if header else []) + table["rows"]
    ensure(isinstance(table, list) and len(table) >= 2 and table[0] and
           all(isinstance(row, list) and len(row) == len(table[0]) for row in table),
           "A table needs rectangular rows and a header")
    return [list(map(plain, row)) for row in table]


def _borders(cell, first, last):
    # Direct tcPr formatting overrides theme borders, including implicit internal grid lines.
    props = cell._tc.get_or_add_tcPr()
    for edge in reversed(("L", "R", "T", "B")):
        weight = 1.6 if (edge == "T" and first or edge == "B" and last) else (
            1.1 if first and edge == "B" else 0)
        line = OxmlElement("a:ln" + edge)
        line.set("w", str(int(Pt(weight))))
        if weight:
            solid = OxmlElement("a:solidFill")
            ink = OxmlElement("a:srgbClr")
            ink.set("val", "23465D")
            solid.append(ink)
            line.append(solid)
        else:
            line.append(OxmlElement("a:noFill"))
        props.insert(0, line)


def _table(slide, entry, box, scale, warnings):
    rows = table_rows(entry)
    n, m = len(rows), len(rows[0])
    spec = entry["table"] if isinstance(entry["table"], dict) else {}
    zebra = spec.get("zebra", entry.get("zebra", False))
    x, y, w, h = box
    height = min(h, n * 50 * scale)
    shape = slide.shapes.add_table(n, m, Pt(x), Pt(y+(h-height)/2), Pt(w), Pt(height))
    shape.name = "Readings"
    table = shape.table
    table.first_row = table.horz_banding = table.vert_banding = False
    dense = False
    for i, row in enumerate(rows):
        for j, val in enumerate(row):
            cell = table.cell(i, j)
            cell.margin_left = cell.margin_right = Pt(min(7, .04*w/m))
            cell.margin_top = cell.margin_bottom = Pt(0)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            bg = "E6EDF1" if i == 0 else ("F3F7F9" if zebra and i % 2 == 0 else "FFFFFF")
            _fill(cell.fill, bg)
            _borders(cell, i == 0, i == n-1)
            dense |= _style(cell.text_frame, val, w/m - 2*cell.margin_left.pt, height/n,
                            16*scale, "17384F", i == 0, PP_ALIGN.LEFT if j == 0 else PP_ALIGN.CENTER)
    if dense:
        warnings.append("A table cell reached 10 pt. Inspect long labels and row heights.")


def _metrics(slide, data, box, scale, dark, warnings):
    rows = [{"label": k, "value": v} for k, v in data.items()] if isinstance(data, dict) else data
    ensure(2 <= len(rows) <= 4, "Use two to four metrics")
    x, y, w, h = box
    gap = .018*w
    width = (w-(len(rows)-1)*gap) / len(rows)
    height = min(172*scale, h)
    y += (h-height)/2
    fg, muted, accent, panel = _ink(dark)
    for i, row in enumerate(rows):
        left = x + (width+gap)*i
        if not isinstance(row, dict):
            row = {"label": row[0], "value": row[1]}
        label = row.get("label", row.get("name", row.get("title", "")))
        value = str(row.get("value", ""))
        unit = str(row.get("unit", ""))
        if unit:
            value += ("" if unit.startswith(("%", "‰", "×")) else " ") + unit
        note = row.get("note", row.get("detail"))
        name = "Metric %d" % (i+1)
        _bar(slide, name, (left, y, width, height), panel)
        _bar(slide, name+" rule", (left, y, width, 2), accent)
        opts = dict(align=PP_ALIGN.CENTER, warnings=warnings)
        _text(slide, name+" value", (left, y+.06*height, width, .49*height),
              value, 36*scale, accent, True, **opts)
        _text(slide, name+" label", (left, y+.55*height, width, (.21 if note else .32)*height),
              label, 17*scale, fg, True, **opts)
        if note:
            _text(slide, name+" note", (left, y+.76*height, width, .21*height),
                  note, 13*scale, muted, **opts)


def _panels(slide, data, box, scale, dark, warnings):
    sides = [data["left"], data["right"]] if isinstance(data, dict) else data
    ensure(len(sides) == 2, "two_column takes two panels")
    x, y, w, h = box
    fg, muted, accent, panel = _ink(dark)
    for index, side in enumerate(sides):
        name = ("Left", "Right")[index]
        item = side if isinstance(side, dict) else {"body": side}
        title = item.get("heading", item.get("title", item.get("label", "")))
        body = next((item[k] for k in ("remarks", "body", "text", "items", "bullets", "content")
                     if k in item), "")
        left, width = x+index*.51*w, .49*w
        _bar(slide, name+" panel", (left, y, width, h), panel)
        _bar(slide, name+" rule", (left, y, width, 2.4), accent if index else fg)
        inside = left + .055*width
        offset = min(.26*h, 69*scale) if title else .035*h
        if title:
            _text(slide, name+" title", (inside, y+.025*h, .89*width, offset-.025*h),
                  title, 21*scale, accent if index else fg, True, warnings=warnings)
        if body:
            frame = _text(slide, name+" body", (inside, y+offset, .89*width, .96*h-offset),
                          body, 17*scale, fg, gap=6, warnings=warnings).text_frame
            frame.vertical_anchor = MSO_ANCHOR.TOP


def _layout(layouts, number, requested, warnings):
    if type(requested) is int and 0 <= requested < len(layouts):
        return layouts[requested]
    if requested is not None:
        warnings.append(f"Layout {requested!r} unavailable. Selected a compatible layout.")
    for kind in (("title", "blank", "titleOnly") if number == 1 else ("blank", "titleOnly")):
        for layout in layouts:
            if layout._element.get("type") == kind:
                return layout
    return min(layouts, key=lambda layout: len(layout.placeholders))


def _canvas(parts, layout, slide):
    # The slide is not yet in the archive. Point a virtual slide at its real layout chain.
    rels = ET.Element("Relationships")
    ET.SubElement(rels, "Relationship", Type="/slideLayout", Target=str(layout.part.partname))
    virtual = ChainMap({"ppt/slides/_rels/current.xml.rels": ET.tostring(rels)}, parts)
    _, canvas = backdrop(virtual, "ppt/slides/current.xml", slide._element)
    return canvas


def _footer(slide, layout, w, h, number, standalone):
    roles = {PP_PLACEHOLDER.DATE, PP_PLACEHOLDER.FOOTER, PP_PLACEHOLDER.SLIDE_NUMBER}
    for ghost in list(slide.placeholders):
        if ghost.placeholder_format.type not in roles and not ghost.text.strip():
            ghost._element.getparent().remove(ghost._element)
    if standalone:
        return .89*h
    # python-pptx skips these latent placeholders when cloning a slide layout.
    limit = .92*h
    for ph in layout.placeholders:
        role = ph.placeholder_format.type
        if role not in roles:
            continue
        bounds = (ph.left, ph.top, ph.width, ph.height)
        if any(v is None for v in bounds):
            continue
        x, y, width, height = (v.pt for v in bounds)
        if x < 0 or y < 0 or min(width, height) <= 0 or x+width > w+.001 or y+height > h+.001:
            continue
        if y > .65*h:
            limit = min(limit, y-.012*h)
        slide.shapes.clone_placeholder(ph)
        fresh = slide.shapes[-1]
        # Keep editable footer text and live numbering. Never paste the designer's sample date.
        if role == PP_PLACEHOLDER.SLIDE_NUMBER:
            field = ph._element.find(".//" + qn("a:fld"))
            if field is not None:
                copied = deepcopy(field)
                label = copied.find(qn("a:t"))
                if label is not None:
                    label.text = str(number)
                fresh.text_frame.paragraphs[0]._p.append(copied)
        elif role == PP_PLACEHOLDER.DATE and ph._element.find(".//" + qn("a:fld")) is not None:
            # A completely missing run makes LibreOffice show the layout's cached sample date.
            fresh.text_frame.paragraphs[0].add_run().text = ""
            fresh.text_frame.word_wrap = False
        elif ph.text.strip():
            fresh.text = ph.text
    return limit


def _regions(keys, box):
    x, y, w, h = box
    if "remarks" in keys and len(keys) == 2 and keys[1] in {"chart", "figure"}:
        yield "remarks", (x, y, .32*w, h)
        yield keys[1], (x+.35*w, y, .65*w, h)
        return
    if len(keys) > 1 and keys[0] == "remarks":
        yield "remarks", (x, y, w, .23*h)
        y, h = y+.27*h, .73*h
        keys = keys[1:]
    if len(keys) > 1 and keys[0] == "metrics":
        yield "metrics", (x, y, w, .32*h)
        y, h = y+.36*h, .64*h
        keys = keys[1:]
    cols = min(len(keys), 2)
    rows = math.ceil(len(keys)/cols)
    width, height = (w-(cols-1)*.03*w)/cols, (h-(rows-1)*.04*h)/rows
    for i, key in enumerate(keys):
        row, col = divmod(i, cols)
        yield key, (x+col*(width+.03*w), y+row*(height+.04*h), width, height)


def _compose(slide, entry, w, h, bottom, number, standalone, canvas, load_image, warnings):
    dark = bool(canvas and wcag_contrast("FFFFFF", canvas) > wcag_contrast("000000", canvas))
    fg, muted, accent, panel = _ink(dark, canvas)
    scale = min(w/900, h/510)
    x, width = .055*w, .89*w
    keys = [k for k in ("remarks", "metrics", "two_column", "table") if entry.get(k)]
    if "chart" in entry or "columns" in entry:
        keys.append("chart")
    if "figure" in entry or "image" in entry:
        keys.append("figure")
    if standalone:
        _bar(slide, "Top rule", (0, 0, w, .009*h), "103451")
        _bar(slide, "Accent", (0, 0, .18*w, .009*h), "00877C")
        _bar(slide, "Footer rule", (x, .902*h, width, .8), "CCD9E1")
        _text(slide, "Page number", (.886*w, .912*h, .059*w, .055*h),
              f"{number:02d}", 12*scale, muted, align=PP_ALIGN.RIGHT)
        bottom = .89*h
    if entry.get("citation"):
        top = .912*h if standalone else bottom-.055*h
        _text(slide, "Citation", (x, top, .808*w if standalone else width, .055*h),
              entry["citation"], 12*scale, muted, warnings=warnings)
        if not standalone:
            bottom = top - .012*h
    if entry.get("takeaway"):
        band = .112*h
        _text(slide, "Takeaway", (x, bottom-band, width, band), entry["takeaway"],
              17*scale, _ink(dark)[0], True, bg=panel, inset=.02*w, warnings=warnings)
        bottom -= band+.023*h
    heading = entry.get("heading")
    ensure(isinstance(heading, str) and heading.strip(), "Supply a nonempty page heading")
    cover = not keys
    y, title_h = (.285*h, .195*h) if cover else (.035*h, .135*h)
    _text(slide, "Heading", (x, y, width, title_h), heading,
          (40 if cover else 29)*scale, fg, True, warnings=warnings)
    y += title_h
    if entry.get("subtitle"):
        sub_h = (.11 if cover else .068)*h
        _text(slide, "Subtitle", (x, y, width, sub_h), entry["subtitle"],
              (21 if cover else 16)*scale, muted, warnings=warnings)
        y += sub_h
    if not keys:
        return
    y += .025*h
    for key, box in _regions(keys, (x, y, width, bottom-y)):
        if key == "remarks":
            _text(slide, "Remarks", box, entry[key], (21 if len(keys) == 1 else 17)*scale,
                  fg, gap=min(10*scale, .06*box[3]), warnings=warnings)
        elif key == "table":
            _table(slide, entry, box, scale, warnings)
        elif key == "chart":
            _chart(slide, chart_spec(entry), box, scale, dark)
        elif key == "figure":
            spec = entry.get("figure", entry.get("image"))
            attrs = spec if isinstance(spec, dict) else {}
            add_picture(slide, box, load_image(spec), attrs.get("caption", entry.get("caption")),
                        attrs.get("name", "Figure"), dark)
        elif key == "metrics":
            _metrics(slide, entry[key], box, scale, dark, warnings)
        else:
            _panels(slide, entry[key], box, scale, dark, warnings)


def add_pages(book, pages, parts, *, standalone=False, load_image=None, put_notes=None):
    """Append pages to an open presentation. The caller owns snapshots and design locks."""
    ensure(isinstance(pages, list) and pages, "Provide a nonempty pages list")
    layouts = [layout for master in book.slide_masters for layout in master.slide_layouts]
    ensure(layouts, "The template has no slide layout")
    w, h = book.slide_width.pt, book.slide_height.pt
    warnings = []
    for entry in pages:
        notices = []
        number = len(book.slides) + 1
        layout = _layout(layouts, number, entry.get("layout"), notices)
        slide = book.slides.add_slide(layout)
        bottom = _footer(slide, layout, w, h, number, standalone)
        canvas = _canvas(parts, layout, slide)
        _compose(slide, entry, w, h, bottom, number, standalone, canvas, load_image, notices)
        if entry.get("speaker"):
            put_notes(slide, _lines(entry["speaker"]))
        warnings.extend(f"Page {number}. {notice}" for notice in notices)
    return warnings
