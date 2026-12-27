# Source and delivery checks

Run `python3 -B scripts/assemble_briefing.py --plan talk.json` from the package directory to rebuild the presentation and its evidence files.

## Evidence and interpretation

Use one-based physical PDF pages. TXT and Markdown use form feeds, TeX also accepts explicit page breaks.
CSV, TSV and JSON supply the indexed rows on page 1. Preserve signs, units, subscripts and identifiers.
Use the exact indexed text in `support.quote`. The checker tolerates wrapping, ligatures and typographic
spacing. Inspect each normalization warning. A fabricated or wrong-page quote stops the build, including
a passage without numbers. Supply a reviewed transcription for unreadable scans.

For a paraphrase, omit `quote` and supply `summary` with matching content words or numerical anchors.
A summary remains labeled and carries `unverified_warning`. Audit the actual `source_passage` in
`evidence_map.json`. Checks stay within the matched local passage. Review the conditions, sample
population, uncertainty and time window yourself. The automated checks use local clauses and shared
terms. They can miss synonyms, translations and ambiguous group assignments.

Use `prior` and name the original authors in both quotation and assertion for historical results.
A comparison with prior baselines can still describe a current measurement. Verify every named
group against its own reading. Keep a single measurement distinct from a mean, an untested condition
distinct from a validated one and an insignificant effect distinct from a significant one.

Use one assertion and 1–4 concise beats of at most 140 characters each. Semicolons and colons are fine.
Write `speech` as one paragraph of up to 500 characters or supply `explain`, `qualify` and `bridge`
with 1–3 sentences of up to 500 characters per field. Paragraph mode distributes up to nine sentences
in reading order and omits empty blocks. Use separate fields when their exact roles matter.
Academic abbreviations and decimals stay together. References, years, ordinary counts and spoken
timing cues may occur in narration. Signed values and measurements require local support.

## Visual channels

- Native tables use a heavier top and bottom rule and a thin header rule. Check labels and signed measurements against the quoted passage.
- For native charts use `plot.type` of `column`, `bar` or `line`. The default is `column`. A single series
  takes `legend` and `values`. For two to four series use `series` and a common unit. Legends can be
  translated. Preserve the category labels, measurements and source order where it disambiguates series.
- The saved chart, linked cell ranges, workbook values, categories, units, caches, axis bounds and
  `autoZero` crossing are independently checked. Columns and bars use `invertIfNegative=0`.
  Line series use straight segments and markers. The workbook audit uses ZIP and XML readers.

For example, cite “Control: F07 12 g/L and F08 14 g/L. Active: F07 16 g/L and F08 19 g/L.”
Use the following plot for a grouped comparison.

```json
{"type":"bar","categories":["F07","F08"],"unit":"g/L","series":[
  {"legend":"Control","values":[12,14]},
  {"legend":"Active","values":[16,19]}
]}
```

- Use `"illustration": {"file": "report.pdf", "page": 2}` to extract the dominant figure at 300 DPI. Keep the source quotation on the same page.
- Prefer the appropriate `figure_candidates` entry from the physical page in the digest. Copy its
  `region` for vector art, a raster panel or an equation. Verify the axes, caption and crop visually.
  Independent PNG or JPEG artwork can use `{"file":"panel.jpg"}` with a separate text anchor.
  The engine retains its pixels and records its source digest. A 300 DPI tag cannot recover missing detail.
- Optional `region` contains four fractional edges in displayed left, top, right, bottom order. Supply it for competing illustrations or crowded axis labels.
- Use an ordered `diagram` array for a schematic. Each label must occur in the source excerpt. Confirm manually that the proposed order follows the paper.
- Aim for at most 245 characters to keep the passage legible. Select a precise phrase that adds evidence to the headline.

## Timing and visual review

All supplied durations must be positive integers summing to the total. Otherwise omit every per-page allocation.
The automatic schedule reserves five seconds per page and distributes the balance by weight. The cover receives one share, quotations and diagrams three, plots, tables and figures four.
The sum includes the cover. Each slide carries its advance time in milliseconds and its time budget in the speaker notes.
Text bounds are measured at the slide scale. Each trial reduces eligible text by 1.5 design points, subject to role-specific floors.
The same proof method must show a lower penalty before a trial replaces its predecessor.
Fallback SVG and PNG wireframes show estimated positions. They cannot verify actual fonts, rendered pictures or chart fidelity.
A supplied template retains its page size, master and layout relationships. The talk reads solid slide, layout and master surfaces and selects text colors for WCAG contrast of at least 4.5 to 1. Review the saved color pairs in `validation.json`. Inspect any inherited logos or fixed artwork manually.

