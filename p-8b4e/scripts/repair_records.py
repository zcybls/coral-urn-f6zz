import sys; sys.dont_write_bytecode = True

from collections import Counter, defaultdict
import argparse
import json
import re
from pathlib import Path
import csv
from decimal import Decimal, InvalidOperation

try:
    import delivery
    from repair_cells import (
        FIELDS, UnitConflictError, _canonical_unit, _norm_key_piece,
        check_release, fingerprint, read_cell, read_csv, reconcile, render, strips,
    )
    from repair_workspace import attachment, ensure, parse, publish, run_command, replay_script, inventory
    from audit_tables import (
        apply_distribution_flags, audit_tables, channel_metrics,
        date_fields, normalize_date, quality_report, review_notes,
    )
    from table_probe import decode_snapshot, decode_table, decode_workbook
except ImportError as exc:
    raise ImportError("Keep the culture table modules together") from exc


_METADATA_KEYS = {"note", "notes", "description", "rule_id", "comment", "source_note"}
_SOURCE_OPTION_KEYS = {
    "file", "delimiter", "encoding", "table", "sheet",
    "skip_preamble_rows", "skip_blank_rows", "skip_repeated_headers",
    "skip_footer_prefixes", "allow_replacement_char", "ragged_rows",
    "allow_cached_formulas",
}
_SUMMARY_LAYOUT_ALIASES = {"summary_table", "summary_clean", "wide_summary", "wide_preserved"}


def _name(value):
    return isinstance(value, str) and value and value.isprintable() and value == value.strip()


def _summary(headers):
    words = set()
    for heading in headers:
        words.update(re.findall(r"[a-z]+", heading.casefold()))
    central = words.intersection({"mean", "average", "median", "avg", "means", "medians"})
    counts = words.intersection({"n", "count", "counts", "replicates"})
    spread = words.intersection({"sd", "stdev", "std", "sem", "iqr", "variance"})
    joined = " ".join(headers)
    return bool(central or (counts and spread) or re.search(r"\u5747\u503c|\u5e73\u5747\u503c?|\u4e2d\u4f4d\u6570", joined)
                or ("\u6837\u672c\u91cf" in joined and re.search(r"\u6807\u51c6\u5dee|\u6807\u51c6\u8bef|\u56db\u5206\u4f4d", joined)))


def _validate_precision_and_units(rule):
    dec_keys = [k for k in ("decimal_places", "decimals") if k in rule]
    ensure(len(dec_keys) <= 1, "Specify at most one of decimal_places or decimals")
    has_dec = bool(dec_keys)
    has_sig = "significant_digits" in rule
    ensure(not (has_dec and has_sig), "Choose either decimal_places or significant_digits, not both")
    if has_dec:
        val = rule[dec_keys[0]]
        ensure(type(val) is int and 0 <= val <= 2000, "decimal_places must be an integer in [0, 2000]")
    if has_sig:
        val = rule["significant_digits"]
        ensure(type(val) is int and 1 <= val <= 2000, "significant_digits must be an integer in [1, 2000]")
    for bkey in ("allow_rounded_repeating", "allow_rounded_nonterminating", "scale_only", "dimensionless"):
        if bkey in rule:
            ensure(type(rule[bkey]) is bool, f"{bkey} must be boolean")
    if "outlier_method" in rule and rule["outlier_method"] is not None:
        ensure(rule["outlier_method"] in ("iqr", "mad"), "outlier_method must be 'iqr' or 'mad'")
    if "molar_mass" in rule or "mass" in rule:
        mm_val = rule.get("molar_mass", rule.get("mass"))
        try:
            mm_dec = Decimal(str(mm_val))
        except InvalidOperation as exc:
            raise ValueError("molar_mass must be numeric") from exc
        ensure(mm_dec.is_finite() and mm_dec > 0, "molar_mass must be a positive finite number")
    for ukey in ("unit_map", "conversions"):
        if ukey in rule:
            umap = rule[ukey]
            ensure(isinstance(umap, dict), f"{ukey} must map source unit names to conversion rules")
            for src, entry in umap.items():
                ensure(_name(src), "Unit map keys must be non-empty unit labels")
                params = entry if isinstance(entry, dict) else {"factor": entry, "offset": "0"}
                ensure("factor" in params and set(params) <= {"factor", "offset"},
                       "Custom conversion requires factor and optional offset")
                try:
                    fac = Decimal(str(params["factor"]))
                    off = Decimal(str(params.get("offset", "0")))
                except InvalidOperation as exc:
                    raise ValueError("Custom conversion factor and offset must be numeric") from exc
                ensure(fac.is_finite() and fac != 0 and off.is_finite(),
                       "Custom conversion factor must be non-zero finite")


def _route(spec, headers):
    if not isinstance(spec, dict):
        raise ValueError("A table mapping must be an object")
    raw_mode = spec.get("layout", "auto")
    if spec.get("clean_summary") is True and raw_mode == "auto":
        raw_mode = "summary_table"
    mode = "summary_table" if raw_mode in _SUMMARY_LAYOUT_ALIASES else raw_mode
    if mode not in ("auto", "aggregate", "long", "wide", "summary_table"):
        raise ValueError("Unknown assay layout")
    long = "analyte" in spec or "value" in spec or "units" in spec
    wide = "measurements" in spec
    if mode == "aggregate" or (mode in ("long", "wide") and _summary(headers)):
        return "aggregate", []
    if mode == "auto" and _summary(headers):
        if wide and not long:
            mode = "summary_table"
        else:
            return "aggregate", []

    if mode == "summary_table":
        ensure(wide and not long, "summary_table layout requires wide measurements mapping")
        layout = "summary_table"
    else:
        if long == wide:
            raise ValueError("Choose exactly one long or wide column mapping")
        layout = "long" if long else "wide"
        if mode not in (layout, "auto"):
            raise ValueError("The declared layout contradicts the mapped columns")

    if spec.get("decimal_mark", ".") not in (".", ","):
        raise ValueError("Choose a point or a comma as the decimal mark")

    if "key_columns" in spec:
        keys = spec["key_columns"]
        min_keys = 0 if layout == "summary_table" else 1
        ensure(isinstance(keys, list) and len(keys) >= min_keys and all(_name(k) for k in keys)
               and len(set(keys)) == len(keys),
               "key_columns must list distinct column names")
    elif layout == "summary_table" and "batch" not in spec and "id" not in spec:
        keys = []
    else:
        keys = [spec.get("batch"), spec.get("id")]
        ensure(all(_name(k) for k in keys) and len(set(keys)) == 2,
               "Map batch, id and all measurement fields to existing column names")

    dates = date_fields(spec)
    strategy = spec.get("duplicate_strategy", "exact")
    if strategy not in ("exact", "richest", "priority", "quarantine"):
        raise ValueError("Unknown duplicate_strategy")

    extra_role_cols = []
    if strategy == "priority":
        auth = spec.get("authority_column", spec.get("priority_column"))
        ensure(_name(auth), "priority strategy requires an authority_column")
        extra_role_cols.append(auth)
        order = spec.get("priority_order", [])
        ensure(isinstance(order, list) and len(set(map(str, order))) == len(order),
               "priority_order must list distinct authority values")
    if spec.get("dispersion_column"):
        ensure(_name(spec["dispersion_column"]), "dispersion_column must be a column name")
        extra_role_cols.append(spec["dispersion_column"])
    reject_rules = spec.get("reject_rules", {})
    ensure(isinstance(reject_rules, dict) and all(_name(k) and isinstance(v, list) for k, v in reject_rules.items()),
           "reject_rules must map column names to lists of rejected values")
    for rcol in reject_rules:
        ensure(rcol in headers, f"reject_rules column not found: {rcol}")

    bindings = spec.get("measurements", {})
    ensure(isinstance(bindings, dict), "Map measurement columns by name")
    for rule in [spec, *bindings.values()]:
        ensure(isinstance(rule, dict), "Use an object for each measurement binding")
        ensure(isinstance(rule.get("missing_codes", []), list), "missing_codes must be a list")
        ensure(isinstance(rule.get("allow_zero_as_missing", False), bool), "Use a Boolean zero policy")
        ensure(isinstance(rule.get("limits", {}), dict), "limits must map bound names to source values")
        ensure(isinstance(rule.get("ranges", {}), dict), "ranges must map analytes to pairs")
        _validate_precision_and_units(rule)
        ranges = list(rule.get("ranges", {}).values())
        if "range" in rule:
            ranges.append(rule["range"])
        for pair in ranges:
            ensure(isinstance(pair, list) and len(pair) == 2, "Each range needs a lower and an upper bound")
            try:
                low, high = (Decimal(str(v)) if v is not None else None for v in pair)
            except InvalidOperation as exc:
                raise ValueError("Range bounds must be numeric or null") from exc
            ensure(all(v is None or v.is_finite() for v in (low, high)) and
                   (low is None or high is None or low <= high), "Invalid range")
        lo_s = rule.get("floor", rule.get("physical_min"))
        hi_s = rule.get("ceiling", rule.get("physical_max"))
        if lo_s is not None and hi_s is not None:
            ensure(Decimal(str(lo_s)) <= Decimal(str(hi_s)), "Invalid floor/ceiling range")

    measure_cols = []
    unit_cols = []
    if layout == "long":
        measure_cols.extend([spec.get("analyte"), spec.get("value")])
        units = spec.get("units", {})
        if not isinstance(units, dict) or any(not _name(k) or (v != "" and not _name(v))
                                              for k, v in units.items()):
            raise ValueError("Use analyte names and exact unit strings in units")
        sources = spec.get("source_units", {})
        if not isinstance(sources, dict) or any(k not in units or not _name(v) for k, v in sources.items()):
            raise ValueError("Declare exact source units only for known analytes")
        if "unit_column" in spec:
            unit_cols.append(spec["unit_column"])
        channels = [(spec.get("value"), None, None)]
    else:
        if "unit_column" in spec or "source_units" in spec:
            raise ValueError("Define source_unit or unit_column on individual wide columns")
        columns = spec["measurements"]
        if not isinstance(columns, dict) or not columns:
            raise ValueError("Map at least one wide measurement column")
        measure_cols.extend(columns)
        channels = []
        for column, binding in columns.items():
            if not isinstance(binding, dict):
                raise ValueError("Every measurement column needs a rule object")
            analyte_name = binding.get("name", column if layout == "summary_table" else None)
            if not _name(analyte_name):
                raise ValueError("Every measurement column needs an analyte name")
            if layout == "summary_table" and "name" not in binding:
                binding["name"] = analyte_name
            unit = binding.get("unit", binding.get("target_unit", ""))
            if unit != "" and not _name(unit):
                raise ValueError("Use a unit string for each wide channel")
            if "unit_column" in binding and binding["unit_column"]:
                ensure(_name(binding["unit_column"]), "unit_column must be a column name")
                unit_cols.append(binding["unit_column"])
            channels.append((column, analyte_name, unit))
        if len({name for _, name, _ in channels}) != len(channels):
            raise ValueError("Wide columns cannot silently merge under the same analyte name")

    unique_unit_cols = list(dict.fromkeys(unit_cols))
    all_referenced = list(keys) + list(dates) + list(extra_role_cols) + list(measure_cols) + unique_unit_cols
    if not all(_name(key) and key in headers for key in all_referenced):
        raise ValueError("Map batch, id and all measurement fields to existing column names")

    # Keys, measurement columns, unit columns, and authority/dispersion columns must be pairwise disjoint;
    # date_columns are permitted to serve as part of key_columns (e.g. composite key [group, date]).
    disjoint_roles = list(keys) + list(extra_role_cols) + list(measure_cols) + unique_unit_cols
    if len(set(disjoint_roles)) != len(disjoint_roles):
        raise ValueError("Each source column may serve only one role")
    if set(dates) & (set(measure_cols) | set(unique_unit_cols)):
        raise ValueError("A date column cannot also be a measurement or unit column")
    if "key_columns" not in spec and set(dates) & set(keys):
        raise ValueError("Each source column may serve only one role")

    return layout, sorted(channels, key=lambda channel: headers.index(channel[0]))


