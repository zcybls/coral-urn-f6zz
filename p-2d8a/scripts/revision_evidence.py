import sys; sys.dont_write_bytecode = True

import secrets
import shutil
import tempfile
"""Human-readable and replayable evidence for academic slide revisions."""
import base64
import html
import json
from pathlib import Path
import zlib

from revision_room import attachment, hashed, publish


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
                 "file", "image", "citation", "evidence", "source")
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
        revisions.append(entry)
    return {"case_id": job["case_id"], "source": job.get("starting") or job["master"],
            "source_sha256": hashed(base), "deck": final.relative_to(stage).as_posix(),
            "deck_sha256": hashed(final), "rolled_back": rollback, "revisions": revisions,
            "slides": records, "protected_design": design, "anchors": citation_check["anchors"],
            "anchor_status": "unverified_warning" if citation_check["warnings"] else
                             "verified" if citation_check["anchors"] else "not_requested",
            "warnings": citation_check["warnings"], "evidence_sha256": citation_check["sources"]}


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
base = job.get("starting") or job["master"]
folder = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
folder.mkdir(parents=True, exist_ok=True)
try:
    root = Path(folder)
    inbox = root / "input"
    inbox.mkdir()
    for name, digest in payload["sources"].items():
        if name == base and args.source:
            source = args.source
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
    (inbox / "case.json").write_bytes(json.dumps(job, ensure_ascii=False).encode("utf-8"))
    (inbox / "task.md").write_bytes(b"Replay the saved presentation plan against verified originals.")
    bench = args.bench or args.release.with_name(args.release.name + "-work")
    interpreter = [sys.executable, "-B"] + (["-S"] if sys.flags.no_site else [])
    sys.exit(subprocess.call([*interpreter, str(root / "revise_slides.py"),
                              "--inbox", str(inbox), "--bench", str(bench),
                              "--release", str(args.release)]))
finally:
    shutil.rmtree(folder, ignore_errors=True)
'''


def replay(job, inbox, stage, citation_sources=()):
    # Only validated attachment names and the installed implementation are embedded.
    names = {job.get("starting") or job.get("master")}
    names.update(citation_sources)
    for operation in job.get("edits", []):
        if operation["action"] in ("picture", "replace_picture") or "image" in operation or "file" in operation:
            names.add(operation.get("file", operation.get("image", operation.get("new"))))
    sources = {n: hashed(attachment(inbox, n)) for n in sorted(names)}
    scripts = {p.name: p.read_text(encoding="utf-8") for p in sorted(Path(__file__).parent.glob("*.py"))}
    payload = json.dumps(dict(job=job, sources=sources, scripts=scripts), ensure_ascii=False).encode("utf-8")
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
