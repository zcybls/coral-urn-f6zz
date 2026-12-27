import sys; sys.dont_write_bytecode = True

from collections import Counter, defaultdict
import csv
from datetime import date
from decimal import Decimal
from fractions import Fraction
import io
import re

try:
    from repair_cells import _canonical_unit, _exact_fraction_or_none
except ImportError:
    def _canonical_unit(label):
        return (label or "").strip()

    def _exact_fraction_or_none(value):
        if value is None or value == "":
            return None
        if isinstance(value, str) and "/" in value:
            a, b = value.split("/", 1)
            return Fraction(int(a), int(b))
        return Fraction(Decimal(str(value)))


_MONTH_NAMES = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}


def date_fields(spec):
    names = spec.get("date_columns", spec.get("date_column", spec.get("date", [])))
    if isinstance(names, str):
        names = [names]
    if not isinstance(names, list) or not all(isinstance(n, str) and n for n in names):
        raise ValueError("Map dates to one column or a list of columns")
    return names


def normalize_date(raw):
    """Normalize only when a complete calendar date (or timestamp) has exactly one interpretation."""
    token = raw.strip()
    if not token:
        return raw, None

    # Optional ISO time + timezone tail, e.g. "2026-03-25 14:30+08:00" or "2026/03/25T14:30:00Z"
    ts_match = re.fullmatch(
        r"(\d{4})([-/.])(\d{1,2})\2(\d{1,2})[ T](\d{2}:\d{2}(?::\d{2})?)(Z|[+-]\d{2}:?\d{2})?",
        token,
    )
    if ts_match:
        try:
            iso_d = date(int(ts_match[1]), int(ts_match[3]), int(ts_match[4])).isoformat()
            h, m, *sec = (int(p) for p in ts_match[5].split(":"))
            if not (0 <= h <= 23 and 0 <= m <= 59 and (not sec or 0 <= sec[0] <= 59)):
                raise ValueError("Invalid clock time")
            tz = ts_match[6] or ""
            if tz and tz != "Z" and ":" not in tz:
                tz = tz[:3] + ":" + tz[3:]
            return f"{iso_d}T{ts_match[5]}{tz}", None
        except ValueError:
            return raw, "Unresolved date preserved verbatim"

    # Unambiguous named month formats: "25-Mar-2026", "25 Mar 2026", "Mar 25, 2026"
    dmy_word = re.fullmatch(r"(\d{1,2})[\s\-/]([A-Za-z]+)[\s\-,/]+(\d{4})", token)
    mdy_word = re.fullmatch(r"([A-Za-z]+)\s+(\d{1,2}),?\s+(\d{4})", token)
    if dmy_word and dmy_word[2].casefold() in _MONTH_NAMES:
        try:
            return date(int(dmy_word[3]), _MONTH_NAMES[dmy_word[2].casefold()], int(dmy_word[1])).isoformat(), None
        except ValueError:
            return raw, "Unresolved date preserved verbatim"
    if mdy_word and mdy_word[1].casefold() in _MONTH_NAMES:
        try:
            return date(int(mdy_word[3]), _MONTH_NAMES[mdy_word[1].casefold()], int(mdy_word[2])).isoformat(), None
        except ValueError:
            return raw, "Unresolved date preserved verbatim"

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


def _percentile_exact(sorted_vals, p_num, p_den):
    """Exact linear-interpolation percentile on sorted Fraction values."""
    n = len(sorted_vals)
    pos = Fraction((n - 1) * p_num, p_den)
    lo = int(pos)
    hi = min(lo + 1, n - 1)
    frac = pos - lo
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * frac


def _fmt_frac(val):
    return f"{float(val):.6g}"


