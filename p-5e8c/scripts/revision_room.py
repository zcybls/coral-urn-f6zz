import sys; sys.dont_write_bytecode = True

import argparse
import delivery
from delivery import allowed_files, contract_parts, delivery_result
import hashlib
import json
from pathlib import Path
import re
import tempfile
import secrets
import shutil
import xml.etree.ElementTree as ET
from zipfile import BadZipFile


def ensure(fact, why):
    if not fact:
        raise ValueError(why)


def hashed(item):
    sha = hashlib.sha256()
    with item.open("rb") as handle:
        for block in iter(lambda: handle.read(1048576), b""):
            sha.update(block)
    return sha.hexdigest()


def inventory(base):
    index = {}
    for path in sorted(base.rglob("*")):
        ensure(not path.is_symlink(), "Use regular input files")
        if path.is_file():
            index[path.relative_to(base).as_posix()] = hashed(path)
    return index


def attachment(folder, leaf):
    ensure(isinstance(leaf, str) and leaf and not re.match(r"^[/\\]|^[a-zA-Z]:", leaf)
           and ".." not in re.split(r"[/\\]", leaf), "Use a relative input filename")
    folder = folder.resolve()
    path = (folder / leaf).resolve()
    ensure(folder in path.parents and path.is_file(), "Missing or out-of-scope attachment")
    return path


def read_text(path):
    raw = path.read_bytes()
    codec = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    return raw.decode(codec)


def parse(path):
    def distinct(fields):
        obj = dict(fields)
        ensure(len(obj) == len(fields), "Repeated field in case or plan")
        return obj
    return json.loads(read_text(path), object_pairs_hook=distinct)


def publish(path, value):
    raw = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2,
                                                         allow_nan=False)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        temp.write((raw.rstrip("\n") + "\n").encode("utf-8"))
    pending = Path(temp.name)
    try:
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def envelope(case, facts, issues, folder=None):
    return delivery_result(case, facts, issues, case.get("result_keys", {}) if facts else {}, folder)


def transact(options, worker, recheck=None):
    return delivery.run(options, "ferment-slide-patch",
                        lambda case, src, work: delivery.merge_plan(case, work, options.plan),
                        lambda job, src, scratch, stage: worker(job, src, options.bench.resolve(), stage),
                        recheck, snapshot=inventory)


def verify_saved(options, recheck):
    """Reassemble the verified bundle in scratch, including work-only evidence."""
    roots = tuple(delivery.safe(p) for p in (options.inbox, options.bench, options.release))
    incoming, work, release = roots
    ensure(len(set(roots)) == 3 and all(a not in b.parents for a in roots for b in roots),
           "Use disjoint input, work and output directories")
    sources = inventory(incoming)
    case = delivery.read_json(incoming / "case.json")
    receipt = delivery.read_json(release / "result.json")
    delivery.verify_receipt(receipt, "ferment-slide-patch", case, sources, release, work / "evidence")
    info = receipt["output_contract_check"]
    permitted = allowed_files(case.get("output_contract"))
    if permitted is not None:
        ensure(set(delivery.files(release)) <= permitted, "Unlisted file in restricted output")
    temp = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
    temp.mkdir(parents=True, exist_ok=True)
    try:
        stage = temp.resolve()
        for field, root in (("artifact_sha256", release), ("evidence_sha256", work / "evidence")):
            for name, expected in info[field].items():
                name = delivery.relative(name)
                target = stage / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(delivery.safe(root / name), target)
                ensure(hashed(target) == expected, "Changed evidence " + name)
        delivery.replace(stage / "result.json", delivery.encoded(receipt))
        saved = delivery.read_json(stage / "replay.json")
        job = dict(case)
        for key, value in saved.items():
            ensure(key not in ("case_id", "output_contract") and case.get(key, value) == value,
                   "Saved revision conflicts with the input case")
            job[key] = value
        if options.plan:
            merged = delivery.merge_plan(case, work, options.plan)
            ensure(all(merged.get(k) == v for k, v in saved.items()), "Plan differs from verified revisions")
        recheck(job, incoming, stage)
        ensure(inventory(incoming) == sources, "Sources changed during verification")
    finally:
        shutil.rmtree(temp, ignore_errors=True)
    print(json.dumps({"status": receipt["status"], "contract_valid": receipt["contract_valid"],
                      "needs_agent_mapping": info["needs_agent_mapping"], "warnings": receipt.get("warnings", [])}))
    return 0 if receipt["status"] == "completed" and receipt["contract_valid"] else 2


def cli(summary, worker, recheck=None, inspect=None):
    command = argparse.ArgumentParser(description=summary)
    command.add_argument("--inbox", "--input", dest="inbox", type=Path, default=Path("/input"))
    command.add_argument("--bench", "--work", dest="bench", type=Path, default=Path("/app/work"))
    command.add_argument("--release", "--output", dest="release", type=Path, default=Path("/app/output"))
    command.add_argument("--finalize-values", help="JSON field values in the work directory")
    command.add_argument("--plan", help="Supplemental JSON file in the work directory")
    actions = command.add_mutually_exclusive_group()
    actions.add_argument("--inspect", action="store_true", help="List slide objects and notes without editing")
    actions.add_argument("--extract-figures", nargs="?", const="", metavar="SOURCE",
                         help="Copy original PDF/PPTX figures into work/extracted_figures (default: all sources)")
    command.add_argument("--page", "--figure-page", type=int,
                         help="Render this one-based PDF page as PNG instead of extracting embedded images")
    command.add_argument("--rect", "--crop", "--figure-rect", type=float, nargs=4, metavar=("X", "Y", "W", "H"),
                         help="Crop a PDF page in points from the top left, with width and height")
    command.add_argument("--dpi", type=int, default=220, help="PDF page or crop resolution (default: 220)")
    actions.add_argument("--verify", action="store_true", help="Verify the released deck and every revision")
    try:
        options = command.parse_args()
        if options.inspect or options.verify or options.extract_figures is not None:
            ensure(not options.finalize_values, "Finalize before running a read-only check")
            if options.extract_figures is not None:
                from deck_inventory import extract_figures
                return extract_figures(options)
            if options.inspect:
                return inspect(options)
            return verify_saved(options, recheck)
        return transact(options, worker, recheck)
    except (OSError, ValueError, TypeError, KeyError, BadZipFile, ET.ParseError) as exc:
        command.error(str(exc))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="List case files and their original SHA-256 digests.")
    parser.add_argument("directory", type=Path)
    print(json.dumps(inventory(parser.parse_args().directory.resolve()), indent=2))
