# Paper evidence talk

## Problem & Scope

A paper presentation needs to preserve the meaning of the source while giving an audience time to follow its argument. A chart can retain the right numbers but attach a negative reading to the wrong strain. A slide about earlier work can look like a result of the present study. A precise calculation may be arithmetically correct and still use an unsupported operand. These risks motivate separate checks of quotations, measurements, provenance, visible text and spoken explanation.

The package takes a reviewed plan and local paper files. It produces a timed, editable presentation with a cover and one evidence section per subsequent slide. The synthetic examples include a signed titer comparison, a historical baseline, a schematic and a figure cropped from a physical PDF page. The package can start from a template or rebuild a previous presentation in its existing page slots. The author specifies the audience, selects the claims and confirms that the evidence warrants each interpretation.

## Engineering Architecture & Explicit Limits

The inspection phase reads text by physical page. It returns a searchable page and caption index plus a short Markdown digest. Plain text and Markdown sources use form feeds between pages. PDF intake relies on extractable text. Caption detection looks for recognizable caption lines. It cannot recover a scanned paper or reliably infer every panel boundary. Template inspection inventories slide text, layouts, solid background colors, frozen design parts and available font matches. Font substitution and complex inherited artwork warrant a visual check.

The planner reconciles exact page counts, maxima and durations across the case, output contract and constraints. The cover consumes one slide. A fixed schedule must sum to the total. Otherwise the schedule apportions whole seconds across the opening and evidence channels. The final archive is reopened to compare each advance time, visible assertion, evidence class and embedded note with the reviewed plan.

Every content slide cites a contiguous passage on one physical page. The evidence checker retains scientific signs, identifiers, units and category bindings. Calculated claims use a small arithmetic interpreter over a validated syntax tree with source-bound operands. It verifies decimal results and explicit rounding. The author must establish the scientific meaning of the calculation. Earlier baselines require visible attribution. Schematic stages must be present in the quote and carry a distinct badge. Speaker cues explain, qualify and connect the evidence. A similarity and containment check catches copied observations and recycled cues.

Signed measurements become editable columns. The checker follows package relationships to the native chart and its embedded workbook. It compares worksheet cells and cache values with source categories and verifies the zero crossing, bounds and negative-column formatting. Separate PDF figure crops retain a digest and page locator. The cropper supports a caption anchor or a reviewed rectangle.

Supplied design XML and relationship files under masters, layouts and themes retain their original bytes. Generated text receives explicit East Asian typefaces where appropriate. Automatic resizing is removed from generated slide content. A frozen design that already contains AutoFit is preserved and flagged. Adaptation records per-slide original and final text, object counts, actions and XML fingerprints. It rebuilds the scientific layer from the plan, so old annotations or objects need deliberate inclusion in the new presentation.

LibreOffice and PyMuPDF provide rendered page proofs. A maximum of two page-specific corrections can replace an earlier proof, each requiring a strictly lower penalty with the same review method. Without optional rendering tools, the reviewer receives wireframes and an advisory. A missing required proof remains a blocker. The standalone replay embeds the implementation and plan and uses the original inputs. A restricted file list diverts supporting evidence to the work directory.

## Offline Synthetic Verification Results

Run `python3 -B demo/guardrail_probes.py` for six offline synthetic guardrail probes.
The probe results are not official benchmark scores.

The test suite used local CPython 3.14.3 and temporary documents. No external service or production data participated. The following results summarize the assertions exercised by the tests.

| Test module | Passed | Observed checks and injected faults |
|---|---:|---|
| `test_delivery_values.py` | 7 | Verified typed finalization, preserved unrelated files, rolled back interrupted publication and rejected links, altered evidence and false completion claims. |
| `test_paper_intake.py` | 14 | Resolved nested constraints, indexed page captions, verified arithmetic, flagged font substitution, reopened a POTX-based deck, preserved the exact theme inventory when adding notes and rejected a changed master relationship. |
| `test_assemble_briefing.py` | 14 | Reopened rendered slides, verified notes and schedule, rejected unsupported claims and retained the better proof after a worse refit. Checked required fields, permitted aliases, artifact presence and incomplete contracts. |
| `test_empirical_bars.py` | 6 | Verified signed columns and zero-only ranges. Detected modified caches, changed axis crossings and an altered worksheet with an intact cache. |
| `test_source_trace.py` | 12 | Checked exact page quotations, original authorship, schematic stages, signed category bindings and rotated PDF crops. |
| `test_talk_proof.py` | 11 | Detected overflow, partial text, duplicate assignments, page-count mismatches and stale exports. |
| **Total** | **64** | **Zero failures, errors or skips.** |

The smoke demo read a synthetic two-page source and built a two-slide talk lasting 60 seconds. It verified the signed chart, absence of the internal identifier on the cover and exact replay of the evidence map and speaker notes. The process exited with code 0. The optional-renderer fault completed with a warning, while a separately required missing PDF produced a partial receipt.
