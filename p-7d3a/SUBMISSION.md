# Scientific figure label correction and bilingual review

## Problem & Scope

A pilot-batch chart can carry a correct series of measurements and a misspelled title. Correcting that title is useful only if the sample size, qualifiers, units and underlying curves survive. A second problem arises when a reviewer writes instructions in Chinese for an English figure. Treating the instructions as the target language could replace many labels that the reviewer intended to keep.

This package handles an approved set of local wording changes in one scientific figure. Each entry identifies a source phrase and approved replacement or erasure. Native raster edits can omit pixel boxes. The workflow covers isolated spelling fixes, glossary-based translations in either direction, bilingual lines in a specified order, scientific symbols and long titles. It keeps editable SVG text when the source permits. For a raster, an editor supplies a corrected image or a clean plate for local typesetting.

The verifier checks supplied readings against the approved wording. Without a transcript, it can read the revised 3× crops with local Tesseract or check the language, scientific tokens and image differences. The proof records the method and origin of each result. A semantic check leaves `observed_text` null and `visual_verified` false. Review the image to establish its exact spelling and scientific meaning.

## Engineering Architecture & Explicit Limits

Inspection discovers the artwork, declared tools, glossary and font rules. It writes a digest, starter worksheet and two prompt files even before boxes or labels are supplied. The figure language follows explicit requirements or preserves each source label. Translations retain notation, sample sizes and glossary terms. Same-language corrections also protect lexical qualifiers. Titles can wrap to two lines per language. Check clearance visually.

The editable route finds the unique SVG text element and verifies its original content before changing it. Complex styled runs require separate review. When raster rendering is available, a strict outside-region check applies to this route and to a trusted local adapter. Without a renderer, the SVG route regenerates the expected XML and pairs threefold vector viewports. This fallback carries an advisory and makes no pixel-equivalence claim.

Native raster inspection composites on white. Up to 5% relative aspect drift permits bilinear alignment for comparison. Native PNGs keep their submitted resolution. JPEGs are converted to PNG. The 64 by 64 grid covers the canvas if any box is missing. Otherwise it excludes target boxes plus 20 pixels. Correlation and color cosine minima are 0.78 and 0.85 for glossary translation, 0.84 and 0.90 for long titles with deletion, and 0.88 and 0.92 otherwise. Color comparison omits nearly white margins. Uniform surrounds use an absolute difference test when correlation is unstable. Loss of a distinct colored layer blocks release.

For local edits affecting at most 45% of the canvas, the runner groups visible channel changes above 12 and blends the expanded boxes into a copy of the source. A 3-pixel Gaussian feather stays within the 10-pixel margins. Glossary translations retain the full response. Audit, attestation and replay check the same final image.

Small rendering differences produce advisories. Blank, radically altered or unchanged responses fail review. Check fine strokes, line breaks and edge clearance visually. The independent tile checker verifies each threefold block against its source. Readback tolerates ordinary spacing and layout wraps only. Scientific symbols, punctuation and spelling must match the approved Unicode code points.

The final receipt records the reviewed file and evidence. Without a file restriction, the release also contains a Markdown report, a label audit CSV and a standalone replay program. Named path contracts publish the requested artifacts and receipt. Other evidence goes to work. An explicit allowlist takes precedence. The replay program reopens the original input and corrected artwork, checks the reading or recorded lack of visual verification and reconstructs the tiles. Use matching renderer versions. Replay does not rerun the image model.

## Offline Synthetic Verification Results

Run `python3 -B demo/guardrail_probes.py` for six offline synthetic guardrail probes. These are not official benchmark scores.

All test images were constructed locally. The demo created an editable pilot-batch chart in temporary storage, corrected the title, checked the paired views, supplied a synthetic fixture reading and replayed the release. The reviewer step in a live job remains independent.

| Check or injected fault | Observed outcome |
| --- | --- |
| Full unittest discovery | 120 tests passed with zero failures, errors or skips. |
| Two distant edits, a transparent margin and the 45% boundary | The intervening background matched the source. One pixel above the cutoff kept the full candidate. |
| Path contract and custom proof name | The two named files and receipt published without bindings. Replay found the requested proof. |
| Audit and repair | New ink on a clean two-pixel border raised a warning. Local edits retained neighboring pixels. |
| Unboxed native edit | Overview and corner pairs reproduced. The semantic check retained its evidence source and left the visual flag false. |
| Missing glossary and resource files | Native and clean-plate releases completed with explicit evidence sources. |
| OCR integration fixtures | Revised crops reached the reader. Timeouts fell back to semantic checks and a conflicting transcript was flagged. |
| Combined edit and read-back | Equivalent wrapping passed. Stale fingerprints, incorrect tags and wrong subscripts failed. |
| Offline smoke demo | Exit 0 after inspection, edit, attestation and replay. |
| Transparent RGBA source and opaque RGB response | White compositing gave zero changed outside pixels on the matching fixture. |
| Indexed PNG, grayscale PNG and JPEG | All three produced a reviewable candidate and paired views. |
| Source width 600, response widths 570 and 630, height 320 | Both 5% boundaries passed. The 630-pixel release retained the reviewed dimensions and aligned source background. |
| Width 631 at the same height, or a transparent blank | Both were blocked before a review fingerprint was issued. |
| Two-pixel displacement with a small color change | The release completed with an advisory and replay succeeded. |
| Repainted structure, a hue swap and an erased thin colored curve | Each failed its applicable integrity check. |
| Wrong language, omitted sample size and baseline digit replacing a subscript | Each invalid plan or reading was rejected. |
| Altered tile, stale reading and replaced released PNG | Review or standalone replay detected the changed evidence. |
| Three-file allowlist and unrestricted output | The restricted run published three files. The unrestricted run published six. |
| Simulated missing SVG renderer | Paired SVG review and attestation completed with a disclosed warning. |
