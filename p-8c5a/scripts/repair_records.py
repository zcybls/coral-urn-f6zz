import sys; sys.dont_write_bytecode = True

from collections import Counter, defaultdict
import argparse
import json
import re
from pathlib import Path
import csv
from decimal import Decimal, InvalidOperation

try:
    from repair_cells import FIELDS, reconcile, check_release
    from repair_workspace import attachment, ensure, parse, publish, run_command, replay_script, inventory
    from audit_tables import date_fields, normalize_date, audit_tables, review_notes, quality_report
    from repair_cells import fingerprint, read_cell, render, strips
    from table_probe import decode_table, decode_snapshot
except ImportError as exc:
    raise ImportError("Keep the culture table modules together") from exc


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


def _route(spec, headers):
    if not isinstance(spec, dict):
        raise ValueError("A table mapping must be an object")
    mode = spec.get("layout", "auto")
    if mode not in ("auto", "aggregate", "long", "wide"):
        raise ValueError("Unknown assay layout")
    if mode == "aggregate" or _summary(headers):
        return "aggregate", []
    long = "analyte" in spec or "value" in spec or "units" in spec
    wide = "measurements" in spec
    if long == wide:
        raise ValueError("Choose exactly one long or wide column mapping")
    layout = "long" if long else "wide"
    if mode not in (layout, "auto"):
        raise ValueError("The declared layout contradicts the mapped columns")
    if spec.get("decimal_mark", ".") not in (".", ","):
        raise ValueError("Choose a point or a comma as the decimal mark")
    mapped = [spec.get("batch"), spec.get("id"), *date_fields(spec)]
    strategy = spec.get("duplicate_strategy", "exact")
    if strategy not in ("exact", "richest", "priority", "quarantine"):
        raise ValueError("Unknown duplicate_strategy")
    if strategy == "priority":
        mapped.append(spec.get("authority_column", spec.get("priority_column")))
        order = spec.get("priority_order", [])
        ensure(isinstance(order, list) and len(set(map(str, order))) == len(order),
               "priority_order must list distinct authority values")
    bindings = spec.get("measurements", {})
    ensure(isinstance(bindings, dict), "Map measurement columns by name")
    for rule in [spec, *bindings.values()]:
        ensure(isinstance(rule, dict), "Use an object for each measurement binding")
        ensure(isinstance(rule.get("missing_codes", []), list), "missing_codes must be a list")
        ensure(isinstance(rule.get("allow_zero_as_missing", False), bool), "Use a Boolean zero policy")
        ensure(isinstance(rule.get("limits", {}), dict), "limits must map bound names to source values")
        ensure(isinstance(rule.get("ranges", {}), dict), "ranges must map analytes to pairs")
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
    if long:
        mapped.extend([spec.get("analyte"), spec.get("value")])
        units = spec.get("units", {})
        if not isinstance(units, dict) or any(not _name(k) or (v != "" and not _name(v))
                                              for k, v in units.items()):
            raise ValueError("Use analyte names and exact unit strings in units")
        sources = spec.get("source_units", {})
        if not isinstance(sources, dict) or any(k not in units or not _name(v) for k, v in sources.items()):
            raise ValueError("Declare exact source units only for known analytes")
        if "unit_column" in spec:
            mapped.append(spec["unit_column"])
        channels = [(spec.get("value"), None, None)]
    else:
        if "unit_column" in spec or "source_units" in spec:
            raise ValueError("Define source_unit on individual wide columns")
        columns = spec["measurements"]
        if not isinstance(columns, dict) or not columns:
            raise ValueError("Map at least one wide measurement column")
        mapped.extend(columns)
        channels = []
        for column, binding in columns.items():
            if not isinstance(binding, dict) or not _name(binding.get("name")):
                raise ValueError("Every measurement column needs an analyte name")
            unit = binding.get("unit", "")
            if unit != "" and not _name(unit):
                raise ValueError("Use a unit string for each wide channel")
            channels.append((column, binding["name"], unit))
        if len({name for _, name, _ in channels}) != len(channels):
            raise ValueError("Wide columns cannot silently merge under the same analyte name")
    if not all(_name(key) and key in headers for key in mapped):
        raise ValueError("Map batch, id and all measurement fields to existing column names")
    if len(set(mapped)) != len(mapped):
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
        return reading["censor_direction"] + reading["limit"]
    if state == "sentinel":
        return reading["sentinel"]
    return "" if state == "blank" else state


