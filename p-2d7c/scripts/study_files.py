import sys; sys.dont_write_bytecode = True

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile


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
    ensure(":" not in leaf, "Invalid input filename")
    path = (folder / leaf).resolve()
    ensure(folder.resolve() in path.parents and path.is_file(), "Missing or out-of-scope attachment")
    return path


def parse(path):
    def distinct(fields):
        obj = dict(fields)
        ensure(len(obj) == len(fields), "Repeated field in case or plan")
        return obj
    return json.loads(path.read_bytes(), object_pairs_hook=distinct)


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


def contract_parts(contract):
    """Separate result keys from artifact paths without treating type hints as files."""
    fields, paths = set(), set()
    file_keys = {"expected_files", "required_files", "required_artifacts", "artifacts", "deliverables",
                 "files", "output_filename"}
    reserved = {"required", "properties", "required_fields", "additionalProperties",
                "type", "$schema", "description", "title", "allowed_files"}
    invalid = "<invalid artifact>"

    def collect(items, files=False):
        if isinstance(items, dict):
            if any(k in items for k in ("path", "filename", "file", "name")):
                items = [items]
            elif files:
                items = [v if isinstance(v, dict) or (isinstance(v, str) and Path(v).suffix)
                         else k for k, v in items.items()]
            else:
                items = list(items)
        if not isinstance(items, (list, tuple)):
            items = [items]
        for item in items:
            if isinstance(item, dict):
                if item.get("required") is False:
                    continue
                item = next((item[k] for k in ("path", "filename", "file", "name") if k in item), None)
            if not isinstance(item, str) or not item.strip():
                paths.add(invalid)
            elif files or "/" in item or "\\" in item or Path(item).suffix:
                paths.add(item.replace("\\", "/").removeprefix("/app/output/"))
            else:
                fields.add(item)

    if isinstance(contract, list):
        collect(contract)
    elif isinstance(contract, dict):
        schema = any(k in contract for k in ("required", "properties", "required_fields"))
        collect(contract.get("required", []))
        collect(contract.get("required_fields", []))
        if isinstance(contract.get("fields"), (list, dict)):
            collect(contract["fields"])
            reserved.add("fields")
        properties = contract.get("properties", {})
        if isinstance(properties, dict):
            fields.update(properties)
        else:
            paths.add(invalid)
        for key, value in contract.items():
            if key in file_keys and (isinstance(value, (dict, list)) or
                                     isinstance(value, str) and Path(value).suffix):
                collect(value, True)
            elif key not in reserved and not schema:
                collect(key)
    else:
        paths.add(invalid)
    return fields, sorted(paths)


def required_keys(contract):
    """Exclude schema properties that are explicitly optional."""
    fields, _ = contract_parts(contract)
    if isinstance(contract, dict) and "required" in contract and isinstance(contract.get("properties"), dict):
        required = contract["required"]
        names = required if isinstance(required, list) else [required]
        extras = contract.get("required_fields", [])
        if isinstance(extras, (dict, list)):
            names = [*names, *extras]
        fields -= set(contract["properties"]) - {key for key in names if isinstance(key, str)}
    return fields


def delivery_result(case, facts, problems, aliases, folder=None):
    """Measure required artifacts separately from scientific quality and review status."""
    contract = case.get("output_contract", {})
    fields, expected = contract_parts(contract)
    closed = isinstance(contract, dict) and contract.get("additionalProperties") is False
    result = {} if closed else dict(facts)
    missing = []
    if not isinstance(aliases, dict):
        aliases = {}
        problems.append("Result bindings must be a mapping")
    optional = fields - required_keys(contract)
    for key in sorted(fields - {"case_id", "status", "uncertainty", "all_present", "missing_files"}):
        source = aliases.get(key, key)
        if not isinstance(source, str) or (key in facts and source != key):
            problems.append("Invalid result binding for " + key)
            source = key
        if key in optional and source not in facts:
            continue
        result[key] = facts.get(source)
        if result[key] is None and key not in optional:
            missing.append(key)
    if folder is not None and missing:
        problems.append("Unresolved result fields: " + ", ".join(missing))
    checked, absent = [], []
    if folder is not None:
        root = folder.resolve()
        actual = {p.relative_to(root).as_posix(): p for p in root.rglob("*")
                  if p.is_file() and not p.is_symlink() and root in p.resolve().parents}
        for name in expected or sorted(actual):
            if name == "result.json":
                continue
            file = actual.get(name)
            if file is None or not file.stat().st_size:
                absent.append(name)
            else:
                checked.append(name)
        if absent:
            problems.append("Missing or empty artifacts: " + ", ".join(absent))
    else:
        absent = [p for p in expected if p != "result.json"]
    present = bool(folder is not None and facts and not missing and not absent
                   and (checked or expected == ["result.json"]))
    if not present and not problems:
        problems.append("No verified deliverables")
    result.update(case_id=case["case_id"], status="partial" if problems else "completed")
    for key, value in (("all_present", present), ("missing_files", absent), ("uncertainty", list(problems))):
        if not closed or key in fields:
            result[key] = value
    return result


