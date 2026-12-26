---
name: culture-table-repair
description: Clean long, wide or aggregate scientific tables from delimited files or SQLite. Preserve measurement qualifiers, convert units, resolve duplicates by an explicit policy and trace every output cell to its source.
---

# Reconcile scientific tables

Read `/input/task.md`, `/input/case.json` and the supplied codebook.
Keep the input tree read-only. Keep input, work and output directories separate.
Check `output_contract` before naming artifacts or mapping custom result fields.

## Inspect the source

```sh
SKILL_ROOT=/skills/weekly-skill
[ -d "$SKILL_ROOT/scripts" ] || SKILL_ROOT=.
python3 -B "$SKILL_ROOT/scripts/table_probe.py" /input/attachments/titers.csv
```

1. Inspect repaired headers, row widths, unit labels, missing codes and sampling level.
2. Confirm the decoder and delimiter where possible. A delimiter tie needs an explicit choice.
3. For SQLite, name an ordinary table in a closed snapshot. Stop if writes are pending.
4. Preserve aggregate rows in `summary.csv`. Never manufacture observations from a mean or count.
5. Map long input by analyte and value, or bind each wide measurement to a distinct analyte.
6. Treat IDs as text. Compare only within a batch, an exact ID and a single analyte.

## Prepare a mapping

Save the following plan as `/app/work/columns.json` after matching the headers to the source.
The case supplies `case_id` and the output contract. Omit settings already fixed in the case.

```json
{
  "source": "attachments/titers.csv",
  "mapping": {
    "batch": "batch",
    "id": "sample",
    "date_column": "collected",
    "missing_codes": ["NA", "-999"],
    "duplicate_strategy": "exact",
    "measurements": {
      "product": {
        "name": "Titer", "source_unit": "mg/L", "unit": "g/L",
        "limits": {"LOD": "0.010", "ULOQ": "1000"}
      },
      "absorbance": {"name": "OD600", "range": [0, 4]}
    }
  }
}
```

For long input, replace `measurements` with `"analyte": "assay", "value": "reading"`.
Map `units` and `source_units` by analyte, or specify a `unit_column` for source units.
Use `sources` for files with identical repaired headers. Supply `file` and any `encoding`,
`delimiter` or SQLite `table` overrides for each entry.

## Run the plan and verify the tables

```sh
SKILL_ROOT=/skills/weekly-skill
[ -d "$SKILL_ROOT/scripts" ] || SKILL_ROOT=.
python3 -B "$SKILL_ROOT/scripts/repair_records.py" --plan columns.json
```

Omit `--plan` for a complete case. Default roots are `/input`, `/app/work` and `/app/output`.
Check `result.json` for status, warnings and actual file locations before opening evidence.
Inspect `report.md`, `row_lineage.csv` and `cell_audit.csv` alongside the cleaned table.
Reconcile every mapped cell to one accepted, duplicate or quarantined observation.
Compare measured zeros separately from blanks, sentinels, non-detections and censored values.
Read the converted `value_bound` with `censor_direction`. A symbolic limit may have no number.
Review `duplicates.json` and `quarantine.json` before downstream analysis.
Use `reproduce.py` with the original input and a separate destination to compare a replay.

## Finalize the receipt

Reuse `/app/output` for revisions. Regular files are replaced atomically. Reject symlinks and parent traversal.
An absent or empty `allowed_files` publishes the full bundle, including `fields`, `report` and `artifacts`
in `result.json`. A restrictive list sends unlisted evidence to `/app/work`.
Check that `cleaned.csv` or `summary.csv` and its audit trail agree with the requested layout.

Read `/app/output/result.json`. Verify `case_id`, the input paths and SHA-256 hashes in `sources`,
`uncertainty` and `change_record`. Inspect `output_contract_check.needs_agent_mapping`.
Resolve missing fields from the cell ledger. Save the exact keys and typed JSON values in
`/app/work/contract_values.json` and apply them to the receipt without resupplying the plan.

```sh
python3 -B "$SKILL_ROOT/scripts/repair_records.py" --finalize-values /app/work/contract_values.json
```

Reopen the receipt and verify that `contract_valid` is true, `needs_agent_mapping` is empty and
`status` is `completed`. Fix unresolved evidence or file errors and repeat the build and checks.

## Failure and fallback

| Finding | Action |
|---|---|
| Unreadable file, invalid mapping or missing required artifact | Resolve the blocker and rerun in the same release directory. |
| True zero appears in `missing_codes` | Keep it measured unless the codebook authorizes `allow_zero_as_missing: true`. |
| Ambiguous date or soft range flag | Keep the reported text or value and review the warning. |
| Conflicting units or an unresolved duplicate | Trace the held cells. Do not impute them. |
| Optional renderer unavailable | Use verified SVG coordinates and counts. |
| No releasable measurements or altered evidence | Inspect the source and correct the cause before rebuilding. |

See [quality rules](docs/qa_rules.md) for unit conversion, date parsing and duplicate policies.
See [contract handling](docs/contract_and_fallbacks.md) for file restrictions and replay.

## Pace a 64-request / 900-second run

- Requests 1–12, through 180 seconds. Inspect the task, codebook, contract and source profiles.
- Requests 13–32, through 450 seconds. Confirm mapping, units, duplicate strategy and thresholds.
- Requests 33–52, through 720 seconds. Run the release, inspect ledgers and resolve blockers.
- Requests 53–64, through 900 seconds. Verify evidence, review warnings and deliver the receipt.
