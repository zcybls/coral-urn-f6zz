import sys; sys.dont_write_bytecode = True

from collections import Counter, defaultdict
from contextlib import closing
import csv
from decimal import Decimal, InvalidOperation
import sqlite3

import argparse
import delivery
from delivery import contract_parts, delivery_result
import hashlib
import json
from pathlib import Path
import re
import tempfile


def check(ok, message):
    if not ok:
        raise ValueError(message)


def attachment(root, name):
    check(isinstance(name, str) and name and not re.search(r"^[/\\]|:", name)
          and ".." not in re.split(r"[\\/]", name), "Use a relative attachment name")
    base = root.resolve()
    file = (base / name).resolve()
    check(file.is_file() and base in file.parents, "Attachment is missing or outside the input tree")
    return file


def read(file):
    def unpack(pairs):
        blob = dict(pairs)
        check(len(blob) == len(pairs), "Duplicate field in JSON")
        return blob
    return json.loads(file.read_bytes(), object_pairs_hook=unpack)


def put(file, value):
    if not isinstance(value, str):
        value = json.dumps(value, allow_nan=False, ensure_ascii=False, indent=2)
    with tempfile.NamedTemporaryFile(dir=file.parent, delete=False) as stream:
        stream.write((value.rstrip("\n") + "\n").encode("utf-8"))
    tmp = Path(stream.name)
    try:
        tmp.replace(file)
    finally:
        tmp.unlink(missing_ok=True)


def checksum(file):
    sha = hashlib.sha256()
    with file.open("rb") as fp:
        for block in iter(lambda: fp.read(1048576), b""):
            sha.update(block)
    return sha.hexdigest()


def snapshot(root):
    hashes = {}
    for entry in sorted(root.rglob("*")):
        check(not entry.is_symlink() and root in entry.resolve().parents, "Unexpected link in case")
        if entry.is_file():
            hashes[entry.relative_to(root).as_posix()] = checksum(entry)
    return hashes


def _token(field):
    if type(field) not in (str, int):
        return None
    name = str(field)
    if not name or not name.isprintable() or name != name.strip():
        return None
    return name


