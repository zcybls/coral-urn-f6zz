import sys; sys.dont_write_bytecode = True

import secrets
import shutil
"""Validate the delivered slide package and reported evidence from the original inputs."""
import argparse
import csv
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

from fit_room import (fingerprint, insist, inventory, local_path, permitted, read, read_text, resolve_job, store)
from master_map import presentation_source, probe
from migration import (A, AUTO, EA, compare_prior, contents, objects, page_specs, payloads,
                       rel_name, resolve, seal)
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


def normalized(value):
    return " ".join(str(value).replace("\u00ad", "").split())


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


def visible(leaf):
    rows = [leaf["headline"]]
    form = leaf["form"]
    if form == "opening":
        rows.append(leaf.get("byline", ""))
    elif form == "grid":
        rows.extend(value for row in leaf["matrix"] for value in row)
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


def citations(leaf, inputs, number):
    guard_repetition(leaf)
    records = leaf.get("evidence", leaf.get("sources", leaf.get("citations", [])))
    if isinstance(records, dict):
        records = [records]
    if not records and all(k in leaf for k in ("source", "quote", "page")):
        records = [{k: leaf[k] for k in ("source", "quote", "page")}]
    if not records and isinstance(leaf.get("source"), (dict, list)):
        records = leaf["source"] if isinstance(leaf["source"], list) else [leaf["source"]]
    insist(isinstance(records, list), "List page-specific evidence")
    verified, supported = [], set()
    for item in records:
        path = local_path(inputs, item["source"])
        page = item["page"]
        passage = normalized(item["quote"])
        insist(isinstance(item["quote"], str) and passage and passage in normalized(source_page(path, page)),
               f"Non-contiguous or absent quotation on slide {number}")
        verified.append(dict(source=item["source"], page=page, quote=passage, sha256=fingerprint(path)))
        supported.update(scientific(passage))
        # A table often separates the unit in its header from the numeric cells below.
        for token in scientific(passage):
            match = re.fullmatch("(" + NUMBER + r")\s*(" + COMPOUND + ")", token)
            if match:
                supported.update(match.groups())
    claims = {tok for s in visible(leaf) + [spoken(leaf)] for tok in scientific(s)}
    missing = sorted(claims - supported)
    insist(not missing, f"Unsupported number, unit or figure ID on slide {number}: " + ", ".join(missing))
    return dict(page=number, mode="paper", evidence=verified, checked_tokens=sorted(claims))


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
    screen(" ".join(objects(deck.slides[0])), job["case_id"])
    if migration:
        changes = compare_prior(local_path(inputs, job["prior_deck"]), path, leaves)
    else:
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
            notes = page.notes_slide.notes_text_frame.text if page.has_notes_slide else ""
            insist(normalized(notes) == normalized(spoken(leaf)), f"Notes changed on page {no}")
            changes.append(citations(leaf, inputs, no))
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


def export(stage, job, audit):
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
    from delivery import output_name, safe
    inputs, scratch, release = (safe(p) for p in (options.inbox, options.bench, options.release))
    job = resolve_job(options)
    before = inventory(inputs)
    allowed = permitted(job)
    record = read(local_path(release, "result.json"))
    insist(record["case_id"] == job["case_id"], "Case identifier changed")
    if allowed is not None:
        insist(set(inventory(release)) <= allowed, "Unexpected file in restricted output")
    def file(name):
        base = release if allowed is None or name in allowed else local_path(scratch, "evidence")
        return local_path(base, name)
    audit = read(file("fit_audit.json"))
    insist(before == audit["source_hashes"] and before == record.get("source_hashes", before),
           "Source files changed")
    insist(audit["plan"] == job, "Resolved worksheet changed")
    insist(Presentation is not None, "Install python-pptx for independent review")
    template, output = local_path(inputs, job["canvas"]), file(output_name(job, "adapted.pptx"))
    leaves = job.get("leaves")
    if job.get("prior_deck"):
        migration = page_specs(job, Presentation(str(local_path(inputs, job["prior_deck"]))))
    else:
        migration = None
    leaves = migration or leaves
    layout_default = next((i for i, p in enumerate(Presentation(presentation_source(template)).slide_layouts)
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
    frames = read(file("slide_frames.json"))
    insist(audit["frame_sha256"] == fingerprint(file("slide_frames.json")), "Frame records changed")
    check = audit["render"]
    verified = False
    if check["pdf"]:
        proof = file(check["pdf"])
        insist(pdf_engine is not None, "Install PyMuPDF to check the saved proof")
        with pdf_engine.open(str(proof)) as doc:
            insist(len(doc) == len(index), "Rendered page count differs")
        work = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
        work.mkdir(parents=True, exist_ok=True)
        try:
            reread = inspect_deck(proof, Path(work), frames["frames"], frames["width"], frames["height"])
            insist(reread["renderer"] and not reread["issues"], "Visible text or page geometry differs")
        finally:
            shutil.rmtree(work, ignore_errors=True)
        insist(audit["proof_sha256"] == fingerprint(proof), "Proof PDF changed")
        verified = True
    insist(record.get("page_count", len(index)) == len(index), "Receipt count differs")
    for leaf, digest in audit["artifact_sha256"].items():
        insist(fingerprint(file(leaf)) == digest, "Changed evidence " + leaf)
    insist(inventory(inputs) == before, "Sources changed during review")
    state = record.get("output_contract_check", {})
    mapping_only = state.get("needs_agent_mapping") and not state.get("blocking_issues")
    insist(not audit["issues"] and (record["status"] == "completed" or mapping_only),
           "Release has unresolved requirements")
    return dict(status=record["status"], pages=len(index), template_verified=True, object_hashes_verified=True,
                rendered_pdf_verified=verified, warnings=audit["warnings"])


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
