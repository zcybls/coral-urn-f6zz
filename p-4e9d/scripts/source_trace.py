import sys; sys.dont_write_bytecode = True

import argparse
import ast
import operator
import contextlib
from decimal import Decimal
import hashlib
from io import BytesIO
import json
import math
from pathlib import Path
import re

try:
    with contextlib.redirect_stdout(sys.stderr):
        import pymupdf as pdf_engine
except ImportError:
    pdf_engine = None
except OSError:
    pdf_engine = None

try:
    from PIL import Image
except ImportError:
    Image = None


# Long alternatives come first so e.g. mg/L cannot be read as mg.
UNITS = ("% ‰ 个百分点 百分点 fold 倍 °C °F K ms s min h d µL mL L g/L mg/L µg/L ng/mL U/mL "
         "mol/L mmol/L mM µM t/ha kg/ha kg g mg µg ng nm µm mm cm m m/s m³/s V mV mA/cm² "
         "mA/cm2 W J eV Pa kPa MPa Hz rpm OD600 Km Vmax SPAD ppm ppb NTU S/cm").split()
UNIT_PATTERN = r"(?:percentage\s+points?|" + "|".join(
    re.escape(u).replace("µ", "[µμ]") for u in sorted(UNITS, key=len, reverse=True)) + r")(?![A-Za-z])"
UNIT = re.compile(r"(?<![A-Za-z])" + UNIT_PATTERN)
NUMBER = re.compile(r"(?<![A-Za-z0-9_])((?:[+\-−–±]\s*)?(?:\d{1,3}(?:,\d{3})+|\d+)"
                    r"(?:\.\d+)?(?:[eE][+\-]?\d+)?%?)(?=" + UNIT_PATTERN + r"|[^A-Za-z0-9_]|$)")
CODE = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z][A-Za-z_]*[-_]?\d+[A-Za-z0-9_]*"
                  r"(?![A-Za-z0-9_])")
WORD_SPACE = re.compile(r"\s+")
ABBREVIATIONS = ("fig", "figs", "tab", "eq", "eqs", "ref", "refs", "vs", "e.g", "i.e",
                 "ca", "approx", "dr", "p", "pp", "et al", "no", "nos", "prof")
SENTENCE = re.compile("".join(r"(?<!\b" + re.escape(x) + ")" for x in ABBREVIATIONS)
                      + r"\.(?=\s|$|[\u4e00-\u9fff])|[!?。！？]+", re.I)
CUES = ("explain", "qualify", "bridge")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def safe_child(root, name):
    require(isinstance(name, str) and name.strip(), "Evidence file is required")
    path = Path(name)
    require(not path.is_absolute() and not re.match(r"^[A-Za-z]:|^[\\/]", name),
            "Evidence path must be relative")
    require(".." not in re.split(r"[\\/]", name), "Evidence path cannot leave the input folder")
    resolved = (root / path).resolve()
    require(root.resolve() in resolved.parents, "Evidence path is outside the input folder")
    require(resolved.is_file(), "Evidence file is missing")
    return resolved


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def normal(text):
    return WORD_SPACE.sub(" ", str(text)).strip()


# Normalize typographic punctuation only. Compatibility folding would change scientific subscripts.
PUNCTUATION = str.maketrans({**{chr(code): chr(code - 0xFEE0) for code in range(0xFF01, 0xFF5F)
                              if not chr(code - 0xFEE0).isalnum()},
                             "\u3002": ".", "\ufb01": "fi", "\ufb02": "fl",
                             "\ufb03": "ffi", "\ufb04": "ffl", "\ufb00": "ff",
                             "\u00ad": "", "\u200b": ""})


def passage(text, keep_hyphen=False):
    text = text.translate(PUNCTUATION)
    text = re.sub(r"(?<=[^\W\d_])[-‐][ \t]*\r?\n[ \t]*(?=[^\W\d_])",
                  "-" if keep_hyphen else "", text)
    text = re.sub(r"(?<=\d)(?=[A-Za-zµμ°])(?=" + UNIT_PATTERN + ")", " ", text)
    return normal(text)


def contiguous_quote(source, quote, pdf):
    """Permit PDF word wrapping and typography without stitching separate passages."""
    wanted = passage(quote)
    reason = "Quote is not present on the cited physical page"
    require(wanted, reason)
    left = r"(?<![A-Za-z0-9_.+\-−])" if wanted[0].isdigit() else (
        r"(?<![A-Za-z0-9_])" if re.match(r"[A-Za-z]", wanted) else "")
    right = r"(?![A-Za-z0-9_%]|\.\d)" if wanted[-1].isdigit() else (
        r"(?![A-Za-z0-9_])" if re.match(r"[A-Za-z]", wanted[-1]) else "")
    for preserve in (False, True):
        candidate = passage(source, preserve)
        if re.search(left + re.escape(wanted) + right, candidate):
            return wanted, quote.strip() not in source
    if pdf:
        raw = source.translate(PUNCTUATION)
        pieces = []
        for i, char in enumerate(wanted):
            if i and wanted[i-1].isalpha() and char.isalpha():
                pieces.append(r"(?:[-‐]?[ \t]*\r?\n[ \t]*)?")
            if char.isspace():
                unit_space = i and wanted[i-1].isdigit() and UNIT.match(wanted, i+1)
                pieces.append(r"\s*" if unit_space else r"\s+")
            elif char in ",:;!?()":
                pieces.append(r"\s*" + re.escape(char) + r"\s*")
            else:
                pieces.append(re.escape(char))
        match = re.search(left + "".join(pieces) + right, raw)
        if match and numeric_tokens(match[0]) == numeric_tokens(wanted):
            return wanted, True
    raise ValueError(reason)


def check_anchor(source, quote, page, pdf, summary=False):
    """Return the real local evidence separately from any proposed paraphrase."""
    reason = "Quote is not present on the cited physical page"
    require(normal(source) and normal(quote), reason)
    if not summary:
        text, wrapped = contiguous_quote(source, quote, pdf)
        if not wrapped and quote in source:
            return text, text, "verified", []
        return text, text, "unverified_warning", [
            f"Page {page}: check the source wording after normalizing typography, spacing or line breaks."]
    wording = passage(quote)
    facts = set(numeric_tokens(wording))
    ids = set(CODE.findall(wording))
    terms = content_words(wording)
    candidates = []
    # An adjacent sentence is included only if the shorter span lacks an anchor.
    sentences = sentences_of(passage(source))
    for length in range(1, min(3, len(sentences)) + 1):
        for i in range(len(sentences)-length+1):
            text = " ".join(sentences[i:i+length])
            if not facts <= set(numeric_tokens(text)) or not ids <= set(CODE.findall(text)):
                continue
            overlap = len(terms & content_words(text))
            if len(facts) + len(ids) < 2 and overlap < max(1 if facts or ids else 2, len(terms)*.5):
                continue
            candidates.append((overlap, -len(text), text))
        if candidates:
            break
    require(candidates, reason + ". Anchor the summary to a local source sentence.")
    local = max(candidates)[2]
    require_numbers_in(wording, local, "Summary")
    require_units_in(wording, local, "Summary")
    return wording, local, "unverified_warning", [
        f"Page {page}: the supplied summary is not verbatim. Review its meaning against the cited page."]


