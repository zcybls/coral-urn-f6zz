import sys; sys.dont_write_bytecode = True

import secrets
import shutil
"""Validate the delivered slide package and reported evidence from the original inputs."""
import argparse
import csv
import math
from decimal import Decimal
from zipfile import ZipFile
import io
import json
from pathlib import Path
import re
import tempfile
import xml.etree.ElementTree as ET
from zipfile import BadZipFile

try:
    from pptx import Presentation
except ImportError:
    Presentation = None

from fit_room import (case_matches, fingerprint, insist, inventory, local_path, permitted, read, read_text, resolve_job, store)
from master_map import presentation_source, probe
from migration import (A, AUTO, EA, compare_prior, contents, objects, page_specs, payloads,
                       rel_name, resolve, seal, walk)
from slide_metrology import collapse, pdf_engine, inspect_deck

UNIT = (r"(?:[fpnumkMGµμ]?(?:mol|kat|IU|Pa|Hz|W|V|J|M|g|L|l|m|s|h|U|A|K)|min|days?|hours?|"
        r"minutes?|seconds?|weeks?|years?|rpm|ppm|ppb|CFU|OD|°[CF]|℃|%|‰|mM|kDa|Da|bar|AU|dB|pH)")
POWER = r"(?:[⁰¹²³⁴⁵⁶⁷⁸⁹⁻]+|\^-?\d+)?"
COMPOUND = UNIT + POWER + r"(?:(?:\s*[/·]\s*|\s+(?=\w+[⁻]))" + UNIT + POWER + r")*(?![A-Za-z])"
NUMBER = r"[+−-]?(?:\d+(?:[.,]\d+)*|\.\d+)(?:[Ee][+-]?\d+)?"
CLAIM = re.compile(r"(?i:\b(?:fig(?:ure)?|table|panel)\.?\s*[A-Z]?\d+[a-z]?(?:[-–][a-z])?(?!\w))"
                   r"|(?:\u56fe|\u8868)\s*[A-Za-z]?\d+[a-z]?(?![0-9])"
                   r"|(?<![A-Za-z0-9])[A-Za-z]+\d+(?:[A-Za-z]+)?(?![A-Za-z0-9])"
                   r"|(?<![A-Za-z0-9])" + NUMBER + r"(?:\s*" + COMPOUND + r")?(?!\d)"
                   r"|(?<![\w/])(?:[fpnumkMGµμ]?(?:mol|kat|Pa|Hz|W|M|g|L|U)|min|rpm|ppm|CFU|°[CF]|℃|%)"
                   + POWER + r"(?:[/·]" + UNIT + POWER + r")*(?!\w)")


def normalized(value, join_breaks=True):
    """Fold only typographic variants. Keep number signs, units, case and powers exact."""
    table = str.maketrans({"\ufb01": "fi", "\ufb02": "fl", "\ufb00": "ff", "\ufb03": "ffi",
                           "\ufb04": "ffl", "\uff0c": ",", "\uff1a": ":", "\uff1b": ";",
                           "\uff08": "(", "\uff09": ")", "\uff0e": ".", "\uff01": "!",
                           "\uff1f": "?", "\u00ad": "", "\u200b": ""})
    text = str(value).replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"(?<=[A-Za-z])\u00ad[ \t]*\n[ \t]*(?=[A-Za-z])", "", text).translate(table)
    text = re.sub(r"(?<=[A-Za-z])[-\u2010][ \t]*\n[ \t]*(?=[A-Za-z])",
                  "" if join_breaks else "-", text)
    return " ".join(text.split())


def scientific(value):
    return [normalized(m.group()) for m in CLAIM.finditer(normalized(value))]


def spoken(leaf):
    notes = leaf.get("notes", leaf.get("speaker_notes", ""))
    if isinstance(notes, dict):
        notes = list(notes.values())
    if isinstance(notes, list):
        insist(all(isinstance(item, str) for item in notes), "Notes must contain text")
        notes = "\n".join(notes)
    insist(isinstance(notes, str), "Use plain text or a list for speaker notes")
    return notes.strip()