def _representative(item):
    record, _ = item
    precision = sum(len(record[key].partition(".")[2]) for key in
                    ("value", "limit", "uncertainty", "lower", "upper") if record.get(key))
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


def reshape(spec, sheet):
    """Partition each mapped measurement exactly once using batch, ID and analyte."""
    headers, rows = sheet.get("headers"), sheet.get("rows")
    if (not isinstance(headers, list) or not headers or not all(map(_name, headers))
            or len(headers) != len(set(headers))):
        raise ValueError("Expected distinct, nonempty repaired headers")
    if not isinstance(rows, list) or not all(isinstance(row, list) and
                                             all(isinstance(cell, str) for cell in row) for row in rows):
        raise ValueError("Read the source table as rows of text")
    layout, channels = _route(spec, headers)
    result = dict(layout=layout, observations=0, accepted=[], quarantine=[], duplicates=[], repairs=[],
                  warnings=[], date_warnings={})
    if layout == "aggregate":
        return result
    grouped = defaultdict(list)
    changes = result["repairs"]
    positions = {name: i for i, name in enumerate(headers, 1)}
    date_columns = date_fields(spec)
    for row, values in enumerate(rows, 1):
        fields = dict(zip(headers, values))
        batch = _key_text(row, spec["batch"], fields, positions, changes)
        ident = _key_text(row, spec["id"], fields, positions, changes)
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
        for column, name, unit in channels:
            result["observations"] += 1
            if layout == "long":
                name = _key_text(row, spec["analyte"], fields, positions, changes)
                unit = spec.get("units", {}).get(name, "")
            raw = fields.get(column)
            record = dict(batch=batch, id=ident, analyte=name, row=row, column=column, raw=raw)
            if dates:
                record.update(date=next(iter(dates.values())), dates=dates)
            if "locations" in sheet:
                record["source"], record["source_row"] = sheet["locations"][row - 1]
            key = (batch, ident, name)
            if not all(map(_name, key)):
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
            else:
                try:
                    reading = read_cell(spec, fields, name, column)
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


def load_inputs(job, incoming):
    ensure(("source" in job) != ("sources" in job), "Provide either source or sources")
    specifications = job["sources"] if "sources" in job else [job["source"]]
    ensure(isinstance(specifications, list) and specifications, "Select at least one source file")
    locations, profiles, history = [], [], []
    headers, rows, seen = None, [], set()
    for selection in specifications:
        item = {"file": selection} if isinstance(selection, str) else selection
        ensure(isinstance(item, dict) and set(item) <= {"file", "delimiter", "encoding", "table"},
               "Each source may specify file, delimiter and encoding")
        name = item["file"]
        file = attachment(incoming, name)
        ensure(file not in seen, "A source file was supplied twice")
        seen.add(file)
        table = item.get("table", job.get("table"))
        if table is not None or file.suffix.lower() in (".db", ".sqlite", ".sqlite3"):
            sheet = decode_snapshot(file, table)
        else:
            sheet = decode_table(file, item.get("encoding", job.get("encoding")),
                                 item.get("delimiter", job.get("delimiter")))
        if headers is None:
            headers = sheet["headers"]
        ensure(sheet["headers"] == headers, "Harmonize column names and order before combining tables")
        profiles.append(dict(source=name, **sheet["profile"]))
        history.extend(dict(change, source=name, source_row=change["row"],
                            row=change["row"] + len(rows) if change["row"] else 0)
                       for change in sheet["repairs"])
        locations.extend((name, n) for n in range(1, len(sheet["rows"]) + 1))
        rows.extend(sheet["rows"])
    spec = dict(job.get("mapping", {}))
    for key in ("duplicate_strategy", "authority_column", "priority_column", "priority_order",
                "missing_codes", "allow_zero_as_missing", "limits", "ranges", "date_column", "date_columns"):
        if key in job:
            ensure(key not in spec or spec[key] == job[key], "Conflicting settings for " + key)
            spec[key] = job[key]
    joined = dict(headers=headers, rows=rows, locations=[list(loc) for loc in locations])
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
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n", quoting=csv.QUOTE_ALL)
        writer.writerow(header)
        writer.writerows(records)


def lineage(sheet, spec, parts, repairs):
    indices = {key: i for i, key in enumerate(sheet["headers"], 1)}
    actions = defaultdict(list)
    for i, repair in enumerate(repairs):
        actions[(repair["row"], repair["column"])].append(i)
    trace = []
    for bucket in ("accepted", "duplicates", "quarantine"):
        for record in parts[bucket]:
            columns = [spec["batch"], spec["id"], record["column"]]
            columns.extend(date_fields(spec))
            if spec.get("duplicate_strategy") == "priority":
                columns.append(spec.get("authority_column", spec.get("priority_column")))
            if parts["layout"] == "long":
                columns.append(spec["analyte"])
                if "unit_column" in spec:
                    columns.append(spec["unit_column"])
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


