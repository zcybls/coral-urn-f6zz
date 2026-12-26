---
name: reactor-slide-fit
description: Adapt a prior academic presentation to a frozen PowerPoint template or compose source-backed paper slides, then verify object hashes, geometric fit and rendered text.
---

# Fit research slides to a supplied template

Read the task, case and scientific source pages under `/input` before editing.
Use `canvas` or the case's `template` to identify the design. Keep all inputs read-only.
If discovery is needed, check that a template, master, theme or POTX was chosen over a draft or prior deck.
Store settings under `/app/work` and deliver to `/app/output`. Keep all three directories disjoint.
Keep the original `case_id` out of the cover.

## Inspect the design

```sh
SKILL_ROOT=/skills/weekly-skill
[ -d "$SKILL_ROOT/scripts" ] || SKILL_ROOT=.
python3 -B "$SKILL_ROOT/scripts/master_map.py" /input/seminar.pptx --layout-index 0
```

Check the inherited background, protected parts, font family, keep-out regions and available area.
Layout indices start at zero on the first master. A blank layout is preferred when available.
Review complex imagery or gradients manually before accepting the inferred contrast.

## Choose a route

- To migrate slides, provide `prior_deck`. Omitted pages default to `keep`.
  Use `slides` to declare each one-based `page` and its `mode`.
  Use `edit` with `updates` for approved placeholder text. Verify the original value with `old`.
  Keep notes, pictures, chart caches and embedded workbooks intact.
- To compose slides from a paper, provide ordered `leaves`.
  Give each slide a `headline`, a `form` and any `notes` or `foot`.
  For each displayed or spoken measurement or figure ID, supply a contiguous physical-page quote.
  Use a list of `evidence` entries for multiple passages. Verify each one against the original.
  Never infer numerical readings from unlabeled picture pixels.

## Minimal paper plan

Save the following object as `/app/work/pages.json`. The case supplies its ID and output contract.
Replace the example wording with evidence from the supplied files.

```json
{
  "canvas": "seminar.pptx",
  "leaves": [
    {
      "form": "opening",
      "headline": "Fermentation records",
      "byline": "Batch archive"
    },
    {
      "form": "briefing",
      "headline": "Archived measurements",
      "points": ["The median titer was 8.20 g/L."],
      "evidence": [
        {"source": "article.txt", "page": 1, "quote": "The median titer was 8.20 g/L."}
      ]
    }
  ]
}
```

## Select a form

Use `scores` for two to four readings and `grid` for a rectangular native table.
Apply `reference_rows` or `emphasized_rows` to numbered data rows, excluding the header.
Choose `versus` or `triple` for two or three comparison columns.
Use `stages` for a left-to-right sequence of three to five steps.
Use `exhibit` with `art` and `points` to show a figure. PDF `sheet` numbers start at one.
Check the crop window, axis labels, figure IDs and white backing on a dark slide.

## Build and verify the deck

```sh
SKILL_ROOT=/skills/weekly-skill
[ -d "$SKILL_ROOT/scripts" ] || SKILL_ROOT=.
python3 -B "$SKILL_ROOT/scripts/fit_master.py" --worksheet pages.json
python3 -B "$SKILL_ROOT/scripts/fit_master.py" review --worksheet pages.json
```

Omit `--worksheet` on both commands for a complete case.
Inspect `page_diff.json`, `object_audit.csv`, `report.md` and available full-size previews.
Confirm each populated placeholder has explicit coordinates and unused placeholders are removed.
Keep inherited short titles. Check that overflowing titles wrap and fit at 14 to 28 pt, vertically centered.
Fill a footer only when requested.
Confirm the table contrast is at least 4.5 to 1 and picture distortion is at most 2%.
A refit may reduce affected pages by one point per step, up to four times above role floors.
Accept only strict rendering improvements. Clean pages must retain their type sizes.
Review [QA rules](docs/qa_rules.md) and [contract details](docs/contract_and_fallbacks.md).

## Finalize the receipt

Reuse `/app/output` for revisions. Regular files are replaced atomically. Reject symlinks and parent traversal.
An absent or empty `allowed_files` publishes the full bundle, including `fields`, `report` and `artifacts`
in `result.json`. A restrictive list sends unlisted evidence to `/app/work`.
Check `adapted.pptx`, the rendered PDF and the numbered PNGs together when available.
If LibreOffice or PyMuPDF is unavailable, read `warnings` and inspect the measured frames.
A valid deck can complete without optional previews. A missing required PDF blocks completion.

Read `/app/output/result.json`. Verify `case_id`, the input paths and SHA-256 hashes in `sources`,
`uncertainty` and `change_record`. Inspect `output_contract_check.needs_agent_mapping`.
Resolve missing fields from the source pages and object audit. Save the exact keys and typed JSON values in
`/app/work/contract_values.json` and apply them to the receipt without resupplying the plan.

```sh
python3 -B "$SKILL_ROOT/scripts/fit_master.py" --finalize-values /app/work/contract_values.json
```

Reopen the receipt and verify that `contract_valid` is true, `needs_agent_mapping` is empty and
`status` is `completed`. Fix unresolved evidence or file errors and repeat the build and checks.

## Failure and fallback

| Finding | Response |
|---|---|
| Missing quote or repeated title and footer | Correct the plan and rerun from the source. |
| Frozen AutoFit conflict | Preserve the template bytes and review the disclosed warning. |
| Optional renderer absent | Inspect the measured frames and open the slides manually. |
| Required proof absent or clipping unresolved | Keep the receipt partial and identify the affected pages. |
| Changed source, slide object or protected part | Withhold the release and rebuild from intact inputs. |

## Budget

Use up to 64 requests and 900 seconds. Reserve 10 requests and 120 seconds for inspection,
18 and 240 for the page plan, 22 and 360 for generation and bounded render passes,
and 14 and 180 for reopening and delivery. Stop retries when verification needs the remaining time.
