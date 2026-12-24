# Reading and figure review

## Scientific text

File a separate patch for each edit. Reconcile units, measurements and sample sizes with the source before editing.
Use `hold` for strain names, assay identifiers and qualifications outside the automatic checks.
A label such as `CO₂ ≤ 5 μm` must retain the inequality, subscript, value and unit.
Symbol checks accept the micro sign and Greek mu, a Celsius sign and its two-character spelling, and a mathematical minus and hyphen.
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
Drift up to and including 5% allows bilinear alignment for comparison. The PNG release retains the returned resolution and bytes.
A JPEG response is decoded once and stored as a PNG. Blank responses and larger aspect changes require a fresh edit.

When every target has a box, the structural check masks each target plus 20 source pixels on all sides.
If any box is absent, the grid covers the whole image. Paired overviews and four corner crops supplement any 3× views.
An unboxed change cannot establish which individual pixels belong to a label.
A 64 by 64 grid compares luminance correlation against 0.88 and RGB cosine against 0.95.
The RGB vectors omit cells that are nearly white in both images so wide margins cannot hide a color substitution.
A Gaussian filter on the grid dampens small antialiasing shifts. For nearly uniform backgrounds, an absolute grid difference of up to 15 levels substitutes for an unstable correlation.
If padding obscures all context, the grid uses the exact target boundaries and records an advisory.
A separate color check flags near-total loss of a distinct colored layer, such as an erased curve against neutral axes.
Every edit needs evidence of a change. Small corrections and tolerable drift generate warnings. Noise alone cannot certify a new label.
Inspect the regions immediately around every edit manually because the padded grid intentionally excludes them.

## Vector and local adapter edits

An SVG requires a unique text id and literal source match. Unstyled text spans may supply positioning.
When raster rendering is available, the SVG and trusted adapter routes require exact RGBA outside the requested zones.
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

```json
{
  "fingerprint": "replace with the current inspection digest",
  "readings": {
    "phase": {"observed_text": "\u8fdf\u6ede\u671f OD600\nLag phase OD600"},
    "obsolete": {"erased": true}
  }
}
```

For a one-pass native PNG, use the SHA-256 of the ASCII session from `prompt.json` followed by the exact PNG bytes.
For staged review, use the fingerprint in `inspection.json`. The [workflow](../SKILL.md) includes both commands.
The verifier rejects extra tags, global approval flags, stale fingerprints and changed tiles.
A text-only native release with no reading records `visual_verified: false` and `UNVERIFIABLE_BITMAP_OCR`.
The replay checks the figure and recorded absence of readings. No OCR observation is inferred.
For raster tiles it expands each original scanline independently and checks all nine pixels of each 3× block.
The reviewer remains responsible for scientific meaning, font support, legibility, visual clearance and the absence of artifacts.