def _key_text(row, column, fields, positions, changes):
    raw = fields.get(column, "")
    trimmed = raw.strip()
    if trimmed != raw:
        changes.append(dict(row=row, column=positions[column], reason="key_padding",
                            before=raw, after=trimmed))
    return trimmed


def _display(reading):
    state = reading["state"]
    if state == "measured":
        text = reading["value"]
        if reading["uncertainty"] is not None:
            text += " ± " + reading["uncertainty"]
        return text
    if state == "interval":
        return "[" + reading["lower"] + " ; " + reading["upper"] + "]"
    if state in ("below_limit", "above_limit"):
        op = reading.get("censor_operator") or reading["censor_direction"]
        return op + reading["limit"]
    if state == "sentinel":
        return reading["sentinel"]
    return "" if state == "blank" else state


def _representative(item):
    record, _ = item
    precision = sum(len(record[key].partition(".")[2]) for key in
                    ("exact_value", "exact_bound", "exact_uncertainty", "exact_lower", "exact_upper",
                     "value", "limit", "uncertainty", "lower", "upper")
                    if record.get(key) and "/" not in str(record.get(key)))
    raw = record["raw"]
    return (-precision, len(raw), raw, record.get("source", ""), record["row"])


def _rank(item, sheet, spec):
    record, _ = item
    raw = sheet["rows"][record["row"] - 1]
    strategy = spec.get("duplicate_strategy", "exact")
    if strategy == "exact":
        return _representative(item)
    authority = 0
    if strategy == "priority":
        field = spec.get("authority_column", spec.get("priority_column"))
        label = raw[sheet["headers"].index(field)].strip()
        order = list(map(str, spec.get("priority_order", [])))
        if order:
            ensure(label in order, "Authority missing from priority_order")
            authority = order.index(label)
        else:
            try:
                authority = Decimal(label).copy_negate()
            except InvalidOperation as exc:
                raise ValueError("Use numeric authority or declare priority_order") from exc
            ensure(authority.is_finite(), "Authority must be finite")
    # Break ties on the source contents before consulting any row coordinates.
    informative = {"measured": 4, "interval": 3, "censored": 2, "not_detected": 1}
    return (authority, -informative.get(record["quality_state"], 0),
            -sum(bool(value.strip()) for value in raw), -int(record["uncertainty"] is not None),
            _representative(item)[0], tuple(raw), record.get("source", ""), record["row"])


def _partition(groups, result, sheet, spec):
    strategy = spec.get("duplicate_strategy", "exact")
    for rows in groups.values():
        problems = any("reason" in record for record, _ in rows)
        disagreement = len({key for _, key in rows}) > 1
        if len(rows) > 1 and (problems or strategy == "quarantine" or (strategy == "exact" and disagreement)):
            for record, _ in rows:
                if "reason" in record:
                    record["cell_issue"] = record["reason"]
                record["reason"] = "key_conflict"
                result["quarantine"].append(record)
        elif problems:
            result["quarantine"].append(rows[0][0])
        else:
            if len(rows) > 1:
                rows.sort(key=lambda pair: _rank(pair, sheet, spec))
            first = rows[0][0]
            result["accepted"].append(first)
            for repeated, _ in rows[1:]:
                result["duplicates"].append(dict(repeated, reason=strategy if disagreement else "equivalent_reading",
                                                 kept_row=first["row"], kept_column=first["column"]))


def _is_missing_key_token(value, missing_codes):
    t = value.strip()
    if not t:
        return True
    up = t.upper()
    if up in ("NA", "N/A", "ND", "NULL", "NONE", "NAN", "-999", "<LOD", "<LOQ"):
        return True
    for code in missing_codes:
        s = str(code).strip()
        if s and s != "0" and t.casefold() == s.casefold():
            return True
    return False


