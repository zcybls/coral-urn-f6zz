import sys; sys.dont_write_bytecode = True

import argparse
from decimal import Decimal, InvalidOperation
from io import BytesIO
import json
from pathlib import Path
import posixpath
import re
from xml.parsers import expat
import xml.etree.ElementTree as XML
from zipfile import BadZipFile, ZipFile


CH = "{http://schemas.openxmlformats.org/drawingml/2006/chart}"
SL = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
XL = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
LINK = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
RANGE = re.compile(r"(?:'((?:[^']|'')+)'|([^'!\[\]]+))!\$?([A-Za-z]{1,3})\$?([1-9]\d*)"
                   r"(?::\$?([A-Za-z]{1,3})\$?([1-9]\d*))?")
NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?")


def unquote(text):
    """Decode a sequence of percent-encoded UTF-8 bytes in one pass."""
    def decode(match):
        return bytes.fromhex(match[0].replace("%", "")).decode("utf-8")
    return re.sub(r"(?:%[0-9a-fA-F]{2})+", decode, text)


def check(valid, reason):
    if not valid:
        raise ValueError(reason)


def single(matches, label):
    check(len(matches) == 1, "Expected one " + label)
    return matches[0]


def read_node(parts, key):
    check(key in parts, "Missing package part " + key)
    data = parts[key]
    check(b"<!DOCTYPE" not in data.upper() and b"<!ENTITY" not in data.upper(),
          "Unsupported XML declaration")
    return XML.fromstring(data)


def decimal_value(value):
    token = str(value).strip()
    check(len(token) <= 128 and NUMBER.fullmatch(token), "Provide finite numeric chart values")
    result = Decimal(token)
    check(result.is_finite() and -307 <= result.adjusted() <= 307, "Value outside workbook range")
    return result


def resolve(base, edge):
    check(edge.get("TargetMode", "Internal") == "Internal", "External data cannot be revised")
    path = unquote(edge.attrib["Target"])
    check("\\" not in path and ":" not in path and "?" not in path and "#" not in path,
          "Invalid relationship path")
    dest = posixpath.normpath(posixpath.join(base, path)).lstrip("/")
    check(dest not in ("", ".", "..") and not dest.startswith("../"), "Invalid package path")
    return dest


def ref_target(parts, owner, rid, kind):
    prefix, leaf = posixpath.split(owner)
    relations = posixpath.join(prefix, "_rels", leaf + ".rels")
    edges = read_node(parts, relations)
    chosen = single([e for e in edges if e.get("Id") == rid], kind + " relationship")
    check(chosen.get("Type", "").endswith("/" + kind), "Wrong relationship type")
    dest = resolve(prefix, chosen)
    check(dest in parts, "Missing linked " + kind)
    if kind in {"chart", "package", "image"}:
        refs = 0
        for key in parts:
            if not key.endswith(".rels") or "_rels/" not in key:
                continue
            parent = posixpath.dirname(posixpath.dirname(key))
            for edge in read_node(parts, key):
                if edge.get("TargetMode", "Internal") != "Internal" or not edge.get("Target"):
                    continue
                target = unquote(edge.attrib["Target"]).split("#")[0]
                if posixpath.normpath(posixpath.join(parent, target)).lstrip("/") == dest:
                    refs += 1
        check(refs == 1, "Shared " + kind + " would affect another object")
    return dest


def column_number(name):
    n = 0
    for c in name.upper():
        n = n * 26 + ord(c) - 64
    check(1 <= n <= 16384, "Invalid spreadsheet column")
    return n


def column_name(index):
    chars = ""
    while index:
        index, digit = divmod(index - 1, 26)
        chars = chr(65 + digit) + chars
    return chars


def read_range(formula):
    match = RANGE.fullmatch((formula or "").strip())
    check(match, "Require a direct one-dimensional worksheet range")
    sheet = (match[1] or match[2]).replace("''", "'")
    check(not any(mark in sheet for mark in "[]:"), "External workbook reference")
    left, top = column_number(match[3]), int(match[4])
    right, bottom = column_number(match[5] or match[3]), int(match[6] or match[4])
    check(left <= right and top <= bottom <= 1048576 and (left == right or top == bottom),
          "Require an increasing row or column range")
    return sheet, left, top, right, bottom


