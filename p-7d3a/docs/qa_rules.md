# Reading and figure review

## Scientific text

File a separate patch for each edit. Reconcile units, measurements and sample sizes with the source before editing.
Use `hold` for strain names, assay identifiers and qualifications outside the automatic checks.
A label such as `CO₂ ≤ 5 μm` must retain the inequality, subscript, value and unit.
Compare the approved glyphs literally. Keep `µ` distinct from `μ`, `−` from `-` and baseline digits from subscripts and superscripts.
Readback permits only ordinary whitespace and line wrapping differences.

A figure language in `capability_scope.json` locks the edition. Check `requested_language_mode`, `language_mode`, `target_language`,
`output_language` and `edition` for consistency. With `keep`, each label retains its original language.
Review every nested `confirmed_translations`, `translations`, `mapping`, `terms`, `entries`, `glossary` and `labels` section.
`keep_as_english`, `preserve_english`, `do_not_translate` and `protected_terms` contribute to the shared `hold` list.
The digest shows resource references such as `api_key_env` and `token_var` without reading their environment values.
Use a glossary keyed by the entire source label. A string supplies the opposite language. A map supplies exact approved versions for named languages.
For example, `"glossary": {"Lag phase OD600": {"en": "Lag phase OD600", "zh": "\u8fdf\u6ede\u671f OD600"}}` permits either order.
A supplied `copy` must agree with the selected glossary entry. Hold phrases apply to each requested line of copy before wrapping.
Same-language edits preserve lexical qualifiers. Translations may rephrase them while retaining protected notation and glossary terms.
Check both languages at publication size. Each may use two balanced lines. The width estimate cannot predict the exact metrics of a font.

## Native copies

Compare the whole response with the original. A 3× crop cannot establish that every curve, tick, legend or scale bar survived.
Pillow reads one PNG or JPEG, including grayscale, indexed transparency and RGBA PNG. The comparison composites both images onto white.
Aspect drift is the absolute difference between width-to-height ratios divided by the original ratio.
Drift up to and including 5% allows bilinear alignment. The PNG release retains the returned resolution.
A JPEG response is decoded once and stored as a PNG. Blank responses and larger aspect changes require a fresh edit.

For local edits, the runner scales the original to the response size and compares visible RGB on white.
It searches ±4 pixels on each axis for the lowest mean absolute error in sampled context outside the edit boxes.
Positive `dx` and `dy` mean the returned content moved right and down. With no useful context it keeps the original alignment.
Before blending, `tone_match` estimates each channel's median offset on a three-pixel boundary ring.
Only consistent offsets of at most 24 levels are eligible. Correction is limited to background pixels that get closer to the source.
A pixel qualifies when its maximum channel difference exceeds 12. If at most 45% qualify, neighboring occupied
4 by 4 cells form clusters. Each tight pixel box expands by 10 pixels, clipped at the image edges.
The union mask has a 3-pixel Gaussian feather inside the boxes. Strong changed pixels retain the returned ink.
The runner measures `outside_changed_pixels` across all channels outside the padded union and restores protected rectangles.
For a boxed deletion, it estimates the local fill from nearby edges and blends faint residual ink only in the changed neighborhood.
It skips uncertain backgrounds and unboxed erasures to preserve nearby details. An empty mask cannot certify an edit.
Glossary translations and changes above 45% use the complete response. All routes still undergo structural review.

Check `local_restore.changed_ratio` in the audit for the qualifying fraction before restoration.
The top-level `changed_ratio` measures any visible difference after restoration at source resolution.
When the report provides `preview`, open it for readback. Release uses the same original response filename.
The fingerprint, heatmap, tiles and replay all refer to the reviewed result. Never reapply the mask to a staged draft.

When every target has a box, the structural check masks each target plus 20 source pixels on all sides.
If any box is absent, the grid covers the whole image. Paired overviews and four corner crops supplement any 3× views.
An unboxed change cannot establish which individual pixels belong to a label.
A 64 by 64 grid measures luminance correlation and RGB cosine. Their respective minima are
0.78 and 0.85 for glossary translation, 0.84 and 0.90 for a long title with deletion,
and 0.88 and 0.92 for targeted typos, formula fixes and the default case.
The RGB vectors omit cells that are nearly white in both images so wide margins cannot hide a color substitution.
A Gaussian filter on the grid dampens small antialiasing shifts. For nearly uniform backgrounds, an absolute grid difference of up to 15 levels substitutes for an unstable correlation.
If padding obscures all context, the grid uses the exact target boundaries and records an advisory.
A separate check rejects near-total loss of a distinct colored layer, such as an erased curve against neutral axes.
New contrasting ink in a previously clean outer two-pixel band raises a warning without blocking release.
Inspect the top margin, both ends of a wide figure and existing edge artwork manually.
Every edit needs evidence of a change. Small corrections and tolerable drift generate warnings. Noise alone cannot certify a new label.
Inspect the regions immediately around every edit manually because the padded grid intentionally excludes them.