def apply_distribution_flags(records, spec):
    """Non-destructive IQR or MAD statistical outlier diagnostics on valid scalar measurements."""
    methods = {}
    default_method = spec.get("outlier_method")
    if "measurements" in spec:
        for col, binding in spec["measurements"].items():
            m = binding.get("outlier_method", default_method)
            if m:
                methods[binding["name"]] = m
    else:
        for name, m in spec.get("outlier_methods", {}).items():
            if m:
                methods[name] = m
        if default_method:
            for r in records:
                if r.get("analyte") and r["analyte"] not in methods:
                    methods[r["analyte"]] = default_method

    if not methods:
        return {}, []

    by_analyte = defaultdict(list)
    for rec in records:
        name = rec.get("analyte")
        if name not in methods:
            continue
        if rec.get("quality_state") != "measured" or rec.get("range_flag") or rec.get("reason"):
            continue
        ev = rec.get("exact_value") if rec.get("exact_value") is not None else rec.get("value")
        if ev is None:
            continue
        by_analyte[name].append((_exact_fraction_or_none(ev), rec))

    diagnostics = {}
    warnings = []
    for name, method in sorted(methods.items()):
        if method not in ("iqr", "mad"):
            raise ValueError("outlier_method must be 'iqr' or 'mad'")
        pairs = by_analyte.get(name, [])
        n = len(pairs)
        if n < 5:
            diagnostics[name] = dict(method=method, n=n, evaluated=False, flagged=0,
                                     note="Requires at least 5 in-range scalar measurements")
            continue
        xs = sorted(val for val, _ in pairs)
        q1 = _percentile_exact(xs, 1, 4)
        med = _percentile_exact(xs, 1, 2)
        q3 = _percentile_exact(xs, 3, 4)
        iqr = q3 - q1
        flagged = 0
        if method == "iqr":
            if iqr > 0:
                lo_fence = q1 - Fraction(3, 2) * iqr
                hi_fence = q3 + Fraction(3, 2) * iqr
                for val, rec in pairs:
                    if val < lo_fence or val > hi_fence:
                        rec["stat_outlier_flag"] = "iqr_outlier"
                        flagged += 1
                        warnings.append(
                            f"Row {rec['row']}, {rec['column']}. Statistical outlier ({method}: "
                            f"value {rec['value']} outside [{_fmt_frac(lo_fence)}, {_fmt_frac(hi_fence)}]). Retained."
                        )
            diagnostics[name] = dict(method="iqr", n=n, evaluated=iqr > 0, flagged=flagged,
                                     median=_fmt_frac(med), iqr=_fmt_frac(iqr),
                                     min=_fmt_frac(xs[0]), max=_fmt_frac(xs[-1]))
        else:
            devs = sorted(abs(x - med) for x in xs)
            mad = _percentile_exact(devs, 1, 2)
            if mad > 0:
                # Modified z-score threshold 3.5 -> |x - med| > 3.5 * MAD / 0.67449
                limit = Fraction(35, 10) * mad / Fraction(67449, 100000)
                for val, rec in pairs:
                    if abs(val - med) > limit:
                        rec["stat_outlier_flag"] = "mad_outlier"
                        flagged += 1
                        warnings.append(
                            f"Row {rec['row']}, {rec['column']}. Statistical outlier ({method}: "
                            f"value {rec['value']} exceeds 3.5*MAD from median {_fmt_frac(med)}). Retained."
                        )
            diagnostics[name] = dict(method="mad", n=n, evaluated=mad > 0, flagged=flagged,
                                     median=_fmt_frac(med), mad=_fmt_frac(mad), iqr=_fmt_frac(iqr),
                                     min=_fmt_frac(xs[0]), max=_fmt_frac(xs[-1]))
    return diagnostics, warnings


METRIC_COLUMNS = (
    "observations", "measured", "true_zero", "blank", "invalid_sentinel",
    "not_detected", "left_censored", "right_censored", "interval",
    "range_outliers", "stat_outliers", "unit_converted", "unit_conflicts",
    "duplicates", "conflicts", "quarantined",
)


