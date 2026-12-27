import sys; sys.dont_write_bytecode = True

import argparse
from contextlib import contextmanager, ExitStack
import hashlib
import json
from pathlib import Path
import re
import secrets
import shutil

CANONICAL = "analysis_evidence.json"
RECEIPT = "result.json"
PACKAGE = "strain-inference"


@contextmanager
def scratch_directory(parent):
    folder = parent / (".study-" + secrets.token_hex(6))
    folder.mkdir()
    try:
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def ensure(fact, why):
    if not fact:
        raise ValueError(why)


def hashed(item):
    sha = hashlib.sha256()
    with item.open("rb") as handle:
        for block in iter(lambda: handle.read(1048576), b""):
            sha.update(block)
    return sha.hexdigest()


def regular(path):
    return not path.is_symlink() and not getattr(path, "is_junction", lambda: False)()


def inventory(base):
    index = {}
    ensure(regular(base), "Use a regular directory")
    for path in sorted(base.rglob("*")):
        ensure(regular(path) and (path.is_file() or path.is_dir()), "Use regular input files")
        if path.is_file():
            index[path.relative_to(base).as_posix()] = hashed(path)
    return index


def attachment(folder, leaf):
    ensure(isinstance(leaf, str) and leaf and not re.match(r"^[/\\]|^[a-zA-Z]:", leaf)
           and ".." not in re.split(r"[/\\]", leaf), "Use a relative input filename")
    ensure(":" not in leaf, "Invalid input filename")
    item = folder / leaf
    ensure(regular(item) and all(regular(p) for p in item.parents), "Use regular attachments")
    path = item.resolve()
    ensure(folder.resolve() in path.parents and path.is_file(), "Missing or out-of-scope attachment")
    return path


def parse(path):
    def distinct(fields):
        obj = dict(fields)
        ensure(len(obj) == len(fields), "Repeated field in case or plan")
        return obj
    return json.loads(path.read_bytes(), object_pairs_hook=distinct)


def publish(path, value):
    options = {"separators": (",", ":")} if path.name == RECEIPT else {"indent": 2}
    raw = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, allow_nan=False, **options)
    pending = path.parent / (".pending-" + secrets.token_hex(6))
    handle = pending.open("xb")
    try:
        with handle:
            handle.write((raw.rstrip("\n") + "\n").encode("utf-8"))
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
        if isinstance(contract.get("fields"), (list, dict)) and not (
                isinstance(contract["fields"], dict) and "type" in contract["fields"]):
            collect(contract["fields"])
            reserved.add("fields")
        properties = contract.get("properties", {})
        if isinstance(properties, dict):
            fields.update(properties)
        else:
            paths.add(invalid)
        for key, value in contract.items():
            if key in file_keys and isinstance(value, dict) and "type" in value:
                fields.add(key)
            elif key in file_keys and (isinstance(value, (dict, list)) or
                                     isinstance(value, str) and Path(value).suffix):
                collect(value, True)
            elif key not in reserved and (not schema or key in ("fields", "report", "artifacts")):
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
    for key in sorted(fields - {"case_id", "status", "uncertainty", "all_present", "missing_files",
                                "output_contract_check", "contract_valid"}):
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
    """Resolve the scientific plan separately from delivery-only values."""
    job = dict(meta)
    if getattr(options, "plan", None):
        supplement = parse(attachment(work, options.plan))
        ensure(isinstance(supplement, dict), "Supply a plan object")
        for name, specification in supplement.items():
            ensure(name not in ("case_id", "output_contract") and
                   (name not in meta or meta[name] == specification), "Plan conflicts with case")
            job[name] = specification
    return job


def saved_job(meta, stage):
    saved = parse(attachment(stage, CANONICAL))
    job = saved["job"]
    ensure(saved.get("package") == PACKAGE and saved["case_id"] == meta["case_id"]
           and all(key in job and job[key] == value for key, value in meta.items()),
           "Saved analysis does not match the input case")
    return job


