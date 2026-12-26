# Source and delivery checks

Run `python3 -B scripts/assemble_briefing.py --plan talk.starter.json` from the package directory to rebuild the presentation and its evidence files.

## Evidence and interpretation

Use a PDF with extractable text, or TXT or Markdown with form feeds between physical pages. Page numbers begin at one.
Use one physical page as the anchor. Changes in whitespace, punctuation, line-end hyphenation, ligatures or wording receive `anchor_status` of `unverified_warning`. Read the original page before relying on an interpretation. Paraphrases appear as summaries. The checker verifies numerical claims against the cited page. Preserve signs, units, subscripts and scientific identifiers. An unsupported page or scanned passage needs a reviewed transcription before use.
For prior work, use the same author attribution in the supplied quotation and assertion. Identify the cited authors visibly. Avoid presenting a historical baseline as a current measurement.
The checker verifies text, selected scientific tokens and data bindings. A reviewer must still confirm the direction of inference, conditions, population, uncertainty and temporal scope.
Choose one short assertion and one to three distinct observations. Avoid packing paragraphs or multiple conclusions into a heading.
Place the interpretive explanation, limitation and transition in separate, nonrepeating speaker cues. Each cue is one sentence. The script checks repetition and rejects unsupported quantities.

## Visual channels

- Native tables use a heavier top and bottom rule and a thin header rule. Check labels and signed measurements against the quoted passage.
- For an editable chart, supply a measured excerpt containing the legend, unit and one unambiguous reading for each category. Signed values must follow the same categories as in the source.
- Use a native series with `invertIfNegative=0` and `autoZero` on the category crossing. Check the zero baseline, worksheet links, cached points and units. Duplicate, ambiguous and non-finite readings block delivery.
- Use `"illustration": {"file": "report.pdf", "page": 2}` to extract the dominant figure at 300 DPI. Keep the source quotation on the same page.
- Optional `region` contains four fractional edges in displayed left, top, right, bottom order. Supply it for competing illustrations or crowded axis labels.
- Use an ordered `diagram` array for a schematic. Each label must occur in the source excerpt. Confirm manually that the proposed order follows the paper.
- Aim for at most 245 characters to keep the passage legible. Select a precise phrase that adds evidence to the headline.

## Timing and visual review

All supplied durations must be positive integers summing to the total. Otherwise omit every per-page allocation.
The automatic schedule reserves five seconds per page and distributes the balance by weight. The cover receives one share, quotations and diagrams three, plots, tables and figures four.
The sum includes the cover. Each slide carries its advance time in milliseconds and its time budget in the speaker notes.
Text bounds are measured at the slide scale. Each trial reduces eligible text by 1.5 design points, subject to role-specific floors.
The same proof method must show a lower penalty before a trial replaces its predecessor.
A fallback SVG shows estimated positions. It cannot verify actual fonts, rendered pictures or chart fidelity.
A supplied template retains its page size, master and layout relationships. The talk reads solid slide, layout and master surfaces and selects text colors for WCAG contrast of at least 4.5 to 1. Review the saved color pairs in `validation.json`. Inspect any inherited logos or fixed artwork manually.

## Outputs

- `paper-talk.pptx` holds editable content, embedded notes, timings, native charts, tables and original image crops.
- `evidence_map.json` records source digests, physical pages, checked quotations, the evidence route and chart verification.
- `speaker_notes.md` contains the complete embedded cues for each slide.
- `talk_frames.json` records page dimensions and the assigned frame rectangles.
- `talk_review.json` records timing, rendering measurements, refit history and artifact digests.
- PDF crops appear in `figures/`. Successful renders yield `talk-proof.pdf` and numbered PNGs. Missing renderers yield numbered SVG wireframes.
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

The quotation remains mandatory for a computed claim. Supply a `computed` object or a list in
`computed_claims`. The checker accepts finite numeric constants, optional named `inputs`,
parentheses, unary signs and the four arithmetic operations. Every operand must occur with its
sign in the cited excerpt. A factor of 100 is also allowed for percentages.
Use `places` to declare decimal rounding. Without a rounding declaration the decimal result must agree.
The verified value must appear in the assertion, beats or spoken cues. Calculations cannot create
new empirical chart observations. A reviewer must verify dimensional consistency and interpretation.

```json
{
  "computed": {
    "formula": "second - first",
    "inputs": {"first": -1.2, "second": 0.8},
    "value": 2,
    "unit": "g/L"
  }
}
```

The note check compares normalized cues with the visible assertion, observations, quotation,
diagram labels and plotted categories. It rejects close copies, combined copied bullets and
reused cues. Read the notes aloud to check clarity and confirm their scientific intent.

## Release review

For adaptation, compare the original and revised page inventories in `slide_changes.json`.
Preserve both `.xml` and `.rels` bytes for supplied designs. Inspect frozen AutoFit warnings
in `talk_review.json` along with the actual previews and whether any optional proof is missing.
A completed wireframe-only review leaves real font rendering to the presenter.
The standalone `reproduce.py` accepts the original input and a separate destination for comparison.
See [the contract guide](contract_and_fallbacks.md) for explicit limits and file routing.
