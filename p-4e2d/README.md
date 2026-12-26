# Figure label proofing

Use this package to prepare approved label edits, check returned artwork, and publish a reviewed scientific figure with its evidence. It runs locally and does not call an image model or recognize text automatically.

## Installation and layout

Copy the folder to `/skills/weekly-skill` or work from its root. Use CPython 3.9 or later.
Install Pillow 9.1 or later in the runtime for PNG and JPEG work. PyMuPDF enables raster comparison for SVG.
A standard-library SVG route produces inspectable vector tiles when the renderer is unavailable.
The full synthetic suite exercises Pillow and PyMuPDF when installed.

| Location | Purpose |
| --- | --- |
| `SKILL.md` | Workflow, worksheet and container commands |
| `scripts/figure_intake.py` | Resource, language, glossary and font discovery |
| `scripts/proof_labels.py` | Prompt compilation, edits, audit and attestation |
| `scripts/review_tiles.py` | White compositing, border checks and independent tile checks |
| `scripts/canvas_tools.py` | Grid, non-destructive audit, crop, composite and repair actions in the main CLI |
| `scripts/touchup_pil.py` | Local replacement or erasure on a uniform background |
| `scripts/release_evidence.py` | Contract filtering, report, CSV and standalone replay |
| `docs/` | [Review rules](docs/qa_rules.md) and [contract mappings](docs/contract_and_fallbacks.md) |
| `demo/` and `tests/` | Temporary offline example and fault tests |

## Quickstart

Run these commands from the package root. The demo creates its own editable pilot-batch diagram and verifies the release in a temporary directory.

Run `python3 -B demo/guardrail_probes.py` for six offline synthetic guardrail probes. These are not official benchmark scores.

```sh
python3 -B demo/smoke_demo.py
python3 -B -m unittest discover -s tests -v
```

For live work use [the worksheet and command sequence](SKILL.md). Put `case.json`, `task.md` and artwork in the input directory.
Keep the approved wording separate from the reviewer's transcription. Inspect each candidate before attesting.

| Flag | Effect |
| --- | --- |
| `--inbox`, `--bench`, `--release` or `--input`, `--work`, `--output` | Set disjoint source, scratch and output directories. |
| `--worksheet NAME` | Fill undeclared case fields from a scratch JSON file. |
| `--inspect` | Write `inspect_digest.md`, `worksheet.starter.json`, `prompt.json` and `locked_prompt.txt` in scratch. No patches or boxes are required. |
| `--grid` | Generate a human coordinate reference in work. |
| `--audit-only NAME` or `--tiles NAME` | Write metrics, heatmap, overlapping tiles and comparison strips in work. |
| `--crop [TAG]` | Prepare a square context crop and its source mapping. |
| `--composite TAG IMAGE` | Align and feather a corrected crop into a new canvas. Use `--base` and `--out` for later rounds. |
| `--repair-prompt NAME` | Lock passing labels and describe the remaining defects. |
| `--native-edit NAME` | Check a whole PNG or JPEG returned to scratch by an image editor. |
| `--clean NAME` | Typeset boxed labels on a clean plate with the supplied font constraints. |
| `--prepare-only` | Stage inspection tiles for a later attestation without releasing the image. |
| `--edit-tool PATH` | Use an explicitly trusted local adapter. |
| `--attest NAME` | Check the independent reading file in scratch and finalize. |
| No action flag | Perform an editable SVG correction. |

Use `--native-edit native.png --attest reading.json` together for one-pass verification.
With visual tools, read each 3× AFTER crop independently before signing off. Repair defects locally and
reread the revised crops. Allow one or two repair rounds. Reserve `--text-only` for environments
without visual tools. The runner attempts local Tesseract where available.
`visual_verified` remains false without independent attestation. Check `actual_text_source` for provenance.
Every supplied reading is checked. The tile checker accepts `--bench`.
An audit exits 0 when the comparison runs. Check `passed` in `audit_report.json` before release.
For [local touch-ups and repair prompts](docs/prompt_playbook.md), work on a new copy and recheck all labels.
An explicit figure and label-proof path contract sends supplementary evidence to work.
Exit 2 signals invalid inputs, a failed integrity check or a conflicting supplied reading. Check the receipt and scratch index.
Advisories alone never make a valid release partial. The MIT license is in [`LICENSE.md`](LICENSE.md).
