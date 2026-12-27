"""Portable result contracts, verified reruns and atomic publication."""
import sys
sys.dont_write_bytecode = True

import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import tempfile


CONTROL = {"status", "case_id", "all_present", "missing_files", "uncertainty", "contract_valid",
           "output_contract_check"}
FILE_KEYS = {"expected_files", "required_files", "required_artifacts", "artifacts",
             "deliverables", "files", "output_filename"}
SCHEMA_KEYS = {"properties", "required", "required_fields", "allowed_files", "additionalProperties",
               "type", "$schema", "description", "title", "max_slides", "page_target"}
LIMITS = {"slide_count", "num_slides", "page_count", "duration_seconds", "talk_seconds", "duration_minutes"}
INVALID = "<invalid artifact>"


def check(ok, message):
    if not ok:
        raise ValueError(message)


def relative(name):
    check(isinstance(name, str), "Expected a file name")
    name = name.replace("\\", "/").removeprefix("/app/output/")
    check(":" not in name and all(x not in ("", ".", "..") for x in name.split("/")),
          "Unsafe artifact path " + name)
    return name


def filename(value):
    if isinstance(value, dict):
        return next((value[k] for k in ("path", "filename", "file", "name", "value") if k in value), None)
    return value


def allowed_files(contract):
    values = contract.get("allowed_files") if isinstance(contract, dict) else None
    if values is None or values == [] or values == ["*"]:
        return None
    check(isinstance(values, list), "allowed_files must be a list")
    names = {relative(filename(x)) for x in values}
    check("result.json" in names, "The contract must permit result.json")
    return names


class Contract:
    """Separate result fields, optional properties and required physical files."""

    def __init__(self, spec):
        self.required, self.fields, self.paths = set(), set(), set()
        self.types, self.named_paths, self.defaults = {}, {}, {}
        self.properties = {}
        self.closed = isinstance(spec, dict) and spec.get("additionalProperties") is False
        if isinstance(spec, list):
            self.collect(spec)
            return
        if not isinstance(spec, dict):
            self.paths.add(INVALID)
            return
        properties = spec.get("properties", {})
        self.properties = properties if isinstance(properties, dict) else {}
        self.collect(spec.get("required", []))
        self.collect(spec.get("required_fields", []), keys_only=True)
        if isinstance(properties, dict):
            for key, value in properties.items():
                self.field(key, value, False)
        else:
            self.paths.add(INVALID)
        for key, value in spec.items():
            if key in SCHEMA_KEYS or (key in LIMITS and isinstance(value, (int, float))):
                continue
            descriptor = isinstance(value, dict) and any(k in value for k in ("type", "value"))
            if key in FILE_KEYS and not descriptor and (
                    isinstance(value, (dict, list)) or isinstance(value, str) and Path(value).suffix):
                self.collect(value, files=True)
            elif key == "fields" and not descriptor and isinstance(value, (list, dict)):
                self.collect(value, keys_only=True)
            else:
                self.field(key, value, True)

    def field(self, key, item, mandatory):
        if not isinstance(key, str) or not key.strip():
            self.paths.add(INVALID)
            return
        self.fields.add(key)
        # Some published cases bind the primary files by string or filename
        # instead of a JSON Schema path descriptor.
        suffix = {"editable_source": ".pptx", "export_artifact": ".pdf",
                  "deck": ".pptx", "pdf": ".pdf"}.get(key)
        file = filename(item)
        if suffix and isinstance(file, str) and file.lower().endswith(suffix):
            if isinstance(item, dict):
                mandatory = item.get("required", mandatory) is True
            try:
                self.named_paths[key] = relative(file)
                if mandatory or key in self.required:
                    self.paths.add(self.named_paths[key])
            except ValueError:
                self.paths.add(INVALID)
        if isinstance(item, dict):
            mandatory = item.get("required", mandatory) is True
            if "type" in item:
                self.types[key] = item["type"]
            if item.get("type") in ("file", "path", "filepath", "file_path") and "value" in item:
                try:
                    name = relative(item["value"])
                    self.named_paths[key] = name
                    if mandatory or key in self.required:
                        self.paths.add(name)
                except ValueError:
                    self.paths.add(INVALID)
            elif "value" in item and self.accepts(key, item["value"]):
                self.defaults[key] = item["value"]
        elif isinstance(item, str):
            self.types[key] = item
        if mandatory:
            self.required.add(key)

    def collect(self, items, files=False, keys_only=False):
        if isinstance(items, dict) and not any(isinstance(items.get(k), str) for k in
                                                  ("filename", "path", "file", "name")):
            for key, value in items.items():
                if not files:
                    self.field(key, value, True)
                elif not isinstance(value, dict) or value.get("required") is not False:
                    name = filename(value)
                    self.collect(name if isinstance(name, str) and Path(name).suffix else key, True)
            return
        for item in items if isinstance(items, (list, tuple)) else [items]:
            key = filename(item)
            if isinstance(item, dict) and item.get("required") is False and files:
                continue
            if not isinstance(key, str) or not key.strip():
                self.paths.add(INVALID)
            elif files or "/" in key or "\\" in key or (not keys_only and key not in self.properties and Path(key).suffix):
                try:
                    self.paths.add(relative(key))
                except ValueError:
                    self.paths.add(INVALID)
            else:
                self.field(key, item if isinstance(item, dict) else {}, True)

    def accepts(self, key, value):
        kind = self.types.get(key)
        if value is None:
            return False
        types = {"integer": (int,), "number": (int, float), "boolean": (bool,),
                 "array": (list,), "object": (dict,), "string": (str,),
                 "file": (str,), "path": (str,), "file_path": (str,), "filepath": (str,)}
        aliases = {"float": "number", "int": "integer", "str": "string", "bool": "boolean",
                   "list": "array", "dict": "object"}
        kinds = kind if isinstance(kind, list) else [kind]
        kinds = [aliases.get(k, k) for k in kinds if isinstance(k, str)]
        return kind is None or any(k not in types or type(value) in types[k] for k in kinds)


