# Reading and figure review

## Scientific text

File a separate patch for each edit. Reconcile units, measurements and sample sizes with the source before editing.
Use `hold` for strain names, assay identifiers and qualifications outside the automatic checks.
A label such as `CO₂ ≤ 5 μm` must retain the inequality, subscript, value and unit.
Worksheet protection checks accept the micro sign and Greek mu, a Celsius sign and its two-character spelling, and a mathematical minus and hyphen.
They do not normalize arbitrary Unicode. A baseline 2 cannot replace a subscript or superscript.

Set the edition explicitly for translations. With `keep`, each label retains its original language.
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

For local edits, the runner aligns a copy of the original to the response size. It compares visible RGB on white.
A pixel qualifies when its maximum channel difference exceeds 18. If at most 45% qualify, neighboring occupied
4 by 4 cells form clusters. Each tight pixel box expands by 10 pixels, clipped at the image edges.
The union mask has a 3-pixel Gaussian feather inside the boxes. Strong changed pixels retain the returned ink.
Outside these boxes every channel matches the aligned source. An empty mask cannot certify an edit.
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
Run the main script with the chosen worksheet and no action flag to prepare an editable SVG.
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

Open the full candidate and each pair listed by the tile checker. Read the edited glyphs without copying the approved wording.
Enter one observation per tag. Use a literal JSON newline escape between displayed lines.
The comparison collapses whitespace and accepts equivalent line wrapping. It treats full-width colons,
parentheses and commas as their half-width counterparts. All other glyphs must match exactly,
including digits, subscripts, superscripts, signs, units, Latin spelling and Chinese characters.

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
A text-only native release with no reading records `visual_verified: false` and `UNVERIFIABLE_BITMAP_OCR`.
The replay checks the figure and recorded absence of readings. No OCR observation is inferred.
For raster tiles it expands each original scanline independently and checks all nine pixels of each 3× block.
The reviewer remains responsible for scientific meaning, font support, legibility, visual clearance and the absence of artifacts.
