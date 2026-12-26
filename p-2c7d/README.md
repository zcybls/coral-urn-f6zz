# Reactor slide fit

Fit scientific content to a PowerPoint template and verify the saved deck against its source.
Migrate an earlier presentation or build a new talk from quoted passages and figure windows.

## Installation

Copy this directory intact to your skills folder or mount it at `/skills/weekly-skill`.
Use CPython 3.10 or newer. Install python-pptx for authoring and review, Pillow for picture
processing and PyMuPDF for PDF evidence and proofs. Expose LibreOffice as `soffice` or
`libreoffice` on PATH to render presentations. The template probe uses the standard library.
The tools run locally. No installation, font retrieval or network request occurs during a case.

## Quickstart

From the package directory run the smoke case and synthetic tests.

```sh
python3 -B demo/smoke_demo.py
python3 -B -m unittest discover -s tests -v
```

Run `python3 -B demo/guardrail_probes.py` for six offline synthetic guardrail probes.
Their results are not official benchmark scores.

For an actual case, read the examples in [SKILL.md](SKILL.md). Put `case.json`, `task.md`
and the named sources in the input directory. Use separate, disjoint folders.

```sh
python3 -B scripts/fit_master.py --inspect
python3 -B scripts/fit_master.py --worksheet pages.starter.json
python3 -B scripts/fit_master.py --verify
```

Use `--inbox`, `--bench` and `--release` to change the defaults `/input`, `/app/work`
and `/app/output`. Omit `--worksheet` when the case is complete. The worksheet path
is relative to the work directory. Revisions can reuse the same release directory.
Inspection saves the inventory and `pages.starter.json` under the work directory.
With a template and a draft, an omitted or empty `slides` list migrates the whole deck
in source order. Review each `unverified_warning` against the cited page before sharing.
Verification reopens the saved plan,
checks the editable chart worksheets and compares the exported notes and evidence map. The alternative entry point is `scripts/review.py`.
The crop command accepts `--sheet` and `--window`. See [QA rules](docs/qa_rules.md).

Exit 0 indicates that the requested checks passed. Exit 2 indicates invalid arguments,
an incomplete delivery or a failed integrity check. Inspect `warnings` for limitations.

## Directory layout

- `scripts/` holds template inspection, migration, slide composition, rendering and review.
- `docs/` describes [contract mapping](docs/contract_and_fallbacks.md) and measurement limits.
- `demo/` builds two slides in temporary storage, inspects them and runs standalone replay.
- `tests/` contains offline fixtures, including fault injection and rendering checks.
- `SUBMISSION.md` records actual verification results.
