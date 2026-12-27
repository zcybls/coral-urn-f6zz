# Pathway Style Kit

Use this offline tool to align scientific SVGs and build editable diagrams from approved lists of objects and links. It also prepares missing-art requests and accepts reviewed local backfills.

## Install and run

Copy this directory intact. Use Python 3.9 or newer. The standard library supports SVG creation and auditing. Install Pillow and resvg-py in the environment for rendered previews. Pillow also validates JPEG backfills.

From the package directory, run the self-contained demonstration and tests.

```sh
python3 -B demo/smoke_demo.py
python3 -B -m unittest discover -s tests -v
```

Run `python3 -B demo/guardrail_probes.py` for six offline synthetic guardrail probes covering SVG edits, asset counts and worksheet precedence. The results are not official benchmark scores.

For a new series, copy the JSON example in [SKILL.md](SKILL.md) into `input/case.json` and run the following command.

```sh
python3 -B scripts/unify_svg_series.py --inbox input --bench work --release output
```

| Option | Meaning | Default |
|---|---|---|
| `--inbox` | Read-only case directory | `/input` |
| `--bench` | Independent scratch folder | `/app/work` |
| `--release` | Empty output directory | `/app/output` |
| `--worksheet` | Optional supplementary JSON relative to scratch | Omitted |
| `--inspect` | Write a series inventory and starter worksheet in scratch | Off |

Run `python3 -B scripts/unify_svg_series.py --inspect --inbox input --bench work` to review the inventory in `work/series_digest.md`. Copy `work/series.starter.json` to `work/series.json`, check the panel choices, then add `--worksheet series.json` to the release command.

The worksheet fills missing case settings before discovery. Explicit panel lists, palettes, libraries and inherited locks take priority over loose files. Conflicting case settings and invalid worksheet values stop the run.

Exit 0 means inspection finished or the required delivery completed. Inspection lists unresolved choices in the digest and leaves the release directory untouched. Exit 2 signals missing delivery requirements, invalid inputs or a command error. Warnings remain available for visual review. Use a fresh release directory for each delivery.

## Layout

- `scripts/` contains the entry point, planning and composition code, CSS color math and optional visual inspection.
- `docs/` covers [evidence checks](docs/qa_rules.md) and [contract examples](docs/contract_and_fallbacks.md).
- `tests/` contains offline behavioral tests and fault injections. `demo/` creates temporary synthetic F07 artwork.
- `SUBMISSION.md` records measured verification results. [`LICENSE.md`](LICENSE.md) contains the MIT terms.

The default release includes figure files, JSON evidence, a Markdown report and a standalone replay program. Run `python3 -B output/reproduce.py --inbox input --release replayed` with the original attachments.