def output_name(job, default):
    """Use a unique contracted filename when one exists for this artifact type."""
    spec = job.get("output_contract", {})
    suffix = Path(default).suffix.lower()
    schema = Contract(spec)
    primary = {"pdf": "export_artifact", "pptx": "editable_source"}.get(suffix[1:])
    for field in (primary, "pdf" if suffix == ".pdf" else "deck"):
        if field in schema.named_paths:
            return schema.named_paths[field]
    for names in (schema.paths, allowed_files(spec) or ()):
        # Required version snapshots are evidence, never the final deck or PDF.
        choices = [name for name in names if name.lower().endswith(suffix)
                   and not name.lower().startswith("versions/")]
        if choices:
            return choices[0] if len(choices) == 1 else default
    return default


def contract_parts(contract):
    schema = Contract(contract)
    return schema.fields, sorted(schema.paths)


def linked(path):
    return path.is_symlink() or getattr(path, "is_junction", lambda: False)()


def safe(path):
    path = Path(path)
    check(".." not in path.parts and not any(linked(p) for p in (path, *path.parents)),
          "Unsafe path or link " + str(path))
    return path.resolve()


def files(root):
    found = {}
    for path in root.rglob("*"):
        check(not linked(path) and (path.is_file() or path.is_dir()), "Expected regular files")
        if path.is_file():
            found[relative(path.relative_to(root).as_posix())] = path
    return found


_DELIVERABLE_ALIASES = {
    "editable_source": ("deck",),
    "export_artifact": ("pdf",),
    "slide_plan": ("slide_plan",),
    "plan": ("slide_plan",),
    "claim_source_map": ("evidence_map",),
    "claim_source": ("evidence_map",),
    "speaker_notes": ("speaker_notes",),
    "notes": ("speaker_notes",),
    "change_log": ("history",),
    "overview": ("overview",),
    "pptx": ("deck",),
    "output_pptx": ("deck",),
    "deck_pptx": ("deck",),
    "revised_deck": ("deck",),
    "revised_pptx": ("deck",),
    "presentation": ("deck",),
    "presentation_pptx": ("deck",),
    "slide_deck": ("deck",),
    "deck_pdf": ("pdf",),
    "slide_diff": ("diff",),
    "slide_diff_json": ("diff",),
    "report_md": ("report",),
    "content_map": ("content",),
    "validation_json": ("validation",),
}


