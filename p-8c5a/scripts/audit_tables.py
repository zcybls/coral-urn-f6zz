import sys; sys.dont_write_bytecode = True

from collections import Counter, defaultdict
import csv
from datetime import date
import io
import re


def date_fields(spec):
    names = spec.get("date_columns", spec.get("date_column", spec.get("date", [])))
    if isinstance(names, str):
        names = [names]
    if not isinstance(names, list) or not all(isinstance(n, str) and n for n in names):
        raise ValueError("Map dates to one column or a list of columns")
    return names


def normalize_date(raw):
    """Normalize only when a complete calendar date has exactly one interpretation."""
    token = raw.strip()
    if not token:
        return raw, None
    candidates = []
    year_first = re.fullmatch(r"([0-9]{4})([-/.])([0-9]{1,2})\2([0-9]{1,2})", token)
    year_last = re.fullmatch(r"([0-9]{1,2})([-/.])([0-9]{1,2})\2([0-9]{4})", token)
    if year_first:
        candidates = [(year_first[1], year_first[3], year_first[4])]
    elif year_last:
        candidates = [(year_last[4], year_last[3], year_last[1]), (year_last[4], year_last[1], year_last[3])]
    possibilities = set()
    for parts in candidates:
        try:
            possibilities.add(date(*map(int, parts)).isoformat())
        except ValueError:
            continue
    if len(possibilities) == 1:
        return possibilities.pop(), None
    reason = "Ambiguous" if possibilities or re.fullmatch(r"\d{1,2}/\d{1,2}", token) else "Unresolved"
    return raw, reason + " date preserved verbatim"


def _csv(header, values):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n", quoting=csv.QUOTE_ALL)
    writer.writerow(header)
    writer.writerows(values)
    return stream.getvalue()


def audit_tables(sheet, parts, changes):
    """Export both the local record position and the combined row position."""
    by_position = defaultdict(list)
    for index, change in enumerate(changes):
        by_position[(change["row"], change["column"])].append(index)
    counts = defaultdict(Counter)
    records = {}
    for bucket in ("accepted", "duplicates", "quarantine"):
        for item in parts[bucket]:
            records[item["row"], item["column"]] = bucket, item
            counts[item["row"]][bucket] += 1
    rows, cells = [], []
    headers = sheet["headers"]
    for row, (fields, (source, local)) in enumerate(zip(sheet["rows"], sheet["locations"]), 1):
        count = counts[row]
        rows.append((source, local, row, len(fields), count["accepted"], count["duplicates"],
                     count["quarantine"], "summary" if not count else ", ".join(sorted(count))))
        for column in range(1, max(len(headers), len(fields)) + 1):
            name = headers[column - 1] if column <= len(headers) else ""
            bucket, item = records.get((row, name), ("source", {}))
            indices = by_position[row, column]
            raw = fields[column - 1] if column <= len(fields) else None
            original = changes[indices[0]]["before"] if indices else raw
            normalized = raw
            for index in indices:
                if isinstance(changes[index]["after"], str):
                    normalized = changes[index]["after"]
            flags = [item[k] for k in ("reason", "detail", "range_flag", "zero_policy") if k in item]
            if name in parts.get("date_warnings", {}).get(row, {}):
                flags.append(parts["date_warnings"][row][name])
            cells.append((source, local, row, column, name, original, normalized, bucket,
                          item.get("quality_state"), item.get("value"), item.get("unit"),
                          item.get("uncertainty"), item.get("censor_direction"), item.get("value_bound"),
                          item.get("kept_source"), item.get("kept_source_row"), " | ".join(flags),
                          " ".join(str(n) for n in indices)))
    return {
        "row_lineage.csv": _csv(("source", "source_row", "row", "source_width", "accepted", "duplicates",
                                "quarantine", "disposition"), rows),
        "cell_audit.csv": _csv(("source", "source_row", "row", "column", "header", "original", "normalized",
                               "disposition", "quality_state", "value", "unit", "uncertainty", "censor_direction",
                               "value_bound", "kept_source", "kept_source_row", "flags", "repair_indices"), cells)
    }


def review_notes(parts, profile, geometry=None):
    notes = [source["source"] + " — " + w for source in profile["inputs"] for w in source["warnings"]]
    if geometry is not None:
        notes.extend(geometry["issues"])
        raster = geometry["attempts"][geometry["chosen"]]["raster"]
        if raster["method"] == "geometry":
            notes.append(raster["reason"] + ". Verified vector counts and coordinates.")
    notes.extend(parts.get("warnings", []))
    return notes


def _escape(value):
    return str(value).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace(
        "|", r"\|").replace("\r", " ").replace("\n", " ")


def quality_report(case_id, spec, profile, balance, notes):
    lines = ["# Scientific table quality report", "", f"Case {_escape(case_id)} contains "
             f"{balance['source_rows']} source rows from {len(profile['inputs'])} input tables. "]
    if balance["layout"] == "aggregate":
        lines[-1] += "The source reports summaries. No individual observations were inferred."
    else:
        n = balance["disposition"]
        lines[-1] += (f"Of {balance['source_cells']} mapped cells, {n['accepted']} were retained, "
                      f"{n['duplicates']} were recorded as duplicates and {n['quarantine']} were held for review.")
        lines += ["", "## Measurement accounting", "",
                  f"The {_escape(spec.get('duplicate_strategy', 'exact'))} policy compares batch, identifier "
                  "and analyte. Held values contribute nothing to the checksums. "
                  f"The accepted measurements include {balance['measured_zeros']} true zeros. "
                  "Missing and censored values were left empty.", "",
                  "| Recorded state | Accepted cells |", "|---|---:|"]
        lines.extend(f"| {_escape(key)} | {value} |" for key, value in balance["states"].items())
        lines += ["", "## Decimal checksums", "",
                  "Each sum covers measured values in one target unit. These are accounting totals, "
                  "not estimates of a population parameter.", "",
                  "| Batch | Analyte | Unit | Count | Sum |", "|---|---|---|---:|---:|"]
        for item in balance["decimal_checksums"]:
            lines.append("| " + " | ".join(_escape(item[k]) for k in
                                            ("batch", "analyte", "unit", "count", "checksum")) + " |")
        if not balance["decimal_checksums"]:
            lines.append("| No measured values | | | 0 | |")
    lines += ["", "## Source checks", "", "| Source | Decoder | Rows | Irregular rows |", "|---|---|---:|---:|"]
    lines.extend(f"| {_escape(item['source'])} | {_escape(item['encoding'])} | {item['row_count']} | "
                 f"{len(item['malformed_rows'])} |" for item in profile["inputs"])
    lines += ["", "## Warnings", ""]
    lines.extend(("- " + _escape(note) for note in notes) if notes else ["No review flags were raised."])
    lines += ["", "## Audit trail and limits", "",
              "Follow the source name and local record number in row_lineage.csv to cell_audit.csv. "
              "Repair indices refer to repairs.json, starting at zero. The audit preserves raw spellings "
              "and records units separately. Verify disputed source entries against the codebook before analysis.",
              "", "Run reproduce.py against the same input tree in the chosen output directory. "
              "The replay checks original bytes and applies the recorded mapping without a network connection."]
    return "\n".join(lines) + "\n"
