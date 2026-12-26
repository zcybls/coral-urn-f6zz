---
name: ferment-slide-patch
description: Revise selected PowerPoint text, tables, pictures or linked chart readings while preserving untouched slides and design parts. Reorder pages or build an editable academic deck from a supplied template.
---

# Revise an academic presentation

Read `/input/task.md`, `/input/case.json` and the source presentation.
Confirm the language, requested changes, page order, measurement units and precision.
Keep source files read-only. Use disjoint input, work and output directories.
Check whether the contract requires rendered previews and which artifacts it allows.

## Inspect the source and choose a route

- Use `starting` for an existing deck and supply `edits`, `page_order` or both.
  Every page selector refers to the original sequence. Apply edits before reordering.
- Use `master` with a nonempty `pages` list for a new presentation.
  Each page needs `heading` and one or more of `remarks`, `table` or `columns`.
  Optional `speaker` and `citation` fields add notes and a visible source line.
  Keep case identifiers out of visible cover text. Use slide language appropriate to the audience.
- Confirm each edit against the source. Select native text, table and chart objects by their names.
  Number pages, paragraphs, rows, columns, series and points from one.
  Choose a template layout by its zero-based index.

## Minimal plan

The following plan corrects an existing two-page presentation and retains both pages.
Save the supplemental fields to `/app/work/revision.json`.
Keep `case_id` and `output_contract` in the input case.

```json
{
  "starting": "assays.pptx",
  "edits": [
    {
      "page": 1,
      "action": "replace",
      "shape": "Heading",
      "old": "Titer by strain",
      "new": "Final titer by strain"
    },
    {
      "page": 1, "action": "reading",
      "table": "Readings", "chart": "Assay",
      "row": 2, "column": 2, "series": 1, "point": 1,
      "old": "8.2", "new": "9.1"
    }
  ],
  "page_order": [2, 1]
}
```

## Select the smallest change

- `replace` matches a unique phrase across adjacent styled runs. Fields and line breaks are boundaries.
- `paragraph` replaces the entire selected paragraph. Name the shape and set `paragraph`.
  The previous wording is read from the file. Supply `old` to enforce an exact match.
- `cell` requires the complete old value. `point` checks the chart cache and workbook cell.
- `reading` updates a cell and a point together. Check that their labels and units agree.
- `picture` takes a local `file` and resets a prior crop by default. Inspect the full frame.
- List each retained page once in `page_order`. Omitted pages are deleted.
  Review links, sections and custom shows before requesting deletion.

## Build and verify the revision

```sh
SKILL_ROOT=/skills/weekly-skill
[ -d "$SKILL_ROOT/scripts" ] || SKILL_ROOT=.
python3 -B "$SKILL_ROOT/scripts/revise_slides.py" --plan revision.json
```

Omit `--plan` when the case already contains the full plan.
The default roots are `/input`, `/app/work` and `/app/output`.
Inspect `result.json` for completion, warnings, file locations and any rollback.
Compare `versions/v0/slides.pptx` with the source and open the last version beside `revised.pptx`.
Read `report.md`, `change_log.md`, `content_map.json` and `slide_diff.json`.
Check the enlarged previews in `visuals/` for wraps, clipping, data labels and signs.
For repeated point edits, check each final value against both the chart cache and the final workbook.
Verify any added notes and confirm that active AutoFit is removed only on edited or new slides.
Compare untouched slide, master and theme hashes with the original.
Use [quality rules](docs/qa_rules.md) and [contracts and replay](docs/contract_and_fallbacks.md).

## Finalize the receipt

Reuse `/app/output` for revisions. Regular files are replaced atomically. Reject symlinks and parent traversal.
An absent or empty `allowed_files` publishes the full bundle, including `fields`, `report` and `artifacts`
in `result.json`. A restrictive list sends unlisted evidence to `/app/work`.
Check `revised.pptx`, the rendered PDF and the PNGs under `visuals/` together when available.
If LibreOffice or PyMuPDF is unavailable, read `warnings` and inspect the editable slides manually.
A valid deck can complete without optional previews. A missing required PDF blocks completion.

Read `/app/output/result.json`. Verify `case_id`, the input paths and SHA-256 hashes in `sources`,
`uncertainty` and `change_record`. Inspect `output_contract_check.needs_agent_mapping`.
Resolve missing fields from the change log and reopened deck. Save the exact keys and typed JSON values in
`/app/work/contract_values.json` and apply them to the receipt without resupplying the plan.

```sh
python3 -B "$SKILL_ROOT/scripts/revise_slides.py" --finalize-values /app/work/contract_values.json
```

Reopen the receipt and verify that `contract_valid` is true, `needs_agent_mapping` is empty and
`status` is `completed`. Fix unresolved evidence or file errors and repeat the build and checks.

## Failure and fallback

| Finding | Action |
|---|---|
| Ambiguous wording or dynamic field | Narrow the selector to an ordinary run or paragraph. |
| Formula, external workbook or shared part | Obtain an editable unambiguous source before changing data. |
| Already identical value | Verify the selected value and keep the version byte-identical. |
| Optional renderer unavailable | Review the XML evidence and inspect the deck in the intended viewer. |
| Changed locked part or mismatched reading | Withhold the inconsistent release and inspect the source. |
| New visual regression | Inspect the restored original and the retained attempted version. |

## Pace a 64-request / 900-second run

1. Use requests 1–12 through second 150 for source and contract inspection.
2. Use requests 13–32 through second 420 for selectors, evidence and versioned edits.
3. Use requests 33–52 through second 720 for reopening, render comparison and review.
4. Reserve requests 53–64 and 180 seconds for replay and final delivery.