def destination(chart, series_no, point_no):
    seq = chart.findall(CH + "chart/" + CH + "plotArea/*/" + CH + "ser")
    check(1 <= series_no <= len(seq), "Series index is out of range")
    series = seq[series_no - 1]
    measures = [e for e in series if e.tag in {CH + "val", CH + "yVal"}]
    row = single(measures, "value vector")
    ref = single(row.findall(CH + "numRef"), "numeric reference")
    formula = single(ref.findall(CH + "f"), "series range")
    sheet, x0, y0, x1, y1 = read_range(formula.text)
    count = 1 + x1 - x0 + y1 - y0
    check(1 <= point_no <= count, "Point index does not match the source range")
    col = x0 + (point_no - 1 if x0 != x1 else 0)
    line = y0 + (point_no - 1 if y0 != y1 else 0)
    for other in chart.iter(CH + "f"):
        if other is formula:
            continue
        tab, l, t, r, b = read_range(other.text)
        check(tab.casefold() != sheet.casefold() or not (l <= col <= r and t <= line <= b),
              "Requested cell also feeds a different chart reference")
    storage = single(ref.findall(CH + "numCache"), "chart cache")
    total = int(single(storage.findall(CH + "ptCount"), "point count").attrib["val"])
    check(total == count, "Cache and worksheet ranges differ in length")
    points = storage.findall(CH + "pt")
    lookup = {int(p.attrib["idx"]): p for p in points}
    check(len(lookup) == len(points) and all(0 <= i < total for i in lookup), "Ambiguous cache index")
    check(point_no - 1 in lookup, "Cannot infer a missing chart reading")
    value = single(lookup[point_no - 1].findall(CH + "v"), "cached observation")
    return sheet, column_name(col) + str(line), value


def scalar_edit(raw, tree, needle, amount):
    # Match a parsed element by start order and replace its text only.
    raw.decode("utf-8-sig")
    check(b"\x00" not in raw, "Use UTF-8 XML parts")
    elements = iter(tree.iter())
    scanner = expat.ParserCreate()
    mark = []

    def locate(tag, attrs):
        if next(elements) is needle:
            mark.append(scanner.CurrentByteIndex)

    scanner.StartElementHandler = locate
    scanner.Parse(raw, True)
    tag = single(mark, "numeric element position")
    start = raw.index(b">", tag) + 1
    end = raw.index(b"<", start)
    check(raw[end:end+2] == b"</" and decimal_value(raw[start:end].decode()) ==
          decimal_value(needle.text), "Require plain numeric XML text")
    return raw[:start] + str(amount).encode("ascii") + raw[end:]


def book_contents(archive):
    names = archive.namelist()
    check(len(names) == len(set(names)), "Repeated package parts")
    return {name: archive.read(name) for name in names}