def standard_facts(job, facts):
    """Expose direct equivalents only. An absent statistic requires explicit review."""
    fields, _ = contract_parts(job.get("output_contract", {}))
    aliases = job.get("result_keys", {})
    ensure(isinstance(aliases, dict), "Result bindings must be a mapping")
    analyses = facts.get("analyses", {})
    selected = analyses.get(facts.get("primary_analysis"), next(iter(analyses.values()), {}))
    primary = selected.get("primary", {})
    candidates = {
        "statistics": ("analyses",), "results": ("analyses",), "summary": ("analyses",),
        "n_rows": ("n", "row_count"), "key_findings": ("exploratory_screen", "findings", "summary"),
        "report_path": ("report",), "sources": ("source_hashes",),
        "change_record": ("row_quality",), "artifacts": ("files",),
        "p_value": ("p",), "confidence_interval": ("ci",),
        "effect_size": ("effect_size", "hedges_g", "eta_squared", "epsilon_squared", "cohens_dz",
                        "rank_biserial", "cramers_v", "r", "risk_difference", "r_squared"),
    }
    for name, sources in candidates.items():
        if (sources == ("analyses",) and analyses and name not in fields
                and aliases.get(name) == "analyses"):
            facts.setdefault(name, analyses)
        if name in facts or aliases.get(name, name) != name or (name not in fields and name not in aliases.values()):
            continue
        for source in sources:
            value = facts.get(source, primary.get(source))
            if value is not None:
                facts[name] = value
                break


def _screen_receipt(projected, requested):
    """Keep a single table inventory and one summary per test in a large Holm family."""
    for name in ("profile", "summary", "findings"):
        if name not in requested:
            projected.pop(name, None)
    screen = projected["exploratory_screen"]
    if len(screen["tests"]) <= 10:
        return
    keys = {"id", "dataset", "type", "group", "x", "outcome", "y", "method", "n",
            "estimate", "r", "effect_size", "p", "holm_p", "selection_reason"}
    tests = [{k: v for k, v in test.items() if k in keys} for test in screen["tests"]]
    reduced = dict(screen, tests=tests, full_evidence_file=CANONICAL)
    projected["exploratory_screen"] = reduced
    if projected.get("key_findings") == screen:
        projected["key_findings"] = reduced
    if "assumptions" in projected and "assumptions" not in requested:
        projected["assumptions"] = {k: v for k, v in projected["assumptions"].items() if k != "analyses"}
    projected["full_evidence_file"] = CANONICAL


def receipt_facts(job, facts, stage=None):
    """Project only the receipt. The saved facts remain suitable for a full numerical audit."""
    from analysis_plan import compact_for_receipt
    projected = dict(facts)
    standard_facts(job, projected)
    requested, _ = contract_parts(job.get("output_contract", {}))
    requested.update(v for v in job.get("result_keys", {}).values() if isinstance(v, str))
    if "analyses" in facts:
        reduced = compact_for_receipt(facts["analyses"])
        for name in ("analyses", "findings", "statistics", "results", "summary", "key_findings"):
            if name in projected and projected[name] == facts["analyses"]:
                projected[name] = reduced
        if "assumptions" in facts:
            projected["assumptions"] = compact_for_receipt(facts["assumptions"])
        members = facts.get("included_keys", [])
        if len(members) > 50 or (members and facts.get("method") == "ols"):
            projected["included_count"] = len(members)
            projected["full_evidence_file"] = "analyses.json"
            if "included_keys" not in requested:
                projected.pop("included_keys")
    elif "exploratory_screen" in facts:
        _screen_receipt(projected, requested)
    elif (facts.get("mode", facts.get("method")) == "regression"
          and facts.get("findings", {}).get("n", 0) > 50):
        reduced = compact_for_receipt(facts["findings"], "inference.json")
        if stage is not None:
            # Additional classical intervals come from the checked QR audit, never from the receipt.
            rows = parse(stage / "recalculation.json")["coefficients"]
            original = reduced["coefficients"]
            ensure(len(rows) == len(original) and all(
                all(row.get(k) == v for k, v in source.items()) for row, source in zip(rows, original)),
                "Coefficient audit differs from inference")
            reduced["coefficients"] = projected["coefficients"] = rows
        projected.update(findings=reduced, full_evidence_file="inference.json")
        for name in ("statistics", "summary", "results", "key_findings"):
            if name not in requested:
                projected.pop(name, None)
            elif name in projected:
                projected[name] = reduced
        if "assumptions" in facts:
            projected["assumptions"] = compact_for_receipt(facts["assumptions"], "inference.json")
        if "duplicate_sensitivity" in facts:
            projected["duplicate_sensitivity"] = compact_for_receipt(
                facts["duplicate_sensitivity"], "duplicate_sensitivity.json")
    return projected


