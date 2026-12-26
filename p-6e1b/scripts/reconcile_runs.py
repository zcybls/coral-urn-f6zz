import sys; sys.dont_write_bytecode = True

from decimal import Context, Decimal, InvalidOperation, ROUND_HALF_EVEN, localcontext
import re

import csv
import html
import io

try:
    from desk_case import check, checkpoint, entry, plate_required, put, reconcile, stage_artifacts
    from estimate_plate import render
    from verify_release import audit
except ImportError as exc:
    raise ImportError("Keep all analysis scripts together in the scripts directory") from exc


def _observation(row):
    if not isinstance(row, dict):
        raise ValueError("Each accepted observation must be an object")
    for field in ("id", "group", "value"):
        value = row.get(field)
        if not isinstance(value, str) or not value or not value.isprintable() or value != value.strip():
            raise ValueError("An accepted observation needs a clean " + field)
    spelling = row["value"]
    if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", spelling):
        raise ValueError("A measurement must be a decimal number")
    try:
        value = Decimal(spelling)
    except InvalidOperation as exc:
        raise ValueError("Invalid decimal measurement") from exc
    if value.is_zero():
        return Decimal(0)
    if len(value.as_tuple().digits) > 24 or not -12 <= value.adjusted() <= 12:
        raise ValueError("Measurement exceeds the supported decimal range or precision")
    return value


def _quartile(sorted_values, quarter):
    """Type 7 quantile with p equal to one, two or three quarters."""
    left, steps = divmod((len(sorted_values) - 1) * quarter, 4)
    low = sorted_values[left]
    if steps == 0:
        return low
    return low + (sorted_values[left + 1] - low) * steps / 4


def _row(group, analysis, values, quantum):
    def fixed(number):
        rounded = number.quantize(quantum, rounding=ROUND_HALF_EVEN)
        return format(abs(rounded) if rounded.is_zero() else rounded, "f")

    n = len(values)
    total = sum(values, Decimal(0))
    sd = None
    if n > 1:
        # The numerator stays exact through the subtraction, including near-equal values.
        squares = sum((x * x for x in values), Decimal(0))
        variance = (n * squares - total * total) / (n * (n - 1))
        sd = fixed(variance.sqrt())
    return {"group": group, "analysis": analysis, "n": n, "mean": fixed(total / n),
            "median": fixed(_quartile(values, 2)), "sd": sd}


def summarize(accepted, places=3):
    """Keep all QC-passing records in the primary estimates and flag sensitivity omissions."""
    if type(places) is not int or not 0 <= places <= 6:
        raise ValueError("Specify an integer from zero through six for decimal places")
    if not isinstance(accepted, list) or not accepted:
        raise ValueError("At least one accepted observation is required")
    by_group, identifiers = {}, set()
    for row in accepted:
        measurement = _observation(row)
        if row["id"] in identifiers:
            raise ValueError("Accepted identifiers must be unique across groups")
        identifiers.add(row["id"])
        by_group.setdefault(row["group"], []).append((measurement, row["id"], row["value"]))
    rows, flags = [], []
    # The allowed data span at most 48 decimal positions. Reserve space for
    # squares, two factors of n, and guard digits for the final square root.
    with localcontext(Context(prec=144 + 4 * len(str(len(accepted))), rounding=ROUND_HALF_EVEN)):
        quantum = Decimal(1).scaleb(-places)
        for group, samples in sorted(by_group.items()):
            samples.sort()
            primary = [x for x, _, _ in samples]
            rows.append(_row(group, "primary", primary, quantum))
            retained = primary
            if len(samples) >= 4:
                q1, q3 = _quartile(primary, 1), _quartile(primary, 3)
                distance = (q3 - q1) * 3 / 2
                retained = []
                for x, identifier, spelling in samples:
                    if q1 - distance <= x <= q3 + distance:
                        retained.append(x)
                    else:
                        flags.append({"group": group, "id": identifier, "value": spelling})
            rows.append(_row(group, "sensitivity", retained, quantum))
    flags.sort(key=lambda item: (item["group"], item["id"]))
    return {"rows": rows, "flags": flags}


def text_label(value):
    check(isinstance(value, str) and value.strip() and value.isprintable(),
          "Specify a single-line measurement name and unit")
    return value.strip()


def markdown(text):
    escape = html.escape(text, quote=False)
    return "".join("&#%d;" % ord(ch) if ch in "\\|*_[\x60]~" else ch for ch in escape)


def write_table(stage, rows):
    buffer = io.StringIO(newline="")
    table = csv.DictWriter(buffer, fieldnames=["group", "analysis", "n", "mean", "median", "sd"],
                           lineterminator="\n")
    table.writeheader()
    table.writerows(rows)
    put(stage / "estimates.csv", buffer.getvalue())


