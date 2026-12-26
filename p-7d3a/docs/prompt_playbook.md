# Prompt playbook for scientific figure edits

Start with the original figure and the current `locked_prompt.txt`. Read every approved line before sending it.
Treat the patterns below as checks on that prompt. Substitute only wording and positions confirmed in the source.
Preserve layout, data marks, axes, ticks, colors, frames and arrowheads throughout.
Begin every raster scenario with the full canvas. Audit the response before considering a local repair.

## Choose the edit

### Targeted spelling correction

> Find every occurrence of “Batch yeild” in the designated labels. Replace each with “Batch yield”.
> Match the surrounding weight, spacing and baseline. Keep all other glyphs and pixels in place.

Keep the entire instruction in the figure language. Never append task prose from another language.
If a typo survives, use the enlarged crop and its own `edit_zone`. Ask the editor to return the complete crop.
Compare the context around the patch before feathering. A shifted frame is a reason to repeat the local edit.

### Glossary translation

> Inspect the complete canvas, including legends, inset panels and rotated axes. Follow the numbered
> glossary from first to last and apply each pair to every occurrence. Preserve the supplied acronyms,
> variables, strain IDs and numeric labels. Use crisp, complete CJK strokes within the original boxes.

Give the model the full checklist from the generated prompt. Check each source term off against the result.
Read every translated line with a declared visual tool. A bilingual label must retain the requested order.
Search for leftover source-language words and verify that each exception is a protected identifier.

### Formula or wide banner

> Keep the entire original width and both end margins. Render CO₂ with C and O on the baseline and
> a lowered ₂. In 10⁻³, raise the minus and the three together. In μm, keep Greek mu immediately
> before the lowercase m. Preserve the degree mark in °C and the direction of ≤ and ≥.

Use the character guide in the compiled prompt. Send only the corrections required by this figure.
Inspect formulas at high zoom, then read the complete line at normal size. Check ±, decimal points,
subscripts, exponents and sample sizes individually. Reserve a padded crop for tiny glyphs that remain defective.

### Expanded title or clean deletion

> Set the exact approved title on two balanced lines at the indicated semantic break. Leave a clean
> top margin and keep every qualifier, unit, condition and sample size. Remove only the marked obsolete
> annotation. Restore its surrounding background and any continuous line underneath it without a seam.

Keep quantities with units. Read the two lines together and check their meaning against the source.
Inspect the erased region for gray traces, abrupt texture changes or breaks in neighboring arrows and frames.

## Repair the current best candidate

1. Audit the entire returned canvas and read the actual text. Save the best candidate under a stable filename.
2. List only defects you observed in `/app/work/defects.json`. Use exact worksheet tags.
3. Run `--repair-prompt defects.json` with the current worksheet. Check the locked and failing lists.
4. For 1–3 failing glossary nodes, use the Pass 2 crop and composite commands in [the workflow](../SKILL.md). Send each crop with its own edit instruction. Protect all passing boxes. For broader repairs, use the best candidate and `repair_prompt.txt`. Save each version separately.
5. Run `--audit-only` on the new file. Review the heatmap, four overlapping tiles and paired strips.
6. Read every 3× AFTER crop again. Repair defects once locally and, if necessary, repeat once. Only attest to a clean result.

```json
{
  "defects": [
    {"tag": "gas", "observed": "CO2", "defect": "The final digit is on the baseline."},
    {"tag": "old_limit", "observed": "Faint gray trace", "defect": "The deleted threshold is still visible."}
  ]
}
```

The repair prompt locks the other labels verbatim. A passing grid score cannot establish glyph correctness.
Use only the latest fingerprint for the selected candidate and supply fresh readings after any pixel change.

## Pillow touch-up on a uniform background

For a single missed typo or deletion ghost, use a small source-pixel rectangle on the current candidate.
Here is a `touchup.json` example with two independent edits. Remove any edit that does not apply.

```json
{
  "patches": [
    {"tag": "yield", "action": "replace", "zone": [40, 20, 300, 70], "text": "Batch yield (n = 6)"},
    {"tag": "old_limit", "action": "delete", "zone": [320, 35, 475, 63]}
  ]
}
```

Use coordinates from the actual candidate if it differs in size from the source. Leave a uniform exterior ring.
The helper samples the border median and rejects varying backgrounds. Keep underlying data and frames outside the zone.
For a nonuniform background or a line crossing the text, use local model repair instead.
A local crop can isolate a stubborn glyph. On uniform backgrounds the Pillow helper can remove a ghost or reset text.

```sh
WORK=/app/work
python3 -B "$SKILL_ROOT/scripts/touchup_pil.py" --base "$WORK/native.png" \
  --patches "$WORK/touchup.json" --out "$WORK/native_patched.png" --font-rules /input/font_rules.json
python3 -B "$RUNNER" --worksheet worksheet.json --audit-only native_patched.png
```

Omit `--font-rules` if no rules were supplied. Check font coverage, line breaks and contrast of at least 3.0.
For Chinese labels, `NotoSansCJK*.ttc` selects the Simplified Chinese face at index 2 unless `font_index` is supplied.
The helper writes a new PNG and reports the chosen type settings. It does not supply a visual attestation.
When no image editor is declared, first place a copy of the original raster in work and apply the same checks.
Return to [audit and release](../SKILL.md) for every candidate, including manually patched images.