def _reshape_summary_table(spec, sheet, channels):
    """Clean a published summary table while preserving whole-row granularity and exact keys."""
    headers, rows = sheet["headers"], sheet["rows"]
    positions = {name: i for i, name in enumerate(headers, 1)}
    date_columns = date_fields(spec)
    key_cols = (list(spec["key_columns"]) if "key_columns" in spec
                else [] if ("batch" not in spec and "id" not in spec)
                else [spec["batch"], spec["id"]])
    norm_keys = bool(spec.get("normalize_keys", False))
    ci_keys = bool(spec.get("case_insensitive_keys", False))
    reject_rules = spec.get("reject_rules", {})
    missing_codes = spec.get("missing_codes", ())
    corrupt_set = {tuple(pos) for pos in sheet.get("corrupt_cells", ())}

    mapped_cols = {col for col, _, _ in channels}
    paired_unit_cols = {b["unit_column"] for b in spec["measurements"].values() if b.get("unit_column")}
    key_col_set = set(key_cols)
    context_cols = [h for h in headers if h not in mapped_cols and h not in paired_unit_cols and h not in key_col_set]

    result = dict(layout="summary_table", observations=0, accepted=[], quarantine=[], duplicates=[],
                  repairs=[], warnings=[], date_warnings={}, summary_rows=[], unit_conflicts=[])
    changes = result["repairs"]
    grouped_rows = defaultdict(list)

    for row, values in enumerate(rows, 1):
        fields = dict(zip(headers, values))
        raw_src, raw_local = sheet["locations"][row - 1] if "locations" in sheet else ("", row)

        # Normalize mapped date columns first so dates participating in keys match cleanly.
        dates = {}
        for field in date_columns:
            original = fields.get(field, "")
            clean_date, warning = normalize_date(original)
            dates[field] = clean_date
            fields[field] = clean_date
            if warning:
                result["warnings"].append(f"Row {row}, {field}. {warning} ({original})")
                result["date_warnings"].setdefault(row, {})[field] = warning
            if clean_date != original:
                changes.append(dict(row=row, column=positions[field], reason="iso_date",
                                    before=original, after=clean_date))

        raw_key_vals = [_key_text(row, k, fields, positions, changes) for k in key_cols]
        if key_cols:
            group_key = tuple(_norm_key_piece(v, normalize_keys=norm_keys, case_insensitive=ci_keys) for v in raw_key_vals)
            batch_val = raw_key_vals[0] if len(raw_key_vals) >= 2 else ""
            id_val = raw_key_vals[1] if len(raw_key_vals) == 2 else " | ".join(raw_key_vals) if len(raw_key_vals) > 2 else raw_key_vals[0]
        else:
            group_key = ("__row__", str(row))
            batch_val = ""
            id_val = str(row)

        rejected_by = [col for col, bad in reject_rules.items() if fields.get(col, "").strip() in bad]
        bad_width = len(values) != len(headers)
        bad_key = bool(key_cols) and any(_is_missing_key_token(v, missing_codes) for v in raw_key_vals)
        row_quarantined = bad_width or bad_key or bool(rejected_by)
        row_q_reason = ("row_width" if bad_width else "invalid_key" if bad_key else
                        "qc_rejected:" + ",".join(rejected_by) if rejected_by else None)

        row_cells = []
        cell_sigs = []
        for column, name, unit in channels:
            result["observations"] += 1
            raw = fields.get(column, "")
            record = dict(
                batch=batch_val, id=id_val, composite_key=raw_key_vals,
                analyte=name, row=row, column=column, raw=raw,
                source=raw_src, source_row=raw_local,
            )
            if dates:
                record.update(date=next(iter(dates.values())), dates=dates)
            if (row, positions[column]) in corrupt_set or "\ufffd" in raw:
                record.update(reason="encoding_corrupt", detail="Cell contains U+FFFD replacement character")
                cell_sigs.append(("cell_error", column, "encoding_corrupt", raw, fields.get(spec["measurements"][column].get("unit_column", ""), "")))
                result["warnings"].append(f"Row {row}, {column}. Corrupted replacement character isolated.")
            else:
                try:
                    reading = read_cell(spec, fields, name, column, layout="summary_table")
                except UnitConflictError as exc:
                    record.update(reason="unit_conflict", error_code="unit_conflict",
                                  inline_unit=exc.inline_unit, declared_unit=exc.declared_unit,
                                  detail=str(exc))
                    result["unit_conflicts"].append(dict(
                        source=raw_src, row=raw_local, column=column,
                        inline_unit=exc.inline_unit, declared_unit=exc.declared_unit, raw=raw,
                    ))
                    result["warnings"].append(f"Row {row}, {column}. Held for review (unit conflict). {exc}")
                    cell_sigs.append(("cell_error", column, "unit_conflict", raw, fields.get(spec["measurements"][column].get("unit_column", ""), "")))
                except ValueError as exc:
                    record.update(reason="invalid_reading", detail=str(exc))
                    result["warnings"].append(f"Row {row}, {column}. Held for review (invalid reading). {exc}")
                    cell_sigs.append(("cell_error", column, "invalid_reading", raw, fields.get(spec["measurements"][column].get("unit_column", ""), "")))
                else:
                    record.update(reading)
                    if reading.get("zero_policy"):
                        result["warnings"].append(f"Row {row}, {column}. Zero in missing_codes was "
                                                  + reading["zero_policy"] + ".")
                    if reading.get("range_flag"):
                        result["warnings"].append(f"Row {row}, {column}. Out of bounds in the target unit. "
                                                  "The measurement was retained.")
                    cell_sigs.append(("ok", column, fingerprint(reading)))
                    clean = _display(reading)
                    if reading["source_unit"] != reading["unit"]:
                        changes.append(dict(row=row, column=positions[column], reason="unit_conversion",
                                            before=raw, after=clean, source_unit=reading["source_unit"],
                                            target_unit=reading["unit"]))
                    elif clean != raw:
                        changes.append(dict(row=row, column=positions[column], reason="reading_format",
                                            before=raw, after=clean))
            row_cells.append(record)

        norm_ctx = {c: fields.get(c, "") for c in context_cols}
        for dcol in date_columns:
            norm_ctx[dcol] = fields.get(dcol, "")
        row_entry = dict(
            row=row, source=raw_src, source_row=raw_local,
            composite_key=raw_key_vals, group_key=list(group_key),
            normalized_context=norm_ctx,
            row_disposition="quarantined" if row_quarantined else "kept",
            quarantine_reason=row_q_reason,
            kept_row=None, kept_source="", kept_source_row="",
            cleaned_row="",
            cells=row_cells,
            full_signature=(group_key, tuple(cell_sigs), tuple((c, norm_ctx[c]) for c in context_cols)),
        )
        if row_quarantined:
            for rec in row_cells:
                if "reason" in rec:
                    rec["cell_issue"] = rec["reason"]
                rec["reason"] = row_q_reason
                if bad_width:
                    rec["source_cells"] = values.copy()
                result["quarantine"].append(rec)
            result["warnings"].append(f"Row {row}. Summary row quarantined ({row_q_reason}).")
            result["summary_rows"].append(row_entry)
        else:
            grouped_rows[group_key].append(row_entry)
            result["summary_rows"].append(row_entry)

    # Whole-row duplicate/conflict partitioning (strictly permutation-invariant!).
    for entries in grouped_rows.values():
        distinct_sigs = {e["full_signature"] for e in entries}
        if len(entries) > 1 and len(distinct_sigs) > 1:
            for e in entries:
                e["row_disposition"] = "conflict"
                for rec in e["cells"]:
                    rec["row_disposition"] = "conflict"
                    if "reason" in rec:
                        result["quarantine"].append(rec)
                    else:
                        result["accepted"].append(rec)
            result["warnings"].append(
                f"Composite key {entries[0]['composite_key']} has {len(entries)} conflicting summary rows; "
                "all members retained with reconciliation_status=conflict."
            )
        else:
            def rank_row(e):
                prec = sum(
                    len(r[k].partition(".")[2])
                    for r in e["cells"]
                    for k in ("exact_value", "exact_bound", "exact_uncertainty")
                    if r.get(k) and "/" not in str(r.get(k))
                )
                raw_tuple = tuple(r["raw"] for r in e["cells"])
                return (-prec, sum(len(x) for x in raw_tuple), raw_tuple, e["source"], e["row"])

            ordered = sorted(entries, key=rank_row)
            winner = ordered[0]
            winner["row_disposition"] = "kept"
            for rec in winner["cells"]:
                rec["row_disposition"] = "kept"
                if "reason" in rec:
                    result["quarantine"].append(rec)
                else:
                    result["accepted"].append(rec)
            for dup in ordered[1:]:
                dup["row_disposition"] = "duplicate"
                dup["kept_row"] = winner["row"]
                dup["kept_source"] = winner["source"]
                dup["kept_source_row"] = winner["source_row"]
                for rec in dup["cells"]:
                    rec["row_disposition"] = "duplicate"
                    dup_rec = dict(
                        rec, reason="equivalent_summary_row",
                        kept_row=winner["row"], kept_column=rec["column"],
                        kept_source=winner["source"], kept_source_row=winner["source_row"],
                    )
                    if "reason" in rec and rec["reason"] in ("unit_conflict", "invalid_reading", "encoding_corrupt"):
                        dup_rec["cell_issue"] = rec["reason"]
                    result["duplicates"].append(dup_rec)

    # Assign 1-based cleaned_row indices in original source order and run non-destructive IQR/MAD checks.
    delivered_idx = 0
    for e in result["summary_rows"]:
        if e["row_disposition"] in ("kept", "conflict"):
            delivered_idx += 1
            e["cleaned_row"] = delivered_idx

    diag, stat_warnings = apply_distribution_flags(result["accepted"], spec)
    result["distribution_diagnostics"] = diag
    result["warnings"].extend(stat_warnings)

    for field in ("accepted", "quarantine", "duplicates"):
        result[field].sort(key=lambda r: (r["row"], positions[r["column"]]))
    # Strip internal-only keys before serialization safety
    for e in result["summary_rows"]:
        e.pop("full_signature", None)
        e.pop("cells", None)
    return result