def channel_metrics(parts, spec):
    """Independently compute per-analyte counts and rates with explicit observation denominators."""
    ordered_names = []
    if "measurements" in spec:
        ordered_names = [b["name"] for b in spec["measurements"].values()]
    elif "units" in spec:
        ordered_names = list(spec["units"])
    summary = {name: dict.fromkeys(METRIC_COLUMNS, 0) for name in ordered_names}

    for bucket in ("accepted", "duplicates", "quarantine"):
        for rec in parts.get(bucket, []):
            name = rec.get("analyte") or "(unnamed)"
            if name not in summary:
                summary[name] = dict.fromkeys(METRIC_COLUMNS, 0)
            c = summary[name]
            c["observations"] += 1
            qs = rec.get("quality_state")
            if qs == "measured":
                c["measured"] += 1
                ev = rec.get("exact_value") if rec.get("exact_value") is not None else rec.get("value")
                if ev is not None and "/" not in str(ev) and Decimal(str(ev)) == 0:
                    c["true_zero"] += 1
            elif qs == "blank":
                c["blank"] += 1
            elif qs == "invalid_sentinel":
                c["invalid_sentinel"] += 1
            elif qs == "not_detected":
                c["not_detected"] += 1
            elif qs == "interval":
                c["interval"] += 1
            cd = rec.get("censor_direction")
            if cd == "<":
                c["left_censored"] += 1
            elif cd == ">":
                c["right_censored"] += 1
            if rec.get("range_flag") == "out_of_bounds":
                c["range_outliers"] += 1
            if rec.get("stat_outlier_flag"):
                c["stat_outliers"] += 1
            if (rec.get("conversion_exact") is not None and rec.get("source_unit")
                    and rec.get("unit") and _canonical_unit(rec["source_unit"]) != _canonical_unit(rec["unit"])):
                c["unit_converted"] += 1
            if rec.get("reason") == "unit_conflict" or rec.get("error_code") == "unit_conflict":
                c["unit_conflicts"] += 1
            if bucket == "duplicates":
                c["duplicates"] += 1
            if rec.get("reason") == "key_conflict" or rec.get("row_disposition") == "conflict":
                c["conflicts"] += 1
            if bucket == "quarantine":
                c["quarantined"] += 1

    for c in summary.values():
        denom = c["observations"]
        c["rates"] = {k: round(c[k] / denom, 6) if denom else None for k in METRIC_COLUMNS[1:]}
    return summary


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
    summary_index = {r["row"]: r for r in parts.get("summary_rows", [])}
    is_summary = parts.get("layout") == "summary_table"

    rows, cells = [], []
    headers = sheet["headers"]
    for row, (fields, (source, local)) in enumerate(zip(sheet["rows"], sheet["locations"]), 1):
        count = counts[row]
        base_row = [source, local, row, len(fields), count["accepted"], count["duplicates"],
                    count["quarantine"], "summary" if not count else ", ".join(sorted(count))]
        if is_summary:
            sr = summary_index.get(row, {})
            base_row.extend([sr.get("row_disposition", ""), sr.get("cleaned_row", ""),
                             sr.get("kept_source", ""), sr.get("kept_source_row", "")])
        rows.append(tuple(base_row))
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
            flags = [item[k] for k in ("reason", "error_code", "detail", "range_flag", "stat_outlier_flag", "zero_policy") if k in item]
            if name in parts.get("date_warnings", {}).get(row, {}):
                flags.append(parts["date_warnings"][row][name])
            cells.append((
                source, local, row, column, name, original, normalized, bucket,
                item.get("quality_state"), item.get("value"), item.get("unit"),
                item.get("uncertainty"), item.get("censor_direction"), item.get("value_bound"),
                item.get("kept_source"), item.get("kept_source_row"), " | ".join(flags),
                " ".join(str(n) for n in indices),
                item.get("exact_value"), item.get("exact_bound"),
                item.get("conversion_exact"), item.get("display_rounded"),
                item.get("recoverable_from_display"),
            ))
    row_hdr = ("source", "source_row", "row", "source_width", "accepted", "duplicates",
               "quarantine", "disposition")
    if is_summary:
        row_hdr = row_hdr + ("summary_disposition", "cleaned_row", "kept_source", "kept_source_row")
    cell_hdr = ("source", "source_row", "row", "column", "header", "original", "normalized",
                "disposition", "quality_state", "value", "unit", "uncertainty", "censor_direction",
                "value_bound", "kept_source", "kept_source_row", "flags", "repair_indices",
                "exact_value", "exact_bound", "conversion_exact", "display_rounded",
                "recoverable_from_display")
    tables = {
        "row_lineage.csv": _csv(row_hdr, rows),
        "cell_audit.csv": _csv(cell_hdr, cells),
    }
    skipped = sheet.get("skipped_records", [])
    if skipped:
        tables["skipped_records.csv"] = _csv(
            ("source", "sheet_or_table", "raw_line", "reason", "raw_content"),
            [(s.get("source", ""), s.get("sheet_or_table", ""), s["raw_line"], s["reason"], s["raw_content"])
             for s in skipped],
        )
    return tables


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


def _metric_table_lines(metrics):
    if not metrics:
        return []
    lines = [
        "", "## Per-analyte quality breakdown", "",
        "Denominator for every rate is all incoming observations of that analyte prior to deduplication or quarantine. "
        "Categories can overlap (e.g., an out-of-range value is also counted under measured). A dash marks an empty denominator.",
    ]
    part_a = ("measured", "true_zero", "blank", "invalid_sentinel", "not_detected", "left_censored", "right_censored")
    part_b = ("interval", "range_outliers", "stat_outliers", "unit_converted", "unit_conflicts", "duplicates", "conflicts", "quarantined")
    titles = {
        "measured": "Measured", "true_zero": "True zero", "blank": "Blank", "invalid_sentinel": "Sentinel",
        "not_detected": "ND", "left_censored": "Left (<,≤)", "right_censored": "Right (>,≥)",
        "interval": "Interval", "range_outliers": "Range flag", "stat_outliers": "Stat flag",
        "unit_converted": "Converted", "unit_conflicts": "Unit conflict", "duplicates": "Duplicates",
        "conflicts": "Conflicts", "quarantined": "Quarantined",
    }
    for group in (part_a, part_b):
        lines.extend([
            "",
            "| Analyte | N | " + " | ".join(titles[k] for k in group) + " |",
            "|---|---:|" + "---:|" * len(group),
        ])
        for name, bucket in metrics.items():
            row_cells = [_escape(name), str(bucket["observations"])]
            for k in group:
                rate = bucket["rates"][k]
                row_cells.append(f"{bucket[k]} ({rate:.1%})" if rate is not None else "0 (—)")
            lines.append("| " + " | ".join(row_cells) + " |")
    return lines