## Outputs

- `paper-talk.pptx` holds editable content, embedded notes, timings, native charts, tables and original image crops.
- `evidence_map.json` records source digests, physical pages, checked quotations, the evidence route and chart verification.
- `speaker_notes.md` contains the complete embedded cues for each slide.
- `talk_frames.json` records page dimensions and the assigned frame rectangles.
- `talk_review.json` records timing, rendering measurements, refit history and artifact digests.
- Both the review and `validation.json` carry `repair_plan` entries with page, severity, category,
  detail and suggested action. `pacing_audit` estimates 240 Han characters or 130 words per minute.
  `storyline_audit` flags repeated, generic or long titles. Rehearse the sequence and check the limits aloud.
- PDF crops appear in `figures/`. Successful renders yield `talk-proof.pdf` and numbered PNGs. Missing renderers yield numbered SVG wireframes and, with Pillow or PyMuPDF, marked PNGs.
- The case may request a list of fields, a flat mapping, or schema keys from `required` and `properties`. Attach `expected_files` to check file names.
- Available fields include `deck`, `notes`, `evidence`, `review`, `geometry`, `pdf`, `previews`, `render_mode`, `page_count`, `duration`, `schedule`, `channels`, `chart_checks`, `source_hashes` and `files`.
- Map custom names in the plan or case with `"aliases": {"seminar_slides": "deck"}`. An unresolved required field remains null and prevents completion.

## Difficult inputs and safe fallback

UTF-8 with or without a BOM and BOM-marked UTF-16 are accepted for text sources, case data, tasks and plans.
On crowded pages select a unique caption prefix, for example `"caption": "Fig. 2"`. The cropper matches the graphic above the same column in reading coordinates and projects it into the displayed page orientation.
Use a fractional region instead if the caption is above the image, split over lines or shared by several panels. A caption selector and a region are mutually exclusive.
For supplied templates, compare the SHA-256 digests of all master, layout and theme XML and relationship parts in `protected_design`. A failed refit keeps the previous candidate. The handoff verifies its digest.
If the authoring backend is absent, review the evidence and notes without treating those files as a completed presentation. Inspect the requested files and the calculated `all_present` separately from completion status.


## Calculations and narration

Use `computed` or a list in `computed_claims`. Give each result a `formula`, `value` and unit.
Use finite literals, named inputs, parentheses, unary signs, `+ - * /`, `abs(x)` or `round(x, places)`.
An input can be a number in the local passage or a record with its own quotation and physical page.
Use `aggregation` of `single` or `mean` when known. Each source value must match, even when a
fabricated baseline would make the arithmetic work. Use equal units for addition and subtraction.
For percentage-point differences use `percentage points`, `个百分点` or `百分点`. Use `fold` or `倍`
for ratios. Relative percent changes may multiply a ratio by 100. Set `places` from 0 to 12 or
use the displayed decimal precision. The source below gives a 15-point gain and a 25% relative gain.

```json
{
  "support": {"file":"study.txt","page":2,"kind":"measured",
              "quote":"Control measured 60% and Active measured 75%."},
  "assertion": "The gain was 15 percentage points",
  "beats": ["The relative increase was 25%"],
  "speech": "The baseline determines how we interpret relative growth.",
  "computed_claims": [
    {"formula":"end - start","inputs":{"end":75,"start":{"value":60,"unit":"%",
     "file":"study.txt","page":2,"quote":"Control measured 60% and Active measured 75%."}},
     "value":15,"unit":"percentage points"},
    {"formula":"round((75-60)/60*100, 1)","value":25,"places":1,"unit":"%"}
  ]
}
```

Review `operand_evidence` and `recomputed`. State the verified result in the assertion, a beat
or the narration. Keep calculated values out of raw measured chart series. A ratio below 1.95
cannot substantiate a doubling claim for two positive, comparable operands.

The note check compares normalized cues with the visible assertion, observations, quotation,
diagram labels and plotted categories. It flags repeated cues and copied bullets. A verbatim full reading blocks delivery. Read the notes aloud to check clarity and confirm their scientific intent.

## Release review

For adaptation, compare the original and revised page inventories in `slide_changes.json`.
Preserve both `.xml` and `.rels` bytes for supplied designs. Inspect frozen AutoFit warnings
in `talk_review.json` along with the actual previews and whether any optional proof is missing.
A completed wireframe-only review leaves real font rendering to the presenter.
The standalone `reproduce.py` accepts the original input and a separate destination for comparison.
See [the contract guide](contract_and_fallbacks.md) for explicit limits and file routing.
