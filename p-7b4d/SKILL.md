---
name: paper-evidence-talk
description: Build or adapt a timed, editable academic talk from a paper, with physical-page citations, verified calculations, native charts, attributed baselines and distinct speaker notes.
---

# Present a paper with traceable claims

Read `/input/task.md` and `/input/case.json`. Confirm the audience, language, scope and time budget.
Keep the paper, supplementary material and any source presentation unchanged.
Use separate input, work and release directories.

## Phase 1 — Inspect the materials

```sh
SKILL_ROOT=/skills/weekly-skill
[ -d "$SKILL_ROOT/scripts" ] || SKILL_ROOT=.
python3 -B "$SKILL_ROOT/scripts/assemble_briefing.py" --inspect
```

Read `/app/work/paper_digest.md` and `/app/work/paper_index.json`.
The index records physical pages, extractable text, caption lines and available design checks.
Check dark surfaces, missing fonts, frozen AutoFit declarations and layout names.
Use `template` for a PPTX or POTX design. Use `starting_deck` to adapt an existing talk.
Review the starting slide inventory before replacing or removing any scientific content.

Check the case root, `output_contract` and `constraints` for timing and page requirements.
Count the cover once. For an exact target of N, prepare N minus one sections.
Treat `max_slides` as a ceiling. Resolve conflicting limits before building.

## Phase 2 — Write the evidence plan

Keep the case identifier and contract in `case.json`. Save only additional fields in `/app/work/talk.json`.
The example requires its quoted sentence on the first physical page of `paper.txt`.

```json
{
  "talk_seconds": 75,
  "opening": {
    "subject": "Titer changes across strains", "credit": "Fermentation seminar",
    "speech": {"explain": "Introduce the measured endpoint.",
      "qualify": "Limit inference to the reported batches.",
      "bridge": "Start with the signs of the changes."}
  },
  "sections": [{
    "assertion": "The recorded changes differ by 2.0 g/L",
    "support": {"file": "paper.txt", "page": 1, "kind": "measured",
      "attribution": "Batch study", "quote": "Titer change was -1.2 g/L for F07 and 0.8 g/L for F08."},
    "computed": {"value": 2.0, "formula": "0.8 - (-1.2)", "unit": "g/L"},
    "beats": ["F07 declined", "F08 rose above the reference"],
    "plot": {"categories": ["F07", "F08"], "values": [-1.2, 0.8], "unit": "g/L", "legend": "Titer change"},
    "speech": {"explain": "Use the zero line to compare directions.",
      "qualify": "The excerpt gives no uncertainty estimate.",
      "bridge": "Close by separating direction from magnitude."}
  }]
}
```

1. Give each section one assertion, one to three observations and a contiguous supporting quotation.
2. Select one evidence channel per section.
   - `measured` accepts native `plot` bars with explicit category, value, legend and unit bindings.
   - `prior` requires the original authors in the quote, attribution and visible assertion.
   - `schematic` requires two to five quoted `diagram` labels. Keep empirical data separate.
   - Use `illustration` for a cited PDF figure. Select a unique caption or a fractional region. Check the 300-DPI crop in the displayed page orientation.
   - Omit visual fields to display a short quotation.
3. State each calculation in `computed` and its result in the assertion, observations or cues.
4. Write distinct `explain`, `qualify` and `bridge` sentences for every page, including the cover.
5. Omit page times for automatic pacing or assign `seconds` on every page, summing to the total.

## Phase 3 — Build and verify the talk

```sh
SKILL_ROOT=/skills/weekly-skill
[ -d "$SKILL_ROOT/scripts" ] || SKILL_ROOT=.
python3 -B "$SKILL_ROOT/scripts/assemble_briefing.py" --plan talk.json
```

Omit `--plan` when the case is complete. Keep the internal case identifier off the cover.
Review `report.md`, `evidence_map.json` and `speaker_notes.md` against the cited pages.
Compare native chart signs, units, the zero line and the embedded workbook.
Check `talk_review.json` for timing, master and layout hashes, warnings and the retained proof.
Review `slide_changes.json` in adaptation mode. Verify any removed slides deliberately.
Inspect available previews at presentation size. Confirm any font reduction improved the fit and rehearse the transitions.

## Finalize the receipt

Reuse `/app/output` for revisions. Regular files are replaced atomically. Reject symlinks and parent traversal.
An absent or empty `allowed_files` publishes the full bundle, including `fields`, `report` and `artifacts`
in `result.json`. A restrictive list sends unlisted evidence to `/app/work`.
Check the editable talk, rendered PDF and slide PNGs together when available.
If LibreOffice or PyMuPDF is unavailable for previewing, read `warnings` and inspect the wireframes.
A valid deck can complete without optional previews. A missing required PDF blocks completion.

Read `/app/output/result.json`. Verify `case_id`, the input paths and SHA-256 hashes in `sources`,
`uncertainty` and `change_record`. Inspect `output_contract_check.needs_agent_mapping`.
Resolve missing fields from the paper and evidence map. Save the exact keys and typed JSON values in
`/app/work/contract_values.json` and apply them to the receipt without resupplying the plan.

```sh
python3 -B "$SKILL_ROOT/scripts/assemble_briefing.py" --finalize-values /app/work/contract_values.json
```

Reopen the receipt and verify that `contract_valid` is true, `needs_agent_mapping` is empty and
`status` is `completed`. Fix unresolved evidence or file errors and repeat the build and checks.

## Failure and fallback

| Finding | Recovery |
|---|---|
| Missing or scanned passage | Obtain a reviewed text transcription with physical page breaks. |
| Count or duration conflict | Reconcile the requested limits before rebuilding. |
| Unsupported calculation or category mismatch | Correct the source binding and repeat verification. |
| Optional renderer unavailable | Inspect the wireframes and review the warning. |
| Required proof absent or altered design | Keep the partial receipt and resolve the failed requirement. |

Read [QA rules](docs/qa_rules.md) and [contract and fallback guidance](docs/contract_and_fallbacks.md).

## Pace a 64-request / 900-second run

Use requests 1–10 through second 120 for intake, then 11–30 through second 390 for the evidence plan.
Use 31–50 through second 690 for assembly and proofing.
Reserve requests 51–64 and the last 210 seconds for corrections, replay and release.