def bind_cells(parts, slide_part, op, editing):
    name, shape_id = op.get("shape"), op.get("shape_id")
    check(op.get("action") == "point" and (name is not None or shape_id is not None),
          "Select a chart shape by name or ID")
    if "shape" in op:
        check(isinstance(name, str) and name.strip(), "Select a named chart shape")
    if "shape_id" in op:
        check(type(shape_id) is int and shape_id > 0, "Use a positive chart shape ID")
    for selector in ("series", "point"):
        check(type(op.get(selector)) is int and op[selector] > 0, "Use one-based chart positions")
    slide = read_node(parts, slide_part)
    frame, label = single([(s, n) for s in slide.iter(SL + "graphicFrame")
                           for n in s.findall(SL + "nvGraphicFramePr/" + SL + "cNvPr")
                           if (name is None or n.get("name") == name)
                           and (shape_id is None or n.get("id") == str(shape_id))],
                          "matching graphic frame")
    rid = single(list(frame.iter(CH + "chart")), "chart frame").attrib[LINK]
    check(sum(e.get(LINK) == rid for e in slide.iter(CH + "chart")) == 1,
          "The same chart is drawn more than once")
    chart_name = ref_target(parts, slide_part, rid, "chart")
    chart = read_node(parts, chart_name)
    sheet, coordinate, cached = destination(chart, op["series"], op["point"])
    source = single(chart.findall(CH + "externalData"), "embedded workbook")
    book_name = ref_target(parts, chart_name, source.attrib[LINK], "package")
    check(book_name.lower().endswith(".xlsx"), "Only embedded XLSX workbooks are supported")
    new = decimal_value(op["new"])
    expected = decimal_value(op["old"]) if editing else new
    check(decimal_value(cached.text) == expected, "Chart cache does not match requested reading")
    with ZipFile(BytesIO(parts[book_name])) as book:
        worksheets = book_contents(book)
        directory = "xl/workbook.xml"
        tabs = read_node(worksheets, directory).findall(XL + "sheets/" + XL + "sheet")
        tab = single([s for s in tabs if s.get("name", "").casefold() == sheet.casefold()],
                     "matching worksheet")
        key = ref_target(worksheets, directory, tab.attrib[LINK], "worksheet")
        grid = read_node(worksheets, key)
        cell = single([c for c in grid.iter(XL + "c") if c.get("r") == coordinate], "worksheet cell")
        check(cell.get("t", "n") == "n" and cell.find(XL + "f") is None,
              "Do not overwrite a formula or nonnumeric worksheet cell")
        stored = single(cell.findall(XL + "v"), "workbook observation")
        recorded = decimal_value(stored.text)
        # XLSX writers may spell the same double with 16 significant digits.
        round_trip = ((editing or op.get("_writer_round_trip") is True) and float(recorded) == float(expected)
                      and Decimal(format(float(expected), ".16g")) == recorded)
        check(recorded == expected or round_trip, "Embedded reading disagrees with chart")
        if not editing:
            return {"chart": chart_name, "workbook": book_name, "sheet": tab.attrib["name"],
                    "cell": coordinate, "shape": label.get("name"), "series": op["series"],
                    "point": op["point"], "value": str(new), "synchronized": True}
        check(new != expected, "Chart edit would not change the reading")
        worksheets[key] = scalar_edit(worksheets[key], grid, stored, new)
        rewritten = BytesIO()
        with ZipFile(rewritten, "w") as package:
            package.comment = book.comment
            for info in book.infolist():
                package.writestr(info, worksheets[info.filename])
    return {chart_name: scalar_edit(parts[chart_name], chart, cached, new),
            book_name: rewritten.getvalue()}


def checked_pair(parts, slide_part, op, editing):
    try:
        return bind_cells(parts, slide_part, op, editing)
    except (KeyError, TypeError, AttributeError, XML.ParseError, BadZipFile, InvalidOperation,
            expat.ExpatError, OSError, RuntimeError, OverflowError, StopIteration) as exc:
        raise ValueError("Unusable chart, worksheet or data binding") from exc


def audit_point(parts: dict, slide_part: str, op: dict) -> dict:
    """Read the chart and workbook afresh and require the requested value in each."""
    return checked_pair(parts, slide_part, op, False)


def revise_point(parts: dict, slide_part: str, op: dict) -> dict:
    """Return two independent ZIP member replacements without mutating the input."""
    delta = checked_pair(parts, slide_part, op, True)
    audit_point({**parts, **delta}, slide_part, op)
    return delta


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Check a chart point against its embedded workbook.")
    parser.add_argument("deck", type=Path)
    parser.add_argument("slide_part", help="Slide XML path within the presentation archive")
    parser.add_argument("operation", type=Path, help="JSON point operation including the expected new value")
    args = parser.parse_args()
    try:
        with ZipFile(args.deck) as pptx:
            result = audit_point(book_contents(pptx), args.slide_part,
                                 json.loads(args.operation.read_text(encoding="utf-8-sig")))
        print(json.dumps(result, ensure_ascii=True))
    except (ValueError, OSError, BadZipFile) as problem:
        parser.error(str(problem))
