# Paper evidence talk

## Problem & Scope

A paper presentation needs to preserve the meaning of the source while giving an audience time to follow its argument. A chart can retain the right numbers but attach a negative reading to the wrong strain. A slide about earlier work can look like a result of the present study. A precise calculation may be arithmetically correct and still use an unsupported operand. These risks motivate separate checks of quotations, measurements, provenance, visible text and spoken explanation.

The package takes a reviewed plan and local paper files. It produces a timed, editable presentation with a cover and one evidence section per subsequent slide. The synthetic examples include a signed titer comparison, a historical baseline, a schematic and a figure cropped from a physical PDF page. The package can start from a template or rebuild a previous presentation in its existing page slots. The author specifies the audience, selects the claims and confirms that the evidence warrants each interpretation.

## Engineering Architecture & Explicit Limits

The inspection phase reads text by physical page. It writes a searchable index, a Markdown digest and a runnable outline with the actual filenames. Plain text and Markdown use form feeds. CSV, TSV, JSON and TeX use their indexed text.
Multi-column PDFs use physical reading order. Each page lists candidate vector, raster and equation
regions when detected. Standalone PNG and JPEG figures retain input pixels. Unreadable attachments
and textless pages have explicit limitations. Caption detection looks for recognizable caption lines. It cannot recover a scanned paper or reliably infer every panel boundary. Template inspection inventories slide text, layouts, solid background colors, frozen design parts and available font matches. Font substitution and complex inherited artwork warrant a visual check.

The brief records task suggestions for the audience, language, duration, page budget and file name.
Free-text hints stay separate from structured limits. Chinese and English labels cover badges, notes
and source footers. Authors can supply structured cues or a paragraph. The planner reconciles exact page counts, maxima and durations across the case, output contract and constraints. The cover consumes one slide. A fixed schedule must sum to the total. Otherwise the schedule apportions whole seconds across the opening and evidence channels. The final archive is reopened to compare each advance time, visible assertion, evidence class and embedded note with the reviewed plan.

Every content slide identifies a physical source page. An explicit quotation must match the cited physical page after limited typography normalization.
A locally anchored summary receives a review warning. The record includes the matched source passage. The evidence checker retains scientific signs, identifiers, units and category bindings. Calculated claims use a small arithmetic interpreter over a validated syntax tree with source-bound operands. The checker records the actual passage for each operand and recomputes decimal results, rounding,
percentage-point differences and relative gains. It checks units, aggregation and unsupported claims of
doubling. Local subject and clause checks address group swaps, loss of negation and single observations
presented as means. They rely on identifiable shared terms and cannot establish every semantic equivalence. The author must establish the scientific meaning of the calculation. Earlier baselines require visible attribution. Schematic stages must be present in the quote and carry a distinct badge. Speaker cues explain, qualify and connect the evidence. A similarity and containment check catches copied observations and recycled cues.

Signed measurements become editable columns, horizontal bars or lines with up to four series. The checker follows package relationships to the native chart and its embedded workbook. Standard-library ZIP and XML readers compare worksheet cells and cache values with source categories and verify the zero crossing, bounds and negative-column formatting. Separate PDF figure crops retain a digest and page locator. The cropper supports a caption anchor or a reviewed rectangle.

Supplied design XML and relationship files under masters, layouts and themes retain their original bytes. The builder respects decorated areas and the inherited slide surface.
Dark and light text are measured against saved solid backgrounds or local panels on complex surfaces.
Generated text receives explicit East Asian typefaces where appropriate. Automatic resizing is removed from generated slide content. A frozen design that already contains AutoFit is preserved and flagged. Adaptation records per-slide original and final text, object counts, actions and XML fingerprints. It rebuilds the scientific layer from the plan, so old annotations or objects need deliberate inclusion in the new presentation.

LibreOffice and PyMuPDF provide rendered page proofs. A maximum of two page-specific corrections can replace an earlier proof, each requiring a strictly lower penalty with the same review method. Without optional rendering tools, the reviewer receives marked SVG and PNG wireframes when a raster backend is available.
Review and validation files include per-page repairs, estimated rehearsal times and a title sequence check. A missing required proof remains a blocker. The standalone replay embeds the implementation and plan and uses the original inputs. A restricted file list diverts supporting evidence to the work directory.

## Offline Synthetic Verification Results

Run these commands inside the package with local dependencies installed.

```powershell
python -B demo\smoke_demo.py
python -B demo\guardrail_probes.py
python -B -m unittest discover -s tests -v
```

The regression suite uses synthetic files in temporary directories. These checks do not estimate
an official benchmark score. The 12 guardrail probes cover correct bilingual controls, forged and
misplaced quotations, reassigned data, false generalizations, legal and illegal calculations,
contract errors, native data tampering, template preservation, Chinese output and typed finalization.

| Test module | Cases | Main checks |
|---|---:|---|
| `test_delivery_values.py` | 7 | Typed finalization, atomic rollback, allowlists and altered evidence |
| `test_paper_intake.py` | 16 | Physical pages, starters, templates, summary review and arithmetic |
| `test_assemble_briefing.py` | 16 | Reopened notes, chart and table data, timing and delivery |
| `test_empirical_bars.py` | 6 | Signed columns, caches, baseline and worksheet corruption |
| `test_source_trace.py` | 15 | Quotations, attribution, numerical fidelity and rotated crops |
| `test_talk_proof.py` | 11 | Overflow, page count, isolated export and stale proofs |
| `test_briefing_upgrade.py` | 12 | Native data, advisory prompts, localized pages, template images and restricted previews |
| `test_intake_upgrade.py` | 8 | New formats, damaged and encrypted files, theme fills and figure candidates |
| `test_trace_upgrade.py` | 15 | Speech, units, conditional evidence, role swaps, anchored operands and matrices |
| `test_visual_upgrade.py` | 9 | Three chart types, multiple series, workbook audit, raster fallback and rehearsal |
| **Total** | **115** | **71 existing cases plus 44 additions** |

The original 71 tests passed before editing. All 71 test methods remain in the suite. Four methods
now reflect changed requirements. The two summary tests distinguish literal quotations from
explicitly anchored paraphrases. The narration test allows ordinary counts and still rejects an
unsupported mass. The arithmetic test accepts unary `abs` and rejects the invalid two-argument form.

The smoke demo uses a two-page synthetic fermentation report. It runs inspection, plan construction,
independent verification and standalone replay. Checks include a 60-second schedule, a signed native
chart, cover anonymity, the contrast threshold, matching audit files and identical replayed notes and evidence.
See [the complete offline run](docs/offline_validation.md) for command output.
