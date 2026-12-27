---
name: culture-table-repair
description: Clean published scientific summary tables and long or wide assay logs from CSV, TSV, XLSX or SQLite. Preserve summary rows, true zeros, censoring limits, dispersion scaling, exact unrounded deduplication and end-to-end verifiable replay.
---

# Reconcile scientific and published summary tables

Read `/input/task.md`, `/input/case.json`, the supplied codebook and any resource notes.
Keep `/input` strictly read-only. Keep `--inbox` (`/input`), `--bench` (`/app/work`) and `--release` (`/app/output`) disjoint.
Always preserve the exact `case_id` and review `output_contract` before setting filenames or finalizing fields.

## 1. Survey inputs and generate a starter plan

Run one read-only survey across `/input` (or a single file) to inspect encodings, delimiters, XLSX sheets, SQLite tables, structural faults, real sample rows, units, missing/censored markers, dispersion columns and key uniqueness:

```sh
SKILL_ROOT=/skills/weekly-skill
[ -d "$SKILL_ROOT/scripts" ] || SKILL_ROOT=.
python3 -B "$SKILL_ROOT/scripts/table_probe.py" /input --survey --starter-out /app/work/columns.starter.json
```

- Add `--redact` if sample cell values must be masked as value shapes during intake.
- Review `columns.starter.json` against the codebook and workorder, fix any `REVIEW_UNIT` placeholders, confirm composite keys, dispersion columns (`scale_only`), bounds and intake flags, then save the reviewed plan as `/app/work/columns.json`.
- For single-file strict JSON profiling (headers, profile, repairs without row text): `python3 -B "$SKILL_ROOT/scripts/table_probe.py" /input/attachments/titers.csv`.

## 2. Choose the cleaning workflow

### Path A · Published summary tables (`layout: "summary_table"`) — recommended for aggregate transcriptions

Use `layout: "summary_table"` (aliases: `summary_clean`, `wide_summary`) whenever the source is a published summary table with one row per experimental group, treatment, timepoint or strain. It keeps `expanded: false` (never manufactures synthetic individuals from means/counts), preserves the original column order, cleans every declared metric in place, separates independent `SD`/`SE`/`IQR` scaling from affine offsets, compares whole rows on exact unrounded values, retains conflicting groups with `reconciliation_status=conflict`, and verifies disjoint row conservation (`raw_rows == cleaned_rows + duplicate_rows + quarantined_rows`).

Multi-table heterogeneous example (two sheets from one `.xlsx` delivered to custom subdirectories, with cross-table key coverage check):

```json
{
  "tables": [
    {
      "id": "thermal",
      "source": {
        "file": "study.xlsx", "sheet": "Thermal",
        "skip_preamble_rows": "auto", "skip_blank_rows": true,
        "skip_repeated_headers": true, "allow_cached_formulas": true
      },
      "output_filename": "cleaned/thermal.csv",
      "mapping": {
        "layout": "summary_table",
        "column_annotations": "compact",
        "key_columns": ["group", "date"],
        "date_columns": ["date"],
        "normalize_keys": true,
        "case_insensitive_keys": true,
        "missing_codes": ["NA", "-999"],
        "measurements": {
          "n": {"name": "Replicates", "dimensionless": true, "unit": "count"},
          "mean_temp": {"name": "MeanTemp", "unit_column": "unit", "unit": "K"},
          "sd_temp": {"name": "SDTemp", "unit_column": "unit", "unit": "K", "scale_only": true},
          "titer": {"name": "Titer", "unit_column": "titer_unit", "unit": "mg/L", "significant_digits": 3}
        }
      }
    },
    {
      "id": "chemistry",
      "source": {"file": "study.xlsx", "sheet": "Chemistry"},
      "output_filename": "cleaned/chemistry.csv",
      "mapping": {
        "layout": "summary_table",
        "key_columns": ["group"],
        "measurements": {
          "pH": {"name": "pH", "dimensionless": true, "unit": "pH", "range": [0, 14], "outlier_method": "iqr"}
        }
      }
    }
  ],
  "cross_table_checks": [{"left": "thermal", "right": "chemistry", "keys": ["group"]}],
  "delivery_names": {"report": "reports/quality_summary.md"}
}
```

- For a single summary table, place one table object's `source`, `mapping` and optional `output_filename` directly at the top level of `/app/work/columns.json`.
- **Independent dispersion (`scale_only: true` / `role: "dispersion"`)**: for `°C ↔ K ↔ °F` or custom affine `unit_map`, `mean = 25 °C → 298.15 K` while independent `sd = 2 °C → 2 K` (never `275.15 K`). Inline `25 ± 2 °C` automatically spares the `± 2` width from offsets.
- **Unrounded deduplication & three-state audit**: `range` checks and duplicate comparison always use exact unrounded values, uncertainties, interval endpoints, censor operators (`<`, `≤`, `>`, `≥`) and exact bounds before applying optional `decimal_places` or `significant_digits`. Check `conversion_exact`, `display_rounded` and `recoverable_from_display` in `cell_audit.csv` and `accepted.json`.
- **Dirty-table intake switches** (all opt-in on `source` / `sources[*]` so strict mode stays fail-closed by default):

