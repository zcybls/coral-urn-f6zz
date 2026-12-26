# Culture table repair

## Problem & Scope

A fermentation log can use the same column for a measured zero, a blank, a non-detection and a concentration below a reporting limit. Converting that column directly to floating point can erase the distinction. A second export can introduce copies of a measurement under different decimal spellings. A reviewer needs to know which values entered the cleaned table, which were held and how to recover each original entry.

This package reconciles long and wide delimited tables and ordinary tables in closed SQLite snapshots. It also preserves aggregate exports at their reported level. A reported mean and sample count cannot establish individual observations. The examples use synthetic titer, absorbance, temperature and power records. The output supports data review and preparation for analysis. It does not estimate missing values, decide the scientific significance of a range flag or select an authority on the analyst's behalf.

## Engineering Architecture & Explicit Limits

The intake probe checks byte-order marks and strict decoders, then compares candidate delimiters using quoted record widths. A logged repair can remove a zero-width space or undo a reversible encoding error. A delimiter tie needs a declared separator. Each SQLite source opens in query-only, immutable mode. A pending journal or nonempty write-ahead log prevents intake. Combined files must have matching repaired headers.

Each observation keeps its batch, text identifier and analyte. The parser separates a measured value, an uncertainty width, a censoring direction and an optional limit. The original marker remains available beside the broader quality category. Zero stays measured even when a missing-code list contains zero, unless the mapping explicitly permits that override. A named threshold such as ULOQ is converted from source units only when its numeric value was supplied. The engine never fills an unknown threshold with zero.

Decimal conversion distinguishes milli- and megawatts. Typographic powers of ten are interpreted in numeric tokens while unit powers retain their meaning. Temperature offsets apply to readings and limits. Widths receive only the scale factor. An unsupported dimension or a repeating conversion that needs a rounding policy places the cell on hold. Complete dates with one valid interpretation become ISO dates. An ambiguous date remains available exactly as recorded in the decoded field.

The default duplicate rule compares normalized readings, qualifiers and uncertainty within the same composite key. Equivalent copies retain a representative with the greatest reported precision. A disagreement holds the group. An analyst can instead request the richest record, prefer an explicit authority or hold all repeated keys. Content breaks richness ties before row coordinates. A held or superseded record remains in the audit trail.

The release records local and combined row numbers, cell changes and references to retained copies. A second pass reopens the inputs and checks the saved ledgers, CSV tables, chart counts, report and replay script. Optional rendering adds an ink-margin check. A missing renderer, preserved date or documented conflict appears among the warnings. Missing required artifacts, changed evidence and a table with no releasable observations block completion.

The standalone replay includes the merged mapping and module sources. It verifies the original input inventory before processing. A concrete output allowlist sends extra evidence to the work directory. Without that restriction the release includes the full evidence bundle. The engine processes tables in memory. Its checks cover release fields and artifacts, with no general-purpose schema interpreter or arbitrary SQL interface.

## Offline Synthetic Verification Results

These are offline synthetic verification runs. They are not official benchmark scores. The command `python3 -B -m unittest discover -s tests -v` ran 72 tests with 72 passes, zero failures, zero errors and zero skips. Each count below refers to test methods. Parameter combinations and injected faults inside a method are included in that method's count.

| Test module | Passed | Observed result |
|---|---:|---|
| `test_delivery_values.py` | 7 | Verified typed finalization, preserved unrelated files, rolled back interrupted publication and rejected links, altered evidence and false completion claims. |
| `test_precision_qc.py` | 12 | Numeric and named bounds remained separate from readings. All six permutations of three conflicting rows selected the same richest and priority values. Changed source bytes stopped replay. |
| `test_reading_tokens.py` | 8 | Zero remained distinct from blanks and sentinel codes. Negative widths and malformed numeric tokens were rejected. |
| `test_repair_flow.py` | 17 | The verifier detected altered readings, identifiers, chart labels, totals and repair history. A documented cross-file conflict left the valid release complete. Missing, empty and out-of-scope artifacts failed presence checks. Closed receipts retained permitted fields. |
| `test_reshape_assays.py` | 10 | Long and wide observations agreed. Aggregate rows stayed intact and an invalid member held its matching group. |
| `test_table_probe.py` | 12 | Quoted newlines survived parsing. Duplicate repaired headers, delimiter ties and irreversible decoding faults failed intake. |
| `test_unit_lineage.py` | 6 | A 1,024-row fixture retained 896 measured values and 128 non-detections. The SQLite trace confirmed immutable, query-only reads. |

Run `python3 -B demo/guardrail_probes.py` for six offline synthetic guardrail probes. All six passed, including checks for zero filling, incorrect bounds, offset errors, conflicting copies, altered identifiers and an attempted SQLite write. These results are not official benchmark scores.

The separate `python3 -B demo/smoke_demo.py` run exited 0. It built six synthetic records covering five quality categories and one measured zero. The replay reproduced the cleaned table, row lineage, cell audit and Markdown report byte for byte. All demo inputs and generated artifacts lived in a temporary directory.