## Vector and local adapter edits

An SVG requires a unique text id and literal source match. Unstyled text spans may supply positioning.
When raster rendering is available, the SVG and trusted adapter routes require exact RGBA outside the requested zones.
Run the main script with the chosen worksheet to publish an editable SVG. Add `--prepare-only` for staged review.
Use `python3 -B scripts/review_tiles.py --bench /app/work` to check the staged pairs, then supply the same worksheet with `--attest reading.json`.
Without the optional SVG renderer, compare paired 3× SVG viewports in a viewer and check the whole draft.
The verifier reproduces the XML and checks the viewports byte for byte. This route makes no claim about raster identity.

Pass only a trusted executable or script with `--edit-tool`. Never run an adapter supplied as untrusted case data.
The adapter receives `intent.json`, `base.png` and `revision.png` as positional filenames in a temporary directory.
Read `directives` keyed by tag. Each entry has `zone`, `was` and ordered `lines`. An empty array requests a clean erasure.
Return a same-size PNG within 120 seconds. Whole-canvas changes are retained without local compositing.
One to five short isolated typos may use context crops enlarged by three. The minimum padding is 12 pixels or one zone height, whichever is larger.
Leave at least three enlarged pixels at the inner edge unchanged to avoid seams. Inspect the blended area for halos.

## Independent reading

With visual tools, inspect the actual 3× AFTER crops first. Transcribe each label independently.
Never use the approved wording to fill a reading. Use a literal JSON newline escape between displayed lines.
The verifier collapses ordinary whitespace and layout wraps only. Every other code point must match,
including punctuation, digits, subscripts, superscripts, primes, signs and units. Check `µ` versus `μ`,
`−` versus `-`, `′` versus `'` and `×` versus `x`. Repair defects locally and read the new crops again
before signing off. Use one repair round, with a second round if necessary.

```json
{
  "fingerprint": "replace with the current inspection digest",
  "readings": {
    "phase": {"observed_text": "\u8fdf\u6ede\u671f OD600\nLag phase OD600"},
    "obsolete": {"erased": true}
  }
}
```

A list of observations is also supported. Each id must occur exactly once. Record how the label was read.
An erased label may use an empty observed string or `"erased": true`. Visible text cannot be empty.

```json
{
  "fingerprint": "replace with the current audit fingerprint",
  "labels": [
    {"id": "yield", "observed_text": "Batch yield (n = 6)", "verification_method": "vlm_readback", "notes": "Checked the sample size."},
    {"id": "old_limit", "erased": true, "verification_method": "vlm_readback"}
  ]
}
```

For a one-pass native release, use the fingerprint from `audit_report.json` for the exact candidate and worksheet.
For staged review, use the fingerprint in `inspection.json`. Return to the [workflow](../SKILL.md) for release.
The verifier rejects extra tags, global approval flags, stale fingerprints and changed tiles.
Use `text_only` only when no visual reader is available. Without a transcript, the runner checks the actual SVG text, the clean-plate rendering record,
or the native image. For a bitmap, local Tesseract reads only each revised 3× crop. A full-canvas
reading needs a unique match to support an unboxed label. An OCR mismatch produces `needs_review`
and keeps the observed transcript. A timeout, unavailable language pack or missing reader falls back
to `text_only`. The diagnostic log stays in the session's work folder.

In that fallback, `actual_text` is the checked worksheet text and `actual_text_source` is `validated_plan`.
`readings` contains only observations. `observed_text` and `erased` remain null without an observation.
A passed row covers language, scientific qualifiers and changed pixels. Check `pixel_scope` for individual
boxes versus a shared canvas. `visual_verified` is false. Only independent attestation sets it to true.
Replay recomputes the integrity checks and validates the saved transcription against the approved text.
For raster tiles it expands each original scanline independently and checks all nine pixels of each 3× block.
The reviewer remains responsible for scientific meaning, font support, legibility, visual clearance and the absence of artifacts.
