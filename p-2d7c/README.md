# Strain inference

Check recorded study variables, profile source tables and estimate paired, independent, binary or regression contrasts.
The tools run locally and write a report, audit data and a standalone replay program.

## Install and test

Copy the complete folder into a skills directory or mount it at `/skills/weekly-skill`.
Use CPython 3.10 or newer with SQLite. Install NumPy and SciPy with conditional odds-ratio support
for inferential runs. Matplotlib provides the group, event and regression diagnostics.
The member plots are plain SVG and require no plotting library.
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
Set `--release` to an empty folder (default `/app/output`). Keep all three roots disjoint.
The optional `--plan` names a JSON file relative to the work directory. It may fill missing case fields.
Use `--profile /input` for a read-only inventory. It writes `input_digest.md` and `study.starter.json`
only in the work directory. Review `ready` and `issues` in stdout JSON even when the command exits 0.
Copy the draft to `study.json` and confirm the source and variables before running the study.
Supply `--finalize keys.json` to map additional contract fields.

```sh
python3 -B scripts/test_contrasts.py --plan study.json
python3 -B scripts/cross_check_stats.py --plan study.json
python3 -B /app/output/reproduce.py --inbox /input --release /app/replayed
```

Use the original plan and bindings on both verification commands. Omit `--plan` for a complete case.
Exit 0 indicates successful processing. Exit 2 identifies a blocker or invalid arguments.
Check `warnings` for qualified results and `uncertainty` for unresolved requirements.
See [contract mapping](docs/contract_and_fallbacks.md) for restricted releases.
