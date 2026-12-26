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


NUMBER = re.compile(r"(?<![A-Za-z0-9_])([+\-−–]?\s*(?:\d{1,3}(?:,\d{3})+|\d+)"
                    r"(?:\.\d+)?(?:[eE][+\-]?\d+)?%?)(?![A-Za-z0-9_])")
CODE = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z][A-Za-z_]*[-_]?\d+[A-Za-z0-9_]*"
                  r"(?![A-Za-z0-9_])")
UNIT = re.compile(r"(?<![A-Za-z])(?:g/L|mg/L|μm|µm|nm|OD600|Km|Vmax|U/mL|mM|μM|µM|°C|K|rpm|h|min|s|%)(?![A-Za-z])")
WORD_SPACE = re.compile(r"\s+")
SENTENCE = re.compile(r"[.!?](?=\s|$)|[\u3002\uff01\uff1f]")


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
    text = re.sub(r"(?<=[^\W\d_])-[ \t]*\r?\n[ \t]*(?=[^\W\d_])",
                  "-" if keep_hyphen else "", text)
    # PDF extraction can collapse a break between a measurement and its following unit.
    text = re.sub(r"(?<=\d)(?=(?:mg/L|g/L|U/mL|mM|rpm|°C|µm|μm|nm)\b)", " ", text)
    return normal(text)


def contiguous_quote(source, quote, pdf):
    """Allow line splits in a single source passage, without stitching unrelated numbers."""
    wanted = passage(quote)
    for preserve in (False, True):
        candidate = passage(source, preserve)
        # Do not match the tail of a signed value, identifier, or decimal.
        left = r"(?<![\w.+\-\u2212])" if wanted[0].isdigit() else (r"(?<!\w)" if wanted[0].isalnum() else "")
        right = r"(?![\w%]|\.\d)" if wanted[-1].isdigit() else (r"(?!\w)" if wanted[-1].isalnum() else "")
        if re.search(left + re.escape(wanted) + right, candidate):
            warn = quote.strip() not in source
            return wanted, warn
    if pdf and numeric_tokens(wanted):
        # Permit wrap-induced spaces at punctuation and within alphabetic words only.
        # Digits, decimal points, signs, strain names, words and their order must survive.
        source_text = source.translate(PUNCTUATION)
        source_text = re.sub(r"(?<=[^\W\d_])(?:-|\u2010)?[ \t]*\r?\n[ \t]*(?=[^\W\d_])",
                             "\n", source_text)
        pieces = []
        for i, char in enumerate(wanted):
            if i and wanted[i-1].isalpha() and char.isalpha():
                pieces.append(r"\n?")
            if char.isspace():
                pieces.append(r"\s+")
            elif char in ",:;!?()":
                pieces.append(r"\s*" + re.escape(char) + r"\s*")
            else:
                pieces.append(re.escape(char))
        match = re.search(left + "".join(pieces) + right, source_text)
        if match and numeric_tokens(match[0]) == numeric_tokens(wanted):
            return wanted, True
    raise ValueError("Quote is not present on the cited physical page")