def reshape(spec, sheet):
    """Partition each mapped measurement exactly once using composite keys and analyte."""
    headers, rows = sheet.get("headers"), sheet.get("rows")
    if (not isinstance(headers, list) or not headers or not all(map(_name, headers))
            or len(headers) != len(set(headers))):
        raise ValueError("Expected distinct, nonempty repaired headers")
    if not isinstance(rows, list) or not all(isinstance(row, list) and
                                             all(isinstance(cell, str) for cell in row) for row in rows):
        raise ValueError("Read the source table as rows of text")
    layout, channels = _route(spec, headers)
    if layout == "aggregate":
        return dict(layout=layout, observations=0, accepted=[], quarantine=[], duplicates=[],
                    repairs=[], warnings=[], date_warnings={})
    if layout == "summary_table":
        return _reshape_summary_table(spec, sheet, channels)

    result = dict(layout=layout, observations=0, accepted=[], quarantine=[], duplicates=[], repairs=[],
                  warnings=[], date_warnings={}, unit_conflicts=[])
    grouped = defaultdict(list)
    changes = result["repairs"]
    positions = {name: i for i, name in enumerate(headers, 1)}
    date_columns = date_fields(spec)
    use_key_cols = "key_columns" in spec
    key_cols = list(spec["key_columns"]) if use_key_cols else [spec["batch"], spec["id"]]
    norm_keys = bool(spec.get("normalize_keys", False))
    ci_keys = bool(spec.get("case_insensitive_keys", False))
    disp_col = spec.get("dispersion_column")
    corrupt_set = {tuple(pos) for pos in sheet.get("corrupt_cells", ())}

    for row, values in enumerate(rows, 1):
        fields = dict(zip(headers, values))
        dates = {}
        for field in date_columns:
            original = fields.get(field, "")
            clean_date, warning = normalize_date(original)
            dates[field] = clean_date
            if warning:
                result["warnings"].append(f"Row {row}, {field}. {warning} ({original})")
                result["date_warnings"].setdefault(row, {})[field] = warning
            if clean_date != original:
                changes.append(dict(row=row, column=positions[field], reason="iso_date",
                                    before=original, after=clean_date))

        raw_keys = [_key_text(row, k, fields, positions, changes) for k in key_cols]
        if use_key_cols:
            batch = raw_keys[0] if len(raw_keys) >= 2 else ""
            ident = raw_keys[1] if len(raw_keys) == 2 else " | ".join(raw_keys) if len(raw_keys) > 2 else raw_keys[0]
        else:
            batch, ident = raw_keys[0], raw_keys[1]
        norm_key_tuple = tuple(_norm_key_piece(v, normalize_keys=norm_keys, case_insensitive=ci_keys) for v in raw_keys)
        disp_extra = (fields.get(disp_col, "").strip(),) if disp_col else ()

        for column, name, unit in channels:
            result["observations"] += 1
            if layout == "long":
                name = _key_text(row, spec["analyte"], fields, positions, changes)
                unit = spec.get("units", {}).get(name, "")
            raw = fields.get(column)
            record = dict(batch=batch, id=ident, analyte=name, row=row, column=column, raw=raw)
            if use_key_cols:
                record["composite_key"] = raw_keys
            if dates:
                record.update(date=next(iter(dates.values())), dates=dates)
            if "locations" in sheet:
                record["source"], record["source_row"] = sheet["locations"][row - 1]
            key = norm_key_tuple + disp_extra + (name,)
            if not all(map(_name, raw_keys + [name])):
                record["reason"] = "invalid_key"
                if len(values) != len(headers):
                    record["source_cells"] = values.copy()
                result["quarantine"].append(record)
                continue
            signature = None
            if len(values) != len(headers):
                record.update(reason="row_width", source_cells=values.copy())
            elif layout == "long" and spec.get("units") and name not in spec["units"]:
                record.update(reason="unmapped_analyte")
            elif (row, positions[column]) in corrupt_set or (isinstance(raw, str) and "\ufffd" in raw):
                record.update(reason="encoding_corrupt", detail="Cell contains U+FFFD replacement character")
            else:
                try:
                    reading = read_cell(spec, fields, name, column)
                except UnitConflictError as exc:
                    record.update(reason="invalid_reading", error_code="unit_conflict",
                                  inline_unit=exc.inline_unit, declared_unit=exc.declared_unit,
                                  detail=str(exc))
                    src_name, src_row = sheet["locations"][row - 1] if "locations" in sheet else ("", row)
                    result["unit_conflicts"].append(dict(
                        source=src_name, row=src_row, column=column,
                        inline_unit=exc.inline_unit, declared_unit=exc.declared_unit, raw=raw,
                    ))
                except ValueError as exc:
                    record.update(reason="invalid_reading", detail=str(exc))
                else:
                    record.update(reading)
                    if reading.get("zero_policy"):
                        result["warnings"].append(f"Row {row}, {column}. Zero in missing_codes was "
                                                  + reading["zero_policy"] + ".")
                    if reading.get("range_flag"):
                        result["warnings"].append(f"Row {row}, {column}. Out of bounds in the target unit. "
                                                  "The measurement was retained.")
                    signature = fingerprint(reading)
                    clean = _display(reading)
                    if reading["source_unit"] != reading["unit"]:
                        changes.append(dict(row=row, column=positions[column], reason="unit_conversion",
                                            before=raw, after=clean, source_unit=reading["source_unit"],
                                            target_unit=reading["unit"]))
                    elif clean != raw:
                        changes.append(dict(row=row, column=positions[column], reason="reading_format",
                                            before=raw, after=clean))
            grouped[key].append((record, signature))
    _partition(grouped, result, sheet, spec)

    diag, stat_warnings = apply_distribution_flags(result["accepted"], spec)
    if diag:
        result["distribution_diagnostics"] = diag
        result["warnings"].extend(stat_warnings)

    for item in result["quarantine"]:
        reason = item["reason"].replace("_", " ")
        detail = item.get("detail", "")
        result["warnings"].append(f"Row {item['row']}, {item['column']}. Held for review ({reason}). {detail}".rstrip())
    for item in result["duplicates"]:
        if item["reason"] in ("richest", "priority"):
            result["warnings"].append(f"Row {item['row']}, {item['column']}. The {item['reason']} policy "
                                      f"retained row {item['kept_row']} for this key.")
    for field in ("accepted", "quarantine", "duplicates"):
        result[field].sort(key=lambda r: (r["row"], positions[r["column"]]))
    return result


def _decode_one_source(file, item, job):
    table = item.get("table", job.get("table"))
    sheet = item.get("sheet", job.get("sheet"))
    skip_pre = item.get("skip_preamble_rows", job.get("skip_preamble_rows", 0))
    skip_blank = item.get("skip_blank_rows", job.get("skip_blank_rows", False))
    skip_rep = item.get("skip_repeated_headers", job.get("skip_repeated_headers", False))
    skip_foot = item.get("skip_footer_prefixes", job.get("skip_footer_prefixes", ()))
    allow_rep_ch = item.get("allow_replacement_char", job.get("allow_replacement_char", False))
    ragged = item.get("ragged_rows", job.get("ragged_rows", "retain"))
    allow_formulas = item.get("allow_cached_formulas", job.get("allow_cached_formulas", False))

    suffix = file.suffix.lower()
    if sheet is not None or suffix == ".xlsx":
        return decode_workbook(
            file, sheet,
            allow_cached_formulas=allow_formulas,
            skip_preamble_rows=skip_pre,
            skip_blank_rows=skip_blank,
            skip_repeated_headers=skip_rep,
            skip_footer_prefixes=skip_foot,
            allow_replacement_char=allow_rep_ch,
            ragged_rows=ragged,
        )
    if table is not None or suffix in (".db", ".sqlite", ".sqlite3"):
        return decode_snapshot(
            file, table,
            skip_blank_rows=skip_blank,
            skip_repeated_headers=skip_rep,
            skip_footer_prefixes=skip_foot,
            allow_replacement_char=allow_rep_ch,
        )
    return decode_table(
        file,
        item.get("encoding", job.get("encoding")),
        item.get("delimiter", job.get("delimiter")),
        skip_preamble_rows=skip_pre,
        skip_blank_rows=skip_blank,
        skip_repeated_headers=skip_rep,
        skip_footer_prefixes=skip_foot,
        allow_replacement_char=allow_rep_ch,
        ragged_rows=ragged,
    )