def measure(case, facts, problems, aliases, folder, primary=False):
    spec = case.get("output_contract", {})
    schema = Contract(spec)
    allowed = allowed_files(spec)
    actual = files(folder) if folder is not None else {}
    actual = {k: v for k, v in actual.items() if k != "result.json" and (allowed is None or k in allowed)}
    result = {} if schema.closed else dict(facts)
    if not isinstance(aliases, dict):
        problems.append("Result bindings must be a mapping")
        aliases = {}
    for key in sorted(schema.fields - CONTROL):
        source = aliases.get(key, key)
        if not isinstance(source, str) or (key in facts and source != key):
            problems.append("Invalid result binding for " + key)
            source = key
        if source not in facts and key not in aliases and key in _DELIVERABLE_ALIASES:
            for cand in _DELIVERABLE_ALIASES[key]:
                if cand in facts and facts[cand] is not None:
                    source = cand
                    break
        if source in facts or key in schema.required or key in schema.defaults:
            result[key] = facts.get(source, schema.defaults.get(key) if folder is not None else None)
        if key in schema.named_paths and schema.named_paths[key] in actual:
            result[key] = schema.named_paths[key]
    missing = sorted(k for k in schema.required - CONTROL if not schema.accepts(k, result.get(k)))
    expected = schema.paths or set(actual)
    absent = sorted(k for k in expected - {"result.json"} if k not in actual or not actual[k].stat().st_size)
    if folder is not None and absent:
        problems.append("Missing or empty artifacts: " + ", ".join(absent))
    valid_files = bool(folder is not None and facts and not absent and
                       (actual or expected == {"result.json"} or allowed == {"result.json"}))
    if not valid_files and not problems:
        problems.append("No verified deliverables")
    blockers = list(problems)
    if primary and ("exceptions" in facts or not facts or "exceptions" in schema.fields):
        exceptions = list(dict.fromkeys([*facts.get("exceptions", []), *blockers]))
        if not schema.closed or "exceptions" in schema.fields:
            result["exceptions"] = exceptions
        if "fields" in facts:
            facts["fields"]["exceptions"] = exceptions
    if missing and folder is not None:
        problems.append("Unresolved result fields: " + ", ".join(missing))
    result.update(case_id=case["case_id"], status="partial" if problems else "completed")
    for key, value in (("all_present", valid_files and not missing), ("missing_files", absent),
                       ("uncertainty", list(problems))):
        if not schema.closed or key in schema.fields or primary and key == "uncertainty":
            result[key] = value
    if primary or not schema.closed or missing:
        result["contract_valid"] = bool(valid_files and not missing and not blockers)
        result["output_contract_check"] = dict(needs_agent_mapping=missing, blocking_issues=blockers)
    return result


def delivery_result(case, facts, problems, aliases, folder=None):
    return measure(case, facts, problems, aliases, folder)


def unique(pairs):
    result = dict(pairs)
    check(len(result) == len(pairs), "Duplicate JSON key")
    return result


def read_json(path):
    raw = safe(path).read_bytes()
    text = raw.decode("utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")
    data = json.loads(text, object_pairs_hook=unique)
    check(isinstance(data, dict), "Expected a JSON object")
    return data


def work_file(work, name):
    path = safe(work / name)
    check(work in path.parents and path.is_file(), "Use a file inside the work directory")
    return path


def merge_plan(case, work, plan):
    job = dict(case)
    if plan:
        for name, value in read_json(work_file(work, plan)).items():
            check(name not in ("case_id", "output_contract") and case.get(name, value) == value,
                  "Plan conflicts with case")
            job[name] = value
    return job


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def encoded(data):
    return (json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False, sort_keys=True) + "\n").encode("utf-8")