def chart_data(leaf):
    """Accept one series of readings or several named series sharing the same categories."""
    data = leaf.get("chart", leaf)
    insist(isinstance(data, dict), "Supply a chart object")
    labels = data.get("categories")
    insist(isinstance(labels, list) and labels and
           all(isinstance(x, (str, float, int)) and not isinstance(x, bool) and str(x).strip() for x in labels),
           "Supply a list of chart categories")
    labels = [str(v) for v in labels]
    insist(len(set(labels)) == len(labels), "Chart categories must be distinct")
    series = data.get("series")
    if series is None and "values" in data:
        series = [{"name": data.get("name", data.get("measure", "Reading")), "values": data["values"]}]
    if isinstance(series, dict):
        series = ([series] if "values" in series else
                  [{"name": name, "values": values} for name, values in series.items()])
    insist(isinstance(series, list) and 1 <= len(series) <= 12, "Use one to twelve named chart series")
    result = []
    for entry in series:
        insist(isinstance(entry, dict) and isinstance(entry.get("name"), str) and entry["name"].strip(),
               "Supply a name for each chart series")
        values = entry.get("values")
        insist(isinstance(values, list) and len(values) == len(labels) and
               all(type(x) in (float, int) and math.isfinite(x) for x in values),
               "Supply one finite measurement per category and series")
        result.append({"name": entry["name"], "values": values})
    insist(len({r["name"] for r in result}) == len(result), "Chart series must be distinct")
    return {"categories": labels, "series": result}


def chart_review(slide, leaf):
    """Reconcile the displayed chart, its cache references and the editable workbook."""
    charts = [shape.chart for shape in slide.shapes if shape.has_chart]
    insist(len(charts) == 1, "Expected one editable chart")
    chart = charts[0]
    data = chart_data(leaf)
    labels = data["categories"]
    root = ET.fromstring(chart.part.blob)
    col = root.find(".//{*}barChart")
    insist(col is not None and col.find("{*}barDir").get("val") == "col" and
           root.find(".//{*}catAx/{*}tickLblPos").get("val") == "low",
           "Category labels must be below the signed columns")
    items = col.findall("{*}ser")
    insist(len(items) == len(data["series"]), "Series count changed")
    workbook = chart.part.chart_workbook.xlsx_part
    insist(workbook is not None, "Missing chart workbook")
    with ZipFile(io.BytesIO(workbook.blob)) as book:
        strings = ["".join(n.itertext()) for n in ET.fromstring(book.read("xl/sharedStrings.xml"))]
        sheet = ET.fromstring(book.read("xl/worksheets/sheet1.xml"))
        rows = {}
        for cell in sheet.findall(".//{*}c"):
            insist(cell.find("{*}f") is None, "Unexpected formula in chart source data")
            value = cell.findtext("{*}v")
            rows[cell.get("r")] = strings[int(value)] if cell.get("t") == "s" else Decimal(value)
    for i, (item, series) in enumerate(zip(items, data["series"])):
        column, last = chr(ord("B") + i), len(labels) + 1
        for key, reference, values in (("tx", f"{column}1", [series["name"]]),
                                       ("cat", f"A2:A{last}", labels),
                                       ("val", f"{column}2:{column}{last}", series["values"])):
            channel = item.find("{*}" + key)
            formula = channel.findtext(".//{*}f", "").replace("$", "")
            insist(formula == "Sheet1!" + reference, "Chart worksheet reference changed")
            points = channel.findall(".//{*}pt")
            insist(len(points) == len(values), "Chart cache length changed")
            for j, (point, planned) in enumerate(zip(points, values)):
                address = "A" + str(j + 2) if key == "cat" else column + str(1 if key == "tx" else j + 2)
                cached = point.findtext("{*}v")
                if key == "val":
                    cached, planned = Decimal(cached), Decimal(str(planned))
                insist(point.get("idx") == str(j) and rows.get(address) == cached == planned,
                       "Chart data or worksheet changed at " + address)
    return dict(data, workbook=str(workbook.partname).lstrip("/"), workbook_sha256=seal(workbook.blob),
                category_labels="low")


def notes_text(slide):
    if not slide.has_notes_slide:
        return ""
    frame = slide.notes_slide.notes_text_frame
    return frame.text if frame is not None else ""