def check_anchor(source, quote, page, pdf):
    """Distinguish saved wording from a quotation and check cited values on the physical page."""
    wanted = passage(quote)
    require(wanted and normal(source), "Quote is not present on the cited physical page")
    try:
        text, wrapped = contiguous_quote(source, quote, pdf)
    except ValueError:
        text = wanted
    else:
        exact = not wrapped and quote in source and text == quote
        if exact:
            return text, text, "verified", []
        return text, text, "unverified_warning", [
            f"Page {page}: check the source wording after normalizing typography, spacing or line breaks."]
    page_text = passage(source)
    reason = "Quote is not present on the cited physical page"
    # Preserve signed values, percentages, identifiers and scientific units even when wording changes.
    require(set(numeric_tokens(text)) <= set(numeric_tokens(page_text)), reason + ". Numeric conflict.")
    require(set(CODE.findall(text)) <= set(CODE.findall(page_text)), reason + ". Identifier conflict.")
    require(set(unit_tokens(text)) <= set(unit_tokens(page_text)), reason + ". Unit conflict.")
    # Never treat a negated measurement as a positive finding, or vice versa.
    sentences = [part for part in re.split(r"(?<=[.!?])\s+", page_text) if part]
    numbers = set(numeric_tokens(text))
    matching = [s for s in sentences if numbers and numbers <= set(numeric_tokens(s))]
    if len(matching) == 1:
        negative = re.compile(r"\b(?:not|never|neither|without|no)\b", re.I)
        require(bool(negative.search(matching[0])) == bool(negative.search(text)),
                reason + ". Check the direction or negation of the measurement.")
    # Reject a swapped assignment even if every number appears somewhere on the same page.
    labels = list(dict.fromkeys(CODE.findall(text)))
    values = numeric_tokens(text)
    if len(labels) > 1 and len(labels) == len(values) and len(matching) == 1:
        for unit in set(unit_tokens(text)):
            try:
                certify_pairs(text, labels, [v for v, _ in values], unit)
                certify_pairs(matching[0], labels, [v for v, _ in values], unit)
            except ValueError as exc:
                if "does not match category" in str(exc):
                    raise
    return text, page_text, "unverified_warning", [
        f"Page {page}: the supplied summary is not verbatim. Review its meaning against the cited page."]


def chart_passage(source, categories, values, unit):
    """Choose a local source passage for a chart whose anchor was paraphrased."""
    sentences = re.split(r"(?<=[.!?])\s+", source)
    for span in range(1, min(3, len(sentences)) + 1):
        for start in range(len(sentences) - span + 1):
            row = " ".join(sentences[start:start+span])
            if all(literal_pattern(label).search(row) for label in categories):
                try:
                    certify_pairs(row, categories, values, unit)
                except ValueError as exc:
                    if "does not match category" in str(exc):
                        raise
                else:
                    return row
    return source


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
        for cell in row:
            require_numbers_in(cell, quote, "Table cell")
            require_units_in(cell, quote, "Table cell")
            if not NUMBER.fullmatch(cell):
                require(literal_pattern(cell).search(quote), "Table text is absent from the source passage")
    labels = [row[0] for row in body]
    units = unit_tokens(headers[1])
    if len(headers) == 2 and all(NUMBER.fullmatch(row[1]) for row in body) and units:
        certify_pairs(quote, labels, [signed(row[1]) for row in body], units[-1])
    elif all(not NUMBER.fullmatch(label) for label in labels):
        # Compare each source row locally when a passage contains several columns.
        positions = [list(literal_pattern(label).finditer(quote)) for label in labels]
        if all(len(matches) == 1 for matches in positions):
            ordered = sorted((matches[0].end(), i) for i, matches in enumerate(positions))
            for pos, (start, i) in enumerate(ordered):
                end = positions[ordered[pos+1][1]][0].start() if pos+1 < len(ordered) else len(quote)
                expected = numeric_tokens(" ".join(body[i][1:]))
                if expected:
                    actual = numeric_tokens(quote[start:end])
                    require(expected == actual[:len(expected)], "Table values disagree with source row " + labels[i])
    return {"headers": headers, "rows": body}


def decoded_text(path):
    raw = path.read_bytes()
    codec = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    return raw.decode(codec)


def page_text(path, page):
    suffix = path.suffix.lower()
    if suffix in {".txt", ".md"}:
        raw = decoded_text(path)
        chunks = raw.split("\f")
        require(1 <= page <= len(chunks), "Requested text page is unavailable")
        return chunks[page - 1]
    require(suffix == ".pdf", "Evidence must be PDF, TXT or Markdown")
    require(pdf_engine is not None, "PyMuPDF is unavailable for PDF evidence")
    with contextlib.redirect_stdout(sys.stderr), pdf_engine.open(str(path)) as document:
        require(1 <= page <= document.page_count, "Requested PDF page is unavailable")
        return document[page - 1].get_text("text")


def sentence_count(text):
    words = re.sub(r"\bet al\.(?=\s)", "et al", text, flags=re.I)
    return len([part for part in SENTENCE.split(words) if part.strip()])