def checked_table(spec, quote):
    """Bind native cells to the same physical-page evidence used for the assertion."""
    require(isinstance(spec, dict), "Use a table with headers and rows")
    headers, rows = spec.get("headers", spec.get("columns")), spec.get("rows")
    require(isinstance(headers, list) and 2 <= len(headers) <= 8 and all(
        isinstance(v, str) and v.strip() for v in headers), "Use two to eight named table columns")
    require(isinstance(rows, list) and rows and all(isinstance(row, list) and len(row) == len(headers)
                                                    for row in rows), "Table rows must align with the headers")
    require(all(isinstance(v, str) and v.strip() or type(v) in (float, int) and math.isfinite(v)
                for row in rows for v in row), "Supply finite readings or explicit cell text")
    headers = [normal(v) for v in headers]
    body = [[normal(value) for value in row] for row in rows]
    for heading in headers:
        require_units_in(heading, quote, "Table heading")
        require_numbers_in(heading, quote, "Table heading")
    for row in body:
        for heading, cell in zip(headers, row):
            reading = cell + "%" if ("%" in heading and NUMBER.fullmatch(cell) and "%" not in cell) else cell
            require_numbers_in(reading, quote, "Table cell")
            require_units_in(cell, quote, "Table cell")
            if not NUMBER.fullmatch(cell):
                require(literal_pattern(cell).search(quote), "Table text is absent from the source passage")
    labels = [row[0] for row in body]
    units = [] if len(headers[1]) == 1 and headers[1].isalpha() else unit_tokens(headers[1])
    if len(headers) == 2 and all(NUMBER.fullmatch(row[1]) for row in body) and units:
        certify_pairs(quote, labels, [signed(row[1]) for row in body], units[-1])
    elif all(not NUMBER.fullmatch(label) for label in labels):
        # Compare each source row locally when a passage contains several columns.
        positions = [list(literal_pattern(label).finditer(quote)) for label in labels]
        if all(len(matches) == 1 for matches in positions):
            ordered = sorted((matches[0].end(), i) for i, matches in enumerate(positions))
            for pos, (start, i) in enumerate(ordered):
                end = positions[ordered[pos+1][1]][0].start() if pos+1 < len(ordered) else len(quote)
                expected = [n for n, _ in numeric_tokens(" ".join(body[i][1:]))]
                if expected:
                    actual = [n for n, _ in numeric_tokens(quote[start:end])]
                    require(expected == actual[:len(expected)], "Table values disagree with source row " + labels[i])
    return {"headers": headers, "rows": body}


def decoded_text(path):
    raw = path.read_bytes()
    codec = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    return raw.decode(codec)


def page_text(path, page):
    return read_evidence_page(path, page)


def sentences_of(text):
    """Keep punctuation in spoken cues and leave academic abbreviations intact."""
    result, start = [], 0
    for match in SENTENCE.finditer(text):
        part = text[start:match.end()].strip()
        if part:
            result.append(part)
        start = match.end()
    if text[start:].strip():
        result.append(text[start:].strip())
    return result


def sentence_count(text):
    return len(sentences_of(normal(text)))


def short_text(value, label, limit=220, sentences=1):
    require(isinstance(value, str) and value.strip(), label + " is required")
    require(len(value) <= limit and "\n\n" not in value, label + " is too long")
    require(sentence_count(value) <= sentences, f"{label} exceeds {sentences} sentence(s)")
    return normal(value)