def visible(leaf):
    rows = [leaf["headline"]]
    form = leaf["form"]
    if form == "opening":
        rows.append(leaf.get("byline", ""))
    elif form == "grid":
        rows.extend(value for row in leaf["matrix"] for value in row)
    elif form == "chart":
        chart_data(leaf)
    elif form in ("briefing", "exhibit"):
        rows.extend(leaf.get("points", []))
    elif form == "scores":
        for item in leaf["items"]:
            rows += [item["reading"], item["measure"], item.get("detail", "")]
    elif form in ("versus", "triple", "stages"):
        for item in leaf.get("items", leaf.get("steps", [])):
            if isinstance(item, str):
                rows.append(item)
            else:
                rows.append(item.get("group", item.get("title", item.get("label", ""))))
                rows.extend(item.get("points", [item.get("detail", item.get("text", ""))]))
    else:
        raise ValueError("Unknown academic layout")
    if form != "opening":
        rows.append(leaf.get("foot", ""))
    return [str(x) for x in rows if str(x).strip()]


def guard_repetition(leaf):
    values = visible(leaf)
    # Repeated short readings and table cells are permitted. Compare actual sentence content.
    if leaf["form"] == "grid":
        values = [leaf["headline"], leaf.get("foot", "")]
    seen = set()
    for value in values:
        for fragment in re.split(r"[!?\u3002\uff01\uff1f\n]+|(?<!\d)\.(?:\s+|$)", str(value)):
            phrase = normalized(fragment).casefold().strip(" .!?\u3002\uff01\uff1f")
            if not phrase or not any(x.isalpha() for x in phrase) or phrase in scientific(phrase):
                continue
            insist(phrase not in seen, "Repeated title, card or footer sentence: " + phrase)
            seen.add(phrase)


def source_page(path, page):
    insist(type(page) is int and page >= 1, "Use one-based physical source pages")
    if path.suffix.lower() == ".pdf":
        insist(pdf_engine is not None, "PDF quote verification requires PyMuPDF")
        with pdf_engine.open(str(path)) as document:
            insist(page <= document.page_count, "Evidence page does not exist")
            return document[page - 1].get_text()
    insist(path.suffix.lower() in (".txt", ".md", ".csv"), "Use PDF or plain text as quote evidence")
    pages = read_text(path).split("\f")
    insist(page <= len(pages), "Evidence page does not exist")
    return pages[page - 1]


def quote_match(passage, original):
    # Do not accept a quote that drops a minus sign or truncates a decimal at its edge.
    left = r"(?<![\d.+\u2212-])" if passage[0].isdigit() else ""
    right = r"(?!\d|[.,]\d)" if passage[-1].isdigit() else ""
    pattern = re.compile(left + re.escape(passage) + right)
    return any(pattern.search(normalized(original, join)) for join in (True, False))


def check_chart_rows(data, verified):
    """Check unambiguous category-to-reading pairs in quoted single-series tables."""
    if len(data["series"]) != 1:
        return
    for category, value in zip(data["categories"], data["series"][0]["values"]):
        pattern = re.compile(r"(?<!\w)" + re.escape(category) + r"\s*[:=|]\s*(" + NUMBER + r")(?![\d.])")
        values = {Decimal(item.replace("\u2212", "-")) for record in verified
                  for item in pattern.findall(record["quote"]) if "," not in item}
        if len(values) == 1:
            insist(Decimal(str(value)) in values, "Chart reading differs from the quoted row for " + category)


def token_key(token):
    """Compare equivalent decimal print precision without losing signs, units or identifiers."""
    token = normalized(token)
    pair = re.fullmatch("(" + NUMBER + r")\s*(" + COMPOUND + ")?", token)
    if pair and "," not in pair[1]:
        return (Decimal(pair[1].replace("\u2212", "-")), re.sub(r"\s+", "", pair[2] or ""))
    return token


def supported_values(text):
    values = set(scientific(text))
    for value in list(values):
        pair = re.fullmatch("(" + NUMBER + r")\s*(" + COMPOUND + ")", value)
        if pair:
            values.update(pair.groups())
    return values