def signed(raw):
    value = re.sub(r"\s+", "", raw).replace(",", "").replace("−", "-").replace("–", "-")
    return Decimal(value.rstrip("%"))


def numeric_tokens(text):
    return [(signed(m[1]), m[1].endswith("%")) for m in NUMBER.finditer(normal(text))]


def unit_tokens(text):
    return UNIT.findall(normal(text))


def require_numbers_in(text, quote, label):
    identifiers = set(CODE.findall(text)) - set(CODE.findall(quote))
    require(not identifiers, label + " introduces an unsupported identifier " + ", ".join(sorted(identifiers)))
    source = numeric_tokens(quote)
    counts = {}
    for item in source:
        counts[item] = counts.get(item, 0) + 1
    for item in numeric_tokens(text):
        if counts.get(item, 0) <= 0:
            raise ValueError(f"{label} contains unsupported numeric token {item}")
        counts[item] -= 1


def require_units_in(text, quote, label):
    source = unit_tokens(quote)
    counts = {}
    for item in source:
        counts[item] = counts.get(item, 0) + 1
    for item in unit_tokens(text):
        if counts.get(item, 0) <= 0:
            raise ValueError(f"{label} contains unsupported unit {item}")
        counts[item] -= 1


def short_text(value, label, limit=220):
    require(isinstance(value, str) and value.strip(), label + " is required")
    require(len(value) <= limit and "\n\n" not in value, label + " is too long")
    require(sentence_count(value) <= 1, label + " must contain one concise claim")
    return normal(value)


def literal_pattern(text):
    return re.compile(r"(?<![A-Za-z0-9_])" + re.escape(text) + r"(?![A-Za-z0-9_])", re.I)


def certify_pairs(quote, categories, values, unit):
    """Bind each bar to its own reading in the source, independent of plotting order."""
    require(len(set(categories)) == len(categories), "Plot categories must be distinct")
    require(literal_pattern(unit).search(quote), "Plot unit is absent from the source")
    slots = []
    for category in categories:
        matches = list(literal_pattern(category).finditer(quote))
        require(len(matches) == 1, "Each plot category needs one unambiguous source occurrence")
        slots.append((matches[0].span(), category))
    slots.sort()
    numbers = []
    for hit in NUMBER.finditer(quote):
        left, right = hit.span()
        if any(max(left, start) < min(right, stop) for (start, stop), _ in slots):
            continue
        explicit = bool(re.match(r"\s*" + re.escape(unit) + r"(?![A-Za-z])", quote[right:]))
        if unit == "%":
            explicit = hit[1].endswith("%") or explicit
        numbers.append((left, signed(hit[1]), explicit))
    specific = [entry for entry in numbers if entry[2]]
    if len(specific) == len(slots):
        numbers = specific
    require(len(numbers) == len(slots), "Select a passage with one reading per plot category")
    order = sorted([(span[0], "C") for span, _ in slots] + [(p, "V") for p, _, _ in numbers])
    sequence = "".join(code for _, code in order)
    require(sequence in ("CV" * len(slots), "VC" * len(slots)) or
            (re.search(r"\brespectively\b", quote, re.I) and
             sequence in ("C" * len(slots) + "V" * len(slots), "V" * len(slots) + "C" * len(slots))),
            "Category and value associations need explicit source wording")
    recorded = {key: row[1] for (_, key), row in zip(slots, numbers)}
    for category, value in zip(categories, values):
        require(recorded[category] == Decimal(str(value)),
                "Plot value does not match category " + category)
    return recorded