def load_inputs(job, incoming):
    ensure(("source" in job) != ("sources" in job), "Provide either source or sources")
    specifications = job["sources"] if "sources" in job else [job["source"]]
    ensure(isinstance(specifications, list) and specifications, "Select at least one source file")
    locations, profiles, history = [], [], []
    skipped_all, corrupt_all = [], []
    headers, rows, seen = None, [], set()
    for selection in specifications:
        item = {"file": selection} if isinstance(selection, str) else selection
        ensure(isinstance(item, dict) and set(item) <= _SOURCE_OPTION_KEYS | _METADATA_KEYS,
               "Each source may specify file, delimiter, encoding, sheet, table and intake options")
        name = item["file"]
        file = attachment(incoming, name)
        sub_id = (file, item.get("sheet", job.get("sheet")), item.get("table", job.get("table")))
        ensure(sub_id not in seen, "A source file was supplied twice")
        seen.add(sub_id)
        sheet = _decode_one_source(file, item, job)
        if headers is None:
            headers = sheet["headers"]
        ensure(sheet["headers"] == headers, "Harmonize column names and order before combining tables")
        profiles.append(dict(source=name, **sheet["profile"]))
        row_offset = len(rows)
        history.extend(dict(change, source=name, source_row=change["row"],
                            row=change["row"] + row_offset if change["row"] else 0)
                       for change in sheet["repairs"])
        sub_label = sheet["profile"].get("sheet") or sheet["profile"].get("table") or ""
        for sk in sheet.get("skipped_records", ()):
            skipped_all.append(dict(sk, source=name, sheet_or_table=sub_label))
        for cr, cc in sheet.get("corrupt_cells", ()):
            corrupt_all.append([cr + row_offset, cc])
        locations.extend((name, n) for n in range(1, len(sheet["rows"]) + 1))
        rows.extend(sheet["rows"])

    spec = dict(job.get("mapping", {}))
    for key in ("duplicate_strategy", "authority_column", "priority_column", "priority_order",
                "missing_codes", "allow_zero_as_missing", "limits", "ranges", "date_column", "date_columns",
                "key_columns", "normalize_keys", "case_insensitive_keys", "outlier_method",
                "column_annotations", "annotation_prefix", "clean_summary", "reject_rules"):
        if key in job:
            ensure(key not in spec or spec[key] == job[key], "Conflicting settings for " + key)
            spec[key] = job[key]

    joined = dict(headers=headers, rows=rows, locations=[list(loc) for loc in locations])
    if skipped_all:
        joined["skipped_records"] = skipped_all
    if corrupt_all:
        joined["corrupt_cells"] = corrupt_all

    partition = reshape(spec, joined)
    for section in ("accepted", "quarantine", "duplicates", "repairs"):
        for record in partition[section]:
            record["source"], record["source_row"] = locations[record["row"] - 1]
            if section == "duplicates":
                origin, number = locations[record["kept_row"] - 1]
                record.update(kept_source=origin, kept_source_row=number)
    history.extend(partition["repairs"])
    for item in partition["accepted"] + partition["duplicates"] + partition["quarantine"]:
        if item.get("uncertainty") is not None:
            history.append(dict(source=item["source"], source_row=item["source_row"], row=item["row"],
                                column=headers.index(item["column"]) + 1, reason="split_uncertainty",
                                before=item["raw"], after={"value": item["value"],
                                                          "uncertainty": item["uncertainty"],
                                                          "unit": item["unit"]}))
    inspection = dict(headers=headers, layout=partition["layout"], inputs=profiles,
                      changes=dict(sorted(Counter(h["reason"] for h in history).items())))
    return joined, spec, partition, inspection, history


