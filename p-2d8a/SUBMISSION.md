# Ferment slide patch

## Problem & Scope

An academic presentation can repeat one result in a formatted sentence, a table and a chart. PowerPoint also stores chart values in an embedded spreadsheet. Changing the visible label alone can leave a different value in the workbook, ready to reappear on the next refresh. A correction can also disturb an unrelated slide, alter a hyperlink or erase a dynamic slide number.

The editor accepts a starting presentation and a list of local changes. It can also generate a new editable deck from a supplied PowerPoint template. The examples use synthetic titer readings, strain labels and a separate optical-density control. The author specifies the original and revised values, their page and the intended objects. A linked reading operation updates one native table cell and one chart point together. The tool cannot establish which experimental result is scientifically correct. That judgment requires the source data and an accountable reviewer.

The release contains the working presentation, a sequence of version snapshots, a readable history, the final page map and evidence from reopening the saved files. A separate report explains what was checked and identifies outstanding visual or contract concerns.

## Engineering Architecture & Explicit Limits

All edit selectors use original page positions. Page order is applied last. The first snapshot is an exact copy of the source. Each effective operation writes a fresh archive with only authorized member replacements. An identical requested value still undergoes selection and verification. It produces a byte-identical version without marking the page as visually changed.

The XML editor locates ordinary text runs by parsed structure and byte offsets. It redistributes replacement characters across existing styles while retaining surrounding run properties, hyperlink relationships and dynamic fields. A line break, paragraph boundary or field terminates a phrase search. Named whole-paragraph replacement can read the old value from the source. Cropped picture replacements discard the previous crop by default. A reviewer must still inspect image framing. Shared images, externally linked content and ambiguous targets need a different source binding.

A chart edit resolves the named frame, series range, point index, worksheet relationship and cell coordinate. It checks both old values before writing. Only numeric cells reached through direct horizontal or vertical ranges are eligible. Formula cells and shared bindings are rejected. A subsequent pass starts with the original snapshot, reconstructs the authorized transitions, compares every saved package member and reads the chart cache and embedded cell again. Each intermediate version remains verifiable even when a later operation revises the same object.

SHA-256 checks protect untouched slide XML and the complete XML and relationship inventory under the template master, layout and theme directories. The editor disables active AutoFit on changed and generated pages, adds missing East Asian font declarations and removes empty placeholders without deleting live fields. Active rules inside frozen template parts are reported and preserved. When the presentation writer creates an extra default notes theme, the generated notes master is linked to the original theme so the template inventory remains unchanged.

LibreOffice, PyMuPDF and Pillow provide a rendered comparison. The checks include page counts, blank pages, changed pixels, off-canvas words and substantial new text overlaps. A newly blank or missing page during local editing restores the original presentation byte for byte and retains the attempted version. Low WCAG contrast, layout reminders, an export timeout (90 seconds by default, set by `SOFFICE_TIMEOUT`) and missing optional rendering software produce warnings. Required missing previews remain unresolved. Pixel checks cannot guarantee that every font or line break will look the same in another viewer.

Two standalone replay programs embed the implementation, the plan and source fingerprints. They can start from the archived original or a matching input copy. Replacement pictures must remain available. The programs use local dependencies for template generation and rendering. Only an explicit file allowlist moves additional evidence into the work directory.

## Offline Synthetic Verification Results

Run `python3 -B demo/guardrail_probes.py` for six offline synthetic guardrail probes. These are not official benchmark scores.

The tests used locally constructed presentations, XML parts, embedded spreadsheets, pictures and PDF pages. Full discovery passed with the installed rendering tools. Separate tests simulate unavailable renderers and check the fallback warnings.

| Test module | Passed | Observed outcome |
|---|---:|---|
| `test_deck_inventory.py` | 7 | Reopened inspection starters, notes, chart workbooks and unchanged slides. Tested paraphrase warnings and conflicting readings. |
| `test_delivery_values.py` | 7 | Verified typed finalization, preserved unrelated files, rolled back interrupted publication and rejected links, altered evidence and false completion claims. |
| `test_run_surgery.py` | 11 | Preserved run formatting and immutable fields, resolved split wording and blocked ambiguous cells. |
| `test_cache_pair.py` | 7 | Checked sheet and cache agreement, rejected formulas and detected changed bindings. |
| `test_revision_flow.py` | 9 | Verified reordered pages, template inheritance, live slide differences and byte-exact rollback. |
| `test_slide_pixels.py` | 10 | Detected new overlap, clipping, changed dimensions and unexpected page changes. |
| `test_delivery_contract.py` | 4 | Checked artifact presence, aliases, closed schemas and malformed contracts. |
| `test_delivery_safeguards.py` | 19 | Checked final chart values, notes, AutoFit, no-ops, picture crops, protected parts and replay. |
| **Total** | **74** | **Zero failures, errors or skips.** |

In four fault injections, the final deck and the last version were altered together. The modified heading, table cell, chart cache and worksheet value each failed the independent transition check. Separate changes to each of six synthetic template XML and relationship parts also failed verification.

The smoke demo created a styled presentation in temporary storage, changed the heading and repeated the revised wording as a no-op. The no-op version and the preceding version were identical. A standalone replay from the original snapshot reproduced the final deck byte for byte. The demo exited with code 0.