def anchor_records(item, *, migration=False):
    records = item.get("evidence", item.get("sources", item.get("citations", [])))
    if isinstance(records, (dict, str)):
        records = [records] if records else []
    if not records and item.get("quote"):
        records = [{"quote": item["quote"]}]
    if not records and isinstance(item.get("source"), (dict, list)):
        records = item["source"] if isinstance(item["source"], list) else [item["source"]]
    insist(isinstance(records, list), "List page-specific evidence")
    resolved = []
    for record in records:
        if isinstance(record, str):
            record = {"quote": record}
        insist(isinstance(record, dict), "Use an evidence object or a quoted passage")
        name = record.get("source") or record.get("file") or item.get("source")
        # The destination slide number is independent of an external source's physical page.
        fallback = None if migration else item.get("page", 1)
        page = record.get("page", record.get("source_page", item.get("source_page", fallback)))
        quote = record.get("quote", record.get("summary", item.get("quote", "")))
        resolved.append({"source": name, "page": page, "quote": quote})
    return resolved


def assess_anchors(records, inputs, number, prior=None):
    """Keep weak text matches traceable. Only source-side observations may support a claim."""
    evidence, warnings, supported, passages = [], [], set(), []
    for record in records:
        name, page, supplied = record["source"], record["page"], record["quote"]
        if not name:
            papers = sorted(p.relative_to(inputs).as_posix() for p in inputs.rglob("*")
                            if p.is_file() and p.suffix.lower() in (".pdf", ".txt", ".md", ".csv")
                            and p.name.casefold() != "task.md")
            name = papers[0] if len(papers) == 1 else prior
        path = local_path(inputs, name)
        if page is None:
            page = number if prior and name == prior else 1
        if prior and name == prior:
            source = Presentation(str(path))
            insist(type(page) is int and 1 <= page <= len(source.slides), "Invalid prior slide reference")
            slide = source.slides[page - 1]
            charts = [value.text for shape in walk(slide.shapes) if shape.has_chart
                      for value in shape.chart._chartSpace.iter("{http://schemas.openxmlformats.org/drawingml/2006/chart}v")
                      if value.text]
            original = "\n".join(objects(slide) + charts + [notes_text(slide)])
        else:
            original = source_page(path, page)
        insist(isinstance(supplied, str), "A quoted passage must be text")
        passage = normalized(supplied)
        literal = bool(passage and supplied == supplied.strip() and supplied in original
                       and quote_match(passage, original))
        actual = supported_values(original)
        tokens = {token_key(t) for t in actual}
        missing = [t for t in scientific(passage) if token_key(t) not in tokens]
        insist(not missing, f"Source quotation conflicts on slide {number}: " + ", ".join(missing))
        status = "verified" if literal else "unverified_warning"
        if not literal:
            warnings.append(f"Slide {number}, {name} page {page}: anchor_status=unverified_warning. "
                            "Check the wording against the cited page. No conflicting reading was found.")
        # A summary can omit the reading that appears on the slide. Verify that reading on the page.
        supported.update(actual if not literal else supported_values(passage))
        passages.append({"quote": normalized(original) if not literal else passage})
        evidence.append(dict(source=name, page=page, quote=supplied, sha256=fingerprint(path),
                             anchor_status=status))
    return evidence, warnings, supported, passages


def migration_evidence(spec, inputs, number, prior, changes=()):
    """Attach citations to the requested edits independently of the source slide snapshot."""
    records = anchor_records(spec, migration=True)
    updates = spec.get("updates", spec.get("placeholders", spec.get("changes", [])))
    for item in updates.values() if isinstance(updates, dict) else updates:
        if isinstance(item, dict):
            records.extend(anchor_records(item, migration=True))
    if not records:
        return {}
    evidence, warnings, supported, _ = assess_anchors(records, inputs, number, prior)
    # Existing readings retain the prior slide as their source. Check new claims against the cited page.
    keys = {token_key(t) for t in supported}
    for edit in changes:
        original = {token_key(t) for t in scientific(edit["old"])}
        missing = [t for t in scientific(edit["new"]) if token_key(t) not in keys | original]
        insist(not missing, f"Unsupported revision on slide {number}: " + ", ".join(missing))
    return dict(evidence=evidence, warnings=warnings,
                anchor_status="unverified_warning" if warnings else "verified")


