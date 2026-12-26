# Academic deck revision rules

## Build

Supply `master` and a nonempty `pages` array. Each page has a `heading` and one or more of the following fields.

- `remarks` contains one to five short statements.
- `table` is a rectangular array of rows with a header. The native table is named `Readings`.
- `columns` contains `groups`, numeric `readings` and `quantity` including its unit. The native chart is named `Assay`.
- Optional `speaker` and `citation` populate notes and a visible source line.
- An optional zero-based `layout` selects a layout on the first master. Inspect background artwork and keep headings clear of inherited branding.

## Edit

Match exactly one ordinary run sequence within a paragraph. Fields and line breaks separate sequences.
The `shape` selector is optional for a unique text replacement. A cell edit requires the table name and full original cell value.
A `point` selects one series and point by chart name (`shape`) or positive integer `shape_id` on the given page. When supplied together, both selectors must match.
Use direct horizontal or vertical worksheet ranges. External links, shared targets, formulas and nonnumeric cells are rejected.
For a linked `reading`, specify `table` and either `chart` or `shape_id` on the same page. Confirm the row label, column label, unit and category yourself.
A source workbook can spell a double with 16 significant digits. The exact numeric value must round-trip to the chart reading. New chart and workbook values must agree exactly.
Each version is written only after validation. Inspect any reflow in changed shapes and compare neighboring objects by eye.
For an isolated check run `python3 -B scripts/revise_slides.py --edit-xml /app/work/slide.xml /app/work/edit.json /app/work/checked.xml`. Use a fresh destination. This low-level command edits a copied XML part, without publishing a deck.

## Audit

Run `python3 -B reproduce.py --release FRESH_OUTPUT_DIRECTORY` or `sh reproduce.sh --release FRESH_OUTPUT_DIRECTORY` from the evidence folder. Both programs include the implementation and plan. Keep the original snapshot and any replacement media available.
Result fields include `deck`, `mode`, `versions`, `history`, `diff`, `content`, `replay`, `renderer`, `revised_pages`, `deck_sha256`, `untouched_verified`, `source_hashes` and `files`.
Map alternate names with `"result_keys": {"presentation": "deck"}`. Field lists, mappings, required properties and expected filenames are checked.
A missing renderer leaves the XML audit available. A diagram or chart can change visually without a change to its slide XML, so inspect both records.

## Page selection and rollback

Use `"page_order": [3, 1]` to retain original pages three and one in that order. Edits run first in original coordinates. Matching a unique phrase needs neither an object index nor a shape name.
A page may occur only once. Reject attempts to edit and delete the same page. Reordering decks with custom shows or sections and deleting slides that remain linked require a reviewed source correction.
The package traversal removes dependent parts reachable solely through deleted slides. It retains shared assets. The map binds each final position to its original page and XML part.
Verify every untouched slide and all master, theme and layout XML and relationship files by SHA-256. On revised slides the editor disables active text or shape autofit without reserializing neighbouring runs.
Compare mapped pages using the rendered pixels. If a rendered slide is newly blank or missing after a surgical edit, `rolled_back` marks a restored original. The last attempted version and its visual review remain available. Inspect any live page-number fields after reordering.
A missing optional renderer leaves a completed XML-checked candidate with an advisory. Inspect it manually. A partial receipt can still have all requested files present after a rollback. Review the issues separately from `all_present`.

## Paragraphs, fields, pictures and repeated values

Use `{"action":"paragraph","page":1,"shape":"Heading","paragraph":1,"new":"Final titer by strain"}`
to expand one complete paragraph. A `replace` edit with a paragraph number also selects a whole paragraph.
An optional `old` must match the full paragraph. Without a paragraph number or old text, the named shape
must contain exactly one paragraph. Never span a dynamic field, break or different paragraph.
The editor redistributes characters across the original run boundaries. It preserves formatting properties,
colors, hyperlinks and field bytes. It inserts missing East Asian typeface declarations in ordinary CJK runs.

Use `{"action":"picture","page":2,"shape":"Panel","file":"replacement.png"}` to replace a local picture.
The existing PNG or JPEG format must match. `reset_crop` defaults to true and removes a prior source rectangle.
Use `false` only for a verified common framing. The standalone `reset_crop` action removes the source
rectangle without replacing the image. An external picture or a shared relationship needs separate review.
Inspect the final aspect ratio and any scientific labels. Removing a crop does not redesign the picture frame.

When a selected value already matches the request, the editor still verifies its identity, keeps the
entire version byte-identical and marks the operation `unchanged_verified`. An identity page order
also preserves bytes. A new effective edit removes empty placeholders on that slide, leaves dynamic fields
intact and replaces both active AutoFit modes with fixed sizing. Untouched slides and template records
are frozen. Template AutoFit conflicts appear in `template_autofit_conflicts` and the report.

## Reopen checks

The final check starts from the input digest and reopens every saved version in order.
It reconstructs the authorized change, compares the expected XML bytes and re-reads each linked point
from both the chart cache and the worksheet. A later edit to the same object is checked against the
preceding version. Each table coordinate and updated run remains recoverable from that history.
The final workbook and chart cache must also match the last requested value for each distinct series and point.
After reordering, compare final positions against original slide parts. Chart-only updates can leave
slide XML unchanged while changing chart and spreadsheet data. Inspect both hashes and the linked values.


## Source inventory and contrast

The inventory walks internal slide and notes relationships in presentation order. Chart values
come from cached points in index order. A gap remains null. The editor independently checks
the selected workbook cells and formula status before any edit.

The contrast audit linearizes sRGB channels, applies luminance weights 0.2126, 0.7152 and
0.0722, and divides the lighter luminance plus 0.05 by the darker luminance plus 0.05.
It checks solid run and paragraph colors against slide, layout, master and shape fills.
Theme text estimates are marked. Verify table styles, gradients, texture, artwork and
transformed fills visually. A contrast advisory never authorizes recoloring an untouched slide.
The optional renderer has a 90-second default timeout. Set `SOFFICE_TIMEOUT` in seconds to override it. A timeout or unavailable renderer leaves
the verified editable revision available unless the contract requires missing proof files.
