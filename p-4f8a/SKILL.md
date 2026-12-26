---
name: paper-evidence-talk
description: Build or adapt a timed, editable academic talk from a paper, with physical-page citations, verified calculations, native tables and charts, attributed baselines and distinct speaker notes.
---

# Present a paper with traceable claims

## 1. Inspect the source and design

Read `/input/task.md` and `/input/case.json`. Check the audience, language, time limit and required filenames.

```sh
SKILL_ROOT=/skills/weekly-skill
[ -d "$SKILL_ROOT/scripts" ] || SKILL_ROOT=.
python3 -B "$SKILL_ROOT/scripts/assemble_briefing.py" --inspect
```

Inspection writes `/app/work/talk.starter.json` with the actual paper and design paths.
It retains supplied sections or selects short physical-page excerpts for a first draft.
Check the evidence and design choices in `paper_digest.md` and `paper_index.json`.
Use `template` for a PPTX or POTX design, or `starting_deck` to adapt a talk.
Count the cover once when reconciling exact limits and `max_slides`.

## 2. Build the editable talk

Run the starter directly, or copy it to `talk.json` and refine that copy. Inspection regenerates the starter.
Keep `case_id` and `output_contract` in the input case.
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

Use one visual per section. Keep one assertion, one to three observations and distinct speaking cues.
Keep all readings, signs, units and strain assignments faithful to the cited physical page.
For calculated values, give a `computed` expression and state its result in the talk.

- `table` creates a native three-line table. Put category names first and units in the headers.
- For native signed columns, replace the table in this example with
  `"plot": {"categories": ["F07", "F08"], "values": [-1.2, 0.8], "unit": "g/L", "legend": "Titer change"}`.
- Use `illustration` with a PDF filename, physical page and unique caption or fractional region for a 300-DPI crop.
- Use `prior` with the original authors in both quote and assertion. Use `schematic` with two to five quoted `diagram` stages.
- Omit visual fields for a short quotation. Omit `seconds` for automatic pacing or time every page.

```sh
python3 -B "$SKILL_ROOT/scripts/assemble_briefing.py" --plan talk.starter.json
```

Omit `--plan` when the case is complete. Reuse `/app/output` for revisions.
The full bundle ships when `allowed_files` is absent or empty. Other evidence goes to `/app/work/evidence/` under a restrictive list.

## 3. Verify the saved files

```sh
python3 -B "$SKILL_ROOT/scripts/assemble_briefing.py" --verify
```

The verifier reopens the recorded plan, source hashes, deck, native data, timing and notes.
Inspect `report.md`, `evidence_map.json`, `speaker_notes.md` and the previews.
Check `slide_changes.json` after adaptation. `validation.json` lists warnings and text contrast against the 4.5 to 1 target.
A render timeout after 30 seconds leaves the editable deck and wireframes. A required missing PDF still blocks delivery.

Check `/app/output/result.json` for `contract_valid`, `status` and `output_contract_check.needs_agent_mapping`.
Only if keys need evidence-backed values, save them as a JSON object in `/app/work/contract_values.json`,
run `python3 -B "$SKILL_ROOT/scripts/assemble_briefing.py" --finalize-values /app/work/contract_values.json` and verify again.
Review `evidence_map.json` for `anchor_status` on each slide. Typography differences and paraphrases
receive `unverified_warning` and stay in the talk. Check the interpretation manually. A paraphrase
is labeled as a summary. Numeric conflicts and altered evidence still block completion.

See [QA rules](docs/qa_rules.md) and the [contract guide](docs/contract_and_fallbacks.md).