def citations(leaf, inputs, number):
    warnings = []
    try:
        guard_repetition(leaf)
    except ValueError as exc:
        if not str(exc).startswith("Repeated "):
            raise
        warnings.append(f"Slide {number} {exc}")
    verified, notices, supported, passages = assess_anchors(anchor_records(leaf), inputs, number)
    warnings.extend(notices)
    claims = {tok for s in visible(leaf) + [spoken(leaf)] for tok in scientific(s)}
    if leaf["form"] == "chart":
        data = chart_data(leaf)
        check_chart_rows(data, passages)
        for label in data["categories"] + [row["name"] for row in data["series"]]:
            claims.update(scientific(label))
        numbers = {Decimal(token.replace("\u2212", "-")) for token in supported
                   if re.fullmatch(NUMBER, token) and "," not in token}
        for row in data["series"]:
            for value in row["values"]:
                token = str(value)
                claims.add(token)
                if Decimal(token) in numbers:
                    supported.add(token)
    support_keys = {token_key(t) for t in supported}
    missing = sorted(t for t in claims if token_key(t) not in support_keys)
    insist(not missing, f"Unsupported number, unit or figure ID on slide {number}: " + ", ".join(missing))
    return dict(page=number, mode="paper", evidence=verified, checked_tokens=sorted(claims),
                anchor_status="unverified_warning" if notices else "verified" if verified else "not_applicable",
                warnings=warnings)


def package_index(path):
    parts = contents(path)
    deck = Presentation(str(path))
    index = []
    for i, slide in enumerate(deck.slides, 1):
        part = str(slide.part.partname).lstrip("/")
        root = ET.fromstring(parts[part])
        insist(not any(n.tag in AUTO for n in root.iter()), "Slide AutoFit detected")
        for run in list(root.iter(A + "r")) + list(root.iter(A + "fld")):
            if EA.search(run.findtext(A + "t") or ""):
                ea = run.find(A + "rPr/" + A + "ea")
                insist(ea is not None and ea.get("typeface"), "Missing East Asian run typeface")
        rels = parts[rel_name(part)]
        layout = next(resolve(part, e.attrib["Target"]) for e in ET.fromstring(rels)
                      if e.attrib["Type"].endswith("/slideLayout"))
        index.append(dict(page=i, part=part, slide_sha256=seal(parts[part]), relationships_sha256=seal(rels),
                          layout=layout, payload_sha256=payloads(parts, part)))
    return index


def verify_content(job, inputs, path, leaves, migration, profiles):
    from fit_master import screen
    deck = Presentation(str(path))
    insist(len(deck.slides) == len(leaves) and len(leaves) > 0, "Wrong number of slides")
    index = package_index(path)
    cover = " ".join(objects(deck.slides[0]))
    if migration:
        original_path = local_path(inputs, job["prior_deck"])
        old_cover = " ".join(objects(Presentation(str(original_path)).slides[0]))
        label = re.compile(r"(?<!\w)" + re.escape(str(job["case_id"])) + r"(?!\w)", re.I)
        insist(len(label.findall(cover)) <= len(label.findall(old_cover)), "Internal identifier added to cover")
        changes = compare_prior(original_path, path, leaves)
        for number, (entry, spec) in enumerate(zip(changes, leaves), 1):
            entry.update(migration_evidence(spec, inputs, number, job["prior_deck"], entry["changes"]))
    else:
        screen(cover, job["case_id"])
        changes = []
        for no, (page, leaf) in enumerate(zip(deck.slides, leaves), 1):
            expected = [collapse(t) for t in visible(leaf)]
            # Long text is often written as multiple paragraphs in one shape.
            observed = objects(page)
            if leaf["form"] != "opening" and leaf.get("foot"):
                observed = [obj for obj in observed if obj != str(leaf["foot"])] + [str(leaf["foot"])] \
                    if observed.count(str(leaf["foot"])) == 1 else observed
            insist("".join(expected) == "".join(map(collapse, observed)),
                   f"Visible slide text differs from the plan on page {no}")
            notes = notes_text(page)
            insist(normalized(notes) == normalized(spoken(leaf)), f"Notes changed on page {no}")
            entry = citations(leaf, inputs, no)
            if leaf["form"] == "chart":
                entry["chart"] = chart_review(page, leaf)
            if leaf["form"] == "exhibit":
                entry["figure"] = {"source": leaf["art"], "page": leaf.get("sheet", 1),
                                   "sha256": fingerprint(local_path(inputs, leaf["art"]))}
            changes.append(entry)
    for item, info in zip(index, profiles):
        insist(item["layout"] == info["layout_part"], "Slide uses an unexpected layout")
    return changes, index


