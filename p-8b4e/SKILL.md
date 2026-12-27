---
name: culture-table-repair
description: Clean published scientific summary tables and long or wide assay logs from CSV, TSV, XLSX or SQLite. Preserve summary rows, true zeros, censoring limits, dispersion scaling, exact unrounded deduplication and end-to-end verifiable replay.
---

# Reconcile scientific and published summary tables

Read `/input/task.md`, `/input/case.json`, the supplied codebook and any resource notes.
Keep `/input` read-only and keep `--inbox` (`/input`), `--bench` (`/app/work`) and `--release` (`/app/output`) disjoint.
Preserve the exact `case_id` and never impute missing values or expand summary means/counts into synthetic individuals.

## 1. Survey inputs and draft a starter plan

```sh
SKILL_ROOT=/skills/weekly-skill
[ -d "$SKILL_ROOT/scripts" ] || SKILL_ROOT=.
python3 -B "$SKILL_ROOT/scripts/table_probe.py" /input --survey --starter-out /app/work/columns.starter.json
```

- Inspects CSV, TSV, `.xlsx` (including Excel serial dates) and SQLite read-only; shows real sample rows (add `--redact` to mask cell values), units, dispersion columns and structural faults; skips dictionary/codebook reference files when drafting `columns.starter.json`.
- Review `columns.starter.json` against the codebook/workorder, confirm keys, target units, dispersion columns (`scale_only`), bounds and any needed intake flags, then save `/app/work/columns.json`.

## 2. Write `/app/work/columns.json`

### Standard published summary table (`layout: "summary_table"`, recommended)

```json
{
  "source": "attachments/summary.csv",
  "mapping": {
    "layout": "summary_table",
    "key_columns": ["group", "date"],
    "date_columns": ["date"],
    "missing_codes": ["NA", "-999"],
    "measurements": {
      "n": {"name": "Replicates", "dimensionless": true, "unit": "count"},
      "titer": {"name": "Titer", "unit_column": "titer_unit", "unit": "mg/L", "significant_digits": 3},
      "mean_temp": {"name": "MeanTemp", "unit_column": "temp_unit", "unit": "K"},
      "sd_temp": {"name": "SDTemp", "unit_column": "temp_unit", "unit": "K", "scale_only": true},
      "pH": {"name": "pH", "dimensionless": true, "unit": "pH", "range": [0, 14]}
    }
  }
}
```

- **Zero-friction defaults in `summary_table`**:
  - Compatible inline units (e.g. `25 ± 2 °C`, `20-30 °C`, `500 ug/L`) auto-convert cleanly to `unit`; genuine contradictions (inline unit vs `unit_column`, or incompatible dimensions) are preserved as `unit_conflict` with raw text and both units logged.
  - Omitting `layout` while providing `measurements` on summary headers auto-selects `summary_table` (`expanded: false`). If rows have no natural primary key, use `"key_columns": []` (or omit it) to clean every row independently.
  - Add `"normalize_keys": true, "case_insensitive_keys": true` when case/spacing variants of the same key should align; add `"outlier_method": "iqr"` or `"mad"` for non-destructive statistical outlier flags; add `"column_annotations": "full"` if all status/bound/qc columns are wanted unconditionally.
- **Independent dispersion (`scale_only: true`)**: for `°C`/`K`/`°F` or custom affine `unit_map`, `mean` receives offset + scale while `SD`/`SE`/`IQR` receives scale only (`25 °C → 298.15 K`, `SD 2 °C → 2 K`). Inline `25 ± 2 °C` spares `± 2` automatically.
- **Unrounded dedup & three-state audit**: `range` and whole-row duplicate checks use exact unrounded values, uncertainties, intervals, censor operators (`<`, `≤`, `>`, `≥`) and bounds before `decimal_places` or `significant_digits`; conflicting keys stay in the table with `reconciliation_status=conflict`. Check `conversion_exact`, `display_rounded` and `recoverable_from_display` in `cell_audit.csv`.
- **Dirty-table intake switches** (set on `"source": {"file": "...", ...}` only when `--survey` reports faults):
  - `skip_preamble_rows` (`"auto"` or int), `skip_blank_rows: true`, `skip_repeated_headers: true`, `skip_footer_prefixes: ["Note:", "注："]`, `ragged_rows: "quarantine"|"pad"`, `allow_replacement_char: true`, `allow_cached_formulas: true` (XLSX formulas fail closed by default), `sheet` / `table` / `encoding` / `delimiter`. Skipped rows are conserved in `skipped_records.csv`.
- **Long, wide & multi-table options**:
  - **Long/wide logs**: set `"layout": "long"` (`"analyte"`, `"value"`, `"units"`, optional `"unit_column"`, `"dispersion_column"`) or `"layout": "wide"` (`"batch"`, `"id"`, `"measurements"`).
  - **Multi-table (`tables[]`)**: use `"tables": [{"id": "t1", "source": {...}, "output_filename": "cleaned/t1.csv", "mapping": {...}}, ...]` plus optional `"cross_table_checks": [{"left": "t1", "right": "t2", "keys": ["group"]}]`.
  - **Refining `case.json`**: `--plan columns.json` may refine `source`, `sources`, `tables` or `mapping` from `case.json` while keeping `case_id` and `output_contract` locked.

## 3. Run, finalize and verify replay

```sh
SKILL_ROOT=/skills/weekly-skill
[ -d "$SKILL_ROOT/scripts" ] || SKILL_ROOT=.
python3 -B "$SKILL_ROOT/scripts/repair_records.py" --plan columns.json
```

- Unique contracted filenames in `output_contract` (e.g. a custom `.md` report or cleaned `.csv`) auto-bind; use `"output_filename"` or `"delivery_names"` when multiple targets share an extension.
- Register extra Agent-generated deliverables under `/app/output` with `--register-artifacts reports/extra.json` (or `"extra_artifacts"` in the plan) so they are hashed, verified and replayed.
- Check `/app/output/result.json` (`status == "completed"`, `all_present == true`, `contract_valid == true`, `output_contract_check.needs_agent_mapping == []`) and `report.md`.
- If `needs_agent_mapping` lists extra top-level contract fields, save verified values to `/app/work/contract_values.json` and run:

```sh
python3 -B "$SKILL_ROOT/scripts/repair_records.py" --finalize-values /app/work/contract_values.json
```

- Verify clean-room replay against read-only `/input`:

```sh
python3 -B /app/output/reproduce.py --inbox /input --bench /app/replay-work --release /app/replay-output
```

## Safeguards and pacing (64 requests / 900s)

- **True zeros** remain measured even in `missing_codes` unless `allow_zero_as_missing: true`. **Ambiguous dates** (`03/04/2026`), range flags and outliers stay verbatim with warnings. **Repeating conversions** (`33 °F → °C`) require `allow_rounded_repeating: true` + `decimal_places`/`significant_digits`.
- Budget: R1–10 survey & read codebook; R11–28 author `columns.json`; R29–48 run `repair_records.py` and inspect `report.md`/`result.json`; R49–64 finalize extra fields and run `reproduce.py`. See [qa_rules.md](docs/qa_rules.md) and [contract_and_fallbacks.md](docs/contract_and_fallbacks.md).