def computed_claims(section, support, quote):
    """Only finite, source-bound operands and a short arithmetic expression are accepted."""
    statements = section.get("computed_claims", section.get("computed", section.get("computed_claim",
                 support.get("computed_claims", support.get("computed", support.get("computed_claim", []))))))
    if isinstance(statements, dict):
        statements = [statements]
    require(isinstance(statements, list), "Use a computed claim object or list")
    statements = list(statements)
    for obj in (section, support):
        if "formula" in obj or "value" in obj:
            statements.append(obj)
    output = []
    source = {n for n, _ in numeric_tokens(quote)}
    for statement in statements:
        require(isinstance(statement, dict), "Invalid computed claim")
        formula = statement.get("formula")
        expected = statement.get("value")
        require(isinstance(formula, str) and 0 < len(formula) <= 300, "Supply a short arithmetic formula")
        require(type(expected) in (int, float, str), "Supply a finite computed value")
        inputs = statement.get("inputs", {})
        require(isinstance(inputs, dict) and all(isinstance(k, str) and k.isidentifier() for k in inputs),
                "Use named numeric inputs")
        unit = statement.get("unit", "")
        require(isinstance(unit, str) and (not unit or unit == "%" or unit in quote),
                "Computed unit is absent from the excerpt")
        try:
            target = Decimal(str(expected).rstrip("%"))
            require(target.is_finite(), "Computed value must be finite")
            root = ast.parse(formula.strip(), mode="eval")
            require(sum(1 for _ in ast.walk(root)) <= 50, "Formula too complex")
            operands = []

            def calculate(node):
                if isinstance(node, ast.BinOp) and type(node.op) in (ast.Add, ast.Sub, ast.Mult, ast.Div):
                    a, b = calculate(node.left), calculate(node.right)
                    return {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
                            ast.Div: operator.truediv}[type(node.op)](a, b)
                if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
                    if not isinstance(node.operand, ast.Constant):
                        value = calculate(node.operand)
                        return -value if isinstance(node.op, ast.USub) else value
                    require(type(node.operand.value) in (int, float), "Invalid numeric literal")
                    v = Decimal(str(node.operand.value)) * (-1 if isinstance(node.op, ast.USub) else 1)
                elif isinstance(node, ast.Constant) and type(node.value) in (int, float):
                    v = Decimal(str(node.value))
                elif isinstance(node, ast.Name) and node.id in inputs:
                    require(type(inputs[node.id]) in (int, float, str), "Invalid named operand")
                    v = Decimal(str(inputs[node.id]))
                else:
                    raise ValueError("Unsupported formula node or unbound name")
                percent = unit == "%" or str(expected).endswith("%")
                require(v.is_finite() and (v in source or (percent and v == 100)),
                        "Formula operand missing from the quoted passage")
                operands.append(str(v))
                return v

            actual = calculate(root.body)
            require(isinstance(root.body, ast.BinOp) and actual.is_finite(), "Use a computed arithmetic claim")
            places = statement.get("places")
            if places is not None:
                require(type(places) is int and 0 <= places <= 12, "Invalid claim precision")
                actual = actual.quantize(Decimal(1).scaleb(-places))
            require(actual == target, "Computed claim disagrees with formula")
        except (ArithmeticError, SyntaxError, TypeError, OverflowError) as exc:
            raise ValueError("Invalid arithmetic in computed claim") from exc
        output.append(dict(formula=formula, value=str(target), inputs=inputs, operands=operands,
                           unit=unit or ("%" if str(expected).endswith("%") else ""), places=places))
    return output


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
    source = page_text(path, page)
    wording, quote_normal, anchor_status, warnings = check_anchor(source, quote, page, path.suffix.lower() == ".pdf")
    warnings = [f"{path.relative_to(folder).as_posix()} — anchor_status={anchor_status}. {message}" for message in warnings]
    paraphrase = wording != quote_normal
    if kind == "excerpt":
        require(not any(k in section for k in ("table", "plot", "illustration", "diagram")),
                "Source excerpts use the passage channel")
    computed = computed_claims(section, support, quote_normal)
    supported = quote_normal + "".join(" " + c["value"] + (c["unit"] if c["unit"] == "%" else " " + c["unit"]) for c in computed)
    assertion = short_text(section.get("assertion"), "Assertion")
    require_numbers_in(assertion, supported, "Assertion")
    require_units_in(assertion, supported, "Assertion")
    if kind == "prior":
        require(normal(attribution) in quote_normal, "Prior evidence attribution is absent from quote")
        require(normal(attribution).lower() in assertion.lower(), "Prior claim lacks attribution")
    elif kind == "measured":
        require(not re.search(r"\b(?:previous(?:ly)? reported|prior (?:work|study|baseline)|"
                              r"earlier (?:study|paper)|et al\. (?:found|reported|observed))\b",
                              wording, re.I), "Credit the prior baseline explicitly")
    if kind == "schematic":
        require("plot" not in section and "illustration" not in section and not computed,
                "A schematic section cannot carry empirical plot data, figures or computed measurements")
        require("diagram" in section, "A schematic requires an explicit diagram")
    elif "[schematic]" in assertion.lower():
        raise ValueError("Empirical evidence cannot be labelled as a schematic")
    beats = section.get("beats", [])
    require(isinstance(beats, list), "beats must be a list")
    checked_beats = []
    for item in beats:
        value = short_text(item, "Beat", 180)
        require_numbers_in(value, supported, "Beat")
        require_units_in(value, supported, "Beat")
        checked_beats.append(value)
    speech = section.get("speech", {})
    require(isinstance(speech, dict), "speech must be an object")
    checked_speech = {}
    for key in ("explain", "qualify", "bridge"):
        value = short_text(speech.get(key), "Speech " + key, 400)
        require_numbers_in(value, supported, "Speech " + key)
        require_units_in(value, supported, "Speech " + key)
        checked_speech[key] = value
    displayed = [assertion, *checked_beats, *checked_speech.values()]
    if kind != "schematic":
        require(not any("[schematic]" in t.casefold() for t in displayed),
                "Empirical evidence cannot be labeled as a schematic")
    else:
        require(not any("[empirical]" in t.casefold() for t in displayed),
                "A schematic cannot be labeled as empirical")
    for claim in computed:
        expected = (Decimal(claim["value"]), claim["unit"] == "%")
        require(any(expected in numeric_tokens(text) for text in displayed),
                "The verified computed value is absent from the claim or notes")
    table = None
    if "table" in section:
        require(kind != "schematic", "A schematic cannot carry measured table data")
        table_source = quote_normal
        spec = section["table"]
        if paraphrase and isinstance(spec, dict) and isinstance(spec.get("rows"), list):
            rows = spec["rows"]
            headers = spec.get("headers", spec.get("columns", []))
            if (rows and all(isinstance(row, list) and len(row) == 2 and NUMBER.fullmatch(str(row[1]))
                             for row in rows) and isinstance(headers, list) and len(headers) == 2
                    and unit_tokens(headers[1])):
                table_source = chart_passage(quote_normal, [str(r[0]) for r in rows],
                                             [signed(str(r[1])) for r in rows], unit_tokens(headers[1])[-1])
        table = checked_table(spec, table_source)
    plot = section.get("plot")
    checked_plot = None
    if plot is not None:
        require(kind == "measured", "Only measured evidence can drive a plot")
        require(isinstance(plot, dict), "plot must be an object")
        categories, values = plot.get("categories"), plot.get("values")
        require(isinstance(categories, list) and isinstance(values, list)
                and len(categories) == len(values) and categories, "Plot arrays must align")
        require(all(isinstance(c, str) and c.strip() for c in categories),
                "Plot categories must be text")
        require(all(type(v) in (int, float) and math.isfinite(v) for v in values),
                "Plot values must be finite numbers")
        unit = short_text(plot.get("unit"), "Plot unit", 60)
        require_units_in(unit, quote_normal, "Plot unit")
        legend = short_text(plot.get("legend"), "Plot legend", 120)
        if paraphrase and not literal_pattern(legend).search(quote_normal):
            require_numbers_in(legend, quote_normal, "Plot legend")
            require_units_in(legend, quote_normal, "Plot legend")
            warnings.append(f"Page {page}: check the chart legend against the cited terminology.")
        else:
            require(literal_pattern(legend).search(quote_normal), "Plot legend is absent from quote")
        excerpt = chart_passage(quote_normal, categories, values, unit) if paraphrase else quote_normal
        readings = certify_pairs(excerpt, categories, values, unit)
        for sentence in [assertion] + checked_beats + list(checked_speech.values()):
            names = [k for k in readings if literal_pattern(k).search(sentence)]
            stated = numeric_tokens(sentence)
            if len(names) == 1 and len(stated) == 1 and unit in sentence:
                require(readings[names[0]] == stated[0][0],
                        "Slide text associates a measurement with the wrong category")
        checked_plot = {"categories": list(categories), "values": list(values),
                        "unit": unit, "legend": legend}
    diagram = section.get("diagram")
    if diagram is not None:
        require(kind == "schematic", "Empirical evidence cannot carry a diagram list")
        require(isinstance(diagram, list) and diagram and
                all(isinstance(item, str) and item.strip() for item in diagram),
                "diagram must be a nonempty list of labels")
        for stage in diagram:
            require(literal_pattern(normal(stage)).search(quote_normal),
                    "Schematic label is absent from the source quote")
    illustration = section.get("illustration")
    image_record = None
    if illustration is not None:
        require(isinstance(illustration, dict), "illustration must be an object")
        image = safe_child(folder, illustration.get("file"))
        image_page = illustration.get("page", 1)
        require(type(image_page) is int and image_page >= 1, "Illustration page is invalid")
        require(image == path and image_page == page and image.suffix.lower() == ".pdf",
                "Illustration must use the cited PDF page")
        region = illustration.get("region")
        if region is not None:
            require(isinstance(region, list) and len(region) == 4 and
                    all(type(v) in (int, float) and math.isfinite(v) for v in region)
                    and 0 <= region[0] < region[2] <= 1 and 0 <= region[1] < region[3] <= 1,
                    "Illustration region must be normalized increasing fractions")
        image_record = {"file": illustration["file"], "page": image_page, "region": region}
        if "caption" in illustration:
            anchor = illustration["caption"]
            require(region is None and isinstance(anchor, str) and normal(anchor),
                    "Use a caption prefix or one explicit region")
            image_record["caption"] = normal(anchor)
    return {"file": path.relative_to(folder).as_posix(), "page": page,
            "quote": wording, "anchor_status": anchor_status, "paraphrase": paraphrase,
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


def _candidate(page, caption=None):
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
    if caption is not None:
        clip, label = _captioned_box(page, merged, caption, lines)
    else:
        require(merged and (len(merged) == 1 or merged[1].get_area() < .6 * merged[0].get_area()),
                "Cannot isolate one paper figure; provide an explicit region")
        clip, label = merged[0], None
    vicinity = clip + (-38, -20, 38, 20)
    for content, source_box in lines:
        rect = source_box * page.rotation_matrix
        if (source_box != label and vicinity.intersects(rect) and len(content) <= 48
                and len(content.split()) <= 7
                and not re.match(r"^(?:Fig(?:ure)?\.?|Table)\s*\d", content, flags=re.I)):
            clip |= rect
    crop = (clip + (-6, -6, 6, 6)) & canvas
    if label is not None:
        reading = crop * page.derotation_matrix
        reading.y1 = min(reading.y1, label.y0)
        crop = reading * page.rotation_matrix
    return crop


def capture_figure(source: Path, destination: Path, page: int = 1, region=None, caption=None) -> dict:
    source, destination = Path(source), Path(destination)
    require(destination.suffix.lower() == ".png" and source.resolve() != destination.resolve(),
            "Use a separate PNG destination")
    require(not destination.exists() or not destination.samefile(source), "Destination aliases the source")
    require(type(page) is int and page >= 1, "Page must be positive")
    fractions = _fractions(region)
    require(caption is None or region is None, "Use either a caption or an explicit region")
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
        data = pix.tobytes("png")
        normalized = [(clip.x0 - canvas.x0) / canvas.width, (clip.y0 - canvas.y0) / canvas.height,
                      (clip.x1 - canvas.x0) / canvas.width, (clip.y1 - canvas.y0) / canvas.height]
    with Image.open(BytesIO(data)) as image:
        require(image.width > 20 and image.height > 20, "Figure crop is too small")
        require(any(lo != hi for lo, hi in image.getextrema()), "No distinguishable figure content")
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