def replay(stage, job):
    here = Path(__file__).resolve().parent
    scripts = {p.name: p.read_text(encoding="utf-8") for p in sorted(here.glob("*.py"))}
    supplement = {key: val for key, val in job.items() if key not in ("case_id", "output_contract")}
    source = """import sys; sys.dont_write_bytecode = True

import argparse
import json
from pathlib import Path
import subprocess
import secrets
import shutil
import tempfile

parser = argparse.ArgumentParser(description="Replay a verified template adaptation.")
parser.add_argument("--inbox", type=Path, default=Path("/input"))
parser.add_argument("--release", type=Path, required=True)
parser.add_argument("--bench", type=Path, help="Retain work-only evidence from restricted cases")
args = parser.parse_args()
temp = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
temp.mkdir(parents=True, exist_ok=True)
try:
    base = Path(temp)
    for name, text in SCRIPTS.items():
        (base / name).write_bytes(text.encode("utf-8"))
    sys.path.insert(0, str(base))
    from delivery import allowed_files, read_json, safe
    restricted = allowed_files(read_json(args.inbox / "case.json").get("output_contract")) is not None
    work = safe(args.bench or (args.release.with_name(args.release.name + "-work") if restricted else base / "work"))
    if any(path.resolve() in work.parents or work in path.resolve().parents
           or path.resolve() == work for path in (args.inbox, args.release)):
        parser.error("Use disjoint input, work and release paths")
    work.mkdir(parents=True, exist_ok=True)
    plan = work / ("replay-" + secrets.token_hex(6) + ".json")
    with plan.open("xb") as handle:
        handle.write(json.dumps(PLAN).encode())
    flags = ["--inbox", str(args.inbox), "--bench", str(work),
             "--release", str(args.release), "--worksheet", plan.name]
    try:
        for script in ("fit_master.py", "review.py"):
            code = subprocess.call([sys.executable, "-B", str(base / script), *flags])
            if code:
                sys.exit(code)
    finally:
        plan.unlink(missing_ok=True)
finally:
    shutil.rmtree(temp, ignore_errors=True)
"""
    head, body = source.split("\n", 1)
    store(stage / "reproduce.py", (head + "\nSCRIPTS = " + repr(scripts) + "\nPLAN = " + repr(supplement)
                                    + "\n" + body).encode())


def summary(audit):
    pages, proof = audit["pages"], audit["render"]
    lines = ["# Template adaptation review", "",
             f'The saved presentation contains {len(pages)} slides. Reopening confirmed '
             f'{len(audit["protected_sha256"])} protected template files and their original hashes.',
             "", "## Slide decisions", "",
             "| Slide | Form | Layout index | Reduction (pt) | Pictures | Changes or evidence passages |",
             "|---:|---|---:|---:|---:|---:|"]
    for page, diff in zip(pages, audit["diff"]):
        count = len(diff.get("changes", diff.get("evidence", [])))
        lines.append(f'| {page["page"]} | {page["form"]} | {page["layout_index"]} | '
                     f'{page["reduction_pt"]} | {len(page["pictures"])} | {count} |')
    lines += ["", "## Rendering and rollback", "",
              "The retained inspection used " + (proof["renderer"] or "frame estimates only") + ".",
              "", "| Attempt | Retained at this step | Penalty |", "|---:|---|---:|"]
    for entry in audit["attempts"]:
        lines.append(f'| {entry["attempt"]} | {"yes" if entry["kept"] else "no"} | {entry.get("score", "unavailable")} |')
    lines += ["", "## Limits and review findings", "",
              "A matching quotation verifies literal evidence within a physical page. Scientific interpretation and "
              "the meaning of unlabeled pixels still require review."]
    for message in audit["warnings"] + audit["issues"]:
        lines.append("- " + message.replace("\n", " "))
    return "\n".join(lines) + "\n"


