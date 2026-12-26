# Culture table repair

Use this package to reconcile synthetic fermentation logs and other measurement tables. Install by copying the directory intact. Use a standard-library installation of CPython 3.9 or newer. Pillow and resvg-py optionally check rendered chart margins. No network connection or setup command is required.

## Directory layout

- `SKILL.md` gives a runnable column mapping and the release sequence.
- `scripts/` contains the intake probe, cell parser, record reconciler, audit tables and workspace checks.
- `docs/` explains [measurement rules](docs/qa_rules.md) and [contract handling](docs/contract_and_fallbacks.md).
- `demo/` runs a synthetic release and standalone replay in temporary directories.
- `tests/` covers data conversion, input preservation, contracts and altered evidence.

## Quickstart

From the package root, run the offline demo and unit suite.

```sh
python3 -B demo/smoke_demo.py
python3 -B -m unittest discover -s tests -v
```

Run `python3 -B demo/guardrail_probes.py` for six offline synthetic guardrail probes covering measurement handling, reconciliation and SQLite write protection. The results are not official benchmark scores.

For an actual release, prepare `task.md`, `case.json` and the original table under `/input`. Put any supplemental mapping in `/app/work/columns.json`.

```sh
SKILL_ROOT=/skills/weekly-skill
[ -d "$SKILL_ROOT/scripts" ] || SKILL_ROOT=.
python3 -B "$SKILL_ROOT/scripts/repair_records.py" --plan columns.json
```

Revisions can reuse the same output directory.

## Command line

| Entry | Flags and behavior |
|---|---|
| `repair_records.py` | `--inbox`, `--bench` and `--release` override the three disjoint roots. `--plan` names a file relative to the work directory. Omit it for a complete case. |
| `repair_records.py --reshape MAPPING SHEET` | Inspect decoded headers and rows with a mapping before publication. |
| `table_probe.py TABLE` | Override `--encoding`, `--delimiter` or `--sqlite-table` to inspect intake. |
| `repair_cells.py` | Pass an accepted JSON ledger, `--chart DIRECTORY` or `--cell TEXT`. Cell mode accepts `--unit`, `--source-unit` and `--decimal-mark`. |
| `reproduce.py` | Generated offline replay accepts the same directory flags and contains the merged plan. Use a separate output path when comparing the replay with the original run. |

Exit 0 means the command completed. Warnings may still require scientific review. Exit 2 means a failed check, invalid arguments or a partial delivery. Read `result.json` and `report.md` before interpreting data. Import identifiers as text to retain leading zeros.
