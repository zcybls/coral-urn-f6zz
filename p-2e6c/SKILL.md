---
name: pathway-style-kit
description: Unify scientific SVG panels, compose new diagrams from supplied nodes and edges, reuse confirmed symbols and styles, or prepare and audit missing figure backfills.
---

# Unify a scientific figure series

Read `/input/case.json`, the task if supplied, and the figure attachments.
Match scientific labels, measurements, edge directions and reusable assets to their sources.
Keep the input read-only. Use `/app/work` for working files and an empty `/app/output` for release.

## Define the series

A complete example for `case.json` follows. It builds one editable panel without attachments.

```json
{
  "case_id": "fermentation-F07",
  "swatches": {
    "background": "white", "primary_palette": ["#0072b2", "#009e73"],
    "text_color": "#172638", "connector_color": "darkslategrey",
    "stroke_width": 2, "corner_radius": 6, "font_family": "Arial",
    "scale": {"label": 16, "heading": 22}
  },
  "library": {},
  "panels": [
    {"slug": "overview", "mode": "compose", "layout": "row",
     "nodes": [{"id": "vessel", "label": "Culture F07"},
               {"id": "probe", "label": "OD600", "slot": 1}],
     "edges": [{"from": "vessel", "to": "probe"}]}
  ],
  "output_contract": {"required_files": ["figures/overview.svg", "result.json"]}
}
```

Omit `swatches` to discover `style.json` and `library` to discover `assets_map.json`.
Omit `panels` to discover series SVGs. Name panels explicitly if icons have ambiguous names.
Use unique filename stems for `slug` and input-relative paths for all artwork.
The optional `terms.csv` accepts `variant,preferred` or `from,to`.
Approved terms match literally, longest first, including words split across text spans.
A worksheet can fill missing settings without changing supplied case fields.

## Choose a route

1. **A, restyle**. Set `source` to an existing SVG. Keep its topology and scientific wording.
   Use `data-part` for paper, node or wire, `data-slot` for palette index and `data-type` for type role.
   Map a library id to a local file and bind `use` with `data-art`. Verify `required_counts`.
2. **B, compose**. Provide evidence-backed `nodes` and `edges` using `row`, `column` or `grid`.
   Put `asset` on a node to instantiate a registered symbol. Preserve activation and inhibition.
3. **C, image_request**. Missing figures and raster sources enter `image_model_requests.json`.
   Review the locked brief, objects, palette and preferred terms before authorized image work.
   Supply a local `generated_svg` for vector audit or `generated_image` for raster embedding.
   A request alone leaves the corresponding figure outstanding.
4. **Incremental work**. Set `inherit` to true with `style_lock.json` and `symbol_registry.json`.
   Use a mapping for custom names. Keep confirmed settings unchanged when replacing a panel.

## Run and review

```sh
SKILL_ROOT=/skills/weekly-skill
[ -d "$SKILL_ROOT/scripts" ] || SKILL_ROOT=.
python3 -B "$SKILL_ROOT/scripts/unify_svg_series.py" --inspect --inbox /input --bench /app/work
```

Read `/app/work/series_digest.md` for panel and icon roles, required figures and declared tools.
Inspection writes only to scratch and returns 0 even when a figure needs a source.
Review `series.starter.json`, copy it to `series.json` in scratch and adjust any ambiguous roles.

```sh
python3 -B "$SKILL_ROOT/scripts/unify_svg_series.py" --inbox /input --bench /app/work --worksheet series.json --release /app/output
```

Omit `--worksheet series.json` to run directly from the case and its attachments.
Check `result.json`, `report.md` and the per-panel evidence in `series_review.json`.
Compare text, unit symbols, opacity, marker direction, counts and label placement at final size.
Inspect the SVG manually when a preview is unavailable. Read `warnings` before release.
Keep the style lock, symbol registry, terminology log and standalone `reproduce.py` together.
Only an explicit `allowed_files` list diverts extra artifacts to the working directory.

## Failure and fallback

| Observation | Action | Outcome |
|---|---|---|
| Missing source or required panel | Review the request and backfill the specified slug | Partial |
| Broken reference, count or label | Correct the source or binding and rerun | Partial |
| Required PNG missing | Install the renderer and rerun with a fresh output folder | Partial |
| Optional renderer absent | Inspect vector and estimated bounds | Warning |
| Possible overlap or failed adjustment | Review the original layout and approved nudges | Warning |
| Inherited lock conflicts | Restore the approved configuration | Partial |

## Pace a 64-request / 900-second run

- Use requests 1–10 and the first 120 seconds for contract, source and role checks.
- Use requests 11–34 through second 480 for all deterministic edits and audits.
- Use requests 35–52 through second 720 for authorized backfills and one correction pass.
- Reserve requests 53–64 and 180 seconds for review and verification. Stop early when complete.

See [QA rules](docs/qa_rules.md) and [contract handling](docs/contract_and_fallbacks.md).
