# Ferment slide patch

Update selected presentation objects or generate an editable academic deck from a local template.
The editor keeps each version, verifies reopened chart and worksheet values and records the original page mapping.

## Install and run

Copy the whole folder to the skill directory or mount it at `/skills/weekly-skill`.
Use CPython 3.10 or newer. The standard library supports text, table and chart edits.
Install python-pptx for template builds and Pillow for new picture validation.
LibreOffice on PATH, PyMuPDF and Pillow enable visual comparison. No network service is needed.

The following commands run from this directory.

Run `python3 -B demo/guardrail_probes.py` for six offline synthetic guardrail probes. These are not official benchmark scores.

```sh
python3 -B demo/smoke_demo.py
python3 -B -m unittest discover -s tests -v
python3 -B scripts/revise_slides.py --inspect
python3 -B scripts/revise_slides.py --plan revision.starter.json
python3 -B scripts/revise_slides.py --verify
```

Put `case.json`, `task.md` and the original PPTX or POTX master in the input directory.
Review the inventory and `revision.starter.json` in `/app/work/` before choosing edit selectors.
See [the example](SKILL.md) for a plan. Omit `--plan` when the input case is complete.
Revisions can reuse the same output directory. Check `result.json` and `report.md` before sharing a deck.

## Layout and command flags

| Location | Purpose |
|---|---|
| `scripts/revise_slides.py` | Run a case or use `--edit-xml SOURCE OPERATION DESTINATION` for one slide part. |
| `scripts/deck_inventory.py` | Inspect native objects and measure WCAG contrast. |
| `scripts/cache_pair.py` | Check one chart point against its embedded workbook. |
| `scripts/slide_pixels.py` | Compare two presentations or PDFs with `--edited-pages` or `--generation`. |
| `scripts/revision_room.py` | Manage source fingerprints, contract bindings and publication. |
| `scripts/revision_anchors.py` | Record exact or advisory quotations and check cited measurements. |
| `scripts/revision_evidence.py` | Generate readable reports and standalone replay programs. |
| `docs/` | Review selection rules, contract details and limitations. |
| `demo/` and `tests/` | Create offline examples and exercise fault checks in temporary storage. |

`--inbox` selects the source root, `--bench` the work directory and `--release` the output directory.
`--plan` names a JSON file under the work directory. Exit 0 means the applicable checks passed.
Exit 2 signals invalid arguments, unmet requirements, altered evidence or rollback.
The replay programs accept `--release` and optionally `--inbox`, `--source` and `--bench`.
See [contract handling](docs/contract_and_fallbacks.md) for standalone replay.
