# Reactor slide fit

## Problem & Scope

A recording of a fermentation seminar may contain a native chart, its embedded worksheet, a photograph and speaker notes. Moving only the visible labels to a new template can separate the chart from its data. Scaling a wide slide independently in two directions can distort the picture. Replacing an inherited master to resolve one overflow can also move an institutional mark across every page.

This package adapts an existing presentation or composes an ordered set of slides from cited paper passages and figure windows. In migration mode the default is to keep each source page. An explicit edit targets a text placeholder, with an optional original string for comparison. Scientific objects, supporting workbooks and notes must survive the move. In paper mode each slide has a form and its own evidence. A visual reading, a table entry and a spoken figure reference all need support on the cited physical page.

The synthetic examples describe recorded batch measurements. A heading and a note may discuss different aspects of a result. A claim that appears only in a speaker note still participates in source verification. The internal case identifier stays in the delivery receipt and outside the cover.

## Engineering Architecture & Explicit Limits

The template probe resolves the first master's relationships, inherited layout background, theme colors and typography. A two-dimensional search chooses a usable rectangle among the protected margins and decorative boxes. The builder restores the original bytes of the master, layout and theme XML and relationship parts. The reviewer reads them again and compares their SHA-256 digests. Frozen template AutoFit instructions remain intact with an explicit warning. Generated slide bodies use manual sizing. East Asian runs carry a typeface entry.

Inspection generates `pages.starter.json`. With a design and a prior deck, omitted or empty `slides` migrate the entire presentation. The builder matches compatible template placeholders and scales dense pages uniformly. It also adjusts text for contrast and removes unused placeholders. It retains native shapes and follows the original relationship graph, redirecting layout and notes-master links to the target. The audit compares each source object's text and table values after applying the approved edits. It checks the original notes, media, chart data and embedded parts along their relationship paths. The page record identifies the source page, changed placeholder and before-and-after wording. The checks cannot predict behavior in every application for grouped effects, animation timing, linked external content or unusual extensions.

Paper slides support a cover, briefing, measurements, two or three comparison columns, a horizontal flow, a three-line table and an illustrated exhibit. Reference and highlighted rows use distinct styles. The ink choice tests table text against the resolved cell surface at a minimum contrast ratio of 4.5 to 1. A figure window uses one-based page numbering and fractional boundaries in the displayed orientation. PDF regions are rasterized at 300 DPI. Distortion above two percent prevents acceptance. Dark templates receive a light backing for white paper figures.

A nonliteral quotation or summary is marked `unverified_warning`. The builder compares its readings against the cited physical page and keeps revisions whose values agree. Numeric readings, units and figure identifiers are gathered from the visible copy and notes for each page. Literal coverage cannot establish the meaning of a measurement or read values from a scanned plot. Scientific attribution, unfamiliar notation and the interpretation of figure pixels still require a reviewer.

LibreOffice renders in a temporary profile. PyMuPDF checks the page count, aspect, glyph placement and overlap. Only affected pages are eligible for up to four one-point reductions above the role floors. A trial must improve the rendering score without introducing a new failing page. Earlier bytes survive a tie, regression or failed trial. An unavailable optional renderer leaves a warning and geometry estimates. A required missing proof prevents completion. The standalone replay includes the implementation and plan and requires the original sources and local dependencies.

## Offline Synthetic Verification Results

Run `python3 -B demo/guardrail_probes.py` for six offline synthetic guardrail probes.
The probe results are not official benchmark scores.

CPython 3.14.3 ran the suite with python-pptx, Pillow, PyMuPDF and LibreOffice available locally. Fixtures created the presentations, chart, embedded workbook, images and PDFs inside temporary directories.

| Test module | Passed | Observed outcome |
|---|---:|---|
| `test_whole_deck.py` | 2 | Migrated a full deck in order, matched layouts and checked contrast, merged tables, images, notes, chart data and workbooks. |
| `test_delivery_values.py` | 7 | Verified typed finalization, preserved unrelated files, rolled back interrupted publication and rejected links, altered evidence and false completion claims. |
| `test_independent_fit.py` | 31 | Verified runnable starters, source aliases, editable charts, notes, weak citations, conflicting revisions and explicit placeholder bounds. |
| `test_fit_workflow.py` | 15 | Rendered the complete synthetic seminar, retained source values and detected invalid identifiers or omitted readings. Checked presence, optional fields, unsafe paths and missing artifacts. |
| `test_master_map.py` | 8 | Verified relationship order, protected template bytes, dark artwork, usable space and table ink. |
| `test_paper_window.py` | 8 | Checked native pixels, rotated PDF windows, 300 DPI extraction and rejected invalid bounds. |
| `test_slide_metrology.py` | 7 | Identified clipped or missing text, matched duplicate readings to distinct cells and detected wrong page counts. |
| **Total** | **78** | **Zero failures, errors or skips.** |

A two-slide migration fixture preserved an editable chart, embedded workbook, picture and notes while changing a second-page heading. Appending bytes to the workbook, altering a notes part and editing a protected relationship each triggered a rejection. A substituted PDF with two pages failed the count check. A one-page substitute failed the visible-text check.

Controlled render scores exercised all four reductions and left the cover at its original size. A tied score and a new fault on an earlier clean page both retained the original presentation digest. The smoke demo generated two slides, reopened the rendered proof and replayed the package in a second temporary directory. The two page-difference records agreed byte for byte. The demo exited with code 0.
