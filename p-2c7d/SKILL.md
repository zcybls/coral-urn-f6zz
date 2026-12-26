---
name: reactor-slide-fit
description: Fit a fermentation presentation to a supplied PowerPoint design or compose evidence-backed slides with editable tables and charts. Verify the slide objects, speaker notes and template against the original files.
---

# Fit slides to a research template

## 1. Inspect

Read `/input/task.md` and `/input/case.json`. Keep inputs read-only. Run from the package root
when the standard skill mount is absent.

```sh
SKILL_ROOT=/skills/weekly-skill
[ -d "$SKILL_ROOT/scripts" ] || SKILL_ROOT=.
python3 -B "$SKILL_ROOT/scripts/fit_master.py" --inspect
```

Read `/app/work/input_inventory.json` or its Markdown companion. Check the chosen design,
zero-based layouts, safe area, draft placeholders and physical paper pages. Explicit `canvas`
or `template` wins over filename hints. A POTX, template, master or theme takes priority
over a prior deck. Choose `prior_deck` if several drafts tie. Inspection regenerates
`/app/work/pages.starter.json` with the selected filenames. Copy it before editing.

## 2. Build

Run the starter directly or omit `--worksheet` for a complete case. A design (`canvas` or
`template`) and a draft (`prior_deck` or `starting_deck`) are enough. Omit `slides` or
leave it empty to migrate every page in order. The builder matches cover and content
placeholders, corrects low-contrast text and removes unused placeholders. Complex layouts
scale together. Notes, native charts, embedded workbooks, merged cells and pictures stay
with their source pages.

Only list pages that need edits. For example, use
`{"slides":[{"page":2,"mode":"edit","updates":[{"placeholder":"title","old":"Draft","text":"Batch review"}]}]}`.
Check the original text and placeholder name or index in the inventory. Without a draft,
the starter uses the first readable paper excerpt or a cover alone if none is available.

For a new paper talk, supply ordered `leaves`. Replace the example with actual source passages.
Keep the case ID off the cover. Cite every displayed or spoken measurement, unit and figure identifier.
Page numbers start at one. Use `notes` for speech and `foot` only for a requested footer.

```json
{
  "leaves": [
    {"form": "opening", "headline": "Fermentation records", "byline": "Batch archive"},
    {
      "form": "chart",
      "headline": "Titer change across sample groups",
      "chart": {
        "categories": ["Early", "Late"],
        "series": [{"name": "Change (g/L)", "values": [-1.2, 2.4]}]
      },
      "notes": "Compare both groups against the same baseline.",
      "evidence": [
        {"source": "article.pdf", "page": 2, "quote": "Change (g/L) was -1.2 in Early and 2.4 in Late."}
      ]
    }
  ]
}
```

```sh
python3 -B "$SKILL_ROOT/scripts/fit_master.py" --worksheet pages.starter.json
```

Use `briefing` for text, `grid` for a three-line table and `exhibit` for a picture or PDF region.
Find additional forms and evidence rules in [QA rules](docs/qa_rules.md).

## 3. Verify

```sh
python3 -B "$SKILL_ROOT/scripts/fit_master.py" --verify
```

Verification reopens the saved plan, source pages and deck. Check `/app/output/result.json`,
`validation.json`, `speaker_notes.md`, `evidence_map.json` and the editable presentation.
Review `warnings` for fit, inherited AutoFit and fonts. Recheck passages marked
`anchor_status` = `unverified_warning` against the cited page. Layout differences or
summaries keep the slide and its edits when the readings agree. Check the signed chart labels
below the columns and confirm that the workbook, plotted readings and source agree.
Unfilled text placeholders are removed and populated ones have explicit bounds.

Inspect `proof.pdf` and the slide PNGs when available. Each LibreOffice attempt has a 30-second
timeout. An unavailable renderer leaves a warning and frame estimates. A missing required
file, conflicting reading, altered evidence file or changed master blocks completion. Reruns may reuse the output folder.

An absent or empty `allowed_files` publishes the full bundle. A restrictive list sends extra
evidence to `/app/work/evidence/`. If `output_contract_check.needs_agent_mapping` lists keys,
put their verified JSON values in `/app/work/contract_values.json`, run the build command
with `--finalize-values /app/work/contract_values.json` alone and repeat verification.
Confirm `contract_valid` is true, the mapping list is empty and `status` is `completed`.
See [contract details](docs/contract_and_fallbacks.md).
