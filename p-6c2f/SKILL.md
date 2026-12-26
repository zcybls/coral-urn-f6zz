---
name: fig-glyph-router
description: Correct fermentation figure labels in native raster artwork or editable SVG. Compile language-locked prompts, audit candidate images, repair local defects and verify independent label readings.
---

# Correct scientific figure labels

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
WORK=/app/work
python3 -B "$RUNNER" --inspect
```

Read `/input/task.md`, `case.json`, the original image and `/app/work/inspect_digest.md`. Check dimensions, `scenario`, `wide_banner_alert`, language and contract.
The banner alert applies at width divided by height of at least 1.8. Check both end margins carefully.
Read `/app/environment/resources.yaml` and `/input/environment/resources.yaml` when present.
Inspect any `capability_scope.json` and the local inbox resource declarations listed in the digest.
Identify the declared image-edit tool and VLM or OCR reader. Invoke them through their platform interfaces.
Inspect `terms.json`, `terms.csv` and `font_rules.json`. Confirm glossary direction and protected acronyms.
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

Use this only if the full-canvas edit leaves a stubborn typo, tiny text on a wide figure or an erasure ghost
on a uniform background. Audit the full result first. Use the affected worksheet tag and the best candidate.

```sh
python3 -B "$RUNNER" --worksheet worksheet.json --base native.png --crop yield
```

Use `edit_zone` from `crop_yield.meta.json` to send the editor an exact local instruction with the enlarged `crop_yield.png`.
Ask for the entire square crop with unchanged surrounding context. Save it as `yield_fixed.png` in work.

```sh
python3 -B "$RUNNER" --worksheet worksheet.json --base native.png --composite yield yield_fixed.png --out rescued.png
```

Check the alignment offset and `seam_warning`. Inspect the feathered edge and nearby strokes.
Use the same `--base` for crop and composite. Audit `rescued.png` and use its name throughout if it wins review.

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
If at most 45% of pixels change by more than 18 in any visible RGB channel, the runner groups the changes,
pads each box by 10 pixels and feathers the edges inward with a 3-pixel Gaussian blur on a copy of the source.
Full glossary translations and larger edits retain the whole response. Read the audit's `preview` when present.
Inspect `diff_heatmap.png`, the four overlapping 2×2 views in `tiles/` and the 3× strips in `strips/`.
Each strip shows BEFORE, AFTER and DIFF. Unboxed edits get four corners and an overview.
Use `--tiles native.png` to regenerate these views. Check that every visible change was intended.

Whenever a VLM or OCR tool is available, read every corrected label from the audited image.
Inspect each line break, CJK stroke, Greek letter, sign and exponent. Check every requested erasure visually.
Use the full view to catch clipping, changed curves and damage to nearby frames or arrows.
Save `reading.json` with the latest audit fingerprint and one observation per tag in either [reading format](docs/qa_rules.md).
Readback tolerates equivalent spacing, wrapping and full-width colons, parentheses or commas. Match every other glyph exactly.

If any defect remains, list failing tags in `defects.json` and preserve the best candidate.

```sh
python3 -B "$RUNNER" --worksheet worksheet.json --repair-prompt defects.json
```

Send the best candidate and `repair_prompt.txt` to the image editor. Preserve all passed labels verbatim.
Use up to two or three targeted repair rounds. Re-audit and read each new candidate.
A local crop can isolate a stubborn glyph. On uniform backgrounds the Pillow helper can remove a ghost or reset text.

```sh
python3 -B "$SKILL_ROOT/scripts/touchup_pil.py" --base "$WORK/native.png" \
  --patches "$WORK/touchup.json" --out "$WORK/native_patched.png" --font-rules /input/font_rules.json
python3 -B "$RUNNER" --worksheet worksheet.json --audit-only native_patched.png
```

Omit `--font-rules` if absent. Use a new destination. See [local repair examples](docs/prompt_playbook.md).
Choose a verified improvement. Keep unresolved visual defects visible in the review notes.

## 5. Release the best candidate once

Pass the same editor response and worksheet used for audit. The fingerprint covers the final pixels and PNG bytes.

```sh
python3 -B "$RUNNER" --worksheet worksheet.json --native-edit native.png --attest reading.json
```

If no visual reader is declared, use the alternative below. Never fabricate readings.

```sh
python3 -B "$RUNNER" --worksheet worksheet.json --native-edit native.png --text-only
```

A text-only release records `visual_verified: false`, zero verified labels and `UNVERIFIABLE_BITMAP_OCR`.
Refresh stale readings. Confirm exit 0, `status: "completed"`, every required result key and the exact artifact filenames.
A named figure and label-proof contract normally publishes only the two artifacts and `result.json`.
Check [output rules](docs/contract_and_fallbacks.md) for explicit allowlists and supplementary work files.

| Finding | Response |
| --- | --- |
| Soft rendering advisory or tolerable drift | Review the warning and retain a valid completed release. |
| Missing required file, failed geometry or wrong reading | Correct the source of the failure, then audit again. |
| Text-only environment | Record the visual limitation and preserve all structural evidence. |

Budget 64 requests and 900 seconds. Reserve 8 and 120 for intake, 20 and 300 for editing, 24 and 330 for review, and 12 and 150 for delivery.
