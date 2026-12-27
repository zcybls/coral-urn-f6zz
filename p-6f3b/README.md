# Strain inference

Audit source tables, screen exploratory associations or analyze several prespecified questions together.
The runner supports independent and paired comparisons, correlations, contingency tables and linear models.
The tools run locally and write a report, audit data and a standalone replay program.

## Install and test

Copy the complete folder into a skills directory or mount it at `/skills/weekly-skill`.
Use CPython 3.10 or newer with SQLite. Install NumPy and SciPy with conditional odds-ratio support
for inferential runs. Matplotlib provides the group, event and regression diagnostics.
Member plots use standard-library SVG. Optional PNG and PDF exports use Matplotlib or PyMuPDF.
From the package directory run these commands with the dependencies already installed.

```sh
python3 -B demo/smoke_demo.py
python3 -B demo/guardrail_probes.py
python3 -B -m unittest discover -s tests -v
```

The six offline synthetic guardrail probes use temporary data and clean up after each run.
Their results are not official benchmark scores.

The demo creates temporary paired readings, verifies the release and runs the embedded replay.
`SKILL.md` contains a working plan. `docs/` describes the input rules, failure modes and checks.
`scripts/` contains the runner, numerical routines and verifier. `tests/` contains the offline fixtures.
`SUBMISSION.md` records the measured verification results.

## Run a case

Place `case.json` with a `case_id`, `task.md` and source tables in `/input`.
Set `--inbox` to change this root. Use `--bench` for plans and extra evidence (default `/app/work`).
Use `--release` for results (default `/app/output`). Keep all three roots disjoint.
A rerun can replace a previous release for the same case. Unrecognized files and links are refused.
A failed computation or verification leaves the previous release in place.
The optional `--plan` names a JSON file relative to the work directory. It may fill missing case fields.
Use `--profile /input` for a read-only inventory. It writes `input_digest.md`, `profile_full.json` and
`study.starter.json` in the work directory. In minimal Python `-S` mode the full JSON is embedded
in the digest to preserve the two-file interface. Review `ready` and `issues` in stdout JSON even when the command exits 0.
Copy the draft to `study.json` and confirm the source and variables before running the study.
Without a plan or design the runner performs an explicitly exploratory screen across eligible tables.
Use `analysis_mode`, `quality_summary`, `exploratory_screen` and the row ledgers to refine the plan.

```sh
python3 -B scripts/test_contrasts.py --profile /input
python3 -B scripts/test_contrasts.py --plan study.json
python3 -B scripts/cross_check_stats.py --plan study.json
python3 -B /app/output/reproduce.py --inbox /input --release /app/replayed
```

An unmapped required field leaves a partial receipt with `contract_valid` false. Read
`output_contract_check.needs_agent_mapping`. Derive those fields from the immutable
`analysis_evidence.json` and write the values to `/app/work/contract_values.json`.

```sh
python3 -B scripts/test_contrasts.py --finalize-values contract_values.json
python3 -B scripts/cross_check_stats.py --plan study.json
```

The standalone value pass validates the saved release and updates the receipt. For any unmapped
`missing_files`, supply the required nonempty regular file before finalization. Its SHA-256 then joins
the evidence inventory. A values-only pass leaves the evidence unchanged.
Use `--finalize keys.json` for aliases or combine either flag with `--plan` for a fresh calculation.
Exit 0 indicates successful processing. Exit 2 indicates unresolved requirements or invalid input.
Check `warnings` and `uncertainty`. An explicitly closed result schema can restrict receipt metadata.
See [contract mapping](docs/contract_and_fallbacks.md) for restricted releases.