def replace(path, source):
    """Use a sibling pending file so moving from the system temp volume is safe."""
    path = safe(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_name(".pending-" + secrets.token_hex(6))
    try:
        with pending.open("xb") as dst:
            if isinstance(source, bytes):
                dst.write(source)
            else:
                with source.open("rb") as src:
                    shutil.copyfileobj(src, dst)
        if not isinstance(source, bytes) and os.name != "nt":
            shutil.copymode(source, pending)
        os.replace(pending, path)
    finally:
        pending.unlink(missing_ok=True)


def seal(result):
    info = result["output_contract_check"]
    info.pop("receipt_sha256", None)
    info["receipt_sha256"] = hashlib.sha256(encoded(result)).hexdigest()
    return encoded(result)


def verify_receipt(result, package, case, sources, release, evidence):
    info = result["output_contract_check"]
    check(result["case_id"] == case["case_id"] and info["package"] == package, "Wrong case_id or package")
    expected = info.get("receipt_sha256")
    seal(result)
    check(expected == info["receipt_sha256"], "Result changed after verification")
    check(sources == result["sources"], "Source hashes changed since the build")
    for key, root in (("artifact_sha256", release), ("evidence_sha256", evidence)):
        for name, expected in info[key].items():
            path = safe(root / relative(name))
            check(path.is_file() and digest(path) == expected, "Missing or changed artifact " + name)


def overlay(case, result, values):
    """Clear only field advisories. Scientific, file and rendering failures survive."""
    info = result["output_contract_check"]
    schema = Contract(case.get("output_contract", {}))
    check(values.pop("case_id", case["case_id"]) == case["case_id"], "Wrong case_id")
    claim = values.pop("status", None)
    check(claim in (None, "completed", "partial"), "Invalid requested status")
    editable = set(info["mapped_fields"])
    editable.update(key for key in info["needs_agent_mapping"] if result.get(key) is None)
    for key, value in values.items():
        check(key.strip() and key not in CONTROL and (key not in result or key in editable),
              "Cannot replace a verified field " + key)
        check(not schema.closed or key in schema.fields, "Undeclared result field " + key)
        check(schema.accepts(key, value), "Wrong value type for " + key)
        if key in schema.named_paths:
            check(relative(value) == schema.named_paths[key] and relative(value) in info["artifact_sha256"],
                  "Unverified path for " + key)
        result[key] = value
    info["mapped_fields"] = sorted(set(info["mapped_fields"]) | set(values))
    missing = sorted(k for k in schema.required - CONTROL if not schema.accepts(k, result.get(k)))
    info["needs_agent_mapping"] = missing
    problems = list(info["blocking_issues"])
    if missing:
        problems.append("Unresolved result fields: " + ", ".join(missing))
    check(claim != "completed" or not problems, "Cannot claim completed with unresolved requirements")
    result["uncertainty"] = problems
    result["contract_valid"] = not problems
    result["status"] = "partial" if problems else "completed"
    if "all_present" in result:
        result["all_present"] = not missing and info["files_verified"]


def envelope(case, package, sources, facts, issues, bindings, stage, artifacts, private):
    if not facts and issues:
        facts["exceptions"] = list(issues)
    facts.update(sources=sources, source_hashes=sources, files=sorted(artifacts), artifacts=sorted(artifacts))
    facts.setdefault("change_record", {"generated": sorted(artifacts), "supporting_files": sorted(private)})
    facts.setdefault("report", "report.md" if "report.md" in artifacts else None)
    facts.setdefault("fields", {k: v for k, v in facts.items() if k not in
                                {"sources", "source_hashes", "change_record", "files", "artifacts", "work_files"}})
    result = measure(case, facts, issues, bindings, stage, primary=True)
    for key in ("sources", "change_record", "artifacts", "fields", "report", "warnings"):
        if key in facts:
            result[key] = facts[key]
    info = result["output_contract_check"]
    info.update(package=package, artifact_sha256=artifacts, evidence_sha256=private, mapped_fields=[],
                files_verified=bool(stage and not result.get("missing_files") and
                                    (artifacts or private or result.get("all_present"))))
    return result


def commit(stage, scratch, release, evidence, result, obsolete, displaced):
    """Verify each replacement, publish the receipt last and restore old files on failure."""
    info = result["output_contract_check"]
    moves = [(root / name, stage / name, value)
             for key, root in (("artifact_sha256", release), ("evidence_sha256", evidence))
             for name, value in info[key].items()]
    if displaced:
        # Keep unrelated files recoverable when a refined case tightens its allowlist.
        archive = evidence.parent / ("previous-output-" + secrets.token_hex(6))
        moves.extend((archive / name, source, digest(source)) for name, source in displaced.items())
        info["previous_output_directory"] = archive.as_posix()
    moves.extend((release / relative(name), None, None) for name in sorted(obsolete | set(displaced)))
    moves.append((release / "result.json", seal(result), None))
    backups = []
    try:
        for path, source, expected in moves:
            safe(path)
            backup = None
            if path.exists():
                check(path.is_file(), "Expected regular file " + str(path))
                backup = scratch / ("prior-" + secrets.token_hex(6))
                shutil.copy2(path, backup)
            if source is None:
                path.unlink(missing_ok=True)
            else:
                replace(path, source)
            backups.append((path, backup))
            if expected:
                check(digest(path) == expected, "Copy verification failed for " + path.name)
    except Exception:
        for path, backup in reversed(backups):
            if backup is None:
                path.unlink(missing_ok=True)
            else:
                replace(path, backup)
        raise


def run(options, package, resolve, build, verify=None, *, snapshot, aliases="result_keys"):
    incoming, work, release = roots = tuple(safe(p) for p in (options.inbox, options.bench, options.release))
    check(len(set(roots)) == 3 and all(a not in b.parents for a in roots for b in roots),
          "Separate the input, work and output directories. They must be disjoint.")
    case = read_json(incoming / "case.json")
    work.mkdir(parents=True, exist_ok=True)
    release.mkdir(parents=True, exist_ok=True)
    existing = files(release)
    allowed = allowed_files(case.get("output_contract", {}))
    receipt = release / "result.json"
    evidence = work / "evidence"
    previous = {}
    if receipt.exists():
        try:
            previous = read_json(receipt)
        except ValueError:
            pass  # A new verified build may replace an incomplete draft.
    old = previous.get("output_contract_check", {})
    owned = {}
    if isinstance(old, dict) and old.get("package") == package:
        old_hash = old.get("receipt_sha256")
        seal(previous)
        if old_hash == old["receipt_sha256"]:
            owned = old["artifact_sha256"]
    displaced = {k: v for k, v in existing.items()
                 if allowed is not None and k not in allowed and k not in owned}
    values = getattr(options, "finalize_values", None)
    sources = {}
    scratch = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
    prior = receipt.exists()
    scratch.mkdir(parents=True, exist_ok=True)
    try:
        scratch = scratch.resolve()
        if not prior:
            draft = envelope(case, package, {}, {}, ["Verification pending"], {}, None, {}, {})
            replace(receipt, encoded(draft))
        sources = snapshot(incoming)
        task = safe(incoming / "task.md").read_bytes()
        task.decode("utf-16" if task.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")
        supplied = None
        if values:
            value_path = Path(values)
            if not value_path.is_absolute() and (work / value_path).exists():
                value_path = work / value_path
            supplied = read_json(safe(value_path))
        if values and prior and not (getattr(options, "plan", None) or getattr(options, "worksheet", None)):
            check(not displaced, "Rebuild to apply the file allowlist before finalizing")
            result = read_json(receipt)
            verify_receipt(result, package, case, sources, release, evidence)
            overlay(case, result, supplied)
            replace(receipt, seal(result))
        else:
            plan = getattr(options, "plan", None) or getattr(options, "worksheet", None)
            if plan:
                work_file(work, plan)
            job = resolve(case, incoming, work)
            stage = scratch / "finished"
            stage.mkdir()
            facts, problems = build(job, incoming, scratch, stage)
            paths = files(stage)
            paths.pop("result.json", None)
            public, private = {}, {}
            for name, path in sorted(paths.items()):
                table = private if allowed is not None and name not in allowed else public
                table[name] = digest(path)
            if private:
                safe(evidence)
                diverted = {k: (evidence / k).as_posix() for k in private}
                facts.update(work_files=diverted, evidence_directory=evidence.as_posix())
                for key, value in list(facts.items()):
                    if isinstance(value, str) and value in private:
                        facts[key] = diverted[value]
                    elif key in ("previews", "plots", "checkpoints"):
                        facts[key] = [diverted.get(x, x) for x in value]
            result = envelope(job, package, sources, facts, list(problems), job.get(aliases, {}),
                              stage, public, private)
            if supplied is not None:
                overlay(case, result, supplied)
            replace(stage / "result.json", seal(result))
            if verify:
                verify(job, incoming, stage)
            check(snapshot(incoming) == sources, "Input hashes changed during verification")
            obsolete = set(owned) - set(public)
            for name in obsolete & set(existing):
                if digest(existing[name]) != owned[name]:
                    displaced[name] = existing[name]
            commit(stage, scratch, release, evidence, result, obsolete, displaced)
    except Exception as error:
        reason = "Missing field " + str(error) if isinstance(error, KeyError) else str(error) or type(error).__name__
        if not prior:
            failed = envelope(case, package, sources, {}, [reason], {}, None, {}, {})
            replace(receipt, encoded(failed))
        print(reason, file=sys.stderr)
        return 2
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    for message in result["uncertainty"]:
        print(message, file=sys.stderr)
    return 0 if result["status"] == "completed" else 2


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Inspect required fields and files in a case contract.")
    parser.add_argument("case", type=Path, help="Path to case.json")
    schema = Contract(read_json(parser.parse_args().case).get("output_contract", {}))
    print(json.dumps({"required_fields": sorted(schema.required), "required_files": sorted(schema.paths)}))