def export(path, header, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n", quoting=csv.QUOTE_ALL)
        writer.writerow(header)
        writer.writerows(records)


def _build_summary_csv_data(sheet, spec, parts):
    """Construct delivered published-summary CSV header and rows deterministically."""
    headers = list(sheet["headers"])
    mapped = list(spec["measurements"])
    mode = spec.get("column_annotations", "compact")
    ensure(mode in ("compact", "full"), "column_annotations must be 'compact' or 'full'")
    prefix = spec.get("annotation_prefix", "qc_")
    decimal_mark = spec.get("decimal_mark", ".")

    cell_lookup = {}
    for bucket in ("accepted", "duplicates", "quarantine"):
        for rec in parts[bucket]:
            cell_lookup[(rec["row"], rec["column"])] = rec

    delivered_entries = [e for e in parts.get("summary_rows", []) if e["row_disposition"] in ("kept", "conflict")]

    # Group measurements sharing a unit_column so we update unit_column only when unanimous & conflict-free.
    unit_col_targets = defaultdict(set)
    for col, binding in spec["measurements"].items():
        uc = binding.get("unit_column")
        if uc:
            unit_col_targets[uc].add(binding.get("unit", binding.get("target_unit", "")))

    def safe_col(name, taken):
        if name not in taken:
            return name
        cand = prefix + name
        ensure(cand not in taken, "Annotation column collision: " + cand)
        return cand

    # Determine which annotation suffixes are active in compact mode.
    active = defaultdict(set)
    for e in delivered_entries:
        r_idx = e["row"]
        for col in mapped:
            rec = cell_lookup[(r_idx, col)]
            if "reason" in rec:
                active[col].add("_status")
                active[col].add("_qc_flag")
            else:
                qs = rec.get("quality_state")
                if qs != "measured":
                    active[col].add("_status")
                elif rec.get("exact_value") is not None and "/" not in str(rec["exact_value"]) and Decimal(str(rec["exact_value"])) == 0:
                    active[col].add("_status")
                if rec.get("uncertainty") is not None:
                    active[col].add("_uncertainty")
                if rec.get("censor_direction"):
                    active[col].add("_censor_direction")
                    if rec.get("value_bound") is not None:
                        active[col].add("_value_bound")
                if rec.get("range_flag") or rec.get("stat_outlier_flag"):
                    active[col].add("_qc_flag")

    out_headers = list(headers)
    taken = set(out_headers)
    annot_map = {}  # (col, suffix) -> out_col_name
    for col in sorted(mapped, key=headers.index):
        binding = spec["measurements"][col]
        suffixes = ("_status", "_unit", "_uncertainty", "_censor_direction", "_value_bound", "_qc_flag")
        for sfx in suffixes:
            if mode == "full":
                include = True
            else:
                if sfx == "_unit":
                    include = bool(binding.get("unit", binding.get("target_unit", "")) and not binding.get("unit_column"))
                else:
                    include = sfx in active[col]
            if include:
                out_name = safe_col(col + sfx, taken)
                taken.add(out_name)
                out_headers.append(out_name)
                annot_map[(col, sfx)] = out_name

    recon_col = safe_col("reconciliation_status", taken)
    taken.add(recon_col)
    out_headers.append(recon_col)

    out_rows = []
    for e in delivered_entries:
        r_idx = e["row"]
        raw_vals = sheet["rows"][r_idx - 1]
        row_dict = dict(zip(headers, raw_vals))
        row_dict.update(e.get("normalized_context", {}))

        # Track whether any column sharing a unit_column had a unit conflict on this row.
        unit_col_conflict = set()
        for col in mapped:
            rec = cell_lookup[(r_idx, col)]
            uc = spec["measurements"][col].get("unit_column")
            if uc and rec.get("reason") == "unit_conflict":
                unit_col_conflict.add(uc)

        for uc, targets in unit_col_targets.items():
            if len(targets) == 1 and uc not in unit_col_conflict:
                target_u = next(iter(targets))
                if target_u:
                    row_dict[uc] = target_u

        for col in mapped:
            rec = cell_lookup[(r_idx, col)]
            binding = spec["measurements"][col]
            target_u = binding.get("unit", binding.get("target_unit", ""))
            if "reason" in rec:
                row_dict[col] = ""
                status_val = rec["reason"]
                unc_val, cdir_val, bnd_val = "", "", ""
                qc_val = rec["reason"]
            else:
                st = rec["state"]
                if st == "measured":
                    row_dict[col] = rec["value"]
                    ev = rec.get("exact_value") if rec.get("exact_value") is not None else rec["value"]
                    is_zero = ev is not None and "/" not in str(ev) and Decimal(str(ev)) == 0
                    status_val = "zero" if is_zero else "measured"
                elif st == "interval":
                    sep = " ; " if decimal_mark == "," else ", "
                    row_dict[col] = f"[{rec['lower']}{sep}{rec['upper']}]"
                    status_val = "interval"
                else:
                    row_dict[col] = ""
                    status_val = rec["quality_state"]
                unc_val = rec["uncertainty"] if rec.get("uncertainty") is not None else ""
                cdir_val = rec.get("censor_operator") or rec.get("censor_direction") or ""
                bnd_val = rec["value_bound"] if rec.get("value_bound") is not None else ""
                qc_bits = [rec[k] for k in ("range_flag", "stat_outlier_flag") if rec.get(k)]
                qc_val = ";".join(qc_bits)

            vals_by_sfx = {
                "_status": status_val, "_unit": target_u, "_uncertainty": unc_val,
                "_censor_direction": cdir_val, "_value_bound": bnd_val, "_qc_flag": qc_val,
            }
            for sfx, val in vals_by_sfx.items():
                if (col, sfx) in annot_map:
                    row_dict[annot_map[(col, sfx)]] = val

        row_dict[recon_col] = e["row_disposition"]
        out_rows.append([row_dict.get(h, "") for h in out_headers])
    return out_headers, out_rows


def lineage(sheet, spec, parts, repairs):
    indices = {key: i for i, key in enumerate(sheet["headers"], 1)}
    actions = defaultdict(list)
    for i, repair in enumerate(repairs):
        actions[(repair["row"], repair["column"])].append(i)
    key_cols = (list(spec["key_columns"]) if "key_columns" in spec
                else [] if ("batch" not in spec and "id" not in spec)
                else [spec["batch"], spec["id"]])
    trace = []
    for bucket in ("accepted", "duplicates", "quarantine"):
        for record in parts[bucket]:
            columns = list(key_cols) + [record["column"]]
            columns.extend(c for c in date_fields(spec) if c not in columns)
            if spec.get("duplicate_strategy") == "priority":
                ac = spec.get("authority_column", spec.get("priority_column"))
                if ac not in columns:
                    columns.append(ac)
            if parts["layout"] == "long":
                if spec["analyte"] not in columns:
                    columns.append(spec["analyte"])
                if "unit_column" in spec and spec["unit_column"] not in columns:
                    columns.append(spec["unit_column"])
            else:
                uc = spec.get("measurements", {}).get(record["column"], {}).get("unit_column")
                if uc and uc not in columns:
                    columns.append(uc)
            row = record["row"]
            cells = []
            for header in columns:
                column = indices[header]
                affected = actions[(row, column)]
                source_values = sheet["rows"][row - 1]
                original = (repairs[affected[0]]["before"] if affected else
                            source_values[column - 1] if column <= len(source_values) else None)
                cells.append(dict(column=column, header=header, original=original, repair_indices=affected))
            trace.append(dict(source=record["source"], source_row=record["source_row"],
                              column=record["column"], row=row, disposition=bucket, cells=cells))
    return sorted(trace, key=lambda entry: (entry["row"], indices[entry["column"]]))


def _resolve_delivery_paths(job, layout):
    names = {
        "cleaned": "cleaned.csv",
        "summary": "summary.csv",
        "report": "report.md",
        "row_lineage": "row_lineage.csv",
        "cell_audit": "cell_audit.csv",
        "skipped": "skipped_records.csv",
    }
    contract = job.get("output_contract", {})
    explicit_clean = False
    if isinstance(contract, dict) and isinstance(contract.get("output_filename"), str):
        rel = delivery.relative(contract["output_filename"])
        names["cleaned"] = rel
        explicit_clean = True
        if layout == "aggregate":
            names["summary"] = rel
    if isinstance(job.get("output_filename"), str):
        rel = delivery.relative(job["output_filename"])
        names["cleaned"] = rel
        explicit_clean = True
        if layout == "aggregate":
            names["summary"] = rel
    custom = job.get("delivery_names", {})
    ensure(isinstance(custom, dict), "delivery_names must be an object")
    for role, target in custom.items():
        ensure(role in names or role in ("conflicts", "quarantine", "duplicates", "accepted"),
               "Unknown delivery_names role: " + str(role))
        names[role] = delivery.relative(target)
        if role in ("cleaned", "summary"):
            explicit_clean = True

    # Auto-bind unique contracted filenames for report/audit/cleaned when not explicitly overridden.
    if isinstance(contract, (dict, list)):
        c_paths = sorted(p for p in delivery.Contract(contract).paths if p != delivery.INVALID)
        if "report" not in custom:
            md_paths = [p for p in c_paths if p.lower().endswith(".md")]
            if len(md_paths) == 1:
                names["report"] = md_paths[0]
        for role, base in (("row_lineage", "row_lineage.csv"), ("cell_audit", "cell_audit.csv"),
                           ("skipped", "skipped_records.csv")):
            if role not in custom:
                matches = [p for p in c_paths if p.lower().endswith("/" + base) or p.lower() == base]
                if len(matches) == 1:
                    names[role] = matches[0]
        if layout != "multi_table" and not explicit_clean:
            audit_names = {names["row_lineage"].lower(), names["cell_audit"].lower(), names["skipped"].lower()}
            data_csvs = [p for p in c_paths if p.lower().endswith(".csv")
                         and p.lower() not in audit_names
                         and Path(p).name.lower() not in ("row_lineage.csv", "cell_audit.csv", "skipped_records.csv")]
            if len(data_csvs) == 1:
                names["cleaned"] = data_csvs[0]
                if layout == "aggregate":
                    names["summary"] = data_csvs[0]
    return names


def _intake_accounting(profile, sheet):
    skipped = sheet.get("skipped_records", [])
    if not skipped:
        return None
    phys = sum(p.get("physical_records", p["row_count"] + 1) for p in profile["inputs"])
    hdrs = len(profile["inputs"])
    data_n = len(sheet["rows"])
    skip_n = len(skipped)
    ensure(phys == hdrs + data_n + skip_n, "Physical intake record accounting does not balance")
    return dict(physical_records=phys, header_records=hdrs, data_records=data_n, skipped_records=skip_n)


def _run_cross_table_checks(job, per_table_keys):
    checks = job.get("cross_table_checks", [])
    if not checks:
        return []
    ensure(isinstance(checks, list), "cross_table_checks must be a list")
    results = []
    for item in checks:
        ensure(isinstance(item, dict) and "left" in item and "right" in item,
               "Each cross_table_check requires left and right table IDs")
        left_id, right_id = item["left"], item["right"]
        ensure(left_id in per_table_keys and right_id in per_table_keys,
               f"Unknown table id in cross_table_checks: {left_id}, {right_id}")
        l_keys = item.get("left_keys", item.get("keys", []))
        r_keys = item.get("right_keys", item.get("keys", []))
        ensure(isinstance(l_keys, list) and isinstance(r_keys, list) and len(l_keys) == len(r_keys) and len(l_keys) >= 1,
               "cross_table_checks requires matching non-empty keys lists")
        left_set = {tuple(row.get(k, "").strip() for k in l_keys) for row in per_table_keys[left_id]}
        right_set = {tuple(row.get(k, "").strip() for k in r_keys) for row in per_table_keys[right_id]}
        shared = left_set & right_set
        left_only = sorted(left_set - right_set)
        right_only = sorted(right_set - left_set)
        results.append(dict(
            left=left_id, right=right_id, keys=l_keys,
            left_count=len(left_set), right_count=len(right_set),
            shared_count=len(shared),
            left_only_count=len(left_only), right_only_count=len(right_only),
            left_only_sample=[list(x) for x in left_only[:10]],
            right_only_sample=[list(x) for x in right_only[:10]],
            left_coverage=round(len(shared) / max(1, len(left_set)), 6),
            right_coverage=round(len(shared) / max(1, len(right_set)), 6),
        ))
    return results


def _clean_multi_table(job, incoming, work, stage):
    tables = job["tables"]
    ensure(isinstance(tables, list) and len(tables) >= 1, "tables must be a non-empty list")
    names = _resolve_delivery_paths(job, "multi_table")
    seen_ids, used_outputs = set(), set()
    table_reports = {}
    all_warnings, all_unit_conflicts, all_skipped = [], [], []
    all_profiles, all_repairs = [], []
    combined_row_lineage, combined_cell_audit = [], []
    per_table_retained_rows = {}
    problems = []

    for idx, entry in enumerate(tables):
        ensure(isinstance(entry, dict) and _name(entry.get("id")), "Each table entry requires a unique id")
        tid = entry["id"]
        ensure(tid not in seen_ids, "Duplicate table id: " + tid)
        seen_ids.add(tid)
        sub_job = dict(entry)
        sub_job["case_id"] = job["case_id"]
        sheet, mapping, parts, review, repairs = load_inputs(sub_job, incoming)
        layout = parts["layout"]
        balance = reconcile(sheet, mapping, parts)
        if layout != "aggregate":
            balance["channel_metrics"] = channel_metrics(parts, mapping)
            balance["metric_denominator"] = "all incoming observations of each analyte prior to deduplication or quarantine"
            if parts.get("distribution_diagnostics"):
                balance["distribution_diagnostics"] = parts["distribution_diagnostics"]
        intake_acc = _intake_accounting(review, sheet)
        if intake_acc:
            balance["intake_accounting"] = intake_acc

        out_rel = delivery.relative(entry.get("output_filename", f"cleaned/{tid}.csv"))
        ensure(out_rel not in used_outputs, "Duplicate table output_filename: " + out_rel)
        used_outputs.add(out_rel)

        if layout == "aggregate":
            export(stage / out_rel, sheet["headers"], sheet["rows"])
            retained_dicts = [dict(zip(sheet["headers"], r)) for r in sheet["rows"]]
        elif layout == "summary_table":
            shdr, srows = _build_summary_csv_data(sheet, mapping, parts)
            export(stage / out_rel, shdr, srows)
            retained_dicts = [dict(zip(shdr, r)) for r in srows]
            if not srows:
                problems.append(f"Table {tid}: no summary rows could be released")
        else:
            export(stage / out_rel, FIELDS, ([row.get(k) for k in FIELDS] for row in parts["accepted"]))
            retained_dicts = [dict(zip(sheet["headers"], sheet["rows"][r["row"] - 1])) for r in parts["accepted"]]
            if not parts["accepted"]:
                problems.append(f"Table {tid}: no readings could be released")

        per_table_retained_rows[tid] = retained_dicts
        t_audit = audit_tables(sheet, parts, repairs)
        # Merge row_lineage and cell_audit with table_id prefix
        for csv_name, target_list in (("row_lineage.csv", combined_row_lineage),
                                      ("cell_audit.csv", combined_cell_audit)):
            parsed_csv = list(csv.reader(t_audit[csv_name].splitlines()))
            if not target_list:
                target_list.append(["table_id"] + parsed_csv[0])
            for r in parsed_csv[1:]:
                target_list.append([tid] + r)

        all_profiles.extend(dict(p, table_id=tid) for p in review["inputs"])
        all_repairs.extend(dict(r, table_id=tid) for r in repairs)
        all_unit_conflicts.extend(dict(uc, table_id=tid) for uc in parts.get("unit_conflicts", ()))
        all_skipped.extend(dict(sk, table_id=tid) for sk in sheet.get("skipped_records", ()))
        for note in review_notes(parts, review, None):
            all_warnings.append(f"[{tid}] {note}")
        table_reports[tid] = dict(output=out_rel, layout=layout, balance=balance,
                                  headers=sheet["headers"], source_rows=len(sheet["rows"]))

    cross_checks = _run_cross_table_checks(job, per_table_retained_rows)
    publish(stage / "inspection.json", dict(layout="multi_table", inputs=all_profiles))
    publish(stage / "repairs.json", all_repairs)
    multi_balance = dict(layout="multi_table", table_reports=table_reports,
                         cross_table_checks=cross_checks,
                         source_rows=sum(t["source_rows"] for t in table_reports.values()))
    publish(stage / "balance.json", multi_balance)
    if combined_row_lineage:
        export(stage / names["row_lineage"], combined_row_lineage[0], combined_row_lineage[1:])
    if combined_cell_audit:
        export(stage / names["cell_audit"], combined_cell_audit[0], combined_cell_audit[1:])
    if all_skipped:
        export(stage / names["skipped"],
               ("table_id", "source", "sheet_or_table", "raw_line", "reason", "raw_content"),
               [(s["table_id"], s.get("source", ""), s.get("sheet_or_table", ""),
                 s["raw_line"], s["reason"], s["raw_content"]) for s in all_skipped])

    report_md = quality_report(
        job["case_id"], {}, {"inputs": all_profiles}, multi_balance, all_warnings,
        unit_conflicts=all_unit_conflicts, skipped_records=all_skipped,
        cross_checks=cross_checks, table_reports=table_reports,
    )
    publish(stage / names["report"], report_md)
    publish(stage / "reproduce.py", replay_script(job, inventory(incoming), job.get("_extra_blobs")))

    facts = dict(
        layout="multi_table",
        source_rows=multi_balance["source_rows"],
        table_reports={tid: {"output": info["output"], "layout": info["layout"],
                             "balance": info["balance"]} for tid, info in table_reports.items()},
        cleaned_tables={tid: info["output"] for tid, info in table_reports.items()},
        cross_table_checks=cross_checks,
        balance="balance.json",
        inspection="inspection.json",
        repairs="repairs.json",
        change_count=len(all_repairs),
        warnings=all_warnings,
        row_lineage=names["row_lineage"],
        cell_audit=names["cell_audit"],
        report=names["report"],
        reproduce="reproduce.py",
    )
    if all_skipped:
        facts["skipped_records"] = names["skipped"]
    return facts, problems


def _confirm_multi_table(job, incoming, stage):
    names = _resolve_delivery_paths(job, "multi_table")
    saved_bal = parse(stage / "balance.json")
    ensure(saved_bal.get("layout") == "multi_table", "Multi-table balance layout changed")
    per_table_retained_rows = {}
    all_warnings, all_unit_conflicts, all_skipped, all_profiles = [], [], [], []
    rebuilt_reports = {}
    for entry in job["tables"]:
        tid = entry["id"]
        sub_job = dict(entry, case_id=job["case_id"])
        sheet, mapping, parts, review, repairs = load_inputs(sub_job, incoming)
        layout = parts["layout"]
        balance = reconcile(sheet, mapping, parts)
        if layout != "aggregate":
            balance["channel_metrics"] = channel_metrics(parts, mapping)
            balance["metric_denominator"] = "all incoming observations of each analyte prior to deduplication or quarantine"
            if parts.get("distribution_diagnostics"):
                balance["distribution_diagnostics"] = parts["distribution_diagnostics"]
        intake_acc = _intake_accounting(review, sheet)
        if intake_acc:
            balance["intake_accounting"] = intake_acc
        out_rel = delivery.relative(entry.get("output_filename", f"cleaned/{tid}.csv"))
        ensure(saved_bal["table_reports"][tid]["balance"] == balance,
               f"Saved balance changed for table {tid}")
        if layout == "aggregate":
            ensure(read_csv(stage / out_rel) == [sheet["headers"]] + sheet["rows"],
                   f"Saved aggregate CSV changed for table {tid}")
            per_table_retained_rows[tid] = [dict(zip(sheet["headers"], r)) for r in sheet["rows"]]
        elif layout == "summary_table":
            shdr, srows = _build_summary_csv_data(sheet, mapping, parts)
            ensure(read_csv(stage / out_rel) == [shdr] + srows,
                   f"Saved summary CSV changed for table {tid}")
            per_table_retained_rows[tid] = [dict(zip(shdr, r)) for r in srows]
        else:
            expected = [list(FIELDS)] + [
                [str(r[k]) if r.get(k) is not None else "" for k in FIELDS] for r in parts["accepted"]]
            ensure(read_csv(stage / out_rel) == expected, f"Saved cleaned CSV changed for table {tid}")
            per_table_retained_rows[tid] = [dict(zip(sheet["headers"], sheet["rows"][r["row"] - 1])) for r in parts["accepted"]]
        all_profiles.extend(dict(p, table_id=tid) for p in review["inputs"])
        all_unit_conflicts.extend(dict(uc, table_id=tid) for uc in parts.get("unit_conflicts", ()))
        all_skipped.extend(dict(sk, table_id=tid) for sk in sheet.get("skipped_records", ()))
        for note in review_notes(parts, review, None):
            all_warnings.append(f"[{tid}] {note}")
        rebuilt_reports[tid] = dict(output=out_rel, layout=layout, balance=balance,
                                    headers=sheet["headers"], source_rows=len(sheet["rows"]))
    cross_checks = _run_cross_table_checks(job, per_table_retained_rows)
    ensure(saved_bal.get("cross_table_checks") == cross_checks, "Cross-table check results changed")
    expected_report = quality_report(
        job["case_id"], {}, {"inputs": all_profiles}, saved_bal, all_warnings,
        unit_conflicts=all_unit_conflicts, skipped_records=all_skipped,
        cross_checks=cross_checks, table_reports=rebuilt_reports,
    )
    ensure((stage / names["report"]).read_bytes() == expected_report.encode("utf-8"), "Quality report changed")
    ensure((stage / "reproduce.py").read_bytes() == replay_script(job, inventory(incoming), job.get("_extra_blobs")).encode("utf-8"),
           "Replay script changed")
    result = parse(stage / "result.json")
    ensure(result["case_id"] == job["case_id"], "Case ID mismatch")


def clean(job, incoming, work, stage):
    if "tables" in job:
        return _clean_multi_table(job, incoming, work, stage)

    sheet, mapping, parts, review, repairs = load_inputs(job, incoming)
    layout = parts["layout"]
    names = _resolve_delivery_paths(job, layout)
    publish(stage / "inspection.json", review)
    publish(stage / "repairs.json", repairs)
    publish(stage / "source_cells.json", sheet)
    balance = reconcile(sheet, mapping, parts)
    if layout != "aggregate":
        balance["channel_metrics"] = channel_metrics(parts, mapping)
        balance["metric_denominator"] = "all incoming observations of each analyte prior to deduplication or quarantine"
        if parts.get("distribution_diagnostics"):
            balance["distribution_diagnostics"] = parts["distribution_diagnostics"]
    intake_acc = _intake_accounting(review, sheet)
    if intake_acc:
        balance["intake_accounting"] = intake_acc
    publish(stage / "balance.json", balance)

    facts = dict(layout=layout, source_rows=len(sheet["rows"]), balance="balance.json",
                 inspection="inspection.json", repairs="repairs.json", change_count=len(repairs),
                 decoded="source_cells.json")
    problems = []
    graph = None
    if not sheet["rows"]:
        problems.append("No data records were present")
    if layout == "aggregate":
        export(stage / names["summary"], sheet["headers"], sheet["rows"])
        facts.update(summary=names["summary"], expanded=False)
        if mapping.get("layout") in ("long", "wide"):
            problems.append("Summary headings prevent the requested individual-record transformation")
        if any(p["malformed_rows"] for p in review["inputs"]):
            parts["warnings"].append("Review inconsistent widths in the summary")
    elif layout == "summary_table":
        trace = lineage(sheet, mapping, parts, repairs)
        publish(stage / "lineage.json", trace)
        facts["lineage"] = "lineage.json"
        for key in ("accepted", "quarantine", "duplicates"):
            publish(stage / (key + ".json"), parts[key])
        shdr, srows = _build_summary_csv_data(sheet, mapping, parts)
        export(stage / names["cleaned"], shdr, srows)
        graph = render(stage / "disposition.svg", strips(balance["states"], balance["disposition"]))
        publish(stage / "geometry.json", graph)
        facts.update(
            cleaned=names["cleaned"], summary=names["cleaned"], expanded=False,
            granularity="published_summary",
            row_accounting=balance["row_accounting"],
            channel_metrics=balance["channel_metrics"],
            accepted="accepted.json", quarantine="quarantine.json", duplicates="duplicates.json",
            states=balance["states"], disposition=balance["disposition"],
            source_cells=balance["source_cells"], measured_zeros=balance["measured_zeros"],
            split_uncertainties=balance["split_uncertainties"], conflict_keys=balance["conflict_keys"],
            preview="disposition.svg", geometry="geometry.json",
            quality_states=balance["quality_states"],
            duplicate_strategy=mapping.get("duplicate_strategy", "exact"),
        )
        if balance.get("distribution_diagnostics"):
            facts["distribution_diagnostics"] = balance["distribution_diagnostics"]
        if not srows:
            problems.append("No summary rows could be released")
    else:
        trace = lineage(sheet, mapping, parts, repairs)
        publish(stage / "lineage.json", trace)
        facts["lineage"] = "lineage.json"
        for key in ("accepted", "quarantine", "duplicates"):
            publish(stage / (key + ".json"), parts[key])
        export(stage / names["cleaned"], FIELDS, ([row.get(k) for k in FIELDS] for row in parts["accepted"]))
        graph = render(stage / "disposition.svg", strips(balance["states"], balance["disposition"]))
        publish(stage / "geometry.json", graph)
        facts.update(cleaned=names["cleaned"], accepted="accepted.json", quarantine="quarantine.json",
                     duplicates="duplicates.json", states=balance["states"], disposition=balance["disposition"],
                     source_cells=balance["source_cells"], measured_zeros=balance["measured_zeros"],
                     split_uncertainties=balance["split_uncertainties"], conflict_keys=balance["conflict_keys"],
                     preview="disposition.svg", geometry="geometry.json",
                     channel_metrics=balance["channel_metrics"])
        facts["quality_states"] = balance["quality_states"]
        facts["duplicate_strategy"] = mapping.get("duplicate_strategy", "exact")
        if balance.get("distribution_diagnostics"):
            facts["distribution_diagnostics"] = balance["distribution_diagnostics"]
        if not parts["accepted"]:
            problems.append("No readings could be released")

    if intake_acc:
        facts["intake_accounting"] = intake_acc
    t_audits = audit_tables(sheet, parts, repairs)
    for key, content in t_audits.items():
        role_map = {"row_lineage.csv": names["row_lineage"],
                    "cell_audit.csv": names["cell_audit"],
                    "skipped_records.csv": names["skipped"]}
        publish(stage / role_map[key], content)
    warnings = review_notes(parts, review, graph)
    publish(stage / names["report"],
            quality_report(job["case_id"], mapping, review, balance, warnings,
                           unit_conflicts=parts.get("unit_conflicts", ()),
                           skipped_records=sheet.get("skipped_records", ())))
    publish(stage / "reproduce.py", replay_script(job, inventory(incoming), job.get("_extra_blobs")))
    facts.update(warnings=warnings, row_lineage=names["row_lineage"], cell_audit=names["cell_audit"],
                 report=names["report"], reproduce="reproduce.py")
    if "skipped_records.csv" in t_audits:
        facts["skipped_records"] = names["skipped"]
    return facts, problems


def confirm(job, incoming, stage):
    if "tables" in job:
        return _confirm_multi_table(job, incoming, stage)

    sheet, spec, parts, profile, changes = load_inputs(job, incoming)
    layout = parts["layout"]
    names = _resolve_delivery_paths(job, layout)
    ensure(profile == parse(stage / "inspection.json"), "Saved table profile changed")
    ensure(sheet == parse(stage / "source_cells.json"), "Decoded source fields changed")
    ensure(changes == parse(stage / "repairs.json"), "Repair history changed")
    if layout != "aggregate":
        ensure(parse(stage / "lineage.json") == lineage(sheet, spec, parts, changes),
               "Saved cell lineage changed")

    extra_keys = ("channel_metrics", "metric_denominator", "distribution_diagnostics", "intake_accounting")
    balance = check_release(stage, sheet, spec, parts,
                            cleaned_rel=names["cleaned"], summary_rel=names["summary"],
                            extra_balance_keys=extra_keys)
    if layout != "aggregate":
        ensure(balance.get("channel_metrics") == channel_metrics(parts, spec),
               "Saved per-analyte metrics disagree with verified records")
        if parts.get("distribution_diagnostics"):
            ensure(balance.get("distribution_diagnostics") == parts["distribution_diagnostics"],
                   "Saved distribution diagnostics changed")
    if layout == "summary_table":
        shdr, srows = _build_summary_csv_data(sheet, spec, parts)
        ensure(read_csv(stage / names["cleaned"]) == [shdr] + srows,
               "Saved published summary CSV differs from verified records")
    intake_acc = _intake_accounting(profile, sheet)
    if intake_acc:
        ensure(balance.get("intake_accounting") == intake_acc, "Intake record conservation changed")

    role_map = {"row_lineage.csv": names["row_lineage"],
                "cell_audit.csv": names["cell_audit"],
                "skipped_records.csv": names["skipped"]}
    for name, content in audit_tables(sheet, parts, changes).items():
        ensure((stage / role_map[name]).read_bytes() == content.encode("utf-8"),
               "Saved audit changed in " + role_map[name])
    graph = parse(stage / "geometry.json") if layout != "aggregate" else None
    if layout == "aggregate" and any(p["malformed_rows"] for p in profile["inputs"]):
        parts["warnings"].append("Review inconsistent widths in the summary")
    notes = review_notes(parts, profile, graph)
    report = quality_report(job["case_id"], spec, profile, balance, notes,
                            unit_conflicts=parts.get("unit_conflicts", ()),
                            skipped_records=sheet.get("skipped_records", ()))
    ensure((stage / names["report"]).read_bytes() == report.encode("utf-8"), "Quality report changed")
    ensure((stage / "reproduce.py").read_bytes() == replay_script(job, inventory(incoming), job.get("_extra_blobs")).encode("utf-8"),
           "Replay script changed")
    result = parse(stage / "result.json")
    ensure(result["case_id"] == job["case_id"], "Case ID mismatch")
    for name, value in result.items():
        field = job.get("result_keys", {}).get(name, name)
        if field in balance:
            ensure(value == balance[field], "Result disagrees with the balance for " + name)
    if "warnings" in result:
        ensure(result["warnings"] == notes, "Warnings changed")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--reshape"]:
        parser = argparse.ArgumentParser(description="Inspect decoded rows with a column mapping.")
        parser.add_argument("--reshape", nargs=2, type=Path, metavar=("MAPPING", "SHEET"))
        mapping, data = parser.parse_args().reshape
        try:
            print(json.dumps(reshape(parse(mapping), parse(data)), indent=2, allow_nan=False))
        except (ValueError, KeyError, TypeError, OSError) as exc:
            parser.error(str(exc))
        sys.exit(0)
    sys.exit(run_command("Repair scientific tables and reconcile every mapped source reading.", clean, confirm))
