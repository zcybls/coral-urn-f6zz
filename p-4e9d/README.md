# Paper evidence talk

Build a timed academic presentation from a reviewed paper and an explicit evidence plan.
Native three-line tables and signed column, bar and line charts remain editable. Charts support one to four series. A WCAG contrast audit checks saved text against a 4.5 to 1 minimum. The package runs locally. The original paper and any template remain read-only.

## Installation and layout

Copy the whole directory into the skills folder or mount it at `/skills/weekly-skill`.
Use CPython 3.10 or newer with python-pptx, lxml and XlsxWriter for editable talks and charts.
The workbook auditor and contract checks run with the Python standard library. Install PyMuPDF and Pillow for PDF text and image crops. LibreOffice and PyMuPDF provide rendered proofs.
Fontconfig's `fc-match` is an optional font check. Missing optional renderers produce an advisory.

- `SKILL.md` gives the workflow and a minimal plan.
- `scripts/` contains the builder, paper intake, source trace, chart checker, proofing and release code.
- `docs/` describes scope, timing, source and contract checks.
- `demo/` and `tests/` create temporary synthetic inputs at runtime.
- `SUBMISSION.md` lists measured verification results. The license is MIT.

## Offline quickstart

Run from this package directory with dependencies already installed.

```powershell
python -B demo\smoke_demo.py
python -B demo\guardrail_probes.py
python -B -m unittest discover -s tests -v
```

The smoke demo builds, reopens and replays a 60-second talk. The suite includes 12 offline guardrail
probes and 115 unit tests. These local checks measure regression coverage. They give no official contest score.

Put `case.json`, any `task.md` and source documents under `/input`. The index covers PDF, TXT,
Markdown, CSV, TSV, TeX and JSON sources plus PNG and JPEG artwork. Confirm the advisory
`brief_constraints`, inferred language, physical-page text and `figure_candidates`. Use `language`
to select Chinese or English labels explicitly. Review `talk.starter.json` and save the authored plan as
`/app/work/talk.json` before building.

```sh
python3 -B scripts/assemble_briefing.py --inspect
python3 -B scripts/assemble_briefing.py --plan talk.json
python3 -B scripts/assemble_briefing.py --verify
```

`--inbox`, `--bench` and `--release` default to `/input`, `/app/work` and `/app/output`.
Use disjoint folders. Revisions can reuse the same release directory. `--plan` is relative to the work folder.
`--inspect` and `--intake` are equivalent. Both write the index, digest and `talk.starter.json` in the work directory.
Omit `--plan` if the case includes the full plan. The standalone replay accepts an optional new
`--bench` directory for preserving auxiliary evidence under a restricted output contract.

Exit 0 means the selected phase completed. Exit 2 identifies a blocker or invalid arguments.
Read `warnings` separately from `uncertainty`. Resolve missing result fields with
`--finalize-values contract_values.json` and verify again. Review the per-page `repair_plan`,
`pacing_audit` and `storyline_audit` in `validation.json`. SVG and PNG wireframes carry a
`WIREFRAME ONLY` label when a real render is unavailable. See [the contract guide](docs/contract_and_fallbacks.md)
for evidence paths, recovery and limits on adaptation.
