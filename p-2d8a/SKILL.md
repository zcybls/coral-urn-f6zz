---
name: ferment-slide-patch
description: Inspect and revise named native objects in PowerPoint decks, update linked chart readings, reorder slides or generate an editable presentation while preserving protected design parts.
---

# Revise an academic presentation

## 1. Inspect the source

Read `/input/task.md` and `/input/case.json`. Confirm the language, requested corrections, units,
precision, page order and required filenames. Keep the input, work and output directories separate.

```sh
SKILL_ROOT=/skills/weekly-skill
[ -d "$SKILL_ROOT/scripts" ] || SKILL_ROOT=.
python3 -B "$SKILL_ROOT/scripts/revise_slides.py" --inspect
```

Read `/app/work/deck_inventory.md` or `deck_inventory.json`. The scan covers PPTX and POTX files
in subfolders without changing them. Use the exact shape name, type, text, table coordinates,
series, categories, cached values, embedded workbook path and speaker notes to identify each target.
Count pages, paragraphs, rows, columns, series and points from one. Layout indices start at zero.

## 2. Write the revision plan

Write `/app/work/revision.json` from `/input/task.md` and the inventory. Match every requested
correction to a specific target. Check the original text or reading, its replacement and any
required page order against the sources. For existing slides, set `starting` to the actual
input-relative PPTX path. Keep `case_id` and `output_contract` in the input case.
Preserve settings fixed there. An unchanged deck or design preview cannot fulfill a request
for edits. Replace the illustrative selectors and values below with the actual ones.

```json
{
  "starting": "assays.pptx",
  "edits": [
    {"page": 1, "action": "replace", "shape": "Heading",
     "old": "Titer by strain", "new": "Final titer by strain"},
    {"page": 1, "action": "reading", "table": "Readings", "chart": "Assay",
     "row": 2, "column": 2, "series": 1, "point": 1, "old": "8.2", "new": "9.1"}
  ]
}
```

- Use `replace` for one matching phrase or `paragraph` for one whole paragraph.
- A `cell` edit checks the original text. A `point` edit checks the chart cache and embedded cell.
  A `reading` updates both objects. Formula cells and shared bindings are protected.
- For `picture`, supply a local `file` in the original format. Review the new crop.
- All edits use original positions. Apply `page_order` last and list each retained page once.
- To build a new talk, supply a PPTX or POTX `master` and a `pages` list. Each page needs
  `heading` and at least one of `remarks`, `table` or `columns`. Optional `speaker` and
  `citation` add notes and a visible source. Keep case identifiers off the cover.
- Attach a physical-page quotation to a revision or a generated page when available, for example
  `"evidence": {"source": "paper.pdf", "page": 2, "quote": "Measured titer reached 9.1 g/L."}`.
  Use the actual paper path and page from the case. A list can cite more than one passage.

## 3. Build and verify the revised deck

```sh
python3 -B "$SKILL_ROOT/scripts/revise_slides.py" --plan revision.json
python3 -B "$SKILL_ROOT/scripts/revise_slides.py" --verify
```

Rebuild in the same output directory as needed. An absent or empty `allowed_files` publishes
the full bundle. A restrictive list diverts other evidence to `/app/work/evidence/`.

Verification reuses the saved edits. It checks source and artifact hashes, reopens every version,
and validates final chart readings against their workbooks. Check `/app/output/result.json` and
`evidence_map.json` for the source, revision selectors, version hashes and final page positions.
Compare the untouched slides, master, layouts and themes in `slide_diff.json`. Examine
`validation.json` for WCAG contrast below 4.5 and unresolved fills. Review the PDF and previews
in `visuals/` when available. LibreOffice has 90 seconds per export by default. Set
`SOFFICE_TIMEOUT` in seconds to change this limit. Missing optional tools, a timeout
and ordinary layout warnings leave the editable deck available. A missing required proof blocks completion.
A newly blank or missing page can trigger a rollback. Check `rolled_back` before delivery.

When wording, line breaks or punctuation differ, review `anchor_status` in `evidence_map.json`.
An `unverified_warning` preserves the edited page and flags the passage for manual checking.
A conflicting numeric reading or a changed sign or unit still blocks release. Supply the original
input folder with `--inbox` when replaying a revision with external evidence.

If `output_contract_check.needs_agent_mapping` lists missing keys, resolve them from the evidence.
Write typed JSON values to `/app/work/contract_values.json`, run
`python3 -B "$SKILL_ROOT/scripts/revise_slides.py" --finalize-values /app/work/contract_values.json`
and repeat verification. Confirm `contract_valid` is true and `status` is `completed`.
See [quality rules](docs/qa_rules.md) and [contracts and replay](docs/contract_and_fallbacks.md).