def value_digest(value):
    data = json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


CONTROL = {"case_id", "status", "uncertainty", "all_present", "missing_files",
           "contract_valid", "output_contract_check"}


def read_overlay(options, work, saved, stage=None):
    """Support flat concrete fields, fact names, and the original result_keys wrapper."""
    job, facts = saved["job"], saved["facts"]
    fields, _ = contract_parts(job.get("output_contract", {}))
    aliases = job.get("result_keys", {})
    values, claim = {}, False
    available = receipt_facts(job, facts, stage)
    sources = {**facts, **available}
    if "analyses" in available:
        for alias in ("statistics", "results", "summary"):
            sources.setdefault(alias, available["analyses"])
    elif available.get("full_evidence_file") == "inference.json":
        for alias in ("statistics", "results", "summary"):
            sources[alias] = available["findings"]
    for flag in ("finalize", "finalize_values"):
        leaf = getattr(options, flag, None)
        if not leaf:
            continue
        data = parse(attachment(work, leaf))
        ensure(isinstance(data, dict), "Supply final values in a JSON object")
        bindings = flag == "finalize" and set(data) == {"result_keys"} and "result_keys" not in fields
        if bindings:
            data = data["result_keys"]
            ensure(isinstance(data, dict), "Supply result key bindings")
        for name, value in data.items():
            if name == "case_id":
                ensure(value == job["case_id"], "Mismatched case_id")
                continue
            if name == "status":
                ensure(value in ("completed", "partial"), "Invalid requested status")
                claim |= value == "completed"
                continue
            ensure(name in fields and name not in CONTROL, "Invalid contract field " + name)
            ensure(value is not None, "Supply a non-null value for " + name)
            if flag == "finalize" and isinstance(value, str) and value in sources:
                value = sources[value]
            elif bindings and not getattr(options, "finalize_values", None):
                raise ValueError("Unknown canonical binding for " + name)
            origin = aliases.get(name, name)
            if origin in available or origin in facts:
                ensure(value_digest(value) == value_digest(sources[origin]) or
                       (origin in facts and value_digest(value) == value_digest(facts[origin])),
                       "Cannot replace canonical fact " + name)
                continue
            ensure(name not in aliases, "Unknown canonical binding for " + name)
            ensure(name not in values or value_digest(values[name]) == value_digest(value),
                   "Conflicting values for " + name)
            values[name] = value
    return values, claim


def render(saved, stage, values):
    job, facts = saved["job"], saved["facts"]
    contract = job.get("output_contract", {})
    fields, _ = contract_parts(contract)
    issues = list(saved["issues"])
    result = envelope(job, {**receipt_facts(job, facts, stage), **values}, issues, stage)
    missing = sorted(name for name in required_keys(contract) - CONTROL if result.get(name) is None)
    closed = isinstance(contract, dict) and contract.get("additionalProperties") is False
    checks = dict(needs_agent_mapping=missing, package=PACKAGE, finalized_sha256=value_digest(values))
    if (stage / CANONICAL).is_file():
        checks["evidence_sha256"] = hashed(stage / CANONICAL)
    if not closed or "output_contract_check" in fields:
        result["output_contract_check"] = checks
    if not closed or "contract_valid" in fields:
        result["contract_valid"] = not issues
    return result, issues


def submitted(saved, result):
    job = saved["job"]
    fields, _ = contract_parts(job.get("output_contract", {}))
    canonical = receipt_facts(job, saved["facts"])
    custom = fields - CONTROL - set(canonical) - set(job.get("result_keys", {}))
    return {name: result[name] for name in custom if result.get(name) is not None}


