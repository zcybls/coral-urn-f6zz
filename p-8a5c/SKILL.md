---
name: titer-chart-studio
description: Inspect CSV, TSV or SQLite measurements and build verified publication charts with editable SVG, vector PDF, 300-DPI PNG and bilingual captions.
---

# Plot assay measurements

## 1. Advise

Read `/input/task.md` and `/input/case.json`. Check the measurement unit and what each row represents.
From the package directory, use the mounted skill when available.

```sh
SKILL_ROOT=/skills/weekly-skill
[ -d "$SKILL_ROOT/scripts" ] || SKILL_ROOT=.
python3 -B "$SKILL_ROOT/scripts/plot_assays.py" --advise
```

Open `/app/work/advisor.json`. Dictionary roles take priority over inferred types.
Use `--dictionary attachments/dictionary.json` or `--table readings` on both advice and automatic
build when needed. For multiple data files, name the intended `source` in the case or a plan.

## 2. Build

```sh
python3 -B "$SKILL_ROOT/scripts/plot_assays.py" --auto
```

This command can run on its own. It profiles the source, writes `/app/work/view.json`,
renders the selected view and checks the exports. It keeps all selected observations,
including measured zeros. Resolve missing or censored readings at the source before plotting.

For an explicit design, edit the saved view or supply a work-relative plan and run
`python3 -B "$SKILL_ROOT/scripts/plot_assays.py" --plan view.json` instead.
A minimal plan for independent observations might use the following fields.

```json
{
  "source": "attachments/titers.csv",
  "chart": {"family": "dot", "x": "strain", "y": "titer", "error": "sd", "y_label": "Titer (g/L)"}
}
```

Use ordered coordinates for trends and measured pairs for scatterplots. Select `sd`, `sem`,
`ci95` or `none` explicitly when uncertainty matters. Enable significance tests only for an
independent comparison with justified assumptions. See [chart plans](docs/contract_and_fallbacks.md).

## 3. Verify

```sh
python3 -B "$SKILL_ROOT/scripts/plot_assays.py" --review
```

Review reuses the saved view, checks raw-data SHA-256 and sample counts, then compares a fresh
render against the saved files. Check `validation.json` for two-pixel border ink, DPI and warnings.
Inspect labels, units and group sizes at print size. See [measurement checks](docs/qa_rules.md).

An open `allowed_files` list publishes `figure.svg`, `figure.pdf`, `figure.png`, `caption.md`,
`caption.txt` and `caption_zh.txt` together in `/app/output`. Keep restricted evidence in
`/app/work/evidence`. In `result.json`, check `fields`, `report`, `artifacts` and `sources`.
A completed delivery has `contract_valid` true and an empty `output_contract_check.needs_agent_mapping`.
If a required key is unresolved, supply its evidence-backed JSON value using
`--finalize-values /app/work/contract_values.json` and repeat the review. Layout advisories
remain visible in `warnings`. Correct data or contract failures before delivery.
