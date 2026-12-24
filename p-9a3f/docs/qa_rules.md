# QA rules for scientific series

Run `python3 -B scripts/unify_svg_series.py --worksheet series.json` from the package directory to apply the approved series plan.

## Preserve the experiment

- Compare every node, branch, edge endpoint, dashed link and inhibition bar with its source. Use the ordered geometry digest and inspect the PNG.
- Preserve fill-free outlines. Assign each scientific class the same palette slot wherever it occurs. Do not infer a new group from a colour difference.
- Keep units, conditions, strain codes and significant digits attached to their original measurements. Check each replacement pair against the approved glossary.
- The glossary is literal and case sensitive. A digest of the approved vocabulary and each normalized label prevents repeat runs from cascading replacements. It can match across text spans and XML entities. A replacement can change the visual width, so check the result.
- No automatic translation, interpolation of missing data or reconstruction of measured curves belongs in the request queue.

## SVG conventions

Use UTF-8 SVG with an SVG namespace, a finite viewport, local references and unique identifiers.
A full-size rectangle at the canvas origin supplies the background. If absent, the runner inserts one behind the artwork.
Use explicit roles whenever heuristics are ambiguous. Unmarked lines, open paths and marker-bearing shapes default to wires.
A closed filled path normally represents a node. Unmarked nodes use slot zero. Shape and asset instance counts are reported separately.
Use opaque palette swatches and positive type sizes in pixels. Specify a family and a scale containing `label`.
All 148 CSS named colours, short and long hex, HSL and RGB channels are accepted. RGB percentages and alpha channels are supported on source artwork.
The runner multiplies source colour alpha by the inherited fill or stroke opacity once. Every ancestor's own group opacity contributes once to the effective visibility. Group opacity stays on its original element.
The `paint_evidence` entries project each mark over the selected paper colour. Use the rendered preview for overlapping marks, gradients and masks. Source colour, channel opacity and group opacity can be reviewed separately.
Choose a positive `connector_width` up to 100 user units to unify wires. Without a declared width, differences across wires are flagged for confirmation.
The case, task and glossary support UTF-8 and BOM-tagged UTF-16. Supply editable SVG as UTF-8 so original symbol byte ranges can be preserved.
The runner resolves `:root` custom properties, nested `var()` fallbacks, inline declarations and simple tag, class and id selectors. It inlines the cascade and removes old stylesheets. Expand font shorthand and complex selectors before use.
Active content, external resources, ambiguous ids and stylesheet priority overrides block the panel.
Review inherited styles in the viewer, especially where symbols depend on their surrounding CSS.

## Reusable artwork

Use a self-contained symbol inside a library SVG or a standalone static icon. Keep geometry, paint definitions and internal references local to that symbol.
A matching `use` with `data-art="vessel"` receives a local reference to `#vessel`. Supply the instance coordinates and dimensions in the source.
The runner imports each needed symbol once, preserving an existing symbol's original bytes. It wraps a standalone icon in a named symbol. A label inside the closest group can identify a single unambiguous placeholder when an explicit asset id is absent. A conflicting definition blocks the binding.
Optional `quantities` maps symbol ids to required nonnegative counts of direct, displayed instances. Definitions alone never count.
The series review flags different byte sequences under the same symbol id, even when an apparent visual match is close.

## Render feedback

Check full previews for label attribution and symbol details. Isolated ink bounds flag label-to-label and node-to-node intersections.
Text may sit inside its own node. Review cross-type overlaps and connector crossings manually.
A second render with each label hidden tests whether the label changes any visible pixel in the complete panel.
If positioning is authorized, give each named label one x and y displacement in SVG units, at most 100 per axis.
A trial must clear all visual issues. Possible collisions, failed nudges or an unavailable optional renderer produce warnings. Confirmed occlusion, an empty panel or a missing required preview leaves work outstanding.
Without the rendering libraries, estimates apply only to simple untransformed geometry. A successful XML audit alone cannot certify appearance.

## Contract and handoff

The runner accepts a list of required keys, a flat field map or a schema with `required` and `properties`.
The release checks `all_present` against actual files. A valid file inventory alone cannot resolve an obscured label or pending image request.
For custom names, add a mapping such as `"bindings": {"publication_figures": "figures"}` in the case or worksheet.
Available fields include `figures`, `channel_log`, `style_lock`, `asset_catalog`, `input_hashes`, `input_unchanged`, `series_review` and `pending_art`.
Use `request_file` only when the series actually needs model requests. Unavailable fields stay null and keep the result partial.
The optional `expected_files` list is checked against emitted names, including nested figure paths. Only `allowed_files` restricts the release inventory. Each panel uses its slug plus `.svg` and, when rendered, `.png`.
A queued request lists the approved brief, artwork reference, relevant digests, vocabulary, visual rules and quantities.
Resolve an absent brief or missing source before generation. Never mark a queue entry as completed artwork.