def artifact_name(name):
    """Validate all components before constructing a destination, including Windows aliases."""
    ensure(isinstance(name, str), "An artifact path must be a string")
    name = name.replace(chr(92), "/").removeprefix("/app/output/")
    parts = name.split("/")
    ensure(all(part and part == part.rstrip(" .") and not re.search(r'[\x00-\x1f<>:"|?*]', part)
               and not re.fullmatch(r"(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?", part)
               for part in parts), "Unsafe artifact path: " + name)
    return name


def required_artifacts(job):
    names = contract_parts(job.get("output_contract", {}))[1]
    paths = {artifact_name(n) for n in names}
    ensure(len({n.casefold() for n in paths}) == len(paths), "Ambiguous artifact names")
    return paths


def semantic_source(name, figure):
    """Choose a standard artifact only when the extension and filename indicate its role."""
    file = Path(name)
    suffix, stem = file.suffix.lower(), file.stem.lower()
    if suffix in (".svg", ".png", ".pdf"):
        return figure
    routes = {
        ".md": (("caption|legend", "@caption"),
                ("report|summary|analysis|interpretation|finding|result", "report.md")),
        ".json": (("evidence|audit|quality", CANONICAL), ("assumption|diagnostic", "assumptions.json"),
                  ("estimate|result|summary|stat|finding", "analyses.json")),
        ".csv": (("clean|processed", "cleaned.csv"), ("raw|snapshot", "raw_snapshot.csv"),
                 ("quality|issue|flag|audit", "row_quality.csv"), ("desc|profile", "descriptives.csv"),
                 ("posthoc|pairwise", "posthoc.csv")),
        ".py": (("reproduce|replay|analysis|run|script", "reproduce.py"),),
    }
    return next((src for pattern, src in routes.get(suffix, ()) if re.search(pattern, stem)), None)


def figure_caption(facts):
    name = facts.get("primary_analysis") or next(iter(facts.get("analyses", {})), "Study")
    item = facts.get("analyses", {}).get(name, {})
    row = item.get("primary", {})
    title = item.get("chart_type", "Descriptive diagnostics")
    method, n = row.get("method", facts.get("method")), row.get("n", facts.get("n"))
    detail = ", ".join(f"{k} = {v}" for k, v in (("method", method), ("n", n), ("p", row.get("p")),
                                                   ("unit", item.get("unit"))) if v is not None)
    return "\n".join([f"# {name} — {title}", "", detail, "", item.get("chart_rationale", "")])


def materialize(job, stage, facts, canonical):
    """Resolve names from a snapshot of generated files, never from external sources or other aliases."""
    from analysis_plan import allowed
    permitted = allowed(job)
    bindings = job.get("file_bindings", {})
    ensure(isinstance(bindings, dict), "file_bindings must map destinations to standard artifacts")
    bindings = {artifact_name(name): artifact_name(source) for name, source in bindings.items()}
    requested = required_artifacts(job) | set(bindings)
    if not requested:
        return []
    ensure(permitted is None or requested <= permitted, "File binding conflicts with allowed_files")
    existing = set(inventory(stage))
    destinations = requested | existing | {RECEIPT, CANONICAL}
    unique = {n.casefold() for n in destinations}
    ensure(len(unique) == len(destinations) and all(
        part.as_posix().casefold() not in unique for n in destinations for part in Path(n).parents if part != Path(".")),
        "Ambiguous or overlapping artifact paths")
    figure = facts.get("figure") or "diagnostics.svg"
    copies = []
    for name in sorted(requested):
        if name in existing or name in (RECEIPT, CANONICAL):
            ensure(name not in bindings or bindings[name] == name, "Cannot replace a standard artifact: " + name)
            continue
        source = bindings.get(name) or semantic_source(name, figure)
        if source == CANONICAL and canonical:
            # A byte-identical copy cannot contain its own SHA-256. Verify against the canonical file.
            copies.append(name)
            continue
        if source == "analyses.json" and source not in existing and name not in bindings:
            source = "inference.json"
        if source != "@caption" and source not in existing:
            ensure(name not in bindings, "Unknown file binding source: " + str(source))
            continue
        target = stage / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if source == "@caption":
            publish(target, figure_caption(facts))
        elif source.endswith(".svg") and target.suffix.lower() in (".png", ".pdf"):
            try:
                from study_charts import render_figure
                render_figure(stage / source, target)
            except (ImportError, OSError, RuntimeError, ValueError) as error:
                target.unlink(missing_ok=True)
                print(f"Could not render {name}: {error}", file=sys.stderr)
                continue
        else:
            shutil.copyfile(stage / source, target)
        if target.suffix.lower() == ".svg" and "figure_hashes" in facts:
            facts["figure_hashes"][name] = hashed(target)
    return copies