def narrative(measure, unit, registry, estimates, places, figure):
    counts = registry["counts"]
    mode = "the intersection of matching source IDs" if figure["paired"] else "one source"
    lines = [
        "# " + markdown(measure) + " (" + markdown(unit) + ")", "",
        f'From {mode}, {counts["accepted_ids"]} unique IDs passed reconciliation and QC. '
        f'Intake excluded {len(registry["excluded"])} entries.',
        "", "## Estimates by group", "",
        "Primary estimates use all accepted observations. Sensitivity estimates omit only the "
        "observations outside the prespecified group fences.",
        "", "| Group | Analysis | N | Mean | Median | Sample SD |", "|---|---|---:|---:|---:|---:|"
    ]
    for row in estimates["rows"]:
        fields = [markdown(row["group"]), row["analysis"], str(row["n"]),
                  row["mean"], row["median"], row["sd"] or "—"]
        lines.append("| " + " | ".join(fields) + " |")
    lines.extend([
        "", "Sample SD uses n − 1. A dash marks an undefined SD for one observation.",
        f"Estimates use {places} decimal places with ties rounded to even.",
        "", "## Sensitivity check", "",
        "For groups with at least four accepted IDs, the lower and upper fences are Q1 − 1.5 × IQR "
        "and Q3 + 1.5 × IQR. Quartiles use linear interpolation at index (n − 1)p. "
        "Values on a fence remain in both estimates. Smaller groups retain every observation.",
        "", f'Sensitivity omissions total {len(estimates["flags"])}. '
        "The [run ledger](run_ledger.json) records each affected ID, group and reading.",
        "", "These descriptive comparisons do not establish causation or independent replication.",
        "", "## Figure", ""
    ])
    if figure["rendered"]:
        lines.append("![Paired mean positions and group estimates](comparison.png)")
        if figure["issues"]:
            lines.extend(["", "Check the visual review findings before using this figure."])
    else:
        lines.append("No verified figure is available. Review the visual inspection record.")
    lines.extend(["", "See [the exclusions](exclusions.json) for unmatched IDs and QC decisions.", ""])
    return "\n".join(lines)


def analyze(job, incoming, stage):
    from analysis_plan import check_measure, ledger_note, report_links
    measure = text_label(job.get("measure", job["columns"]["value"]))
    unit = text_label(job.get("unit"))
    places = job.get("places", 3)
    check(type(places) is int and 0 <= places <= 6, "Use zero to six decimal places")
    registry = reconcile(job, incoming)
    checkpoint(stage, 2, registry)
    accepted = registry["accepted"]
    warnings = []
    check_measure(job, {}, "Summary", job["columns"]["value"],
                  (float(row["value"]) for row in accepted), warnings)
    estimates = summarize(accepted, places) if accepted else {"rows": [], "flags": []}
    checkpoint(stage, 3, estimates)
    paired = "database" in job and "csv" in job
    exclusions = [dict(item, scope="intake") for item in registry["excluded"]]
    exclusions.extend(dict(item, scope="sensitivity", reason="outside_group_fences")
                      for item in estimates["flags"])
    put(stage / "exclusions.json", exclusions)
    ledger = dict(accepted=accepted, counts=registry["counts"], sensitivity_omissions=estimates["flags"])
    put(stage / "run_ledger.json", ledger)
    facts = dict(measure=measure, unit=unit, places=places, counts=registry["counts"],
                 n=len(accepted), statistics=estimates["rows"], sensitivity_omissions=estimates["flags"],
                 exclusions="exclusions.json", ledger="run_ledger.json",
                 intake="mirrored" if paired else ("csv" if "csv" in job else "database"))
    if not accepted:
        checkpoint(stage, 4, stage_artifacts(stage))
        return facts, ["No eligible observations remain. Inspect exclusions.json"]
    write_table(stage, estimates["rows"])
    try:
        visual = render(estimates["rows"], measure, unit, stage)
        visual["rendered"] = True
        facts.update(figure="comparison.png", vector="comparison.svg")
    except (ImportError, ValueError) as exc:
        visual = dict(rendered=False, issues=[str(exc)], attempts=[], chosen=None)
        for name in ("comparison.png", "comparison.svg"):
            (stage / name).unlink(missing_ok=True)
    visual["paired"] = paired
    put(stage / "visual_check.json", visual)
    report = narrative(measure, unit, registry, estimates, places, visual)
    note = ledger_note(job, incoming, registry["counts"], estimates["rows"])
    if note:
        report += "\n## Study notes\n\n" + note + "\n"
    put(stage / "report.md", report_links(job, report))
    checkpoint(stage, 4, stage_artifacts(stage))
    facts.update(table="estimates.csv", report="report.md", visual_check="visual_check.json")
    required = plate_required(job)
    facts["warnings"] = warnings + ([] if required else visual["issues"])
    return facts, visual["issues"].copy() if required else []


if __name__ == "__main__":
    sys.exit(entry(analyze, audit, summarize))
