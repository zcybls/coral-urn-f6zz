import sys; sys.dont_write_bytecode = True

import argparse
from pathlib import Path
import json
import re

from source_trace import require, digest


def allowed_files(job):
    from delivery import allowed_files as parse_allowed
    return parse_allowed(job.get("output_contract"))


def package_name(job, required, ending, default):
    allowed = allowed_files(job)
    choices = sorted(name for name in required if name.lower().endswith(ending))
    if not choices and allowed is not None:
        choices = sorted(name for name in allowed if name.lower().endswith(ending))
    from delivery import relative
    requested = job.get("output_filename")
    if not choices and isinstance(requested, str) and requested.lower().endswith(ending):
        default = requested
    return relative(choices[0] if len(choices) == 1 else default)


def markdown(value):
    return str(value).replace("|", "&#124;").replace("\n", " ")


def report(job, proofs, schedule, warnings, changes, contrast=None):
    heading = job["opening"]["subject"]
    lines = ["# " + markdown(heading), "", f'The talk contains {len(schedule)} slides, including the opening. '
             f'The schedule allocates {sum(p["seconds"] for p in schedule)} seconds in total.',
             "", "## Evidence and timing", "",
             "| Slide | Seconds | Channel | Interpretation | Source |", "|---:|---:|---|---|---|",
             f'| 1 | {schedule[0]["seconds"]} | Opening | {markdown(job["opening"]["credit"])} | Presentation context |']
    for proof, timing in zip(proofs, schedule[1:]):
        source = f'{proof["attribution"]}, {proof["file"]}, p. {proof["page"]}'
        lines.append(f'| {proof["slide"]} | {timing["seconds"]} | {proof["kind"]}, {proof["channel"]} | '
                     f'{markdown(proof["assertion"])} | {markdown(source)} |')
    calculations = [(p["slide"], c) for p in proofs for c in p["computed_claims"]]
    if calculations:
        lines += ["", "## Calculated claims", "", "| Slide | Expression | Verified value |", "|---:|---|---:|"]
        for index, claim in calculations:
            lines.append(f'| {index} | {markdown(claim["formula"])} | {claim["value"]} {markdown(claim["unit"])} |')
    if changes:
        lines += ["", "## Starting presentation", "", "| Slide | Action | Original title | Current title |",
                  "|---:|---|---|---|"]
        for change in changes:
            def title(page):
                labels = (page or {}).get("visible_text", [])
                return markdown(next((s for s in labels if not s.startswith("[")), "Absent"))
            lines.append(f'| {change["slide"]} | {change["action"]} | {title(change["before"])} | '
                         f'{title(change["after"])} |')
    if contrast:
        lines += ["", "## Text contrast", "",
                  f'The lowest saved WCAG contrast ratio was {contrast["minimum"]:.2f} to 1. The target is 4.5 to 1.',
                  "", "| Slide | Text | Background | Ratio |", "|---:|---|---|---:|"]
        pairs = {(r["page"], r["foreground"], r["background"], r["ratio"]) for r in contrast["checks"]}
        for page, ink, background, ratio in sorted(pairs):
            lines.append(f"| {page} | #{ink} | #{background} | {ratio:.2f} |")
    lines += ["", "## Review", "", "Check the interpretation against the quoted physical pages. "
              "Computed values use the stated arithmetic. Schematic labels describe relationships. "
              "Only measured source passages supply native chart values."]
    lines.extend("- " + markdown(note) for note in warnings)
    return "\n".join(lines) + "\n"


def replay(job):
    sources = {p.name: p.read_text(encoding="utf-8") for p in sorted(Path(__file__).parent.glob("*.py"))}
    plan = {k:v for k, v in job.items() if k not in ("case_id", "output_contract")}
    return ("import sys; sys.dont_write_bytecode = True\n"
            "import argparse, json, secrets, shutil, subprocess, tempfile\nfrom pathlib import Path\n"
            + "SOURCES = " + repr(sources) + "\nPLAN = " + repr(plan) + "\n" + '''
parser = argparse.ArgumentParser(description="Rebuild the reviewed talk in the release directory.")
parser.add_argument("--inbox", type=Path, default=Path("/input"))
parser.add_argument("--release", type=Path, required=True)
parser.add_argument("--bench", type=Path, help="Work directory for any restricted evidence")
args = parser.parse_args()
root = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
root.mkdir(parents=True, exist_ok=True)
try:
    for name, content in SOURCES.items():
        (root / name).write_bytes(content.encode("utf-8"))
    sys.path.insert(0, str(root))
    from delivery import allowed_files, read_json, safe, replace
    restricted = allowed_files(read_json(args.inbox / "case.json").get("output_contract")) is not None
    work = args.bench or (args.release.with_name(args.release.name + "-work") if restricted else root / "work")
    if any(path.resolve() in work.resolve().parents or work.resolve() in path.resolve().parents
           or path.resolve() == work.resolve() for path in (args.inbox, args.release)):
        parser.error("Use disjoint input, work and release paths")
    work = safe(work)
    work.mkdir(parents=True, exist_ok=True)
    plan_name = "talk-" + secrets.token_hex(6) + ".json"
    replace(work / plan_name, json.dumps(PLAN, ensure_ascii=False).encode("utf-8"))
    try:
        sys.exit(subprocess.call([sys.executable, "-B", str(root / "assemble_briefing.py"),
             "--inbox", str(args.inbox), "--bench", str(work), "--release", str(args.release), "--plan", plan_name]))
    finally:
        (work / plan_name).unlink(missing_ok=True)
finally:
    shutil.rmtree(root, ignore_errors=True)
''')


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Inspect SHA-256 checksums of released talk evidence.")
    parser.add_argument("folder", type=Path)
    folder = parser.parse_args().folder
    print(json.dumps({p.relative_to(folder).as_posix(): digest(p) for p in folder.rglob("*") if p.is_file()},
                     indent=2))