| Observed source fault | Source option to enable | Audit location |
|---|---|---|
| Title / banner lines above header | `"skip_preamble_rows": "auto"` (or integer) | `skipped_records.csv` + `intake_accounting` |
| Blank separator / trailing rows or sparse XLSX row numbers | `"skip_blank_rows": true` | `skipped_records.csv` |
| Page-break repeated headers or footer notes | `"skip_repeated_headers": true`, `"skip_footer_prefixes": ["Note:", "Source:", "注："]` | `skipped_records.csv` |
| Ragged column widths | `"ragged_rows": "quarantine"` (or `"pad"` for short rows) | `skipped_records.csv` / `repairs.json` |
| Corrupt `U+FFFD` replacement character in one cell | `"allow_replacement_char": true` | Cell flagged `encoding_corrupt`, left blank |
| Cached XLSX formula values (`<f>` + `<v>`) | `"allow_cached_formulas": true` | `warnings` with sheet + cell coordinate |

### Path B · Long or wide individual assay logs (`layout: "long"` or `"wide"`)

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

- For long input, replace `measurements` with `"analyte": "assay", "value": "reading"`, plus `units` / `source_units` or `unit_column`. Add `"dispersion_column": "stat", "dispersion_values": ["SD", "SE", "IQR"]` when a long table mixes means and dispersion stats in the same value column.
- Arbitrary composite keys are also supported via `"key_columns": [...]` in place of `batch` + `id`.
- `layout: "aggregate"` (or omitting `mapping` on summary headers) copies decoded aggregate rows to `summary.csv` verbatim without expansion.

## 3. Run, register extra deliverables, finalize and replay

```sh
SKILL_ROOT=/skills/weekly-skill
[ -d "$SKILL_ROOT/scripts" ] || SKILL_ROOT=.
python3 -B "$SKILL_ROOT/scripts/repair_records.py" --plan columns.json
```

- Omit `--plan` when `case.json` already contains the complete mapping.
- If the workorder requires extra Agent-generated files under `/app/output` (e.g. a bespoke JSON summary or figure), write them first and pass `--register-artifacts reports/extra.json` (or list them in `"extra_artifacts"` in the plan) so they are hashed, verified and bundled into `reproduce.py`.
- Inspect `/app/output/result.json` (`status == "completed"`, `all_present == true`, `contract_valid == true`, `output_contract_check.needs_agent_mapping == []`), `report.md` (per-analyte quality table, unit conflicts, distribution diagnostics, warnings), `row_lineage.csv` and `cell_audit.csv`.
- To supply verified top-level contract fields listed in `needs_agent_mapping`, save them to `/app/work/contract_values.json` and run:

```sh
python3 -B "$SKILL_ROOT/scripts/repair_records.py" --finalize-values /app/work/contract_values.json
```

- Independently verify replay in a clean directory against the read-only inputs:

```sh
python3 -B /app/output/reproduce.py --inbox /input --bench /app/replay-work --release /app/replay-output
```

## Failure and fallback

| Finding | Action |
|---|---|
| Strict intake fails on banners, repeated headers, footnotes or XLSX formulas | Inspect `--survey` output, enable only the confirmed intake flags on that source and rerun. |
| True zero appears in `missing_codes` | Kept measured by default unless codebook authorizes `allow_zero_as_missing: true`. |
| Embedded unit disagrees with `unit_column` or `source_unit` | Recorded as `unit_conflict` with both units and raw text preserved; verify against source before editing mapping. |
| Ambiguous date (`03/04/2026`), physical range flag or IQR/MAD statistical outlier | Preserved verbatim with explicit flag and warning; never silently deleted or imputed. |
| Repeating unit conversion (e.g. `33 °F → °C`) | Held by default; enable `allow_rounded_repeating: true` together with `decimal_places` or `significant_digits` only when the workorder authorizes rounding. |

See [quality rules](docs/qa_rules.md) for units, censoring, precision audit and outlier rules, and [contract handling](docs/contract_and_fallbacks.md) for multi-table paths, extra artifacts and replay.

## Pace a 64-request / 900-second run

- Requests 1–10 (0–150s): Read `task.md`, `case.json`, codebook and run `table_probe.py /input --survey --starter-out /app/work/columns.starter.json`.
- Requests 11–28 (150–420s): Verify keys, units, dispersion columns (`scale_only`), bounds, dirty-table switches and `output_contract` paths; save `/app/work/columns.json`.
- Requests 29–48 (420–700s): Run `repair_records.py --plan columns.json` (plus `--register-artifacts` if needed), inspect `report.md`, `cell_audit.csv` and `result.json`, fix any blockers.
- Requests 49–64 (700–900s): Apply `--finalize-values` if contract fields need mapping, run `reproduce.py` check and confirm final receipt integrity.