def envelope(case, facts, issues, folder=None):
    return delivery_result(case, facts, issues, case.get("result_keys", {}) if facts else {}, folder)


def resolve_job(meta, work, options):
    job = dict(meta)
    if options.plan:
        supplement = parse(attachment(work, options.plan))
        for name, specification in supplement.items():
            ensure(name not in ("case_id", "output_contract") and
                   (name not in meta or meta[name] == specification), "Plan conflicts with case")
            job[name] = specification
    overlay = getattr(options, "finalize", None)
    if overlay:
        mapping = parse(attachment(work, overlay))
        ensure(isinstance(mapping, dict), "Supply result key bindings")
        aliases = dict(job.get("result_keys", {}))
        for name, source in mapping.get("result_keys", mapping).items():
            ensure(isinstance(source, str) and name not in ("status", "case_id", "uncertainty")
                   and aliases.get(name, source) == source, "Only unambiguous field aliases can be finalized")
            aliases[name] = source
        job["result_keys"] = aliases
    return job


def transact(options, worker, recheck=None):
    incoming, work, release = roots = tuple(p.resolve() for p in
                                            (options.inbox, options.bench, options.release))
    ensure(len(set(roots)) == 3 and not any(x in y.parents for x in roots for y in roots),
           "Input, work and release folders must be disjoint")
    meta = parse(attachment(incoming, "case.json"))
    work.mkdir(parents=True, exist_ok=True)
    release.mkdir(parents=True, exist_ok=True)
    ensure(not any(release.iterdir()), "Use an empty release directory")
    from analysis_plan import allowed, destination, manifest
    allowed(meta)
    receipt = release / "result.json"
    publish(receipt, envelope(meta, {}, ["Reviewing input materials"]))
    written = []
    try:
        signatures = inventory(incoming)
        task = attachment(incoming, "task.md").read_bytes()
        task.decode("utf-16" if task.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")
        job = resolve_job(meta, work, options)
        with tempfile.TemporaryDirectory(dir=work) as trial:
            scratch = Path(trial)
            stage = scratch / "finished"
            stage.mkdir()
            facts, issues = worker(job, incoming, scratch, stage)
            ensure(inventory(incoming) == signatures, "Input hashes changed")
            facts["source_hashes"] = signatures
            facts["files"] = sorted(p.relative_to(stage).as_posix()
                                    for p in stage.rglob("*") if p.is_file())
            all_files = manifest(job, facts, work)
            final = envelope(job, facts, issues, stage)
            publish(stage / "result.json", final)
            if recheck:
                recheck(job, incoming, stage)
                ensure(inventory(incoming) == signatures, "Inputs changed during verification")
            for name in all_files:
                target = destination(job, work, release, name)
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.parent == release:
                    written.append(target)
                shutil.copy2(stage / name, target)
                ensure(hashed(target) == hashed(stage / name), "Copy verification failed")
    except Exception as error:
        for target in written:
            target.unlink(missing_ok=True)
        message = str(error) if isinstance(error, (ValueError, ImportError)) else "Processing failed: " + type(error).__name__
        if isinstance(error, KeyError):
            message = "Missing field " + str(error)
        issues = [message]
        final = envelope(meta, {}, issues)
    publish(receipt, final)
    for message in issues:
        print(message, file=sys.stderr)
    return 2 if issues else 0


def cli(summary, worker, recheck=None):
    command = argparse.ArgumentParser(description=summary)
    command.add_argument("--inbox", type=Path, default=Path("/input"))
    command.add_argument("--bench", type=Path, default=Path("/app/work"))
    command.add_argument("--release", type=Path, default=Path("/app/output"))
    command.add_argument("--plan", help="Supplemental JSON file in the work directory")
    command.add_argument("--finalize", "--contract-overlay", help="Result key bindings in a work-relative JSON file")
    try:
        return transact(command.parse_args(), worker, recheck)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        command.error(str(exc))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Inspect SHA-256 fingerprints for the study files.")
    parser.add_argument("directory", type=Path)
    print(json.dumps(inventory(parser.parse_args().directory.resolve()), indent=2))
