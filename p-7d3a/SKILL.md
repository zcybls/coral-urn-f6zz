---
name: fig-glyph-router
description: Correct fermentation figure labels in native raster artwork or editable SVG. Compile language-locked prompts, audit candidate images, repair local defects and verify independent label readings.
---

# Correct scientific figure labels

Use `--input`, `--work` and `--output` or their aliases `--inbox`, `--bench` and `--release`.
Preserve each original and case ID in `/input`. Work on one figure in `/app/work` and release contract files to `/app/output`.

## Rules for every edit

- Follow explicit figure-language requirements. Otherwise keep each original label in its own language.
- Never put Chinese task prose into an English edit prompt. Transcribe only the approved figure wording.
- Cover every glossary entry and every matching occurrence, including inset panels, legends and axis titles.
- Retain every qualifier, unit, condition, sign, formula, variable, sample size and uncertainty mark.
- Preserve axes, curves, scale bars, arrows, borders, backgrounds, typography and unrelated labels.
- Compare subscripts and superscripts literally. `CO₂` and `CO2` are different readings.
- Read the returned artwork independently. Never use the requested copy as evidence of what appeared.
- Keep all trial images and repair instructions in work. Run the release command only on the best candidate.

## 1. Inspect the original

```sh
SKILL_ROOT=/skills/weekly-skill
[ -d "$SKILL_ROOT/scripts" ] || SKILL_ROOT=.
RUNNER="$SKILL_ROOT/scripts/proof_labels.py"
python3 -B "$RUNNER" --inspect
```

Read `/input/task.md`, `case.json`, the original image and `/app/work/inspect_digest.md`. Check dimensions, `scenario`, `wide_banner_alert`, language and contract.
The banner alert applies at width divided by height of at least 1.8. Check both end margins carefully.
Check the language lock in `capability_scope.json` and the declared tools in `resources.yaml`. Keep environment references unexpanded.
Review all sections of `terms.json` or `terms.csv`, the `hold` list and `font_rules.json`. Keep protected spellings exact.
A `confirmed_translations` section or eight or more active glossary entries selects full-canvas `glossary_translate`.
The script discovers PNG, JPEG or SVG artwork without a worksheet. Specify `artwork` if several originals match.
An empty patch list is useful for inspection. Fill it with real label changes before final verification.

## 2. Prepare the worksheet and prompt

Copy `worksheet.starter.json` to `worksheet.json` in work. A worksheet can fill missing case keys.
Keep existing case values intact. Omit `--worksheet worksheet.json` throughout if the case is already complete.
A coordinate grid is optional. It shows normalized 0–1000 positions and original pixel coordinates.

```sh
python3 -B "$RUNNER" --grid
```

Use `grid_reference.png` only for coordinate lookup. Never send the grid to an image-edit model.
Supply a unique tag and exact original wording per target. This sample preserves the sample size.

```json
{
  "artwork": "pilot.png",
  "edition": "en",
  "patches": [
    {
      "tag": "yield",
      "kind": "typo",
      "zone": [40, 20, 300, 70],
      "was": "Batch yeild (n = 6)",
      "copy": {"en": "Batch yield (n = 6)"},
      "limit": 28
    }
  ]
}
```

Mark an absent term with `{"was":"Unused legend","not_in_figure":true}`. It needs no edit or reading.
For a repeated word, use a separate tag, `panel`, `anchor` and `zone` per location. Alternatively supply
`"occurrences":[{"panel":"A","zone":[40,20,160,70]},{"panel":"B","zone":[400,20,520,70]}]`
on a single patch. Use the expanded tag names from `prompt.json` for review.

A zone uses source pixels in left, top, right, bottom order. The right and bottom edges are exclusive.
Include old and new ink. Keep boxes separate from one another and from protected `avoid` regions.
Native edits may omit zones. SVG edits require a unique text id as the tag and a source box.
Choose `keep`, `en`, `zh`, `en-zh` or `zh-en`. Supply copy for each requested language or an exact glossary entry.
Use `hold` for invariant names and identifiers. Use `"drop": true` without `copy` for an erasure.
Use `kind: title` and set `limit` to the measured line capacity. Check the chosen breaks before editing.

```sh
python3 -B "$RUNNER" --worksheet worksheet.json --inspect
```

Check targets and protected regions in `prompt.json` and `locked_prompt.txt` against the [prompt playbook](docs/prompt_playbook.md).

| Scenario | Required checks |
| --- | --- |
| `targeted_typo` | Scan repeated spellings. Keep the entire prompt in the target language. |
| `glossary_translate` | Check every numbered pair, acronym, variable, stroke and language order. |
| `formula_fix` | Follow the character guide. Check degree marks, Greek letters, signs and digit positions. |
| `long_title_and_delete` | Balance two lines per language where needed. Check top clearance and erased areas. |

## 3. Generate a candidate

### Strategy A. Full canvas

Full-canvas native editing is the default first pass for `targeted_typo`, `glossary_translate`, `formula_fix` and `long_title_and_delete`.
Send the original artwork and `/app/work/locked_prompt.txt` to the declared image-edit tool.
Save the full response as `/app/work/native.png` at its returned resolution. A JPEG can keep its name for PNG conversion.
For editable SVG, use the [vector review route](docs/qa_rules.md).

### Strategy B. Optional local context rescue

