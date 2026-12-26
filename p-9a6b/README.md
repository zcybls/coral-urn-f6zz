# Paper evidence talk

Build a timed academic presentation from a reviewed paper and an explicit evidence plan.
Native tables and signed charts remain editable. A WCAG contrast audit checks saved text against a 4.5 to 1 minimum. The package runs locally. The original paper and any template remain read-only.

## Installation and layout

Copy the whole directory into the skills folder or mount it at `/skills/weekly-skill`.
Use CPython 3.10 or newer with python-pptx, lxml and XlsxWriter for editable talks and charts.
For PDF text and image crops install PyMuPDF and Pillow. LibreOffice and PyMuPDF provide rendered proofs.
Fontconfig's `fc-match` is an optional font check. Missing optional renderers produce an advisory.

- `SKILL.md` gives the workflow and a minimal plan.
- `scripts/` contains the builder, paper intake, source trace, chart checker, proofing and release code.
- `docs/` describes scope, timing, source and contract checks.
- `demo/` and `tests/` create temporary synthetic inputs at runtime.
- `SUBMISSION.md` lists measured verification results. The license is MIT.

## Offline quickstart

Run from this package directory with dependencies already installed.

```sh
python3 -B demo/smoke_demo.py
python3 -B -m unittest discover -s tests -v
```

Run `python3 -B demo/guardrail_probes.py` for six offline synthetic guardrail probes.
Their results are not official benchmark scores.

For a real case put `case.json`, `task.md` and source documents under `/input`.
Inspect the sources and review the automatically populated starter before building.

```sh
python3 -B scripts/assemble_briefing.py --inspect
python3 -B scripts/assemble_briefing.py --plan talk.starter.json
python3 -B scripts/assemble_briefing.py --verify
```

`--inbox`, `--bench` and `--release` default to `/input`, `/app/work` and `/app/output`.
Use disjoint folders. Revisions can reuse the same release directory. `--plan` is relative to the work folder.
`--inspect` and `--intake` are equivalent. Both write the index, digest and `talk.starter.json` in the work directory.
Omit `--plan` if the case includes the full plan. The standalone replay accepts an optional new
`--bench` directory for preserving auxiliary evidence under a restricted output contract.

Exit 0 means the selected phase completed. Exit 2 identifies a blocker or invalid arguments.
Read `warnings` separately from `uncertainty`. See [the contract guide](docs/contract_and_fallbacks.md)
for evidence paths, recovery and limits on adaptation.