def normalize_speech(value):
    if isinstance(value, str):
        parts = sentences_of(short_text(value, "Speech", 500, 9))
        # Keep the supplied order and never invent a qualification or transition.
        size = len(parts)
        cuts = [0, (size+2)//3, (2*size+2)//3, size]
        return {key: " ".join(parts[a:b]) for key, a, b in zip(CUES, cuts, cuts[1:])}
    require(isinstance(value, dict), "speech must be an object or paragraph")
    return {key: short_text(value.get(key), "Speech " + key, 500, 3) for key in CUES}


def signed(raw):
    value = re.sub(r"\s+", "", raw).replace(",", "").replace("−", "-").replace("–", "-")
    return Decimal(value.lstrip("±").rstrip("%"))


def canonical(unit):
    return {"个百分点": "percentage points", "百分点": "percentage points", "percentage point": "percentage points",
            "倍": "fold", "mA/cm2": "mA/cm²"}.get(unit, unit.replace("μ", "µ"))


def readings(text):
    codes = iter(CODE.finditer(text))
    code = next(codes, None)
    for hit in NUMBER.finditer(text):
        while code is not None and code.end() <= hit.start():
            code = next(codes, None)
        if code is not None and code.start() < hit.end():
            continue
        after = re.match(r"\s*(" + UNIT_PATTERN + ")", text[hit.end():])
        unit = "%" if hit[1].endswith("%") else canonical(after[1]) if after else ""
        yield hit, signed(hit[1]), unit


def evidence_readings(text):
    """Exclude locators and spoken counts before a shared unit can attach to them."""
    for hit, number, unit in readings(text):
        prefix, tail = text[max(0, hit.start()-40):hit.start()], text[hit.end():hit.end()+22]
        if not unit and hit[1][0] not in "+-−–±":
            if (re.search(r"(?:\b(?:fig(?:ure)?s?|tables?|slides?|eqs?|refs?|pp?|nos?|experiments?)\.?|"
                          r"图|表|第)\s*(?:\d+\s*[-–,]\s*)?$", prefix, re.I)
                    or re.match(r"\s*(?:groups?|steps?|batches|samples?|组|步|页|个|年)\b", tail, re.I)
                    or (1900 <= number <= 2100 and re.search(r"\b(?:in|since|from|during)\s*$", prefix, re.I))):
                continue
        yield hit, number, unit


def numeric_tokens(text):
    return [(value, unit == "%") for _, value, unit in readings(normal(text))]


def unit_tokens(text):
    return [canonical(v) for v in UNIT.findall(normal(text))]


def check_identifiers(text, quote, label):
    identifiers = {x for x in CODE.findall(text.replace("mA/cm2", "mA/cm²")) if not re.fullmatch(
        r"(?:Figs?|Figures?|Tables?|Slides?|Eq|Ref|pp?|No)\d+", x, re.I)}
    missing = identifiers - set(CODE.findall(quote))
    require(not missing, label + " introduces an unsupported identifier " + ", ".join(sorted(missing)))


def require_numbers_in(text, quote, label):
    check_identifiers(text, quote, label)
    source = numeric_tokens(quote)
    for item in numeric_tokens(text):
        require(item in source, f"{label} contains unsupported numeric token {item}")


def require_units_in(text, quote, label):
    source = set(unit_tokens(quote))
    for item in unit_tokens(text):
        if (len(item) == 1 and item.isalpha() and not any(u == item for _, _, u in readings(text))
                and not re.search(r"[(\[]\s*" + re.escape(item) + r"\s*[])]", text)):
            continue
        require(item in source, f"{label} contains unsupported unit {item}")


def require_measurements(text, quote, label):
    """Counts, years and cross-references are free prose. Compare quantities as pairs."""
    check_identifiers(text, quote, label)
    evidence = list(evidence_readings(quote))
    for hit, number, unit in readings(text):
        if not unit and hit[1][0] not in "+-−–±":
            continue
        matching = [(h, u) for h, n, u in evidence if n == number]
        if unit == "s" and not matching and hit[1][0] not in "+-−–±":
            # A time cue is common in speaker copy. Scientific time substitutions still fail.
            if re.fullmatch(r"\s*\d+\s*s[.!。]?\s*", text) or re.search(
                    r"\b(?:spend|allow|take|pause|slide|next|discuss|talk|presentation|questions|speaker|budget)\b|"
                    r"用时|停顿|讲解|秒钟|演讲|汇报|发言|问答|预留", text, re.I):
                continue
        require(matching, f"{label} contains unsupported numeric token {number}")
        if hit[1].startswith("±"):
            require(any(h[1].startswith("±") for h, _ in matching), f"{label} changes the uncertainty")
        if unit:
            require(any(u == unit for _, u in matching) or
                    (any(not u for _, u in matching) and set(unit_tokens(quote)) == {unit}),
                    f"{label} contains unsupported unit {unit} for {number}")


def literal_pattern(text):
    left = r"(?<![A-Za-z0-9_])" if text[:1].isascii() else ""
    right = r"(?![A-Za-z0-9_])" if text[-1:].isascii() else ""
    return re.compile(left + re.escape(text) + right, re.I)


def certify_pairs(quote, categories, values, unit):
    """Bind each observation to one category, including a shared final unit."""
    require(len(set(categories)) == len(categories), "Plot categories must be distinct")
    unit = canonical(unit)
    require(unit in unit_tokens(quote) or literal_pattern(unit).search(quote), "Plot unit is absent from the source")
    slots = []
    for category in categories:
        matches = list(literal_pattern(category).finditer(quote))
        require(len(matches) == 1, "Each plot category needs one unambiguous source occurrence")
        slots.append((matches[0].span(), category))
    slots.sort()
    numbers = []
    for hit, value, found in evidence_readings(quote):
        left, right = hit.span()
        if any(max(left, start) < min(right, stop) for (start, stop), _ in slots):
            continue
        if not found or found == unit:
            numbers.append((left, value, found))
    specific = [entry for entry in numbers if entry[2]]
    if len(specific) == len(slots):
        numbers = specific
    require(len(numbers) == len(slots), "Select a passage with one reading per plot category")
    order = sorted([(span[0], "C") for span, _ in slots] + [(p, "V") for p, _, _ in numbers])
    sequence = "".join(code for _, code in order)
    require(sequence in ("CV" * len(slots), "VC" * len(slots)) or
            (re.search(r"\brespectively\b|分别", quote, re.I) and
             sequence in ("C" * len(slots) + "V" * len(slots), "V" * len(slots) + "C" * len(slots))),
            "Category and value associations need explicit source wording")
    recorded = {key: row[1] for (_, key), row in zip(slots, numbers)}
    for category, value in zip(categories, values):
        require(recorded[category] == Decimal(str(value)),
                "Plot value does not match category " + category)
    return recorded


def check_matrix(text, categories, series, unit):
    """Recognize both series-major and category-major local source rows."""
    legends = [s["legend"] for s in series]
    data = [s["values"] for s in series]
    require(len(set(legends)) == len(legends), "Series names must be distinct")
    require(len(set(categories)) == len(categories), "Plot categories must be distinct")
    require(canonical(unit) in unit_tokens(text) or literal_pattern(unit).search(text),
            "Plot unit is absent from the source")
    # One heading per row, with explicit column labels or ordered table cells.
    for rows, columns, readings_by_row in ((legends, categories, data), (categories, legends, list(zip(*data)))):
        positions = [list(literal_pattern(k).finditer(text)) for k in rows]
        if not all(len(hits) == 1 for hits in positions):
            continue
        order = sorted((hits[0].start(), hits[0].end(), i) for i, hits in enumerate(positions))
        head = text[:order[0][0]]
        for k, (_, start, i) in enumerate(order):
            segment = text[start:order[k+1][0] if k+1 < len(order) else len(text)]
            if all(literal_pattern(col).search(segment) for col in columns):
                certify_pairs(segment + " " + unit, columns, readings_by_row[i], unit)
                continue
            found = [v for _, v, u in readings(segment) if not u or u == canonical(unit)]
            expected = list(map(lambda x: Decimal(str(x)), readings_by_row[i]))
            labels = [literal_pattern(col).search(head) for col in columns]
            if all(labels):
                expected = [expected[ix] for _, ix in sorted((m.start(), ix) for ix, m in enumerate(labels))]
            elif columns == categories:
                raise ValueError("Plot categories must occur in the cited passage")
            require(found == expected, "Plot value does not match category " + rows[i])
        return
    # Translated series labels may be absent. Each source row must independently
    # bind every category, with the values in the original series order.
    source_rows = [row for sentence in sentences_of(text)
                   for row in re.split(r"[;；\n]", sentence)
                   if any(literal_pattern(k).search(row) for k in categories)]
    if len(source_rows) == len(series):
        for row, item in zip(source_rows, series):
            certify_pairs(row, categories, item["values"], unit)
        return
    raise ValueError("Supply one unambiguous source row per category or series")


def checked_plot_data(plot, quote):
    require(isinstance(plot, dict), "plot must be an object")
    require(plot.get("type", "column") in ("column", "bar", "line"), "Unknown plot type")
    categories = plot.get("categories")
    require(isinstance(categories, list) and categories and all(isinstance(c, str) and c.strip() for c in categories),
            "Plot categories must be text")
    unit = short_text(plot.get("unit"), "Plot unit", 60)
    multi = "series" in plot
    series = plot.get("series", [plot])
    require(isinstance(series, list) and (not multi or 2 <= len(series) <= 4), "Use two to four series")
    checked = []
    for item in series:
        require(isinstance(item, dict), "Use a named plot series")
        values = item.get("values")
        require(isinstance(values, list) and len(categories) == len(values), "Plot arrays must align")
        require(all(type(v) in (int, float) and math.isfinite(v) for v in values), "Plot values must be finite numbers")
        legend = short_text(item.get("legend", item.get("name")), "Plot legend", 120)
        require_numbers_in(legend, quote, "Plot legend")
        require_units_in(legend, quote, "Plot legend")
        checked.append(dict(legend=legend, values=list(values)))
    if multi:
        if "legend" in plot:
            legend = short_text(plot["legend"], "Plot legend", 120)
            require_numbers_in(legend, quote, "Plot legend")
            require_units_in(legend, quote, "Plot legend")
        check_matrix(quote, categories, checked, unit)
    else:
        certify_pairs(quote, categories, values, unit)
    return dict(plot)


SINGLE = re.compile(r"\bsingle[ -](?:device|sample|plot|batch|specimen|observation|replicate)\b|单(?:个)?(?:器件|样本|批次|小区|样品)", re.I)
MEAN = re.compile(r"\b(?:means?|averag(?:e|ed|es))\b|平均|均值", re.I)
DOUBLE = re.compile(r"\b(?:doubled?|twice)\b|翻(?:了)?倍", re.I)
NOT_DOUBLE = re.compile(r"\b(?:not|never|neither|less than|almost|nearly|below)\s+(?:quite\s+)?(?:doubled?|twice)\b|未翻倍|没有翻倍|接近翻倍", re.I)


def operand_record(raw, support, quote, folder):
    """Resolve an operand against its own excerpt, never unrelated text on the page."""
    data = raw if isinstance(raw, dict) else {"value": raw}
    value = data.get("value")
    require(type(value) in (str, int, float), "Invalid named operand")
    value = Decimal(str(value).rstrip("%"))
    require(value.is_finite(), "Formula operand must be finite")
    file = data.get("file", support.get("file", support.get("source")))
    page = data.get("page", support.get("page"))
    local = quote
    if "quote" in data or file != support.get("file", support.get("source")) or page != support.get("page"):
        require(folder is not None and isinstance(data.get("quote"), str) and
                type(page) is int and page > 0, "An external operand needs a source quote and physical page")
        path = safe_child(folder, file)
        local = check_anchor(page_text(path, page), data["quote"], page, path.suffix.lower() == ".pdf")[1]
    units = {u for _, n, u in evidence_readings(local) if n == value}
    require(units, "Formula operand missing from the quoted passage")
    if units == {""}:
        shared = set(unit_tokens(local))
        if len(shared) == 1:
            units = shared
    declared = data.get("unit", "%" if str(data["value"]).endswith("%") else "")
    require(isinstance(declared, str), "Invalid input unit")
    unit = canonical(declared)
    require(unit in units if unit else len(units) == 1, "Formula operand unit conflicts with its source")
    unit = unit or next(iter(units))
    agg = data.get("aggregation", "")
    require(agg in ("", "single", "mean"), "Use single or mean aggregation")
    found = set()
    for clause in clauses(local):
        if any(n == value for _, n, _ in readings(clause)):
            if SINGLE.search(clause):
                found.add("single")
            if MEAN.search(clause):
                found.add("mean")
    if len(found) == 1:
        require(not agg or agg in found, "Operand aggregation conflicts with its source")
        agg = next(iter(found))
    return dict(value=str(value), unit=unit, file=file, page=page, quote=local, aggregation=agg)


def computed_claims(section, support, quote, folder=None):
    """Recompute finite decimal arithmetic and carry source units through each operation."""
    statements = []
    for obj in (section, support):
        for key in ("computed_claims", "computed", "computed_claim"):
            if key in obj:
                value = obj[key]
                require(isinstance(value, (dict, list)), "Use a computed claim object or list")
                statements.extend(value if isinstance(value, list) else [value])
        if "formula" in obj:
            statements.append(obj)
    output = []
    for statement in statements:
        require(isinstance(statement, dict), "Invalid computed claim")
        formula, expected = statement.get("formula"), statement.get("value")
        require(isinstance(formula, str) and 0 < len(formula) <= 300, "Supply a short arithmetic formula")
        require(type(expected) in (int, float, str), "Supply a finite computed value")
        inputs = statement.get("inputs", {})
        require(isinstance(inputs, dict) and all(isinstance(k, str) and k.isidentifier() for k in inputs),
                "Use named numeric inputs")
        unit = statement.get("unit", "%" if str(expected).endswith("%") else "")
        require(isinstance(unit, str), "Invalid computed unit")
        result_unit = canonical(unit)
        try:
            target = Decimal(str(expected).rstrip("%"))
            require(target.is_finite(), "Computed value must be finite")
            root = ast.parse(formula.strip(), mode="eval")
            require(sum(1 for _ in ast.walk(root)) <= 50, "Formula too complex")
            named = {k: operand_record(v, support, quote, folder) for k, v in inputs.items()}
            records = []

            def calculate(node):
                if isinstance(node, ast.BinOp) and type(node.op) in (ast.Add, ast.Sub, ast.Mult, ast.Div):
                    op = type(node.op)
                    scale = result_unit == "%" and op == ast.Mult
                    def factor(child):
                        if scale and isinstance(child, ast.Constant) and child.value == 100:
                            return Decimal(100), ""
                        return calculate(child)
                    a, left = factor(node.left)
                    if (op == ast.Sub and left == "ratio" and isinstance(node.right, ast.Constant)
                            and type(node.right.value) in (int, float) and node.right.value == 1):
                        b, right = Decimal(1), "ratio"
                    else:
                        b, right = factor(node.right)
                    if op in (ast.Add, ast.Sub):
                        require(left == right, "Cannot add or subtract unlike units")
                        dimension = left
                    elif op == ast.Div:
                        dimension = "ratio" if left == right else left if not right else left + "/" + right
                    else:
                        dimension = left + "*" + right if left and right else left or right
                    return {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
                            ast.Div: operator.truediv}[op](a, b), dimension
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
                    name = node.func.id
                    require((name == "abs" and len(node.args) == 1) or (name == "round" and len(node.args) in (1, 2)),
                            "Unsupported formula function")
                    a, dimension = calculate(node.args[0])
                    if name == "abs":
                        return abs(a), dimension
                    ndigits = node.args[1] if len(node.args) > 1 else ast.Constant(value=0)
                    require(isinstance(ndigits, ast.Constant) and type(ndigits.value) is int and
                            0 <= ndigits.value <= 12, "Invalid round precision")
                    return round(a, ndigits.value), dimension
                if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
                    if not isinstance(node.operand, ast.Constant):
                        a, dimension = calculate(node.operand)
                        return (-a if isinstance(node.op, ast.USub) else a), dimension
                    require(type(node.operand.value) in (int, float), "Invalid numeric literal")
                    value = -node.operand.value if isinstance(node.op, ast.USub) else node.operand.value
                    record = operand_record(value, support, quote, folder)
                elif isinstance(node, ast.Constant) and type(node.value) in (int, float):
                    record = operand_record(node.value, support, quote, folder)
                elif isinstance(node, ast.Name) and node.id in named:
                    record = named[node.id]
                else:
                    raise ValueError("Unsupported formula node or unbound name")
                records.append(record)
                return Decimal(record["value"]), record["unit"]

            actual, dimension = calculate(root.body)
            require(any(isinstance(n, (ast.BinOp, ast.Call)) for n in ast.walk(root))
                    and records and actual.is_finite(), "Use a computed arithmetic claim")
            require(len({r["aggregation"] for r in records if r["aggregation"]}) <= 1,
                    "Cannot combine single measurements and means")
            if result_unit == "percentage points":
                require(dimension in ("%", "ratio") and any(isinstance(n, ast.Sub) for n in ast.walk(root)),
                        "Percentage points require comparable percentages")
            elif result_unit in ("fold", "%"):
                require(dimension in ("ratio", "%"), "A derived percentage or fold requires compatible inputs")
            else:
                require(not result_unit or result_unit == dimension, "Computed unit disagrees with its operands")
            places = statement.get("places")
            if places is not None:
                require(type(places) is int and 0 <= places <= 12, "Invalid claim precision")
                actual = round(actual, places)
            elif target.as_tuple().exponent < 0:
                actual = round(actual, -target.as_tuple().exponent)
            require(actual == target, "Computed claim disagrees with formula")
        except (ArithmeticError, SyntaxError, TypeError, OverflowError) as exc:
            raise ValueError("Invalid arithmetic in computed claim") from exc
        inferred = unit or (dimension if dimension not in ("ratio", "") and "*" not in dimension else "")
        output.append(dict(formula=formula, value=str(target), inputs=inputs, operands=[r["value"] for r in records],
                           operand_evidence=records, recomputed=str(actual), unit=inferred, places=places))
    return output


BOUNDARY = re.compile(
    r"\b(?:untested|unverified|unevaluated|not (?:yet )?(?:tested|evaluated|verified|validated|confirmed|assessed)|"
    r"remains? to be (?:tested|evaluated|verified|validated))\b|(?:尚未|并未|未经|未)(?:完成|进行)?(?:测试|验证|评估|确认|检验)", re.I)
VALIDATED = re.compile(r"\b(?:validated|verified|confirmed|tested|evaluated|assessed)\b|"
                       r"(?:已|已经|完成|通过|得到|获得|成功)(?:完成|进行|通过)?(?:了)?(?:验证|测试|评估|确认|检验)", re.I)
NOT_SIGNIFICANT = re.compile(r"\b(?:no (?:statistically )?significant (?:difference|change|effect|increase)s?|"
                             r"not (?:statistically )?significant(?:ly)?|non[- ]?significant)\b|无显著(?:性)?差异|不显著|未显著|没有显著", re.I)
SIGNIFICANT = re.compile(r"\bsignificant(?:ly)?\b|显著", re.I)
STOP_WORDS = set(("the a an of to beyond above under and or but while than for from in with by this that these those "
                  "was were is are be been has have had not no only yet remains remain difference differences "
                  "tested untested measured evaluated validated verified confirmed significantly significant "
                  "statistically single mean means average averaged reported reached achieved at on after as it "
                  "we they our result results study data showed show shows increased improved higher lower compared").split())
ZH_STOP = re.compile(r"本研究|本方法|尚未|未经|没有|超过|进行了?|已经?|完成|通过|成功|未|不|已|无|单个?|"
                     r"验证|确认|测试|评估|显著|提高|提升|差异|平均值?|均值|结果|显示|表明|发现|得到|数据|的|为|了|在")


def content_words(text):
    """Use English words and Chinese character bigrams without a domain lexicon."""
    text = UNIT.sub(" ", text)
    result = {s.casefold() for s in re.findall(r"[A-Za-z][A-Za-z0-9_-]+", text)} - STOP_WORDS
    for chunk in re.findall(r"[\u4e00-\u9fff]{2,}", ZH_STOP.sub(" ", text)):
        result.update(chunk[i:i+2] for i in range(len(chunk)-1))
    return result


def clauses(text):
    for sentence in sentences_of(text):
        yield from (s.strip() for s in re.split(
            r"(?<!\d),|,(?!\d)|[，；;。]|\b(?:but|whereas|while|however|and|versus|vs\.)\s+|但是?|然而|而|同时|相比之下",
            sentence, flags=re.I) if s.strip())


def check_limits(quote, displayed):
    """A restriction applies only to a clause about the same topic."""
    source_clauses = list(clauses(quote))
    for source in source_clauses:
        for restriction, reversal in ((BOUNDARY, VALIDATED), (NOT_SIGNIFICANT, SIGNIFICANT), (SINGLE, MEAN)):
            if not restriction.search(source) or reversal.search(restriction.sub("", source)):
                continue
            anchors = content_words(source)
            if not anchors:
                continue
            for text in displayed:
                for claim in clauses(text):
                    if (reversal.search(claim) and not restriction.search(claim)
                            and not re.search(r"\b(?:not|no|never|without)\b|并非|没有|不是|尚未|未能|不可", claim, re.I)
                            and anchors & content_words(claim)):
                        claim_terms = content_words(claim)
                        if any(reversal.search(other) and not restriction.search(other)
                               and claim_terms <= content_words(other) and
                               (claim_terms - anchors) for other in source_clauses):
                            continue
                        raise ValueError("Claim reverses a source limitation, significance or single-sample boundary")


def _subjects(text):
    """Extract a label before a local reading or after an explicit 'for'."""
    for sentence in sentences_of(text):
        if re.search(r"\brespectively\b|分别", sentence, re.I):
            pairs = list(readings(sentence))
            if len(pairs) >= 2 and pairs[-1][2]:
                prefix = sentence[:pairs[0][0].start()]
                names = CODE.findall(prefix)
                if not names:
                    prefix = re.split(r"\b(?:for|of)\s+", prefix, flags=re.I)[-1]
                    prefix = re.split(r"\b(?:reached|were|yielded|achieved|measured|had|scored)\b|分别",
                                      prefix, flags=re.I)[0]
                    names = [s.strip() for s in re.split(r"\band\b|[,、和与]", prefix) if s.strip()]
                if len(names) == len(pairs):
                    for name, (_, value, unit) in zip(names, pairs):
                        yield name.casefold(), value, unit or pairs[-1][2]
                    continue
        yield from _clause_subjects(sentence)


def _clause_subjects(text):
    for clause in clauses(text):
        values = [(h, n, u) for h, n, u in readings(clause) if u]
        if len(values) != 1:
            continue
        hit, number, unit = values[0]
        prefix = clause[:hit.start()]
        suffix = clause[hit.end():]
        post = re.search(r"\b(?:for|in|with)\s+([^,.;]+)[.!?]?$", suffix, re.I)
        subject = post[1] if post and (not prefix.strip() or post[0].lower().startswith("for ")) else prefix
        codes = CODE.findall(subject)
        if codes:
            if len(set(codes)) == 1:
                yield codes[0].casefold(), number, unit
            continue
        subject = re.split(r"\b(?:was|were|is|are|had|has|produced|gave|averaged|reached|yielded|achieved|scored|"
                           r"showed|recorded|generated|measured|increased|decreased|returned|rose|fell|changed|"
                           r"outperformed|matched|compared)\b|(?:分别)?(?:较|比|为|达到了?|达到|达|高达|获得|取得|测得|提高|降低|提升|录得|是|的)",
                           subject, maxsplit=1, flags=re.I)[0]
        subject = re.split(r"\b(?:for|of|in|with|using|under|by)\s+", subject, flags=re.I)[-1]
        subject = re.sub(r"^(?:the|a|an)\s+", "", subject.strip(), flags=re.I).strip(" ：:=-()[]%→⇒↦>").casefold()
        if subject and len(subject) <= 60 and len(subject.split()) <= 6:
            yield subject, number, unit


def check_bindings(quote, displayed):
    """Only two unambiguous, distinct source assignments can establish a swap."""
    sources = {}
    for name, number, unit in _subjects(quote):
        sources.setdefault(unit, {}).setdefault(name, set()).add(number)
    for unit, rows in sources.items():
        bound = {k: next(iter(v)) for k, v in rows.items() if len(v) == 1}
        if len(set(bound.values())) < 2:
            continue
        aliases = {k: {k} for k in bound}
        # A shared metric may follow every treatment name, especially in unsegmented Chinese text.
        for key in bound:
            for other in bound:
                if key == other:
                    continue
                count = 0
                for a, b in zip(reversed(key), reversed(other)):
                    if a != b:
                        break
                    count += 1
                if count >= 2 and (not key[-count].isascii() or key[-count].isspace()):
                    short = key[:-count].strip()
                    if len(short) >= 2:
                        aliases[key].add(short)
        for text in displayed:
            for name, number, found in _subjects(text):
                if found != unit or number not in bound.values():
                    continue
                names = [k for k, variants in aliases.items() if any(literal_pattern(v).search(name) for v in variants)]
                if len(names) == 1:
                    require(bound[names[0]] == number, "Slide text associates a measurement with the wrong category")


def check_magnitude(computed, quote, displayed):
    if not any(DOUBLE.search(NOT_DOUBLE.sub("", t)) for t in displayed):
        return
    sets = [[(Decimal(r["value"]), r["unit"]) for r in c["operand_evidence"]] for c in computed]
    if not sets:
        sets = [[(v, u) for _, v, u in readings(quote) if u]]
    for pairs in sets:
        if len(pairs) > 2:
            pairs = list(set(pairs))
        if len(pairs) == 2:
            (a, left), (b, right) = sorted(pairs)
            if left == right and a > 0:
                require(b/a >= Decimal("1.95"), "The measured ratio does not justify a doubled claim")


def prior_subject(text):
    prior = re.compile(r"^(?:[\w’'-]+(?:\s+[\w’'-]+){0,3}\s+et al\.\s+(?:found|reported|observed|achieved|showed|measured)|"
                       r"(?:the |a )?(?:previous(?:ly)? reported|prior (?:work|study|baseline)|previous (?:work|studies|study)|"
                       r"earlier (?:study|paper))|(?:前人|此前研究|既往研究|先前研究|已有研究|文献)(?:的|曾|报道|表明|发现|显示))", re.I)
    sentences = sentences_of(text)
    return bool(sentences and all(prior.search(s) and not re.search(
        r"\b(?:our|we|(?:this|current|new|present|proposed) (?:study|method|work|approach))\b|"
        r"本(?:方法|研究|工作)|我们|新方法|所提方法", s, re.I) for s in sentences))


def check_evidence(folder: Path, section: dict) -> dict:
    folder = Path(folder).resolve()
    require(isinstance(section, dict), "A section object is required")
    support = section.get("support", section.get("evidence"))
    if isinstance(support, list) and len(support) == 1:
        support = support[0]
    require(isinstance(support, dict), "A support record is required")
    path = safe_child(folder, support.get("file", support.get("source")))
    page = support.get("page")
    require(type(page) is int and page >= 1, "Support page must be a positive integer")
    quote = support.get("quote", support.get("summary"))
    require(isinstance(quote, str) and normal(quote), "Supply the source passage or a summary")
    kind = support.get("kind", "measured")
    require(kind in {"measured", "prior", "schematic", "excerpt"}, "Unsupported evidence kind")
    attribution = short_text(support.get("attribution", "Source paper"), "Attribution", 160)
    paraphrase = "quote" not in support
    try:
        source = page_text(path, page)
    except ValueError as error:
        if not paraphrase and str(error) in ("Requested text page is unavailable", "Requested PDF page is unavailable"):
            raise ValueError("Quote is not present on the cited physical page") from error
        raise
    wording, local, anchor_status, warnings = check_anchor(
        source, quote, page, path.suffix.lower() == ".pdf", summary=paraphrase)
    warnings = [f"{path.relative_to(folder).as_posix()} — anchor_status={anchor_status}. {message}" for message in warnings]
    if kind == "excerpt":
        require(not any(k in section for k in ("table", "plot", "illustration", "diagram")),
                "Source excerpts use the passage channel")
    computed = computed_claims(section, support, local, folder)
    supported = local + "".join(" " + c["value"] + " " + c["unit"] for c in computed)
    assertion = short_text(section.get("assertion"), "Assertion")
    if kind == "prior":
        require(normal(attribution) in local, "Prior evidence attribution is absent from quote")
        require(normal(attribution).lower() in assertion.lower(), "Prior claim lacks attribution")
    elif kind == "measured":
        require(not prior_subject(local), "Credit the prior baseline explicitly")
    if kind == "schematic":
        require("plot" not in section and "illustration" not in section and "table" not in section and not computed,
                "A schematic section cannot carry empirical data, figures or computed measurements")
        require("diagram" in section, "A schematic requires an explicit diagram")
    beats = section.get("beats", [])
    require(isinstance(beats, list) and 1 <= len(beats) <= 4, "Use one to four concise beats")
    checked_beats = [short_text(item, "Beat", 140) for item in beats]
    checked_speech = normalize_speech(section.get("speech"))
    displayed = [assertion, *checked_beats, *checked_speech.values()]
    for text, label in zip(displayed, ["Assertion"] + ["Beat"] * len(beats) + ["Speech " + k for k in CUES]):
        require_measurements(text, supported, label)
    if paraphrase:
        displayed.append(wording)
        require_measurements(wording, local, "Summary")
    check_bindings(local, displayed)
    check_limits(local, displayed)
    check_magnitude(computed, local, displayed)
    if kind != "schematic":
        require(not any("[schematic]" in t.casefold() or "[示意图]" in t for t in displayed),
                "Empirical evidence cannot be labeled as a schematic")
    else:
        require(not any("[empirical]" in t.casefold() or "[实测证据]" in t for t in displayed),
                "A schematic cannot be labeled as empirical")
    for claim in computed:
        expected, unit = Decimal(claim["value"]), canonical(claim["unit"])
        require(any(n == expected and (not unit or unit == u) for text in displayed for _, n, u in readings(text)),
                "The verified computed value is absent from the claim or notes")
    table = checked_table(section["table"], local) if "table" in section else None
    plot = section.get("plot")
    checked_plot = None
    if plot is not None:
        require(kind == "measured", "Only measured evidence can drive a plot")
        checked_plot = checked_plot_data(plot, local)
    diagram = section.get("diagram")
    if diagram is not None:
        require(kind == "schematic", "Empirical evidence cannot carry a diagram list")
        require(isinstance(diagram, list) and diagram and all(isinstance(item, str) and item.strip() for item in diagram),
                "diagram must be a nonempty list of labels")
        for stage in diagram:
            require(literal_pattern(normal(stage)).search(local), "Schematic label is absent from the source quote")
    illustration = section.get("illustration")
    image_record = None
    if illustration is not None:
        require(isinstance(illustration, dict), "illustration must be an object")
        image = safe_child(folder, illustration.get("file"))
        image_page = illustration.get("page", 1)
        require(type(image_page) is int and image_page >= 1, "Illustration page is invalid")
        standalone = image.suffix.lower() in {".jpg", ".jpeg", ".png"}
        require((standalone and image_page == 1) or (image == path and image_page == page and image.suffix.lower() == ".pdf"),
                "Use an input image or the cited PDF page")
        region = illustration.get("region")
        _fractions(region)
        image_record = {"file": illustration["file"], "page": image_page, "region": region}
        if "caption" in illustration:
            anchor = illustration["caption"]
            require(not standalone and region is None and isinstance(anchor, str) and normal(anchor),
                    "Use a PDF caption prefix or one explicit region")
            image_record["caption"] = normal(anchor)
    return {"file": path.relative_to(folder).as_posix(), "page": page,
            "quote": wording, "source_passage": local, "anchor_status": anchor_status, "paraphrase": paraphrase,
            "kind": kind, "attribution": attribution, "computed_claims": computed,
            "digest": digest(path), "assertion": assertion, "beats": checked_beats,
            "speech": checked_speech, "plot": checked_plot, "illustration": image_record,
            "table": table, "warnings": warnings,
            "diagram": list(diagram) if diagram is not None else None}


def _fractions(region):
    if region is None:
        return [0.0, 0.0, 1.0, 1.0]
    require(isinstance(region, (list, tuple)) and len(region) == 4 and
            all(type(v) in (int, float) and math.isfinite(v) for v in region),
            "Region must contain four finite fractions")
    left, top, right, bottom = region
    require(0 <= left < right <= 1 and 0 <= top < bottom <= 1,
            "Region fractions must be increasing within one page")
    return list(region)


def structured_pages(path):
    """Render rows as readable, reproducible evidence without executing any input."""
    import csv
    from io import StringIO

    text, ext = decoded_text(path), path.suffix.lower()
    if ext in {".txt", ".md"}:
        return text.split("\f")
    if ext in {".csv", ".tsv"}:
        rows = csv.reader(StringIO(text, newline=""), delimiter="," if ext == ".csv" else "\t", strict=True)
        try:
            return ["\n".join("\t".join(normal(cell) for cell in row) for row in rows)]
        except csv.Error as exc:
            raise ValueError("Invalid delimited data") from exc
    if ext == ".json":
        data = json.loads(text)
        records = data if isinstance(data, list) else [data]
        return ["\n".join(json.dumps(record, ensure_ascii=False, allow_nan=False) for record in records)]
    require(ext == ".tex", "Unsupported paper format")
    text = re.sub(r"(?<!\\)%[^\n]*", "", text)
    text = text.split(r"\begin{document}", 1)[-1].split(r"\end{document}", 1)[0]
    # Strip common wrappers, retaining literal equations and nested caption text.
    text = re.sub(r"\\(?:begin|end)\{(?:figure|table)\*?\}(?:\[[^\]]*\])?", "\n", text)
    text = re.sub(r"\\includegraphics(?:\[[^\]]*\])?\{[^{}]*\}", "", text)
    for _ in range(8):
        stripped = re.sub(r"\\(?:emph|text(?:bf|it|rm)|mathrm|section|subsection|title)\*?\{([^{}]*)\}", r"\1", text)
        if stripped == text:
            break
        text = stripped
    text = text.replace(r"\%", "%").replace(r"\_", "_").replace("~", " ")
    return re.split(r"\\(?:newpage|clearpage)\b|\f", text)


def pdf_reading_order(page):
    """Read columns as vertical runs, with spanning headers separating the runs."""
    flags = pdf_engine.TEXTFLAGS_DICT & ~pdf_engine.TEXT_PRESERVE_IMAGES
    lines = []
    for block in page.get_text("dict", flags=flags)["blocks"]:
        for line in block.get("lines", []):
            value = "".join(span["text"] for span in line["spans"]).strip()
            if value:
                lines.append((*line["bbox"], value))
    lines.sort(key=lambda item: (item[1], item[0]))
    if not lines:
        return ""
    width = page.rect.height if page.rotation in (90, 270) else page.rect.width

    def order(group, start, end, depth=0):
        if len(group) < 2 or depth == 2:
            return group
        # Prefer a central gutter crossed by very few lines. A split requires
        # overlapping vertical extents, so indented paragraphs stay in order.
        size = end - start
        best = None
        for n in range(25, 76, 2):
            pivot = start + size * n / 100
            left = [x for x in group if x[2] <= pivot]
            right = [x for x in group if x[0] >= pivot]
            if not left or not right or min(len(left), len(right)) * 10 < len(group):
                continue
            if left[-1][3] <= right[0][1] or right[-1][3] <= left[0][1]:
                continue
            gap = min(x[0] for x in right) - max(x[2] for x in left)
            if gap < size * .015:
                continue
            score = (len(left) + len(right), min(len(left), len(right)), -abs(n - 50))
            if best is None or score > best[0]:
                best = (score, pivot)
        if not best or best[0][0] < .6 * len(group):
            return group
        divider = best[1]
        combined, left, right = [], [], []
        for row in group + [None]:
            if row is not None and row[2] <= divider:
                left.append(row)
            elif row is not None and row[0] >= divider:
                right.append(row)
            else:
                combined.extend(order(left, start, divider, depth+1))
                combined.extend(order(right, divider, end, depth+1))
                left, right = [], []
                if row is not None:
                    combined.append(row)
        return combined

    return "\n".join(row[4] for row in order(lines, 0, width))


def read_evidence_page(path, page):
    if path.suffix.lower() != ".pdf":
        pages = structured_pages(path)
        require(1 <= page <= len(pages), "Requested text page is unavailable")
        return pages[page - 1]
    require(pdf_engine is not None, "PyMuPDF is unavailable for PDF evidence")
    with contextlib.redirect_stdout(sys.stderr), pdf_engine.open(str(path)) as document:
        require(not document.needs_pass, "Encrypted PDF requires a reviewed transcription")
        require(1 <= page <= document.page_count, "Requested PDF page is unavailable")
        return pdf_reading_order(document[page - 1])


def _captioned_box(page, drawings, caption, lines):
    """Match in reading coordinates, including on a rotated PDF sheet."""
    require(isinstance(caption, str) and normal(caption), "Supply a caption prefix")
    pattern = re.compile(r"^" + re.escape(normal(caption)) + r"(?!\w)", re.I)
    hits = [rect for content, rect in lines if pattern.match(normal(content))]
    require(len(hits) == 1, "The figure caption must match one unique line")
    label = hits[0]
    matches = []
    for drawing in drawings:
        box = drawing * page.derotation_matrix
        gap = label.y0 - box.y1
        overlap = min(label.x1, box.x1) - max(label.x0, box.x0)
        if -2 <= gap <= 90 and overlap > .4 * min(label.width, box.width):
            matches.append((gap, drawing))
    matches.sort(key=lambda item: item[0])
    require(matches and (len(matches) == 1 or matches[1][0] - matches[0][0] > 3),
            "Cannot isolate an illustration above the same-column caption")
    return matches[0][1], label


def _figure_components(page):
    canvas = page.rect
    full = canvas.get_area()
    candidates = []
    for info in page.get_image_info():
        box = (pdf_engine.Rect(info["bbox"]) * page.rotation_matrix) & canvas
        if not box.is_empty:
            candidates.append(box)
    for drawing in page.get_drawings():
        box = ((pdf_engine.Rect(drawing["rect"]) * page.rotation_matrix)
               + (-1, -1, 1, 1)) & canvas
        if not box.is_empty and box.get_area() < full * .94:
            candidates.append(box)
    require(len(candidates) <= 8000, "Complex page requires an explicit crop region")
    merged = []
    for box in sorted(candidates, key=lambda item: item.get_area(), reverse=True):
        close = box + (-12, -12, 12, 12)
        separate = []
        for old in merged:
            if close.intersects(old):
                box |= old
            else:
                separate.append(old)
        merged = separate + [box]
        require(len(merged) <= 400, "Too many figure components. Supply an explicit region")
    merged = [box for box in merged if box.get_area() >= full * .012 and
              min(box.width, box.height) >= 12]
    merged.sort(key=lambda item: item.get_area(), reverse=True)
    lines = []
    for block in page.get_text("dict", flags=pdf_engine.TEXTFLAGS_DICT
                               & ~pdf_engine.TEXT_PRESERVE_IMAGES)["blocks"]:
        for line in block.get("lines", []):
            content = "".join(span["text"] for span in line["spans"]).strip()
            lines.append((content, pdf_engine.Rect(line["bbox"])))
    return merged, lines


def _candidate(page, caption=None):
    merged, lines = _figure_components(page)
    if caption is not None:
        clip, label = _captioned_box(page, merged, caption, lines)
    else:
        require(merged and (len(merged) == 1 or merged[1].get_area() < .6 * merged[0].get_area()),
                "Cannot isolate one paper figure; provide an explicit region")
        clip, label = merged[0], None
    return _extend_crop(page, clip, label, lines)


def _extend_crop(page, clip, label, lines):
    canvas, clip = page.rect, pdf_engine.Rect(clip)
    vicinity = clip + (-38, -20, 38, 20)
    for content, source_box in lines:
        rect = source_box * page.rotation_matrix
        if (source_box != label and vicinity.intersects(rect) and len(content) <= 48
                and len(content.split()) <= 7
                and not re.match(r"^(?:Fig(?:ure)?\.?|Table|图|表)\s*[A-Z]?\d", content, flags=re.I)):
            clip |= rect
    crop = (clip + (-6, -6, 6, 6)) & canvas
    if label is not None:
        reading = crop * page.derotation_matrix
        reading.y1 = min(reading.y1, label.y0)
        crop = reading * page.rotation_matrix
    return crop


def figure_candidates(page, caption_pattern):
    """Expose the same rotated, label-aware crops used by automatic capture."""
    drawings, lines = _figure_components(page)
    canvas = page.rect
    candidates = []
    captions = [(value, box) for value, box in lines if caption_pattern.match(value)]
    for drawing in drawings:
        box = drawing * page.derotation_matrix
        matches = []
        for value, label in captions:
            gap = label.y0 - box.y1
            overlap = min(label.x1, box.x1) - max(label.x0, box.x0)
            if -2 <= gap <= 90 and overlap > .4 * min(label.width, box.width):
                matches.append((gap, value, label))
        _, title, label = min(matches, key=lambda x: x[0]) if matches else (0, "", None)
        crop = _extend_crop(page, drawing, label, lines)
        if not crop.is_empty:
            region = [(crop.x0-canvas.x0)/canvas.width, (crop.y0-canvas.y0)/canvas.height,
                      (crop.x1-canvas.x0)/canvas.width, (crop.y1-canvas.y0)/canvas.height]
            candidates.append(dict(region=[max(0., min(1., n)) for n in region], caption=title))
    # Some PDF equations consist entirely of glyphs. Expose these separately
    # without changing the dominant-figure choice used for automatic crops.
    for text, box in lines:
        if len(text) > 120 or not re.search(r"[=≈≡∑∫√∝]", text) or caption_pattern.match(text):
            continue
        label = re.search(r"\(\s*\d+[a-z]?\s*\)$", text, re.I)
        if not label and (len(text.split()) > 12 or re.search(r"\b[A-Za-z]{6,}\b", text)):
            continue
        rect = box * page.rotation_matrix
        if any(rect.intersects(drawing) for drawing in drawings):
            continue
        crop = (rect + (-6,-6,6,6)) & canvas
        if crop.is_empty:
            continue
        region = [(crop.x0-canvas.x0)/canvas.width, (crop.y0-canvas.y0)/canvas.height,
                  (crop.x1-canvas.x0)/canvas.width, (crop.y1-canvas.y0)/canvas.height]
        candidates.append(dict(region=region, caption=label[0] if label else "", kind="equation"))
    return candidates


def _standalone_image(source, destination, page, fractions, caption):
    require(page == 1 and caption is None, "Standalone images have one page and use an optional region")
    require(Image is not None, "Standalone image capture requires Pillow")
    from PIL import ImageOps
    with Image.open(source) as original:
        require(original.format in {"PNG", "JPEG"}, "Expected a PNG or JPEG image")
        require(original.width * original.height <= 36000000, "Standalone image is too large")
        image = ImageOps.exif_transpose(original)
        bounds = [round(f * dim) for f, dim in zip(fractions, image.size * 2)]
        image = image.crop(bounds).convert("RGBA" if "A" in image.getbands() or "transparency" in image.info else "RGB")
        require(image.width > 20 and image.height > 20, "Figure crop is too small")
        require(any(lo != hi for lo, hi in image.getextrema()), "No distinguishable figure content")
        destination.parent.mkdir(parents=True, exist_ok=True)
        image.save(destination, format="PNG", dpi=(300, 300))
        return dict(file=destination.name, page=page, dpi=300, width=image.width, height=image.height,
                    aspect=image.width/image.height, crop=fractions, method="standalone image",
                    source_pixels=list(original.size), resampled=False)


def capture_figure(source: Path, destination: Path, page: int = 1, region=None, caption=None) -> dict:
    source, destination = Path(source), Path(destination)
    require(destination.suffix.lower() == ".png" and source.resolve() != destination.resolve(),
            "Use a separate PNG destination")
    require(not destination.exists() or not destination.samefile(source), "Destination aliases the source")
    require(type(page) is int and page >= 1, "Page must be positive")
    fractions = _fractions(region)
    require(caption is None or region is None, "Use either a caption or an explicit region")
    if source.suffix.lower() in {".png", ".jpg", ".jpeg"}:
        return _standalone_image(source, destination, page, fractions, caption)
    require(pdf_engine is not None and Image is not None,
            "PDF figure capture requires PyMuPDF and Pillow")
    require(source.suffix.lower() == ".pdf", "Illustration capture expects a PDF source")
    with contextlib.redirect_stdout(sys.stderr), pdf_engine.open(str(source)) as book:
        require(page <= book.page_count, "Illustration page is unavailable")
        sheet = book[page - 1]
        canvas = sheet.rect
        if region is None:
            clip = _candidate(sheet, caption)
        else:
            clip = pdf_engine.Rect(canvas.x0 + fractions[0] * canvas.width,
                                   canvas.y0 + fractions[1] * canvas.height,
                                   canvas.x0 + fractions[2] * canvas.width,
                                   canvas.y0 + fractions[3] * canvas.height)
        require(clip.get_area() * (300 / 72) ** 2 <= 36000000,
                "Choose a smaller region for the paper illustration")
        pix = sheet.get_pixmap(clip=clip, dpi=300, alpha=False, annots=False)
        require(not pix.is_unicolor, "No distinguishable figure content")
        data = pix.tobytes("png")
        normalized = [(clip.x0 - canvas.x0) / canvas.width, (clip.y0 - canvas.y0) / canvas.height,
                      (clip.x1 - canvas.x0) / canvas.width, (clip.y1 - canvas.y0) / canvas.height]
    with Image.open(BytesIO(data)) as image:
        require(image.width > 20 and image.height > 20, "Figure crop is too small")
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
        return {"file": destination.name, "page": page, "dpi": 300,
                "width": image.width, "height": image.height,
                "aspect": image.width / image.height, "crop": normalized,
                "method": ("explicit region" if region is not None else
                           "same-column caption" if caption is not None else "dominant vector or image")}


def main():
    parser = argparse.ArgumentParser(description="Check source evidence or capture one paper figure.")
    parser.add_argument("folder", type=Path, help="Input folder for evidence checks")
    parser.add_argument("section", type=Path, nargs="?", help="JSON section to check")
    parser.add_argument("--capture", nargs=2, metavar=("SOURCE", "DESTINATION"))
    parser.add_argument("--page", type=int, default=1)
    parser.add_argument("--region", nargs=4, type=float)
    parser.add_argument("--caption", help="Unique start of a caption beneath the target figure")
    args = parser.parse_args()
    try:
        if args.capture:
            destination = Path(args.capture[1]).resolve()
            require(args.folder.resolve() not in destination.parents,
                    "Save figure crops outside the input directory")
            result = capture_figure(safe_child(args.folder, args.capture[0]), destination,
                                    args.page, args.region, args.caption)
        else:
            require(args.section is not None, "Provide a JSON section or --capture")
            result = check_evidence(args.folder, json.loads(decoded_text(args.section)))
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