def clean(job, incoming, work, stage):
    sheet, mapping, parts, review, repairs = load_inputs(job, incoming)
    layout = parts["layout"]
    publish(stage / "inspection.json", review)
    publish(stage / "repairs.json", repairs)
    publish(stage / "source_cells.json", sheet)
    balance = reconcile(sheet, mapping, parts)
    publish(stage / "balance.json", balance)
    facts = dict(layout=layout, source_rows=len(sheet["rows"]), balance="balance.json",
                 inspection="inspection.json", repairs="repairs.json", change_count=len(repairs),
                 decoded="source_cells.json")
    problems = []
    graph = None
    if not sheet["rows"]:
        problems.append("No data records were present")
    if layout == "aggregate":
        export(stage / "summary.csv", sheet["headers"], sheet["rows"])
        facts.update(summary="summary.csv", expanded=False)
        if mapping.get("layout") in ("long", "wide"):
            problems.append("Summary headings prevent the requested individual-record transformation")
        if any(p["malformed_rows"] for p in review["inputs"]):
            parts["warnings"].append("Review inconsistent widths in the summary")
    else:
        trace = lineage(sheet, mapping, parts, repairs)
        publish(stage / "lineage.json", trace)
        facts["lineage"] = "lineage.json"
        for key in ("accepted", "quarantine", "duplicates"):
            publish(stage / (key + ".json"), parts[key])
        export(stage / "cleaned.csv", FIELDS, ([row.get(k) for k in FIELDS] for row in parts["accepted"]))
        graph = render(stage / "disposition.svg", strips(balance["states"], balance["disposition"]))
        publish(stage / "geometry.json", graph)
        facts.update(cleaned="cleaned.csv", accepted="accepted.json", quarantine="quarantine.json",
                     duplicates="duplicates.json", states=balance["states"], disposition=balance["disposition"],
                     source_cells=balance["source_cells"], measured_zeros=balance["measured_zeros"],
                     split_uncertainties=balance["split_uncertainties"], conflict_keys=balance["conflict_keys"],
                     preview="disposition.svg", geometry="geometry.json")
        facts["quality_states"] = balance["quality_states"]
        facts["duplicate_strategy"] = mapping.get("duplicate_strategy", "exact")
        if not parts["accepted"]:
            problems.append("No readings could be released")
    for name, content in audit_tables(sheet, parts, repairs).items():
        publish(stage / name, content)
    warnings = review_notes(parts, review, graph)
    publish(stage / "report.md", quality_report(job["case_id"], mapping, review, balance, warnings))
    publish(stage / "reproduce.py", replay_script(job, inventory(incoming)))
    facts.update(warnings=warnings, row_lineage="row_lineage.csv", cell_audit="cell_audit.csv",
                 report="report.md", reproduce="reproduce.py")
    return facts, problems


def confirm(job, incoming, stage):
    sheet, spec, parts, profile, changes = load_inputs(job, incoming)
    ensure(profile == parse(stage / "inspection.json"), "Saved table profile changed")
    ensure(sheet == parse(stage / "source_cells.json"), "Decoded source fields changed")
    ensure(changes == parse(stage / "repairs.json"), "Repair history changed")
    if parts["layout"] != "aggregate":
        ensure(parse(stage / "lineage.json") == lineage(sheet, spec, parts, changes),
               "Saved cell lineage changed")
    balance = check_release(stage, sheet, spec, parts)
    for name, content in audit_tables(sheet, parts, changes).items():
        ensure((stage / name).read_bytes() == content.encode("utf-8"), "Saved audit changed in " + name)
    graph = parse(stage / "geometry.json") if parts["layout"] != "aggregate" else None
    if parts["layout"] == "aggregate" and any(p["malformed_rows"] for p in profile["inputs"]):
        parts["warnings"].append("Review inconsistent widths in the summary")
    notes = review_notes(parts, profile, graph)
    report = quality_report(job["case_id"], spec, profile, balance, notes)
    ensure((stage / "report.md").read_bytes() == report.encode("utf-8"), "Quality report changed")
    ensure((stage / "reproduce.py").read_bytes() == replay_script(job, inventory(incoming)).encode("utf-8"),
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
