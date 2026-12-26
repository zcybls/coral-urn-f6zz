# Template adaptation checks

## Slide plans

Select the first master's zero-based `layout_index` globally or per slide. Without an index, migration selects a layout by content and new paper slides prefer a blank layout. Leave decorative margins, footers, institutional marks and inherited slide numbers to the template. Review the probe's two-dimensional keep-out boxes before committing to a form.

| Form | Required content | Review |
|---|---|---|
| `opening` | `headline` and optional `byline` | Exclude the internal case ID. |
| `briefing` | `headline` and a list of `points` | Use short statements. |
| `scores` | Two to four `items` containing `measure` and `reading` | Keep units and any `detail` with the reading. |
| `versus` or `triple` | Two or three `items` containing `group` and `points` | Compare like quantities in the same order. |
| `stages` | Three to five `steps` | Use short titles or objects with `title` and `detail`. |
| `grid` | A rectangular `matrix` with 2–18 rows and 2–10 columns | Count the header as row zero. |
| `chart` | A `chart` object with `categories` and named `series` containing numeric `values` | Use one finite value per category. Signed columns retain low tick labels and an editable workbook. |
| `exhibit` | `art` and explanatory `points` | Check the selected page and visible axes. |

Each content page takes a headline and optional `foot`. Do not repeat the same sentence in the title, another card or the footer. Short scientific values and repeated table entries may legitimately recur. Put spoken statements in `notes` as a string, list of paragraphs or ordered mapping. Set `ea_font` to a locally installed East Asian typeface if needed. The default is Microsoft YaHei. Check glyph coverage on the rendering system.

On a grid, specify `reference_rows` for italic baseline rows and `emphasized_rows` for bold highlighted rows. Each list uses one-based data row indices. The two sets must be disjoint. Three rules mark the upper edge, header boundary and bottom edge. Native cells use a background-aware ink choice, including cells with a requested `cell_ink`. Verify a minimum 4.5 to 1 contrast against the resolved surface. Photography and gradients require a visual check.

## Scientific evidence

Place an `evidence` array on each page with scientific tokens. Each entry identifies an input-relative `source`, a one-based physical `page` and a `quote`. A single entry is also accepted. Use a text-bearing PDF, UTF-8 or BOM-marked UTF-16 TXT, Markdown or CSV. A form feed separates plain-text pages.

Prefer a contiguous passage. The verifier records `anchor_status` as `unverified_warning` for nonliteral matches, including line breaks, hyphenation, ligatures, punctuation and summaries. It checks the physical page for the cited values and retains the slide when they agree. Review the wording in `evidence_map.json` and the warnings in `validation.json`. Changed signs, unsupported measurements, mismatched units and incorrect figure references still block delivery.

Read each slide and the spoken notes together. The verifier checks recognizable numeric tokens, measurement units, alphanumeric labels and figure identifiers within that slide's cited passages. A table may place a measurement in a cell and its unit in the header. Token coverage cannot certify that the correct treatment, baseline or scientific conclusion was chosen. Inspect equations, obscure units, scanned pages, abbreviations and unlabeled image pixels manually.

## Figure extraction

```sh
python3 -B scripts/fit_master.py --crop /input/article.pdf /app/work/figure.png --sheet 2 --window 0.1 0.1 0.9 0.7
```

Specify fractional left, top, right and bottom edges in displayed orientation. A PDF window is rendered at 300 DPI. A native raster retains its available pixels. Explicitly select the figure when multiple similar regions compete. Check the aspect ratio after reopening. A white figure on a dark slide receives a rounded white tray. Picture distortion above 2% blocks approval.

## Fit and rollback

The master, layout and theme XML and relationship files remain byte-identical. A frozen AutoFit instruction is reported as a conflict in `warnings`. Generated slide bodies use manual sizing. Each LibreOffice invocation uses a private profile and a 30-second timeout. A missing or failed optional renderer leaves a warning and a geometry estimate. Only a real render creates `proof.pdf` and the numbered PNGs.

Populated text placeholders carry explicit slide coordinates. Empty text placeholders are removed. Title placeholders wrap at the available width. Short titles retain their inherited size. When estimated lines exceed the box, the builder centers the title vertically and searches for a fitting size from 14 to 28 points. If even 14 points cannot fit, inspect the reported overflow.

Only affected pages can receive up to four one-point reductions after the baseline. The floors for ordinary text boxes are 19 points for titles, 16 for claims and metrics, 13 for body text, 11 for cells and 10 for captions. Migration retries adjust only targeted text on edit pages. A candidate must lower the penalty using the same renderer without introducing a new failing page. A tie, failure or regression retains the earlier presentation bytes.

Review `validation.json` for quality reminders and check `speaker_notes.md` against `evidence_map.json`. Review `fit_audit.json`, `slide_frames.json` and `page_diff.json` together. Compare source and destination dimensions, the chosen digest, the retained trial and every affected page. The separate review command reopens original inputs, compares template and object hashes, checks visible content and notes, and remeasures the saved PDF when present.
