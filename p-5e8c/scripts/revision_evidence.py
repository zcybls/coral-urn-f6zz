"""Human-readable and replayable evidence for academic slide revisions."""
import sys
sys.dont_write_bytecode = True

import base64
import html
import json
from pathlib import Path
import re
import zlib

from cache_pair import read_node
from deck_inventory import notes, shape_records
from revision_room import attachment, hashed, publish, read_text


def target_minutes(job, inbox):
    from source_materials import workorder_metadata
    task = inbox / "task.md"
    order = job.get("workorder")
    settings = [job, order if isinstance(order, dict) else {},
                workorder_metadata(read_text(task)) if task.is_file() else {}]
    for key in ("target_duration_minutes", "duration_minutes", "duration"):
        for source in settings:
            match = re.search(r"(\d+(?:\.\d+)?)\s*(hours?|h|小时|seconds?|s|秒)?",
                              str(source.get(key, "")), re.I)
            if match and float(match[1]) > 0:
                unit = (match[2] or "").lower()
                factor = 60 if unit.startswith(("h", "小时")) else 1/60 if unit else 1
                return float(match[1]) * factor
    return None


def selected_text(check, page):
    """Read the specified object, paragraph, table cell, series point or notes."""
    field = check.get("field", check.get("target", ""))
    if field in ("notes", "speaker", "speaker_notes"):
        return [page["notes"]]
    if field in ("heading", "title"):
        return [page["heading"]]
    selector = check.get("shape", check.get("table", check.get("chart")))
    results = []
    for shape in page["shapes"]:
        if selector is not None and shape["name"] != selector:
            continue
        if "shape_id" in check and check["shape_id"] != shape.get("shape_id"):
            continue
        if field == "chart_title" and "chart" not in shape:
            continue
        try:
            if field == "chart_title":
                text = shape["title"]
            elif "row" in check or "column" in check:
                text = shape["table"][check["row"]-1][check["column"]-1]
            elif "point" in check:
                value = shape["chart"]["series"][check.get("series", 1)-1]["values"][check["point"]-1]
                text = str(value)
            elif "paragraph" in check:
                text = shape["text"].splitlines()[check["paragraph"]-1]
            else:
                text = shape["text"]
        except (IndexError, KeyError, TypeError):
            continue
        results.append(text)
    if not (field or selector or "shape_id" in check):
        results.append(page["notes"])
    return results


def workorder_check(check, pages):
    kinds = ("contains", "equals", "absent")
    op = next((k for k in kinds if k in check), None) or check.get(
        "op", check.get("operator", check.get("check", check.get("mode"))))
    wanted = check.get(op, check.get("value", check.get("expected", check.get("text"))))
    page = check.get("page")
    found = [item for p in pages if page in (None, p["page"]) for item in selected_text(check, p)]
    actual = "\n".join(found)
    passed = bool(found) and wanted is not None and op in kinds and (
        str(wanted) in actual if op == "contains" else
        str(wanted) not in actual if op == "absent" else
        actual.strip() == str(wanted).strip())
    return dict(check, op=op, passed=passed, actual=actual[:300], status="passed" if passed else "review_required")