def _reading(field):
    if type(field) not in (str, float, int):
        return None
    token = str(field).strip()
    if len(token) > 128 or not re.fullmatch(
            r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", token):
        return None
    try:
        number = Decimal(token)
    except InvalidOperation:
        return None
    if number.is_zero():
        return "0"
    if len(number.as_tuple().digits) > 24 or not -12 <= number.adjusted() <= 12:
        return None
    text = format(number, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _protocol(job):
    mapping = job.get("columns")
    mandatory = {"id", "group", "value"}
    if not isinstance(mapping, dict) or not mandatory <= set(mapping) <= mandatory | {"qc"}:
        raise ValueError("Map id, group, value and optionally qc to source columns")
    if (not all(isinstance(v, str) and _token(v) for v in mapping.values()) or
            len(set(mapping.values())) != len(mapping)):
        raise ValueError("Column names must be distinct, printable nonempty strings")
    if "pass_values" in job and "qc" not in mapping:
        raise ValueError("Specify a qc column when providing pass_values")
    passing = job.get("pass_values", ["pass"])
    if (not isinstance(passing, list) or not passing or
            not all(isinstance(v, str) and v.strip() and v.strip().isprintable() for v in passing)):
        raise ValueError("List at least one nonempty QC pass value")
    return mapping, {key.strip().casefold() for key in passing}


def _csv_rows(file):
    from analysis_plan import delimited
    yield from delimited(file)


def _snapshot_rows(file, table):
    from analysis_plan import query
    yield from query(file, table=table)


def _index(source, rows, mapping, passing, collected, unidentified):
    header = next(rows, None)
    if not header or any(not key.strip() for key in header) or len(header) != len(set(header)):
        raise ValueError("Expected unique nonempty headers in " + source)
    missing = set(mapping.values()).difference(header)
    if missing:
        raise ValueError("Missing columns in " + source + " — " + ", ".join(sorted(missing)))
    position = {key: header.index(name) for key, name in mapping.items()}
    count = 0
    for count, row in enumerate(rows, start=1):
        fields = {k: row[p] if p < len(row) else None for k, p in position.items()}
        ident = _token(fields["id"])
        group = _token(fields["group"])
        value = _reading(fields["value"])
        reasons = []
        if not ident:
            absent = fields["id"] is None or str(fields["id"]).strip() == ""
            reasons.append("missing_id" if absent else "invalid_id")
        if len(row) != len(header):
            reasons.append("row_width")
        if group is None:
            reasons.append("invalid_group")
        if value is None:
            reasons.append("invalid_value")
        if "qc" in fields and (fields["qc"] is None or
                               str(fields["qc"]).strip().casefold() not in passing):
            reasons.append("failed_qc")
        if ident is None:
            unidentified.append((source, count, fields["id"], reasons))
        else:
            collected[ident][source].append((count, group, value, reasons))
    return count


def _partition(collected, unidentified, mirrored):
    accepted, excluded = [], []
    for ident in sorted(collected):
        entries = collected[ident]
        problems = []
        if any(len(items) > 1 for items in entries.values()):
            problems.append("duplicate_id")
        if mirrored and len(entries) == 1:
            problems.append("unmatched_id")
        observations = [obs for batch in entries.values() for obs in batch]
        for _, _, _, reasons in observations:
            problems.extend(reasons)
        if len({g for _, g, _, _ in observations if g is not None}) > 1:
            problems.append("group_mismatch")
        if len({v for _, _, v, _ in observations if v is not None}) > 1:
            problems.append("value_mismatch")
        if problems:
            rows = {source: [obs[0] for obs in batch] for source, batch in entries.items()}
            excluded.append(dict(id=ident, source="both" if len(entries) == 2 else next(iter(entries)),
                                 reason=problems[0], reasons=list(dict.fromkeys(problems)), rows=rows))
        else:
            _, group, value, _ = observations[0]
            accepted.append(dict(id=ident, group=group, value=value))
    for source, count, raw, reasons in unidentified:
        label = f"[{source} row {count}]"
        while label in collected:
            label = "_" + label
        excluded.append(dict(id=label, source=source, reason=reasons[0], reasons=reasons,
                             raw_id=None if raw is None else str(raw), rows={source: [count]}))
    return accepted, sorted(excluded, key=lambda entry: entry["id"])


def reconcile(job, incoming):
    """Accept at most one measurement per exact identifier and trace every rejected record."""
    mapping, passing = _protocol(job)
    enabled = [name for name in ("csv", "database") if name in job]
    if not enabled or ("table" in job and "database" not in enabled):
        raise ValueError("Select CSV, SQLite with its table, or both sources")
    collected = defaultdict(lambda: defaultdict(list))
    unidentified = []
    counts = {"csv_rows": 0, "database_rows": 0}
    for source in enabled:
        path = attachment(incoming.resolve(), job[source])
        stream = _csv_rows(path) if source == "csv" else _snapshot_rows(path, job.get("table"))
        with closing(stream) as rows:
            counts[source + "_rows"] = _index(source, rows, mapping, passing, collected, unidentified)
    mirrored = len(enabled) == 2
    accepted, excluded = _partition(collected, unidentified, mirrored)
    reasons = Counter(reason for entry in excluded for reason in entry["reasons"])
    counts.update(accepted_ids=len(accepted), mirrored_ids=len(accepted) if mirrored else 0,
                  excluded_entries=len(excluded), reason_counts=dict(sorted(reasons.items())))
    return dict(accepted=accepted, excluded=excluded, counts=counts)


def bindings(case):
    fields = delivery.Contract(case.get("output_contract", {})).required
    mapping = case.get("result_keys", {})
    return {key: mapping.get(key, key) for key in sorted(fields - delivery.CONTROL)}


def statistics_fields(case):
    """A declared optional statistics field is still audited whenever estimates are available."""
    schema = delivery.Contract(case.get("output_contract", {}))
    mapping = case.get("result_keys", {})
    return {key for key in schema.fields - delivery.CONTROL if mapping.get(key, key) == "statistics"}


def plate_required(case):
    schema = delivery.Contract(case.get("output_contract", {}))
    return bool({"figure", "vector"}.intersection(bindings(case).values()) or
                {"comparison.png", "comparison.svg"}.intersection(schema.paths))


def receipt(case, facts, problems, folder=None):
    contract = case.get("output_contract", {})
    if (facts.get("statistics") and isinstance(contract, dict)
            and contract.get("additionalProperties") is False and not statistics_fields(case)):
        problems.append("The closed contract needs a field bound to statistics for numeric verification")
    return delivery_result(case, facts, problems, case.get("result_keys", {}) if facts else {}, folder)


def settings(case, bench, plan):
    job = case.copy()
    if plan:
        for field, data in read(attachment(bench, plan)).items():
            check(field not in ("case_id", "output_contract") and case.get(field, data) == data,
                  "A plan cannot replace case field " + field)
            job[field] = data
    return job


STAGES = ("intake", "reconciliation", "estimates", "presentation", "verification")


def canonical_hash(value):
    payload = json.dumps(value, allow_nan=False, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def checkpoint(stage, number, payload, *, replay=False):
    """Create an exclusive, linked record. Replay reads and checks each existing record."""
    if not 1 <= number <= len(STAGES):
        raise ValueError("Invalid analysis stage")
    previous = None
    if number > 1:
        prior = stage / f"step_{number-1}_{STAGES[number-2]}.json"
        check(prior.is_file(), "The preceding checkpoint is missing")
        previous = checksum(prior)
    record = dict(step=number, name=STAGES[number-1], previous=previous, payload_sha256=canonical_hash(payload),
                  payload=payload)
    file = stage / f"step_{number}_{STAGES[number-1]}.json"
    if replay:
        check(file.is_file() and record == read(file), "Checkpoint changed at " + record["name"])
    else:
        with file.open("xb") as out:
            out.write((json.dumps(record, sort_keys=True, ensure_ascii=False, allow_nan=False, indent=2)
                       + "\n").encode("utf-8"))
    return file.name


def stage_artifacts(stage):
    return {name: checksum(stage / name) for name in
            ("estimates.csv", "comparison.png", "comparison.svg", "visual_check.json", "report.md")
            if (stage / name).is_file()}


def replay_steps(job, source, stage, raw, rows, flags, evidence):
    sources = snapshot(source.resolve())
    inputs = dict(files=sources, settings=canonical_hash(job))
    records = [inputs, raw, dict(rows=rows, flags=flags), stage_artifacts(stage), evidence]
    for number, payload in enumerate(records, 1):
        checkpoint(stage, number, payload, replay=True)
    return checksum(stage / "step_5_verification.json")


def transaction(options, process, audit):
    from analysis_plan import estimates, extended, manifest, replay

    def build(job, incoming, work, stage):
        scratch = options.bench.resolve()
        original = snapshot(incoming)
        if extended(job):
            facts = estimates(job, incoming, stage, "reconcile_runs.py")
            facts.update(source_hashes=original, numeric_check="numeric_check.json")
            facts["files"] = sorted(list(snapshot(stage)) + ["numeric_check.json"])
            manifest(job, facts, scratch)
            problems = []
            result = delivery_result(job, facts, problems, job.get("result_keys", {}))
            put(stage / "result.json", result)
            evidence = audit(job, incoming, stage)
            put(stage / "numeric_check.json", evidence)
            problems = []
        else:
            checkpoint(stage, 1, dict(files=original, settings=canonical_hash(job)))
            facts, problems = process(job, incoming, stage)
            if facts.get("statistics"):
                replay(stage, "reconcile_runs.py", job)
            facts["checkpoints"] = [f"step_{i}_{label}.json" for i, label in enumerate(STAGES, 1)]
            facts["source_hashes"] = original
            facts["numeric_check"] = "numeric_check.json"
            facts["files"] = sorted(list(snapshot(stage)) + [facts["numeric_check"], facts["checkpoints"][-1]])
            manifest(job, facts, scratch)
            result = receipt(job, facts, ["Independent verification pending"])
            put(stage / "result.json", result)
            evidence = audit(job, incoming, stage)
            put(stage / "numeric_check.json", evidence)
            checkpoint(stage, 5, evidence)
            facts["replay_sha256"] = checksum(stage / "step_5_verification.json")
            contract = job.get("output_contract", {})
            if (facts.get("statistics") and isinstance(contract, dict) and
                    contract.get("additionalProperties") is False and not statistics_fields(job)):
                problems.append("The closed contract needs a field bound to statistics for numeric verification")
            check(evidence["complete"] or problems, "Incomplete numeric audit")
        return facts, problems

    def verify(job, incoming, stage):
        check(audit(job, incoming, stage) == read(stage / "numeric_check.json"),
              "Analysis replay differs from the first audit")

    return delivery.run(options, "batch-analysis-desk",
                        lambda case, src, work: settings(case, work, options.plan),
                        build, verify, snapshot=snapshot)


def entry(process, audit, estimator):
    parser = argparse.ArgumentParser(description="Reconcile run IDs, summarize outcomes and verify all exports.")
    parser.add_argument("--inbox", type=Path, default=Path("/input"))
    parser.add_argument("--bench", type=Path, default=Path("/app/work"))
    parser.add_argument("--release", type=Path, default=Path("/app/output"))
    parser.add_argument("--finalize-values", help="JSON field values in the work directory")
    parser.add_argument("--plan", help="Optional JSON settings file under the scratch directory")
    parser.add_argument("--ledger", type=Path, help="Inspect a previously accepted JSON ledger only")
    parser.add_argument("--places", type=int, default=3, help="Decimal places for ledger inspection")
    try:
        args = parser.parse_args()
        if args.ledger:
            print(json.dumps(estimator(read(args.ledger), args.places), allow_nan=False, indent=2))
            return 0
        return transaction(args, process, audit)
    except (ValueError, KeyError, OSError, TypeError) as exc:
        parser.error(str(exc))


import analysis_plan


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Review the output field bindings for an analysis case.")
    parser.add_argument("case", type=Path)
    print(json.dumps(bindings(read(parser.parse_args().case)), indent=2))