Audit the full canvas first. Use a local crop for a surviving typo, tiny text on a wide figure or an erasure ghost.
After glossary translation (Pass 1), read every node at 3×. If only 1–3 nodes fail, lock every passing box.
In Pass 2, list the failing tags in `defects.json` and repair only those boxes, one at a time. Never regenerate the full canvas.

```sh
python3 -B "$RUNNER" --worksheet worksheet.json --base native.png --crop yield
```

Use `edit_zone` from `crop_yield.meta.json` to send the editor an exact local instruction with the enlarged `crop_yield.png`.
Ask for the entire square crop with unchanged surrounding context. Save it as `yield_fixed.png` in work.

```sh
python3 -B "$RUNNER" --worksheet worksheet.json --base native.png --composite yield yield_fixed.png --out rescued.png
```

Use the same `--base` for each crop and its composite. Start the next repair from the last accepted composite and choose a new `--out`.
Check the ±4 px alignment, `tone_match` RGB offsets, `seam_warning` and `outside_changed_pixels == 0`. Inspect the feathered edge.
Run `--audit-only rescued.png` and reread the 3× strips. Use the accepted filename throughout review and release.

## 4. Audit, read and repair

```sh
python3 -B "$RUNNER" --worksheet worksheet.json --audit-only native.png
```

Audit writes only in work. Exit 0 means diagnostics ran. Review `passed`, fingerprint, `changed_ratio`, warnings and failures in `audit_report.json`.
Require `aspect_delta <= 0.05`, no loss of a colored layer and both scenario minima below.

| Scenario | Minimum `grid_corr` | Minimum `color_cos` |
| --- | ---: | ---: |
| `glossary_translate` | 0.78 | 0.85 |
| `long_title_and_delete` | 0.84 | 0.90 |
| `targeted_typo`, `formula_fix` and fallback | 0.88 | 0.92 |

New ink on a clean 2px border sets `border_clipping` and adds a nonblocking warning. Inspect title clearance and both ends of wide figures.
The editor's file stays untouched. For local edits, audit and release use the same restored preview.
If at most 45% of pixels change by more than 12 in any visible RGB channel, the runner groups the changes,
pads each box by 10 pixels and feathers the edges inward with a 3-pixel Gaussian blur on a copy of the source.
Check `outside_changed_pixels` for exact preservation beyond the padded clusters.
For boxed deletions, the runner smooths faint residual ink using nearby background colors when the edges are consistent.
Full glossary translations and larger edits retain the whole response. Read the audit's `preview` when present.
Inspect `diff_heatmap.png`, the four overlapping 2×2 views in `tiles/` and the 3× strips in `strips/`.
Each strip shows BEFORE, AFTER and DIFF. Unboxed edits get four corners and an overview.
Use `--tiles native.png` to regenerate these views. Check that every visible change was intended.

**When a visual reader is available, read the 3× strips before signing off.** Open the AFTER crop
for each tag and transcribe the visible glyphs before comparing them with the worksheet. Never copy
a target into `observed_text` without looking at the image. For unboxed labels, locate each occurrence
in the audited canvas and inspect it at 3×. Confirm erasures, CJK strokes, curves and edge clearance.
Only ordinary whitespace and layout line breaks may differ. Check each Unicode code point, including
`µ` (U+00B5) versus `μ` (U+03BC), `−` versus `-`, `′` versus `'`, `×` versus `x` and punctuation.

**Repair any defect before attestation.** Save failing tags in `defects.json`. Make one local repair
with the editor or [touchup_pil.py](docs/prompt_playbook.md) while protecting passing labels.

```sh
python3 -B "$RUNNER" --worksheet worksheet.json --repair-prompt defects.json
```

Re-audit the repaired file and reread every 3× crop. If necessary, make one more targeted repair
and repeat those checks (1–2 rounds total). Never attest to an unresolved or unreadable label.
Save `reading.json` with the final fingerprint and one [actual reading](docs/qa_rules.md) per tag.

## 5. Release the best candidate once

Use the exact audited file and worksheet. With a visual reader, supply the independent readings.

```sh
python3 -B "$RUNNER" --worksheet worksheet.json --native-edit native.png --attest reading.json
```

For a same-size clean plate, box every change. Run `--clean plate.png --prepare-only` with the worksheet.
Read the session's 3× revised crops listed in `inspection.json`, repair any defects and finish with
`--attest reading.json` on that staged version. For Chinese labels, `NotoSansCJK*.ttc` uses SC face
index 2 unless `font_index` is explicit.

**Only in a text-only environment with no visual reader**, use the fallback below. For a clean plate
substitute `--clean plate.png` for `--native-edit native.png`.

```sh
python3 -B "$RUNNER" --worksheet worksheet.json --native-edit native.png --text-only
```

The runner attempts local Tesseract on revised crops when available. Review any OCR disagreement.
`text_only` checks language, scientific notation and pixel changes. It leaves `observed_text` null
and `visual_verified` false. `actual_text_source` identifies where the checked text came from.
`verified_count` and `all_verified` describe coverage of the selected checks.

Refresh stale readings. Confirm exit 0, `status: "completed"`, every required result key and the exact artifact filenames.
A named figure and label-proof contract normally publishes only the two artifacts and `result.json`.
Check [output rules](docs/contract_and_fallbacks.md) for explicit allowlists and supplementary work files.

Check advisories before sharing. Resolve missing files, failed geometry or incorrect readings and audit again.

Budget 64 requests and 900 seconds. Reserve 8 and 120 for intake, 20 and 300 for editing, 24 and 330 for review, and 12 and 150 for delivery.
