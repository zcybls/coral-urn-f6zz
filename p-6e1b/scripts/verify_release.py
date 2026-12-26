import sys; sys.dont_write_bytecode = True

import argparse
from collections import defaultdict
import csv
from fractions import Fraction
import html
import json
from math import isqrt
from pathlib import Path
import statistics

try:
    import delivery
    from desk_case import attachment, check, read, settings, snapshot
    from estimate_plate import verify_plate
    from desk_case import plate_required, reconcile, replay_steps, statistics_fields
except ImportError as exc:
    raise ImportError("Install the audit with the other analysis modules") from exc


def decimal_text(value, places, *, root=False):
    """Round a rational or its square root by an exact comparison with the midpoint."""
    scale = 10 ** places
    negative = value < 0
    if root:
        check(not negative, "Negative variance")
        number = value * scale * scale
        whole = isqrt(number.numerator // number.denominator)
        boundary = 4 * number - (2 * whole + 1) ** 2
    else:
        number = abs(value) * scale
        whole = number.numerator // number.denominator
        boundary = 2 * number - (2 * whole + 1)
    if boundary > 0 or (not boundary and whole % 2):
        whole += 1
    prefix = "-" if negative and whole else ""
    integer, remainder = divmod(whole, scale)
    fraction = "." + str(remainder).zfill(places) if places else ""
    return prefix + str(integer) + fraction


def recalculate(accepted, places):
    """Use rational arithmetic, inclusive quartiles and deviations from the exact mean."""
    by_strain = defaultdict(list)
    for record in accepted:
        by_strain[record["group"]].append((Fraction(record["value"]), record))
    rows = []
    flags = []
    for strain in sorted(by_strain):
        pairs = by_strain[strain]
        original = [x for x, _ in pairs]
        kept = []
        if len(pairs) >= 4:
            q1, _, q3 = statistics.quantiles(original, n=4, method="inclusive")
            width = Fraction(3, 2) * (q3 - q1)
            for value, record in pairs:
                if q1 - width <= value <= q3 + width:
                    kept.append(value)
                else:
                    flags.append(record)
        else:
            kept = original
        for analysis, values in (("primary", original), ("sensitivity", kept)):
            count = len(values)
            mean = sum(values) / count
            sd = None
            if count > 1:
                variance = sum((x - mean) ** 2 for x in values) / (count - 1)
                sd = decimal_text(variance, places, root=True)
            rows.append(dict(group=strain, analysis=analysis, n=count, mean=decimal_text(mean, places),
                             median=decimal_text(statistics.median(values), places), sd=sd))
    flags.sort(key=lambda rec: (rec["group"], rec["id"]))
    return rows, flags


def compare_exports(stage, expected, measure, unit, counts, omissions, places, note=""):
    with (stage / "estimates.csv").open(encoding="utf-8", newline="") as data:
        table = list(csv.reader(data, strict=True))
    header = ["group", "analysis", "n", "mean", "median", "sd"]
    target = [[str(entry[key]) if entry[key] is not None else "" for key in header]
              for entry in expected]
    check(table == [header] + target, "Table differs from the independent calculation")
    report = (stage / "report.md").read_text(encoding="utf-8")
    body_text, separator, notes = report.partition("\n## Study notes\n\n")
    check(bool(separator) == bool(note) and notes.rstrip("\n") == note, "Report metrics differ")
    lines = body_text.splitlines()
    check(html.unescape(lines[0]) == "# " + measure + " (" + unit + ")", "Report units changed")
    body = [line for line in lines if line.startswith("|")]
    check(body[:2] == ["| Group | Analysis | N | Mean | Median | Sample SD |",
                       "|---|---|---:|---:|---:|---:|"], "Report headings changed")
    printed = []
    for line in body[2:]:
        check(line.endswith(" |") and line.startswith("| "), "Malformed report table")
        cells = line[2:-2].split(" | ")
        cells[0] = html.unescape(cells[0])
        if cells[-1] == "—":
            cells[-1] = ""
        printed.append(cells)
    check(printed == target, "Report differs from the independent calculation")
    check(lines[2].endswith(f', {counts["accepted_ids"]} unique IDs passed reconciliation and QC. '
                            f'Intake excluded {counts["excluded_entries"]} entries.'),
          "Report intake counts differ")
    check(any(s.startswith(f"Sensitivity omissions total {omissions}. ") for s in lines),
          "Report sensitivity count differs")
    check(f"Estimates use {places} decimal places with ties rounded to even." in lines,
          "Report rounding rule differs")


def audit(job, incoming, stage):
    from analysis_plan import extended, check_outputs, verify_mappings
    result = read(stage / "result.json")
    expected = result.get("output_contract_check", {}).get("receipt_sha256")
    if expected:
        delivery.seal(result)
        check(result["output_contract_check"]["receipt_sha256"] == expected, "Result changed after verification")
    if extended(job):
        evidence = check_outputs(job, incoming, stage)
        if (stage / "numeric_check.json").exists():
            check(read(stage / "numeric_check.json") == evidence, "Numeric verification record changed")
        return evidence
    raw = reconcile(job, incoming)
    ledger = read(stage / "run_ledger.json")
    excluded = read(stage / "exclusions.json")
    places = job.get("places", 3)
    calculated, flags = recalculate(raw["accepted"], places)
    rejected = [dict(item, scope="intake") for item in raw["excluded"]]
    rejected += [dict(item, reason="outside_group_fences", scope="sensitivity") for item in flags]
    check(excluded == rejected, "Exclusion ledger differs from intake or the calculated fences")
    check(ledger == dict(accepted=raw["accepted"], counts=raw["counts"], sensitivity_omissions=flags),
          "Run ledger differs from the independent calculation")
    measure = job.get("measure", job["columns"]["value"]).strip()
    unit = job["unit"].strip()
    record = read(stage / "result.json")
    check(record["case_id"] == job["case_id"], "Wrong case identifier")
    fields = dict(statistics=calculated, counts=raw["counts"], sensitivity_omissions=flags,
                  n=len(raw["accepted"]), places=places, measure=measure, unit=unit,
                  source_hashes=snapshot(incoming.resolve()))
    routes = verify_mappings(job, record)
    contract = job.get("output_contract", {})
    closed = isinstance(contract, dict) and contract.get("additionalProperties") is False
    if not closed:
        routes.update({key: key for key in fields})
    else:
        routes.update({key: "statistics" for key in statistics_fields(job) if key in record})
    for key, origin in routes.items():
        if origin in fields:
            check(key in record and json.dumps(record[key], sort_keys=True) ==
                  json.dumps(fields[origin], sort_keys=True), "Result differs in " + key)
    verified = ["run_ledger.json", "exclusions.json"]
    if "statistics" in routes.values():
        verified.append("result.json")
    info = dict(method="Exact rational means, inclusive quartiles, centered sample variance and integer rounding",
                complete=False, rows=len(calculated), places=places, verified=verified)
    def finish():
        if (stage / "numeric_check.json").exists():
            check(read(stage / "numeric_check.json") == info, "Numeric verification record changed")
            digest = replay_steps(job, incoming, stage, raw, calculated, flags, info)
            if "replay_sha256" in record:
                check(record["replay_sha256"] == digest, "Final checkpoint hash differs")
        return info

    if not calculated:
        check(record["status"] == "partial", "An empty cohort was marked complete")
        info["reason"] = "No accepted IDs"
        return finish()
    from analysis_plan import ledger_note, report_links
    note = report_links(job, ledger_note(job, incoming, raw["counts"], calculated))
    compare_exports(stage, calculated, measure, unit, raw["counts"], len(flags), places, note)
    verified.extend(["report.md", "estimates.csv"])
    visual = read(stage / "visual_check.json")
    if visual["rendered"]:
        check(verify_plate(calculated, measure, unit, stage), "Unverified figure")
        verified.extend(["comparison.svg", "comparison.png"])
        chosen = visual["attempts"][visual["chosen"]]
        check(visual["issues"] == chosen["issues"] and min(chosen["dpi"]) >= 300
              and len(chosen["ink_pixels"]) == len(calculated), "Invalid visual inspection record")
    else:
        check(visual["issues"] and not any((stage / f).exists() for f in ("comparison.png", "comparison.svg")),
              "Missing visual evidence")
    required = plate_required(job)
    info["complete"] = (not required or visual["rendered"]) and "result.json" in verified
    if not info["complete"]:
        info["reason"] = "A figure or result statistics field is unavailable"
    if not info["complete"] or required and visual["issues"]:
        check(record["status"] == "partial", "An unverified release was marked complete")
    return finish()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Recheck a published analysis against the original input tables.")
    parser.add_argument("--inbox", type=Path, default=Path("/input"))
    parser.add_argument("--bench", type=Path, default=Path("/app/work"))
    parser.add_argument("--release", type=Path, default=Path("/app/output"))
    parser.add_argument("--plan", help="Same supplemental JSON as the original analysis, if any")
    args = parser.parse_args()
    try:
        source = delivery.safe(args.inbox)
        before = snapshot(source)
        case = settings(read(attachment(source, "case.json")), delivery.safe(args.bench), args.plan)
        from analysis_plan import evidence as bundle
        with bundle(case, args.bench, args.release) as stage:
            evidence = audit(case, source, stage)
            check(before == snapshot(source), "Inputs changed during verification")
            check(evidence == read(stage / "numeric_check.json"), "Stored numeric check differs")
            result = read(stage / "result.json")
            delivery.verify_receipt(result, "batch-analysis-desk", case, before,
                                    delivery.safe(args.release), delivery.safe(args.bench) / "evidence")
    except (KeyError, ValueError, ImportError, OSError, csv.Error) as exc:
        parser.error(str(exc))
    print(json.dumps(evidence, indent=2))
    sys.exit(0 if evidence["complete"] and result.get("contract_valid") and result.get("status") == "completed" else 2)