def anchor_status(diff):
    states = {row.get("anchor_status", "verified" if row["mode"] in ("keep", "edit")
                      else "not_applicable") for row in diff}
    if "unverified_warning" in states:
        return "unverified_warning"
    return "verified" if "verified" in states else "not_applicable"


def supplemental(job, audit, deck_path):
    """Derive the two human-facing records from the actual winning presentation."""
    deck = Presentation(str(deck_path))
    pages, notes = [], ["# Speaker notes", ""]
    for no, (page, diff) in enumerate(zip(deck.slides, audit["diff"]), 1):
        body = notes_text(page)
        title = page.shapes.title
        heading = title.text if title is not None else next(iter(objects(page)), "")
        notes.extend([f"## Slide {no}  {normalized(heading)}", "", body or "*No notes supplied.*", ""])
        entry = dict(diff, headline=heading, notes_sha256=seal(body.encode()),
                     slide_sha256=audit["objects"][no - 1]["slide_sha256"])
        if diff["mode"] in ("keep", "edit"):
            prior = job["prior_deck"]
            snapshot = {"source": prior, "page": no, "sha256": audit["source_hashes"][prior],
                        "anchor_status": "verified"}
            entry["evidence"] = [snapshot, *entry.get("evidence", [])]
            entry.setdefault("anchor_status", "verified")
        pages.append(entry)
    evidence = dict(case_id=job["case_id"], pages=pages, template=job["canvas"],
                    anchor_status=anchor_status(pages),
                    template_sha256=audit["source_hashes"][job["canvas"]])
    return "\n".join(notes).encode(), evidence


def validation(audit):
    return {"pages": len(audit["pages"]), "renderer": audit["render"]["renderer"],
            "anchor_status": anchor_status(audit["diff"]),
            "render_findings": audit["render"]["issues"], "warnings": audit["warnings"],
            "master_unchanged": audit["master_unchanged"], "numeric_coverage": not audit["omitted_numbers"],
            "deck_sha256": audit["selected_sha256"]}


def export(stage, job, audit, deck_path):
    notes, evidence = supplemental(job, audit, deck_path)
    store(stage / "speaker_notes.md", notes)
    store(stage / "evidence_map.json", evidence)
    store(stage / "validation.json", validation(audit))
    store(stage / "page_diff.json", audit["diff"])
    store(stage / "report.md", summary(audit).encode())
    out = io.StringIO()
    table = csv.writer(out, lineterminator="\n")
    table.writerow(["slide", "part", "sha256", "payload_count"])
    for row in audit["objects"]:
        table.writerow([row["page"], row["part"], row["slide_sha256"], len(row["payload_sha256"])])
    store(stage / "object_audit.csv", out.getvalue().encode())
    replay(stage, job)