def publish_evidence(stage, saved):
    publish(stage / CANONICAL, saved)
    for name in saved.get("evidence_copies", []):
        path = stage / artifact_name(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(stage / CANONICAL, path)


def verify_canonical(job, incoming, stage):
    """Check the unchanged evidence and delivery values without re-fitting any model."""
    saved = parse(attachment(stage, CANONICAL))
    ensure(saved.get("package") == PACKAGE and saved["case_id"] == job["case_id"]
           and saved["job"] == job, "Canonical study plan changed")
    ensure(saved["source_hashes"] == saved["facts"]["source_hashes"] == inventory(incoming),
           "Source files changed")
    actual = inventory(stage)
    digest = actual.pop(CANONICAL)
    actual.pop(RECEIPT)
    for name in saved.get("evidence_copies", []):
        ensure(actual.pop(name, None) == digest, "Canonical evidence copy changed: " + name)
    ensure(actual == saved["artifact_sha256"], "Canonical artifact inventory or contents changed")
    facts = saved["facts"]
    if "analyses" in facts and "analyses.json" in actual:
        full = parse(stage / "analyses.json")
        ensure(facts["analyses"] == full and facts.get("findings", full) == full, "Canonical analyses changed")
    elif facts.get("mode") == "regression" and "findings" in facts:
        full = parse(stage / "inference.json")
        ensure(all(facts.get(k) == full for k in ("findings", "summary", "statistics", "results"))
               and facts["coefficients"] == full["coefficients"], "Canonical regression changed")
        if "duplicate_sensitivity" in facts:
            ensure("duplicate_sensitivity.json" in actual and
                   facts["duplicate_sensitivity"] == parse(stage / "duplicate_sensitivity.json"),
                   "Canonical duplicate refit changed")
    elif "exploratory_screen" in facts:
        tables = parse(stage / "column_review.json")
        ensure(all(facts.get(k) == tables for k in ("tables", "profile", "summary", "findings")),
               "Canonical table profiles changed")
    if "exploratory_screen" in facts or (facts.get("mode") == "regression" and "findings" in facts):
        ensure(facts["assumptions"] == parse(stage / "assumptions.json"), "Canonical diagnostics changed")
    result = parse(stage / RECEIPT)
    expected, _ = render(saved, stage, submitted(saved, result))
    for key in sorted(set(result) | set(expected)):
        ensure(key in result and key in expected and value_digest(result[key]) == value_digest(expected[key]),
               "Result differs in " + key)
    return saved


def finalize_existing(options, meta, incoming, work, release, previous=None):
    from analysis_plan import evidence
    with ExitStack() as stack:
        stage = stack.enter_context(evidence(meta, work, release))
        job = saved_job(meta, stage)
        saved = parse(attachment(stage, CANONICAL))
        known = set(saved["artifact_sha256"]) | set(saved.get("evidence_copies", [])) | {CANONICAL, RECEIPT}
        new = set(inventory(stage)) - known
        if new:
            # First reproduce the partial receipt exactly as published, without the new files.
            previous = previous or prior_outputs(meta, work, release)
            ensure(new <= required_artifacts(job) and new <= set(previous[0]), "Unlisted artifacts")
            original = stage
            stage = stack.enter_context(scratch_directory(work))
            for name in known:
                source = attachment(original, name)
                (stage / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, stage / name)
        saved = verify_canonical(job, incoming, stage)
        old = submitted(saved, parse(stage / RECEIPT))
        if new:
            ensure(parse(stage / RECEIPT)["status"] == "partial", "Only drafts can accept missing artifacts")
            for name in sorted(new):
                target = stage / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(attachment(release, name), target)
                digest = hashed(target)
                ensure(target.stat().st_size and digest == previous[0][name], "Empty or changed file: " + name)
                saved["artifact_sha256"][name] = digest
                if target.suffix.lower() == ".svg" and "figure_hashes" in saved["facts"]:
                    saved["facts"]["figure_hashes"][name] = digest
            facts = saved["facts"]
            if facts.get("artifacts") == facts["files"]:
                facts["artifacts"] = sorted(set(facts["files"]) | new)
            facts["files"] = sorted(set(facts["files"]) | new)
            saved["external_files"] = sorted(set(saved.get("external_files", [])) | new)
            publish_evidence(stage, saved)
        updates, claim = read_overlay(options, work, saved, stage)
        result, issues = render(saved, stage, {**old, **updates})
        ensure(not claim or not issues, "Cannot claim completed. " + " ".join(issues))
        ensure(inventory(incoming) == saved["source_hashes"], "Inputs changed during finalization")
        if new:
            publish(stage / RECEIPT, result)
            verify_canonical(job, incoming, stage)
            commit(job, stage, work, release, previous)
        else:
            publish(release / RECEIPT, result)
        return issues


def prior_outputs(meta, work, release):
    """Only a receipt and its own manifest can authorize replacement of existing files."""
    public = inventory(release)
    private = work / "evidence"
    ensure(regular(private), "Unsafe evidence directory")
    if not any(release.iterdir()):
        return public, {}
    reason = "Use an empty release directory or a previous release for this case"
    ensure(RECEIPT in public, reason)
    record = parse(release / RECEIPT)
    ensure(isinstance(record, dict) and record.get("case_id") == meta["case_id"]
           and record.get("status") in ("completed", "partial"),
           reason)
    checks = record.get("output_contract_check", {})
    ensure(isinstance(checks, dict), reason)
    files, diverted = record.get("files", []), record.get("work_files", {})
    additions = set()
    if CANONICAL in public or (private / CANONICAL).is_file():
        root = release if CANONICAL in public else private
        path = attachment(root, CANONICAL)
        saved = parse(path)
        ensure(saved.get("package") == PACKAGE and saved.get("case_id") == meta["case_id"], reason)
        if "evidence_sha256" in checks:
            ensure(checks["evidence_sha256"] == hashed(path), "Canonical evidence changed")
        files = saved["facts"]["files"]
        diverted = saved["facts"].get("work_files", {})
        copies = set(saved.get("evidence_copies", []))
        ensure(set(files) | set(diverted) == set(saved["artifact_sha256"]) | copies | {CANONICAL}, reason)
        additions = set(public) - set(files) - {RECEIPT}
        if additions:
            ensure(record["status"] == "partial" and additions <= required_artifacts(meta)
                   and additions <= required_artifacts(saved["job"])
                   and not additions.intersection(diverted), reason)
            for name in additions:
                ensure(attachment(release, name).stat().st_size, "Empty required artifact: " + name)
    else:
        # Recognize pre-upgrade receipts and incomplete column reviews.
        ensure(isinstance(files, list) and isinstance(diverted, dict), reason)
        ensure(checks.get("package") == PACKAGE or
               (record.get("source_hashes") and any(k in record for k in ("gate", "tables", "analyses"))),
               reason)
        known = {"analysis_plan.json", "analyses.json", "column_review.json", "descriptive.json",
                 "diagnostics.svg", "duplicate_sensitivity.json", "duplicates.json", "exclusions.json",
                 "flow.json", "geometry.json", "inference.json", "interpretation.md", "members.json",
                 "mismatches.json", "missing.json", "observations.json", "outliers.json", "plot_data.json",
                 "recalculation.json", "report.md", "reproduce.py", "sql_results.json"}
        ensure(all(n in known or re.fullmatch(r"plot_[\w.-]+\.svg", n) for n in [*files, *diverted]), reason)
    ensure(set(public) == set(files) | additions | {RECEIPT}, reason)
    other = inventory(private) if diverted else {}
    ensure(set(other) == set(diverted), "Unexpected files in the work evidence directory")
    for base, names in ((release, public), (private, other)):
        if names:
            ensure(all(any((base / n).is_relative_to(d) for n in names)
                       for d in base.rglob("*") if d.is_dir()), reason)
    return public, other


def retain_external(job, stage, work, release, previous):
    """A rerun must neither discard a supplied file nor silently accept edits to an adopted one."""
    public, private = previous
    if CANONICAL not in public and CANONICAL not in private:
        return []
    root = release if CANONICAL in public else work / "evidence"
    saved = parse(attachment(root, CANONICAL))
    supplied = set(saved.get("external_files", []))
    additions = set(public) - set(saved["facts"]["files"]) - {RECEIPT}
    retained = sorted(supplied | additions)
    ensure(set(retained) <= required_artifacts(job), "Preserve existing external artifacts separately")
    for name in retained:
        target = stage / name
        ensure(not target.exists(), "Refusing to replace a supplied file: " + name)
        if name in supplied:
            ensure(public[name] == saved["artifact_sha256"][name], "External artifact changed: " + name)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(attachment(release, name), target)
        ensure(hashed(target) == public[name], "Supplied artifact changed: " + name)
    return retained


def commit(job, stage, work, release, previous):
    """Prepare all copies first, replace the receipt last and roll back a failed commit."""
    from analysis_plan import allowed
    names = allowed(job)
    current = inventory(stage)
    targets = (release, work / "evidence")
    batches = ({}, {})
    for name, digest in current.items():
        batches[int(names is not None and name not in names)][name] = digest
    changes, stale = [], []
    with ExitStack() as stack:
        for root, old, new in zip(targets, previous, batches):
            if not new and not old:
                continue
            root.mkdir(exist_ok=True)
            ensure(inventory(root) == old, "Delivery folder changed during the study")
            pending = stack.enter_context(scratch_directory(root))
            for name in sorted(set(old) | set(new)):
                target = root / name
                ensure(root in target.resolve().parents and regular(target), "Unsafe delivery path")
                backup = pending / "previous" / name
                if name in old:
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(target, backup)
                    ensure(hashed(backup) == old[name], "Previous output changed")
                if name in new:
                    source = pending / "new" / name
                    source.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(stage / name, source)
                    ensure(hashed(source) == new[name], "Copy verification failed")
                    changes.append((target, backup, source))
                else:
                    stale.append((target, backup, None))
        done, created = [], set()
        try:
            for target, backup, source in sorted(changes, key=lambda row: row[0] == release / RECEIPT) + stale:
                if source:
                    parent = target.parent
                    while not parent.exists():
                        created.add(parent)
                        parent = parent.parent
                    target.parent.mkdir(parents=True, exist_ok=True)
                    source.replace(target)
                else:
                    target.unlink()
                done.append((target, backup))
        except BaseException:
            for target, backup in reversed(done):
                if backup.exists():
                    backup.replace(target)
                else:
                    target.unlink(missing_ok=True)
            for folder in sorted(created, key=lambda p: len(p.parts), reverse=True):
                if folder.is_dir() and not any(folder.iterdir()):
                    folder.rmdir()
            raise
    for target, _, _ in stale:
        parent = target.parent
        while parent not in targets and parent.is_dir() and not any(parent.iterdir()):
            parent.rmdir()
            parent = parent.parent


def transact(options, worker, recheck=None):
    roots = (options.inbox, options.bench, options.release)
    ensure(all(regular(p) and all(regular(a) for a in p.parents) for p in roots),
           "Use regular input, work and release folders")
    incoming, work, release = roots = tuple(p.resolve() for p in roots)
    ensure(len(set(roots)) == 3 and not any(x in y.parents for x in roots for y in roots),
           "Input, work and release folders must be disjoint")
    meta = parse(attachment(incoming, "case.json"))
    ensure(isinstance(meta, dict) and "case_id" in meta, "Supply a case identifier")
    work.mkdir(parents=True, exist_ok=True)
    release.mkdir(parents=True, exist_ok=True)
    from analysis_plan import allowed, manifest
    allowed(meta)
    previous = prior_outputs(meta, work, release)
    first = not previous[0]
    receipt = release / RECEIPT
    if first:
        publish(receipt, render(dict(job=meta, facts={}, issues=["Reviewing input materials"]), release, {})[0])
        previous = (inventory(release), {})
    try:
        has_canonical = (release / CANONICAL).is_file() or (work / "evidence" / CANONICAL).is_file()
        if (not first and not getattr(options, "plan", None) and
                (getattr(options, "finalize_values", None) or
                 (getattr(options, "finalize", None) and has_canonical))):
            issues = finalize_existing(options, meta, incoming, work, release, previous)
        else:
            signatures = inventory(incoming)
            task = attachment(incoming, "task.md").read_bytes()
            task.decode("utf-16" if task.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")
            job = resolve_job(meta, work, options)
            with scratch_directory(work) as scratch:
                stage = scratch / "finished"
                stage.mkdir()
                facts, problems = worker(job, incoming, scratch, stage)
                ensure(inventory(incoming) == signatures, "Input hashes changed")
                ensure(not (stage / RECEIPT).exists() and not (stage / CANONICAL).exists(), "Reserved evidence path")
                canonical = not problems or (stage / "report.md").is_file()
                copies = materialize(job, stage, facts, canonical)
                external = retain_external(job, stage, work, release, previous)
                artifacts = inventory(stage)
                facts["source_hashes"] = signatures
                facts["files"] = sorted([*artifacts, *copies, *([CANONICAL] if canonical else [])])
                manifest(job, facts, work)
                standard_facts(job, facts)
                saved = dict(package=PACKAGE, case_id=job["case_id"], job=job, facts=facts,
                             issues=list(problems), source_hashes=signatures, artifact_sha256=artifacts)
                if copies:
                    saved["evidence_copies"] = copies
                if external:
                    saved["external_files"] = external
                if canonical:
                    publish_evidence(stage, saved)
                values, claim = read_overlay(options, work, saved, stage)
                final, issues = render(saved, stage, values)
                ensure(not claim or not issues, "Cannot claim completed. " + " ".join(issues))
                publish(stage / RECEIPT, final)
                if recheck:
                    recheck(job, incoming, stage)
                ensure(inventory(incoming) == signatures, "Inputs changed during verification")
                # A partial draft can advance through successive mapping passes. A failed
                # rerun must leave the preceding completed delivery available for review.
                draft = not first and parse(receipt)["status"] == "partial"
                mapping_only = issues and all(s.startswith(("Unresolved result fields:", "Missing or empty artifacts:"))
                                              for s in issues)
                if first or not issues or (draft and mapping_only):
                    commit(job, stage, work, release, previous)
    except Exception as error:
        message = str(error) if isinstance(error, (ValueError, ImportError)) else "Processing failed: " + type(error).__name__
        if isinstance(error, KeyError):
            message = "Missing field " + str(error)
        issues = [message]
        if first:
            final, _ = render(dict(job=meta, facts={}, issues=issues), release, {})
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
    command.add_argument("--finalize", "--contract-overlay", help="Work-relative JSON with fact names or values")
    command.add_argument("--finalize-values", help="Work-relative JSON with literal contract values")
    try:
        options = command.parse_args()
        code = transact(options, worker, recheck)
        from analysis_plan import print_receipt
        print_receipt(options, code)
        return code
    except (OSError, ValueError, TypeError, KeyError) as exc:
        command.error(str(exc))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Inspect SHA-256 fingerprints for the study files.")
    parser.add_argument("directory", type=Path)
    print(json.dumps(inventory(parser.parse_args().directory.resolve()), indent=2))