def review_deck(job, parts, names, inbox):
    """Derive a narrative budget and read-back checks from the actual released slide order."""
    pages, plan, warnings, script = [], [], [], ["# Speaker notes", ""]
    total = 0
    for index, part in enumerate(names, 1):
        shapes = list(shape_records(parts, part, read_node(parts, part)))
        for shape in shapes:
            if "chart" in shape:
                title = shape["title"] = shape["chart"].get("title", "")
                values = [title, shape["text"]]
                for series in shape["chart"]["series"]:
                    values.extend(map(str, series["categories"] + series["values"]))
                shape["text"] = "\n".join(x for x in values if x)
        texts = [s for s in shapes if s["type"] == "text" and s["text"].strip()]
        heading = next((s["text"] for s in texts if s["name"].casefold() in {"heading", "title"} or
                        s.get("placeholder", {}).get("type") in {"title", "ctrTitle"}),
                       texts[0]["text"] if texts else "")
        speaker = notes(parts, part).strip()
        pages.append(dict(page=index, shapes=shapes, notes=speaker, heading=heading))
        script.extend([f"## {index}. {heading}", "", speaker, ""])
        spoken = speaker or "\n".join(s["text"] for s in shapes)
        han = len(re.findall(r"[\u3400-\u9fff]", spoken))
        words = len(re.findall(r"[A-Za-z0-9]+(?:[.'’-][A-Za-z0-9]+)*", spoken))
        seconds = 60 * (han / 200 + words / 135)
        total += seconds
        plan.append(dict(page=index, heading=heading, basis="speaker_notes" if speaker else "slide_text",
                         chinese_characters=han, english_words=words, estimated_seconds=round(seconds, 2)))
    checked = [workorder_check(item, pages) for item in job.get("workorder_checks", [])]
    for n, item in enumerate(checked, 1):
        if not item["passed"]:
            warnings.append(f"Workorder check {n} review_required. The released slide did not match the request.")
    target = target_minutes(job, inbox)
    budget = dict(chinese_characters_per_minute=200, english_words_per_minute=135,
                  estimated_seconds=round(total, 2), estimated_minutes=round(total / 60, 3),
                  target_duration_minutes=target)
    if target is not None:
        delta = round(total - 60 * target, 2)
        budget["deviation_seconds"] = delta
        if abs(delta) >= 1:
            warning = (f"Time budget: estimated {total / 60:.2f} min against a {target:g} min target "
                       f"({delta:+.1f} s). Review the speaking pace.")
            budget["warning"] = warning
            warnings.append(warning)
    return {"slide_plan": {"page_count": len(plan), "pages": plan, "time_budget": budget},
            "time_budget": budget, "workorder_checks": checked,
            "workorder_passed": all(x["passed"] for x in checked), "review_warnings": warnings,
            "speaker_notes": "\n".join(script) if any(page["notes"] for page in pages) else ""}


def label(value):
    return html.escape(str(value)).replace("|", "&#124;").replace("\n", " ")


def evidence_map(job, base, final, records, edits, rollback, stage, design, citation_check):
    """Bind requested revisions to their source selectors, saved versions and delivered pages."""
    def attach(record, scope, number):
        checks = [row for row in citation_check["anchors"] if row["scope"] == scope and row["index"] == number]
        if checks:
            record["anchors"] = checks
            record["anchor_status"] = ("unverified_warning" if any(
                row["anchor_status"] == "unverified_warning" for row in checks) else "verified")
        return record

    revisions = []
    bindings = {r["source_page"]: r["page"] for r in records}
    selectors = ("shape", "shape_id", "paragraph", "row", "column", "series", "point", "table", "chart",
                 "file", "image", "citation", "evidence", "source", "region", "caption")
    for number, event in enumerate(edits, 1):
        version = f"versions/v{number}/slides.pptx"
        entry = dict(event, version=version, sha256=hashed(stage / version),
                     disposition="rolled back" if rollback else
                     "unchanged" if event.get("unchanged_verified") else "applied")
        if "page" in event:
            request = job["edits"][number-1]
            entry["selectors"] = {k: request[k] for k in selectors if k in request}
            entry["output_page"] = bindings.get(event["page"])
            attach(entry, "edit", number)
        elif event["action"] == "build":
            entry["pages"] = [attach({"page": i, "heading": page["heading"], "citation": page.get("citation"),
                               "evidence": page.get("evidence")}, "page", i)
                              for i, page in enumerate(job["pages"], 1)]
        elif event["action"] == "append_pages":
            entry["pages"] = [attach({"page": event["before"] + i, "heading": page["heading"],
                                      "citation": page.get("citation"), "evidence": page.get("evidence")},
                                     "append", i) for i, page in enumerate(job["append_pages"], 1)]
        revisions.append(entry)
    return {"case_id": job["case_id"], "source": job.get("starting") or job.get("master"),
            "source_sha256": hashed(base) if base else None, "deck": final.relative_to(stage).as_posix(),
            "deck_sha256": hashed(final), "rolled_back": rollback, "revisions": revisions,
            "slides": records, "protected_design": design, "anchors": citation_check["anchors"],
            "anchor_status": "unverified_warning" if citation_check["warnings"] else
                             "verified" if citation_check["anchors"] or citation_check.get("claims") else "not_requested",
            "warnings": citation_check["warnings"] + citation_check.get("review_warnings", []),
            "evidence_sha256": citation_check["sources"], "figures": citation_check.get("figures", []),
            "claims": citation_check.get("claims", []),
            "factual_verification_status": citation_check.get("factual_verification_status", "not_requested"),
            "workorder_checks": citation_check.get("workorder_checks", []),
            "workorder_passed": citation_check.get("workorder_passed", True),
            "time_budget": citation_check.get("time_budget", {})}