def review(options):
    from delivery import output_name, safe, verify_receipt
    inputs, scratch, release = (safe(p) for p in (options.inbox, options.bench, options.release))
    case = read(safe(inputs / "case.json"))
    before = inventory(inputs)
    allowed = permitted(case)
    record = read(local_path(release, "result.json"))
    insist(record["case_id"] == case["case_id"], "Case identifier changed")
    if allowed is not None:
        insist(set(inventory(release)) <= allowed, "Unexpected file in restricted output")
    def file(name):
        base = release if allowed is None or name in allowed else local_path(scratch, "evidence")
        return local_path(base, name)
    audit = read(file("fit_audit.json"))
    insist(before == audit["source_hashes"] and before == record.get("source_hashes", before),
           "Source files changed")
    if options.worksheet:
        job = resolve_job(options)
        insist(audit["plan"] == job, "Resolved worksheet changed")
    else:
        job = audit["plan"]
        insist(case_matches(case, job, inputs), "Plan conflicts with the input case")
        hashes = record["output_contract_check"]
        expected = {**hashes["artifact_sha256"], **hashes["evidence_sha256"]}
        insist(expected["fit_audit.json"] == fingerprint(file("fit_audit.json")), "Saved worksheet changed")
    insist(Presentation is not None, "Install python-pptx for independent review")
    template, output = local_path(inputs, job["canvas"]), file(output_name(job, "adapted.pptx"))
    leaves = job.get("leaves")
    target = Presentation(presentation_source(template))
    if job.get("prior_deck"):
        migration = page_specs(job, Presentation(str(local_path(inputs, job["prior_deck"]))), target)
    else:
        migration = None
    leaves = migration or leaves
    layout_default = next((i for i, p in enumerate(target.slide_layouts)
                           if p._element.get("type") == "blank"), 0)
    indices = [leaf.get("layout_index", job.get("layout_index", layout_default)) for leaf in leaves]
    info = {str(n): probe(template, n) for n in sorted(set(indices))}
    insist(read(file("template_probe.json")) == info, "Template probe changed")
    profiles = [info[str(i)] for i in indices]
    insist(audit["protected_sha256"] == profiles[0]["hashes"] == probe(output, indices[0])["hashes"],
           "Protected template XML or relationships changed")
    diff, index = verify_content(job, inputs, output, leaves, migration, profiles)
    insist(index == audit["objects"], "Saved object hashes differ")
    insist(diff == audit["diff"] == read(file("page_diff.json")), "Page changes or source evidence changed")
    insist(fingerprint(output) == audit["selected_sha256"], "Presentation bytes changed")
    insist(file("report.md").read_bytes() == summary(audit).encode(), "Report changed")
    notes, evidence = supplemental(job, audit, output)
    insist(file("speaker_notes.md").read_bytes() == notes, "Speaker notes export changed")
    insist(read(file("evidence_map.json")) == evidence, "Evidence map changed")
    insist(read(file("validation.json")) == validation(audit), "Validation record changed")
    frames = read(file("slide_frames.json"))
    insist(audit["frame_sha256"] == fingerprint(file("slide_frames.json")), "Frame records changed")
    check = audit["render"]
    verified = False
    warnings = list(audit["warnings"])
    if check["pdf"] and pdf_engine is None:
        warnings.append("PyMuPDF unavailable for visual readback. The proof digest was checked.")
    if check["pdf"] and pdf_engine is not None:
        proof = file(check["pdf"])
        with pdf_engine.open(str(proof)) as doc:
            insist(len(doc) == len(index), "Rendered page count differs")
        work = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
        work.mkdir(parents=True, exist_ok=True)
        try:
            reread = inspect_deck(proof, Path(work), frames["frames"], frames["width"], frames["height"])
            if not reread["renderer"]:
                warnings.append(reread["reason"] or "Visual readback unavailable")
            elif reread["issues"] and fingerprint(proof) != audit["proof_sha256"]:
                raise ValueError("Visible text or page geometry differs")
            elif reread["issues"] and not check["issues"]:
                warnings.append("Review differences in the current rendering environment.")
        finally:
            shutil.rmtree(work, ignore_errors=True)
        insist(audit["proof_sha256"] == fingerprint(proof), "Proof PDF changed")
        verified = bool(reread["renderer"])
    insist(record.get("page_count", len(index)) == len(index), "Receipt count differs")
    for leaf, digest in audit["artifact_sha256"].items():
        insist(fingerprint(file(leaf)) == digest, "Changed evidence " + leaf)
    insist(inventory(inputs) == before, "Sources changed during review")
    verify_receipt(record, "reactor-slide-fit", case, before, release, scratch / "evidence")
    state = record.get("output_contract_check", {})
    mapping_only = state.get("needs_agent_mapping") and not state.get("blocking_issues")
    insist(not audit["issues"] and (record["status"] == "completed" or mapping_only),
           "Release has unresolved requirements")
    return dict(status=record["status"], pages=len(index), template_verified=True, object_hashes_verified=True,
                rendered_pdf_verified=verified, warnings=warnings)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Verify an existing presentation against original evidence.")
    for option, default in (("inbox", "/input"), ("bench", "/app/work"), ("release", "/app/output")):
        parser.add_argument("--" + option, type=Path, default=Path(default))
    parser.add_argument("--worksheet", help="Original work-relative supplemental plan")
    try:
        result = review(parser.parse_args(argv))
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, IndexError, BadZipFile, ET.ParseError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
