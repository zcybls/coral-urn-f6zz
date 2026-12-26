# Titer chart studio

Create data-backed journal figures from one local table. The advisor explains how field types affect chart choice.
The renderer delivers one or more panels, a numerical ledger, English and Chinese captions and an independent review.

## Install

Copy the package into a skills directory or mount it at `/skills/weekly-skill`.
Use CPython 3.10+ with SQLite. The advisor uses the standard library.
Rendering requires Matplotlib and Pillow. Install SciPy with `tukey_hsd` support for tests, t intervals and OLS bands.
PyMuPDF adds a PDF text, drawing and raster check. All processing is offline.

## Quickstart

From the package directory, run the temporary demo and the tests.

```sh
python3 -B demo/smoke_demo.py
python3 -B demo/guardrail_probes.py
python3 -B -m unittest discover -s tests -v
```

The six offline synthetic guardrail probes use temporary data and clean up after each run.
Their results are not official benchmark scores.

For a case, supply `case.json` with a `case_id`, `task.md` and the original table in `/input`.
Use the plan in [SKILL.md](SKILL.md) or put all fields directly in the case.
Keep the work and output directories separate. Refinements can reuse the same output directory.
Open releases deliver editable SVG, vector PDF, 300-DPI PNG and `caption.md` together.

```sh
python3 -B scripts/plot_assays.py --advise --plan view.json
python3 -B scripts/plot_assays.py --plan view.json
python3 -B scripts/plot_assays.py --review --plan view.json
python3 -B /app/output/reproduce.py --inbox /input --release /app/replayed
```

- `--inbox`, `--bench` and `--release` default to `/input`, `/app/work` and `/app/output`.
- `--plan` supplies work-relative additional settings. Omit it for a self-contained case.
- `--advise` accepts an optional table path or case folder. Use `--dictionary` and `--table` as needed.
  The advisor prints JSON. Case mode and an explicit work directory also store `advisor.json`.
- `--review` or `--verify` reopens a published case and compares a fresh render against the saved files.
- Check `output_contract_check.needs_agent_mapping` in `result.json`. Apply supported values with
  `--finalize-values /app/work/contract_values.json`, reopen the receipt and repeat the review.
- Exit 0 indicates success. Exit 2 indicates an invalid invocation or an unresolved delivery.
  Soft warnings can accompany a completed figure.

## Layout

`scripts/titer_plot_advisor.py` profiles the source and recommends charts.
The other scripts handle chart plans, statistics, rendering, delivery and verification.
`demo/` builds a two-panel figure and checks a standalone replay. `tests/` contains the synthetic cases.
`docs/` explains [measurement checks](docs/qa_rules.md) and [field mapping](docs/contract_and_fallbacks.md).
`SUBMISSION.md` records measured results and limits. The package uses the MIT license.
