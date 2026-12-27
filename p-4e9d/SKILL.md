---
name: paper-evidence-talk
description: Build or adapt a timed, editable academic talk from a paper, with physical-page citations, verified calculations, native tables and charts, attributed baselines and distinct speaker notes.
---

# Present a paper with traceable claims

## 1. Inspect the source and design

Read `/input/case.json` and any `task.md`. Keep the same shell for all three steps.

```sh
SKILL_ROOT=/skills/weekly-skill; [ -f "$SKILL_ROOT/scripts/assemble_briefing.py" ] || SKILL_ROOT=.
python3 -B "$SKILL_ROOT/scripts/assemble_briefing.py" --inspect
```

Read `/app/work/paper_digest.md` and `paper_index.json`. Check `brief_constraints` against the audience,
language, time and filenames in the task. Free text gives hints. Structured limits govern delivery.
Count the cover once. Distinguish exact counts from `max_slides`.

## 2. Write the talk plan

Edit `talk.starter.json` into `/app/work/talk.json`. Confirm `language` (`zh` or `en`) and replace the
starter excerpts with a talk for the audience. Read the titles in order. They should explain the question,
comparison, result and limits. Keep `case_id` and `output_contract` in the case. Use `template` for a
PPTX or POTX design, or `starting_deck` to adapt a talk. Replace all example evidence.

This example requires the quoted sentence on the first physical page of `paper.txt`.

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
    "table": {"headers": ["Strain", "Titer change (g/L)"],
              "rows": [["F07", -1.2], ["F08", 0.8]]},
    "speech": {"explain": "Read each change against its named strain.",
      "qualify": "The excerpt gives no uncertainty estimate.",
      "bridge": "Close by separating direction from magnitude."}
  }]
}
```

Give each page one assertion and 1–4 beats of up to 140 characters. Explain the result, state where
it applies and lead into the next question. Each speech field allows 1–3 sentences and 500 characters.
A single paragraph also works. Omit all page times for automatic pacing or time every page.

Use a continuous `quote` on the cited physical page. For a paraphrase use `summary` with local anchors.
Preserve signs, units, group assignments and uncertainty. Cite prior authors in the quote and assertion
with `kind: "prior"`. Choose one channel per section.

- Use a native three-line `table` as above, or omit the visual for a short passage.
- For a chart use `"plot":{"categories":["F07","F08"],"values":[-1.2,0.8],"unit":"g/L","legend":"Titer change"}`.
  Set `type` to `column` (default), `bar` or `line`. For 2–4 series replace `values` with `series`,
  a list of objects with `legend` and `values`, all using the same categories and unit.
- Copy a `figure_candidates` region into `"illustration":{"file":"paper.pdf","page":2,"region":[0.1,0.2,0.9,0.7]}`
  for a 300 DPI vector or raster crop. Use a unique `caption` instead of coordinates, or supply an input PNG/JPEG.
- Use `schematic` with 2–5 source-backed `diagram` stages.

Show each `computed` result in the talk. Bind every operand to the quote or use named `inputs` with
`value, unit, file, page, quote, aggregation`. Subtract comparable percentages for `percentage points`
or `个百分点`. Keep single observations separate from means. See [QA rules](docs/qa_rules.md).

## 3. Build and verify the editable talk

```sh
python3 -B "$SKILL_ROOT/scripts/assemble_briefing.py" --plan talk.json
python3 -B "$SKILL_ROOT/scripts/assemble_briefing.py" --verify
```

Check the reopened deck, embedded notes, native data and timing. Inspect the previews, `report.md`,
`speaker_notes.md`, `evidence_map.json` and any `slide_changes.json`. Revisit each `unverified_warning`
against its source. In `validation.json` check contrast (4.5 to 1), `repair_plan`, `pacing_audit` and
`storyline_audit`. Rebuild after corrections. LibreOffice defaults to 90 seconds per export
(`SOFFICE_TIMEOUT`). SVG and PNG wireframes estimate layout. A mandatory missing PDF blocks delivery.

Check `status`, `contract_valid` and `output_contract_check.needs_agent_mapping` in `/app/output/result.json`.
For missing fields save verified JSON values in `/app/work/contract_values.json`, run
`python3 -B "$SKILL_ROOT/scripts/assemble_briefing.py" --finalize-values contract_values.json` and verify again.
Restricted releases store other evidence under `/app/work/evidence/`. See the [contract guide](docs/contract_and_fallbacks.md).
