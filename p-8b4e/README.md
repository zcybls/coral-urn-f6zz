# Culture table repair

Clean published scientific summary tables, fermentation logs and general measurement tables offline with CPython 3.9+ standard library only. Pillow and `resvg-py` optionally verify rendered SVG ink margins. No network access or Excel installation is required.

## Directory layout

- `SKILL.md` provides the survey-first workflow, `summary_table` and `long`/`wide` plans, dirty-table switches and release checks.
- `scripts/` contains the multi-format intake probe (`table_probe.py`), exact unit and reconciliation engine (`repair_cells.py`), single/multi-table pipeline (`repair_records.py`), metrics and report builder (`audit_tables.py`), atomic contract publisher (`delivery.py`) and workspace/replay helpers (`repair_workspace.py`).
- `docs/` explains [measurement, precision and outlier rules](docs/qa_rules.md) and [contract, multi-table and replay handling](docs/contract_and_fallbacks.md).
- `demo/` runs a synthetic release + replay and six guardrail probes in disposable temporary directories.
- `tests/` contains 94 offline unit tests covering parsing, units, published summaries, dirty CSV/XLSX resilience, multi-table cross-checks, contracts and tamper detection.

## Quickstart

From the package root, run the offline verification suite:

```sh
python3 -B demo/guardrail_probes.py
python3 -B demo/smoke_demo.py
python3 -B tests/test_resilience_and_multitable.py --ablation
python3 -B -m unittest discover -s tests -v
```

For an actual case under `/input` (with `task.md`, `case.json` and raw tables):

```sh
SKILL_ROOT=/skills/weekly-skill
[ -d "$SKILL_ROOT/scripts" ] || SKILL_ROOT=.
python3 -B "$SKILL_ROOT/scripts/table_probe.py" /input --survey --starter-out /app/work/columns.starter.json
# Review and save /app/work/columns.json, then run:
python3 -B "$SKILL_ROOT/scripts/repair_records.py" --plan columns.json
```

## Command line

| Entry | Flags and behavior |
|---|---|
| `table_probe.py TARGET` | Pass `--survey` and `--starter-out PATH` to survey a file or `/input` directory (CSV/TSV/XLSX/SQLite) and draft a plan; add `--redact` to mask sample cells. Single-file mode also accepts `--encoding`, `--delimiter`, `--sqlite-table` or `--sheet`. |
| `repair_records.py` | `--inbox`, `--bench` and `--release` override the three disjoint roots. `--plan` loads a JSON plan from work; `--register-artifacts` hashes extra pre-staged release files; `--finalize-values` overlays verified contract fields. |
| `repair_records.py --reshape MAPPING SHEET` | Inspect reshaped observations before publication. |
| `repair_cells.py` | Pass an accepted JSON ledger, `--chart DIRECTORY` or `--cell TEXT` (`--unit`, `--source-unit`, `--decimal-mark`). |
| `reproduce.py` | Standalone replay script written to release; verifies input hashes and reproduces all tables, reports and registered artifacts into a fresh destination. |

Exit 0 indicates a completed verified delivery (still review `warnings` and `report.md`). Exit 2 indicates a failed check, invalid plan or partial delivery.
