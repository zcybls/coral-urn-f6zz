# Contract and fallback behavior

## Input mapping

Use one `case_id` and the same input root for every relative attachment. A worksheet in scratch can supply `panels`, `swatches`, `library`, `inherit`, `backfill`, `bindings` and `output_names` if absent from the case. Conflicting values stop the run. The CLI checks input hashes before and after processing and refuses overlapping directories.

A flat `style.json` can supply the native `swatches` fields. The following export is also supported.

```json
{
  "palette": {"primary": "#0072b2", "secondary": "#009e73", "text": "#172638", "connector": "#444444"},
  "background": "white",
  "font_family": "Arial",
  "font_sizes": {"title": 22, "label": 16, "caption": 12},
  "stroke_width": 2,
  "corner_radius": 6
}
```

A palette can also be a list. An omitted background defaults to white. Font family and label size default to Arial and 16 pixels. Use explicit color roles and type sizes when fidelity requires them. A common `stroke_width` controls visible outlines and wires. `connector_width` overrides wire width alone.

An `assets_map.json` can map ids directly to filenames, or wrap records in `assets` or `library`.

```json
{
  "assets": {
    "vessel": {"file": "icons/tank.svg", "labels": ["Fermenter"], "required_counts": {"growth": 1}},
    "sensor": "icons/probe.svg"
  },
  "required_counts": {"growth": {"sensor": 1}}
}
```

A numeric count on an asset means the whole series. A count keyed by slug applies to that panel. Panel `quantities` and `required_counts` are synonyms. Resolve conflicts explicitly. A registered file can contain a matching symbol or a standalone icon with a viewBox. Automatic discovery excludes registered files, asset folders, icon-like filenames and definition-only SVGs. Use `panels` for ambiguous mixed folders.

## Release mapping

Give `output_contract` a list of result keys or a schema with `required`, `properties` and optional `additionalProperties: false`. File requirements belong in `required_files`, `expected_files`, `required_artifacts` or `required_figures`. A missing named figure creates a request for its stem. A missing PNG remains a contract gap when rendering is unavailable.

```json
{
  "required": ["case_id", "status", "figures", "warnings"],
  "required_files": ["figures/growth.svg", "config/theme.json", "config/icons.json", "result.json"],
  "allowed_files": ["figures/growth.svg", "config/theme.json", "config/icons.json", "result.json"]
}
```

Contract paths may start with `/app/output/`. Missing files, empty files, path escapes and unresolved fields block completion. Omit `allowed_files` for full evidence. Include `result.json` when listing allowed paths. Other evidence goes to scratch under its relative name. The inventory lists released figures only. `all_present` describes file and field presence independently of scientific checks.

Set `"bindings": {"publication_figures": "figures"}` to expose verified fields under custom names. Available fields include `style_lock`, `style_lock_file`, `symbol_registry`, `asset_catalog`, `report`, `series_review`, `terminology_log`, `pending_art`, `channel_log` and `input_hashes`. Set `output_names` to map evidence roles to arbitrary filenames, for example `{"style_lock":"config/S1.json","symbol_registry":"config/S2.json"}`.

## Incremental additions and backfills

Reference confirmed inputs with `"inherit": {"style_lock":"prior/S1.json","symbol_registry":"prior/S2.json"}`. A registry emitted by this tool embeds the original symbol XML, namespace bindings, labels and each symbol digest. It can be reused without the original asset folder. A legacy asset map still needs its local files. Supply approved configurations from a trusted archive. Hash comparison detects accidental changes relative to the supplied registry.

Set `"backfill": {"growth":{"generated_svg":"approved/growth.svg"}}` in the case or worksheet. A panel may carry `generated_svg` or `generated_image` directly. Prefer editable SVG and list `required_labels` and counts for independently checkable obligations. An embedded PNG or JPEG retains its original bytes inside the SVG. Exact label and symbol checks require a vector. No script contacts an image service.

Review the channels, warning list and unresolved requirements before accepting the series. Rebuild from the unchanged input with the included replay program in a separate empty folder. The replay packages the runner and optional worksheet. It does not include source artwork or preview dependencies.
