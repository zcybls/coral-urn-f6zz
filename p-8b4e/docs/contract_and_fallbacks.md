# Contract handling, multi-table delivery and replay

## Input and plan resolution

The read-only input directory holds `task.md`, `case.json` (with mandatory `case_id`) and relative source files. Supply cleaning configuration either inline in `case.json` or as a reviewed plan in `/app/work` passed via `--plan columns.json`. Plans may refine `source`, `sources`, `tables`, `mapping` or `delivery_names` from `case.json`, while `case_id` and `output_contract` stay locked; harmless annotation keys (`note`, `notes`, `description`, `rule_id`, `comment`, `source_note`) are ignored safely.

Three roots (`--inbox`, `--bench`, `--release`) must remain disjoint and free of symlinks or parent traversal (`..`). Reruns may reuse `--release`; verified replacements commit atomically and restore prior files if interrupted.

## Single-table vs multi-table delivery paths

- **Single-table mode** (`source` or homogeneous `sources`): Honors `output_contract.output_filename`, top-level `output_filename`, `delivery_names` (e.g. `{"cleaned": "cleaned/main.csv", "report": "reports/quality.md", "row_lineage": "audit/row_lineage.csv"}`), and automatically binds unique contracted `.md`/`.csv` targets declared in `output_contract`. Safe relative subdirectories are created automatically.
- **Multi-table mode** (`tables: [...]`): Each table object defines a unique `id`, its own `source`/`sources` (the same `.xlsx` workbook may feed different `sheet` entries, and the same `.sqlite` snapshot may feed different `table` entries across table objects), its own `mapping`, and `output_filename` (default `cleaned/<id>.csv`). Optional top-level `cross_table_checks` verifies key overlap, coverage ratios and orphan keys across retained rows of paired tables.
- **Published summary conservation**: In `layout: "summary_table"`, `balance.json` and `result.json` record `expanded: false`, `granularity: "published_summary"` and `row_accounting` satisfying `raw_rows == cleaned_rows + duplicate_rows + quarantined_rows`. `confirm()` independently reopens all raw inputs, re-verifies every cell conversion, three-state reversibility flag, duplicate merge proof, saved CSV, `channel_metrics`, `row_lineage.csv`, `cell_audit.csv`, `skipped_records.csv` and `report.md`.

## Registering extra contract deliverables

When a case contract requires supplementary deliverables produced alongside the cleaned tables (such as a custom statistical JSON or plot), write them to `/app/output/<relative_path>` and register them on the build command:

```sh
python3 -B "$SKILL_ROOT/scripts/repair_records.py" --plan columns.json --register-artifacts reports/summary.json
```

Alternatively list them in `"extra_artifacts": ["reports/summary.json"]` inside the plan. Registered files are validated as regular non-empty non-symlink files, hashed into `artifact_sha256` and `artifacts`, protected from allowlist displacement, and embedded by bytes into `reproduce.py` so replay reproduces the complete bundle.

## Contracts, allowlists and `--finalize-values`

- `required`, `required_fields`, `properties`, `required_files`, `expected_files`, `required_artifacts` and `output_filename` are parsed from `output_contract`. Use `result_keys` in the case/plan to alias computed facts (e.g. `{"records": "cleaned", "cell_count": "source_cells"}`).
- Absent, empty, null or `["*"]` `allowed_files` publishes the full evidence bundle. A restrictive `allowed_files` list (which must include `result.json`) diverts unlisted evidence files into `/app/work/evidence/` and records `evidence_directory` in `result.json`.
- To fill unresolved top-level fields listed in `output_contract_check.needs_agent_mapping` without re-running the whole pipeline, write exact typed JSON values to `/app/work/contract_values.json` and run:

```sh
python3 -B "$SKILL_ROOT/scripts/repair_records.py" --finalize-values /app/work/contract_values.json
```

Finalization verifies the sealed receipt digest, source hashes and artifact hashes before applying updates, and rejects attempts to override verified pipeline facts or claim `status: "completed"` while blocking issues remain.

## Standalone replay

Run the generated `/app/output/reproduce.py` against the original read-only inputs into fresh work and output directories:

```sh
python3 -B /app/output/reproduce.py --inbox /input --bench /app/replay-work --release /app/replay-output
```

`reproduce.py` embeds the six script sources, the frozen merged plan, the original input SHA-256 inventory and any registered extra artifact blobs. Any modification to `/input` halts replay before writing output.