def reports(stage, edits, records, warnings, issues, rollback, conflicts, contrast):
    lines = ["# Presentation history", "", "The original deck is in versions/v0/slides.pptx.", "",
             "| Version | Action | Original page | Before | After | Verification |", "|---|---|---:|---|---|---|"]
    for i, item in enumerate(edits, 1):
        action = item["action"]
        if action == "build":
            old, new = "Template", str(item["count"]) + " generated slides"
        elif action == "page_order":
            old = "Source order"
            new = ", ".join(map(str, item["source_pages"]))
        else:
            old, new = item["before"], item["after"]
        status = "Unchanged and verified" if item.get("unchanged_verified") else "Reopened"
        lines.append(f'| v{i} | {action} | {item.get("page", "All")} | {label(old)} | {label(new)} | {status} |')
    lines += ["", "## Version details", ""]
    for i, item in enumerate(edits, 1):
        parts = ", ".join(map(label, item.get("parts", []))) or "No individual part edits"
        lines.append(f"- v{i} · {parts}")
        for audit in item.get("chart_audit", []):
            lines.append(f'  - Chart series {audit["series"]}, point {audit["point"]} matches '
                         f'{label(audit["sheet"])}!{audit["cell"]} at {audit["value"]}.')
        if item.get("reset_crop"):
            lines.append("  - Removed the previous picture crop to expose the full replacement frame.")
        if item.get("removed"):
            lines.append("  - Removed original pages " + ", ".join(map(str, item["removed"])) + ".")
    if rollback:
        lines += ["", "The published file is the original deck. The final attempted version remains available."]
    publish(stage / "change_log.md", "\n".join(lines))
    state = ("The original deck was restored byte for byte." if rollback else
             "The deck reopened with all planned changes and protected parts verified.")
    lines = ["# Academic presentation review", "", state, "",
             f'The released deck contains {len(records)} slides. '
             f'{sum(r["protected"] for r in records)} retained source slides were checked for exact XML equality.',
             "", "| Final page | Original page | Protection | Slide XML |", "|---:|---:|---|---|"]
    for row in records:
        source = row["source_page"] if row["original_hash"] else "New"
        role = "Locked" if row["protected"] else "Revised or generated"
        status = "Identical" if row["equal"] else "Changed"
        lines.append(f'| {row["page"]} | {source} | {role} | {status} |')
    lines += ["", "## Design and linked data", "",
              "Master, layout and theme XML and relationship files were compared by SHA-256. "
              "Each requested chart point was read again from its cache and its embedded worksheet. "
              "The version history identifies the exact worksheet address for each updated point."]
    lines += ["", "## Text contrast", "",
              f"WCAG contrast was measurable on {contrast['checked']} runs. "
              f"{contrast['below_threshold']} fell below 4.5 and {contrast['unresolved']} need visual review.",
              "See validation.json for run colors and evidence_map.json for source and version hashes."]
    if conflicts:
        lines += ["", "Existing AutoFit rules remain in frozen template parts. Review any inherited behavior."]
        lines.extend("- " + label(name) for name in conflicts)
    lines += ["", "## Evidence limits", "",
              "XML equality does not prove identical rendering on another machine. Check fonts, wraps, "
              "image placement and dynamic page numbers in the final presentation viewer."]
    for heading, notes in (("Advisories", warnings), ("Unresolved requirements", issues)):
        if notes:
            lines += ["", "## " + heading, ""]
            lines.extend("- " + label(note) for note in notes)
    publish(stage / "report.md", "\n".join(lines))