def quality_report(case_id, spec, profile, balance, notes, *, unit_conflicts=(),
                   skipped_records=(), cross_checks=(), table_reports=None):
    if table_reports is not None:
        lines = [
            "# Scientific table quality report (multi-table)", "",
            f"Case {_escape(case_id)} reconciled {len(table_reports)} heterogeneous source tables.", "",
            "| Table | Layout | Source rows | Cleaned output | Duplicates | Conflicts | Quarantined |",
            "|---|---|---:|---|---:|---:|---:|",
        ]
        for tid, info in table_reports.items():
            bal = info["balance"]
            if "row_accounting" in bal:
                ra = bal["row_accounting"]
                lines.append(
                    f"| {_escape(tid)} | {_escape(bal['layout'])} | {ra['raw_rows']} | "
                    f"{_escape(info['output'])} ({ra['cleaned_rows']} rows) | "
                    f"{ra['duplicate_rows']} | {ra['conflict_rows']} | {ra['quarantined_rows']} |"
                )
            else:
                disp = bal.get("disposition", {"duplicates": 0, "quarantine": 0})
                lines.append(
                    f"| {_escape(tid)} | {_escape(bal['layout'])} | {bal['source_rows']} | "
                    f"{_escape(info['output'])} | {disp.get('duplicates', 0)} | "
                    f"{bal.get('conflict_keys', 0)} | {disp.get('quarantine', 0)} |"
                )
        for tid, info in table_reports.items():
            lines.extend(["", f"## Table: {_escape(tid)}", ""])
            bal = info["balance"]
            if "row_accounting" in bal:
                ra = bal["row_accounting"]
                lines.append(
                    f"Row conservation: {ra['raw_rows']} raw rows = {ra['cleaned_rows']} delivered "
                    f"(including {ra['conflict_rows']} retained conflict rows) + {ra['duplicate_rows']} merged duplicates "
                    f"+ {ra['quarantined_rows']} quarantined rows. Granularity preserved (`expanded=false`)."
                )
            if bal.get("channel_metrics"):
                lines.extend(_metric_table_lines(bal["channel_metrics"]))
        if cross_checks:
            lines.extend([
                "", "## Cross-table key reconciliation", "",
                "| Left table | Right table | Keys | Shared | Left only | Right only | Left coverage | Right coverage |",
                "|---|---|---|---:|---:|---:|---:|---:|",
            ])
            for chk in cross_checks:
                lines.append(
                    f"| {_escape(chk['left'])} | {_escape(chk['right'])} | {_escape(', '.join(chk['keys']))} | "
                    f"{chk['shared_count']} | {chk['left_only_count']} | {chk['right_only_count']} | "
                    f"{chk['left_coverage']:.1%} | {chk['right_coverage']:.1%} |"
                )
        if unit_conflicts:
            lines.extend([
                "", "### Unit conflict review", "",
                "| Source | Row | Column | Embedded unit | Declared unit | Original text |",
                "|---|---:|---|---|---|---|",
            ])
            for uc in unit_conflicts:
                lines.append(
                    f"| {_escape(uc['source'])} | {uc['row']} | {_escape(uc['column'])} | "
                    f"{_escape(uc['inline_unit'])} | {_escape(uc['declared_unit'])} | {_escape(uc['raw'])} |"
                )
        lines += ["", "## Warnings", ""]
        lines.extend(("- " + _escape(note) for note in notes) if notes else ["No review flags were raised."])
        lines += [
            "", "## Downstream analysis guidance", "",
            "Use measured values and true zeros for quantitative summaries. Keep censored limits separate from point estimates, "
            "resolve retained conflict rows before grouping, and never expand published summary rows into individual observations.",
            "", "Run reproduce.py against the same input tree in a separate output directory to verify byte-identical replay.",
        ]
        return "\n".join(lines) + "\n"

    lines = ["# Scientific table quality report", "", f"Case {_escape(case_id)} contains "
             f"{balance['source_rows']} source rows from {len(profile['inputs'])} input tables. "]
    if balance["layout"] == "aggregate":
        lines[-1] += "The source reports summaries. No individual observations were inferred."
    else:
        n = balance["disposition"]
        lines[-1] += (f"Of {balance['source_cells']} mapped cells, {n['accepted']} were retained, "
                      f"{n['duplicates']} were recorded as duplicates and {n['quarantine']} were held for review.")
        if balance["layout"] == "summary_table" and "row_accounting" in balance:
            ra = balance["row_accounting"]
            lines += [
                "", "## Published summary conservation", "",
                f"Published summary granularity preserved (`expanded=false`, no individual records inferred). "
                f"Disjoint row balance: **{ra['raw_rows']}** source rows = **{ra['cleaned_rows']}** delivered "
                f"(including {ra['conflict_rows']} retained conflict rows) + **{ra['duplicate_rows']}** equivalent duplicate merges "
                f"+ **{ra['quarantined_rows']}** quarantined rows.",
            ]
        lines += ["", "## Measurement accounting", "",
                  f"The {_escape(spec.get('duplicate_strategy', 'exact'))} policy compares unrounded exact values, "
                  "uncertainties, interval endpoints, censoring bounds and composite keys. "
                  "Held values contribute nothing to the checksums. "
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

    if balance.get("channel_metrics"):
        lines.extend(_metric_table_lines(balance["channel_metrics"]))

    if balance.get("distribution_diagnostics"):
        lines += [
            "", "## Statistical distribution diagnostics", "",
            "Non-destructive distribution flags computed on in-range scalar measurements (values retained verbatim).", "",
            "| Analyte | Method | N | Median | IQR | Range | Flagged |",
            "|---|---|---:|---:|---:|---|---:|",
        ]
        for name, diag in balance["distribution_diagnostics"].items():
            if not diag.get("evaluated"):
                lines.append(f"| {_escape(name)} | {_escape(diag['method'])} | {diag['n']} | — | — | — | 0 |")
            else:
                lines.append(
                    f"| {_escape(name)} | {_escape(diag['method'])} | {diag['n']} | "
                    f"{_escape(diag['median'])} | {_escape(diag['iqr'])} | "
                    f"[{_escape(diag['min'])}, {_escape(diag['max'])}] | {diag['flagged']} |"
                )

    if unit_conflicts:
        lines += [
            "", "### Unit conflict review", "",
            "| Source | Row | Column | Embedded unit | Declared unit | Original text |",
            "|---|---:|---|---|---|---|",
        ]
        for uc in unit_conflicts:
            lines.append(
                f"| {_escape(uc['source'])} | {uc['row']} | {_escape(uc['column'])} | "
                f"{_escape(uc['inline_unit'])} | {_escape(uc['declared_unit'])} | {_escape(uc['raw'])} |"
            )

    if skipped_records:
        rc = Counter(s["reason"] for s in skipped_records)
        lines += [
            "", "## Skipped structural records", "",
            f"Recorded {len(skipped_records)} skipped non-data rows in `skipped_records.csv`: "
            + ", ".join(f"{k}={v}" for k, v in sorted(rc.items())) + ".",
        ]

    lines += ["", "## Source checks", "", "| Source | Decoder | Rows | Irregular rows |", "|---|---|---:|---:|"]
    lines.extend(f"| {_escape(item['source'])} | {_escape(item['encoding'])} | {item['row_count']} | "
                 f"{len(item['malformed_rows'])} |" for item in profile["inputs"])
    lines += ["", "## Warnings", ""]
    lines.extend(("- " + _escape(note) for note in notes) if notes else ["No review flags were raised."])
    lines += ["", "## Audit trail and limits", "",
              "Follow the source name and local record number in row_lineage.csv to cell_audit.csv. "
              "Repair indices refer to repairs.json, starting at zero. The audit preserves raw spellings, "
              "unrounded exact values, and independent conversion_exact / display_rounded / recoverable_from_display flags. "
              "Verify disputed source entries against the codebook before analysis.",
              "", "## Downstream analysis guidance", "",
              "Use reviewed numeric measurements and true zeros for point statistics. Keep intervals as intervals and "
              "censoring limits as bounds (never substitute half-LOD or zero). Resolve retained conflict rows before plotting "
              "single-series summaries. Published summary rows cannot be expanded into synthetic individual samples.",
              "", "Run reproduce.py against the same input tree in the chosen output directory. "
              "The replay checks original bytes and applies the recorded mapping without a network connection."]
    return "\n".join(lines) + "\n"
