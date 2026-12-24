# Scientific figure label correction and bilingual review

## Problem & Scope

A pilot-batch chart can carry a correct series of measurements and a misspelled title. Correcting that title is useful only if the sample size, qualifiers, units and underlying curves survive. A second problem arises when a reviewer writes instructions in Chinese for an English figure. Treating the instructions as the target language could replace many labels that the reviewer intended to keep.

This package handles an approved set of local wording changes in one scientific figure. Each entry identifies a source phrase and approved replacement or erasure. Native raster edits can omit pixel boxes. The workflow covers isolated spelling fixes, glossary-based translations in either direction, bilingual lines in a specified order, scientific symbols and long titles. It keeps editable SVG text when the source permits. For a raster, an external editor supplies the actual corrected image.

With a visual reader, the workflow checks a transcription of every label or erasure against approved copy. A text-only native run can complete with structural evidence, empty readings, `visual_verified: false` and an explicit OCR warning. A supplied reading must always pass. The software cannot recognize text, authenticate the reviewer or assess a scientific claim.

## Engineering Architecture & Explicit Limits

Inspection discovers the artwork, declared tools, glossary and font rules. It writes a digest, starter worksheet and two prompt files even before boxes or labels are supplied. The figure language follows explicit requirements or preserves each source label. Translations retain notation, sample sizes and glossary terms. Same-language corrections also protect lexical qualifiers. Titles can wrap to two lines per language. Check clearance visually.

The editable route finds the unique SVG text element and verifies its original content before changing it. Complex styled runs require separate review. When raster rendering is available, a strict outside-region check applies to this route and to a trusted local adapter. Without a renderer, the SVG route regenerates the expected XML and pairs threefold vector viewports. This fallback carries an advisory and makes no pixel-equivalence claim.

Native raster inspection treats alpha, palette and grayscale consistently by compositing on white. A response with at most 5% relative aspect-ratio drift is aligned bilinearly for comparison. The native PNG stays at its submitted resolution. A JPEG response is decoded into a PNG container. The 64 by 64 grid covers the full canvas if any box is missing. Otherwise it excludes target boxes and 20 pixels of surrounding context. The minimum luminance correlation is 0.88 and the minimum color cosine is 0.95. Nearly white margins are omitted from the color comparison. Uniform surrounds use an absolute difference test when correlation is unstable. A separate check detects the near-total disappearance of a colored layer.

Small rendering differences produce advisories. A blank, radically altered or unchanged response cannot pass the applicable checks. The grid cannot guarantee preservation of each fine stroke, especially near the masked labels. Before signing off, inspect tick marks, curves, symbols and line breaks in the full candidate. The independent tile checker verifies every threefold block against its source. The attestation permits three equivalent symbol pairs while retaining the distinction between baseline digits, subscripts and superscripts.

The final receipt records the reviewed file and evidence. Without a file restriction, the release also contains a Markdown report, a label audit CSV and a standalone replay program. An explicit allowlist routes additional evidence to the work directory. The replay program reopens the original input and corrected artwork, checks the reading or recorded lack of visual verification and reconstructs the tiles. Use matching rendering library versions when comparing tile bytes. Replay cannot regenerate an external image model response.

## Offline Synthetic Verification Results

Run `python3 -B demo/guardrail_probes.py` for six offline synthetic guardrail probes. These are not official benchmark scores.

All test images were constructed locally. The demo created an editable pilot-batch chart in temporary storage, corrected the title, checked the paired views, supplied a synthetic fixture reading and replayed the release. The reviewer step in a live job remains independent.

| Check or injected fault | Observed outcome |
| --- | --- |
| Full unittest discovery | 63 tests passed with zero failures, errors or skips. |
| Unboxed native edit | Overview and corner pairs reproduced. The text-only receipt disclosed missing OCR. |
| Combined edit and read-back | Valid readings passed. Stale fingerprints, incorrect tags, breaks and subscripts failed. |
| Offline smoke demo | Exit 0 after inspection, edit, attestation and replay. |
| Transparent RGBA source and opaque RGB response | White compositing gave zero changed outside pixels on the matching fixture. |
| Indexed PNG, grayscale PNG and JPEG | All three produced a reviewable candidate and paired views. |
| Source width 600, response widths 570 and 630, height 320 | Both 5% boundaries passed. The 630-pixel response retained its bytes after attestation. |
| Width 631 at the same height, or a transparent blank | Both were blocked before a review fingerprint was issued. |
| Two-pixel displacement with a small color change | The release completed with an advisory and replay succeeded. |
| Repainted structure, a hue swap and an erased thin colored curve | Each failed its applicable integrity check. |
| Wrong language, omitted sample size and baseline digit replacing a subscript | Each invalid plan or reading was rejected. |
| Altered tile, stale reading and replaced released PNG | Review or standalone replay detected the changed evidence. |
| Three-file allowlist and unrestricted output | The restricted run published three files. The unrestricted run published six. |
| Simulated missing SVG renderer | Paired SVG review and attestation completed with a disclosed warning. |