RUNNER = '''import sys; sys.dont_write_bytecode = True
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import secrets
import shutil
import tempfile
import zlib

parser = argparse.ArgumentParser(description="Rebuild the deck from v0 or an original input directory.")
parser.add_argument("--inbox", type=Path, help="Original input root, required for replacement media or cited files")
parser.add_argument("--source", type=Path, help="Optional path to the exact starting deck")
parser.add_argument("--release", type=Path, required=True, help="Output directory")
parser.add_argument("--bench", type=Path, help="Work directory for a restricted release")
args = parser.parse_args()
here = Path(os.environ.get("REPLAY_ROOT", Path(__file__).resolve().parent))
payload = json.loads(zlib.decompress(base64.b64decode(PAYLOAD)))
job = payload["job"]
base = job.get("starting") or job.get("master")
folder = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
folder.mkdir(parents=True, exist_ok=True)
try:
    root = Path(folder)
    inbox = root / "input"
    inbox.mkdir()
    for name, data in payload["workorder"].items():
        (inbox / name).write_bytes(base64.b64decode(data))
    for name, digest in payload["sources"].items():
        if name == base and args.source:
            source = args.source
        elif name in payload["workorder"] and not args.inbox:
            continue
        elif args.inbox:
            source = args.inbox / name
        elif name == base:
            source = here / "versions/v0/slides.pptx"
        else:
            parser.error("Supply --inbox with the original media and citation sources")
        if not source.is_file() or hashlib.sha256(source.read_bytes()).hexdigest() != digest:
            parser.error("Missing or altered source " + name)
        target = inbox / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    for name, content in payload["scripts"].items():
        (root / name).write_bytes(content.encode("utf-8"))
    sys.path.insert(0, str(root))
    from delivery import encoded, read_json, relative, replace, safe
    from source_materials import recreate_figure
    bench = safe(args.bench or args.release.with_name(args.release.name + "-work"))
    release = safe(args.release)
    if bench == release or bench in release.parents or release in bench.parents:
        parser.error("Separate the work and release directories")
    if args.inbox:
        original = safe(args.inbox)
        if any(p == original or p in original.parents or original in p.parents for p in (bench, release)):
            parser.error("Use a separate read-only input directory")
    manifest = bench / "extracted_figures/manifest.json"
    figures = payload["extracted"]
    if figures:
        rows = {row["file"]: row for row in read_json(manifest)["figures"]} if manifest.is_file() else {}
        for item in figures:
            key = relative(item["file"])
            source = here / key
            data = source.read_bytes() if source.is_file() else recreate_figure(item, inbox)
            if hashlib.sha256(data).hexdigest() != item["sha256"]:
                parser.error("Missing or altered figure " + key)
            replace(bench / key, data)
            rows[key] = item
        replace(manifest, encoded(dict(figures=list(rows.values()), warnings=[])))
    plan = bench / ("replay-" + secrets.token_hex(8) + ".json")
    replace(plan, encoded(payload["plan"]))
    try:
        interpreter = [sys.executable, "-B"] + (["-S"] if sys.flags.no_site else [])
        sys.exit(subprocess.call([*interpreter, str(root / "revise_slides.py"),
                                  "--inbox", str(inbox), "--bench", str(bench), "--plan", plan.name,
                                  "--release", str(release)]))
    finally:
        plan.unlink(missing_ok=True)
finally:
    shutil.rmtree(folder, ignore_errors=True)
'''


def replay(job, inbox, stage, citation_sources=(), figures=()):
    """Save verified source names, separate case and plan data, and the installed implementation."""
    from delivery import read_json
    names = {job.get("starting") or job.get("master")} - {None}
    names.update(citation_sources)
    names.update(item["source"] for item in figures)
    sources = {n: hashed(attachment(inbox, n)) for n in sorted(names)}
    extracted = [item for item in figures if item["file"].startswith("extracted_figures/")]
    workorder = {name: base64.b64encode(attachment(inbox, name).read_bytes()).decode("ascii")
                 for name in ("case.json", "task.md")}
    case = read_json(inbox / "case.json")
    plan = {key: value for key, value in job.items() if key not in case}
    scripts = {p.name: p.read_text(encoding="utf-8") for p in sorted(Path(__file__).parent.glob("*.py"))}
    payload = json.dumps(dict(job=job, plan=plan, workorder=workorder, extracted=extracted,
                              sources=sources, scripts=scripts), ensure_ascii=False).encode("utf-8")
    program = RUNNER.replace("PAYLOAD", repr(base64.b64encode(zlib.compress(payload)).decode("ascii")))
    publish(stage / "reproduce.py", program)
    shell = """#!/bin/sh
set -eu
REPLAY_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
export REPLAY_ROOT
if [ "$#" -eq 3 ] && [ "$1" != "--inbox" ] && [ "$1" != "--release" ]; then
    set -- --inbox "$2" --release "$3"
fi
exec python3 -B - "$@" <<'PRESENTATION_REPLAY'
"""
    publish(stage / "reproduce.sh", shell + program + "PRESENTATION_REPLAY\n")
    (stage / "reproduce.sh").chmod(0o755)
