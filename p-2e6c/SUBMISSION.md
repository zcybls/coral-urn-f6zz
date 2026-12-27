# Pathway Style Kit

## Problem & Scope

A scientific series can combine editable diagrams, shared icons, an approved vocabulary and figures that have yet to arrive. In the synthetic fermentation example, a culture identifier and a time point belong to their original measurement. An inhibition bar and an activation arrow also carry different scientific meanings. A consistent typeface would offer little value if a revision changed any of those details.

The kit applies one style to existing SVGs, builds editable diagrams from supplied nodes and links, and prepares requests for unresolved artwork. An incremental run can use a previously confirmed color and symbol configuration. A completed release records what the software checked and which visual questions remain open. The operator supplies the scientific content and decides whether a replacement term or a new diagram is justified.

## Engineering Architecture & Explicit Limits

The command reads the case, an optional worksheet and local attachments. It inventories the input directory before work begins and compares the inventory again before releasing the prepared panels. A working directory holds temporary renders. The runner uses a separate, initially empty output directory and writes an early receipt. A file allowlist diverts supplementary evidence to working storage. A full release includes the panels, style lock, symbol registry, terminology and inspection records, a Markdown report and a standalone replay program.

**Restyling.** The XML reader records byte ranges for elements and text runs. Simple tag, class and id selectors and CSS custom properties are resolved before stylesheet removal. The engine applies the chosen roles to visible marks, including nested spans. An audit compares geometry, marker references, paint opacity and expected text. Color calculations support the 148 CSS names, hexadecimal values, RGB and HSL. A longest-first glossary can span text runs. A digest of the normalized label and vocabulary prevents a second pass from expanding an already applied replacement.

**Symbols and composition.** An explicit asset binding takes precedence. An unambiguous label can identify the nearest group containing a placeholder. Each registered symbol has a digest and a self-contained definition for reuse. Visible direct instances count toward quotas. The composition route places nodes in rows, columns or a rectangular grid and connects the specified endpoints. This deterministic layout can leave crossings or long labels that need an editor's judgment. Explicit panel lists are appropriate for folders where small unlabeled figures resemble icons.

**Backfill and review.** A missing figure produces a local request with the locked colors, type, quantities and approved terms. The tool performs no remote generation. Returned SVGs enter the vector audit. A returned PNG or JPEG can be embedded in an SVG with a warning about editability. The raster path cannot certify the text or inventory inside an image. Where those checks are required, the operator must supply editable artwork. Pillow is needed for JPEG validation. The optional renderer measures ink bounds and can detect obscured text. Estimated bounds remain advisory, and a required PNG must exist for the release to pass.

The parser accepts static SVG with local references. It rejects active content, external paint references and complex stylesheet syntax outside the supported subset. Protected multicolor symbols retain their approved internal colors. A digest verifies consistency against the provided registry. The registry itself must come from a trusted source. Fonts and preview pixels can vary by machine. Inspect the final series at its intended publication size.

## Offline Synthetic Verification Results

These are offline synthetic verification runs using local fixtures. They are not official benchmark scores. The tests construct artwork and isolated case folders at runtime. The following outcomes were observed with `python3 -B -m unittest discover -s tests -v`.

| Test module | Tests passed | Observed behavior |
|---|---:|---|
| `test_delivery_contract.py` | 4 | Missing, empty and escaping paths failed presence checks. Closed schemas retained only declared fields and case identity. |
| `test_plate_integrity.py` | 23 | Source drift, duplicate ids, conflicting dictionaries and inconsistent symbols were caught. Opacity, endpoint geometry and glossary spans survived restyling. |
| `test_series_routes.py` | 8 | Mixed batches preserved editable panels and queued missing art. A missing renderer produced warnings and an intact SVG. |
| `test_series_engine.py` | 23 | Inspection separated panels from icons, found both resource declarations and produced a usable worksheet without changing inputs or releases. Optional preview failures, spacing hints and mixed connector widths remained warnings. Composition, inheritance, backfills and replay passed. Invalid settings and altered colors, labels and registry bytes were rejected. |
| **Total** | **58** | **Zero failures, errors or skips.** |

Run `python3 -B demo/guardrail_probes.py` for six offline synthetic guardrail probes. All six passed, covering off-palette ink, altered time points, moved connectors, broken references, wrong asset counts and stale defaults. These results are not official benchmark scores.

A combined case included a same-folder icon, a registered probe, a split label, two backfills and a restricted set of nested output paths. Exactly three panels were reported. The next run used the saved registry after removal of the original probe file. A separate fault changed a source time point from four to eight hours in the supplied replacement. The release stayed partial.

The smoke demonstration completed with exit code 0. It generated a temporary F07 panel pair, verified the normalized measurement label and checked the new diagram's local vessel reference. The standalone replay test rebuilt the original SVG from raw input with site packages disabled and compared its bytes. All evidence here concerns the synthetic fixtures and the supported file conventions.
