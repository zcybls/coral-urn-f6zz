# Contract and fallback behavior

## Discovery and timing

The first phase reads `paper`, `papers` or `source`. With none present, it discovers PDF, TXT,
Markdown, CSV, TSV, TeX and JSON under the input tree, excluding `case.json` and `task.md`.
Use an explicit list to select sources. PNG and JPEG images appear under `illustrations`.
The physical page text, captions, `figure_candidates` and page-level `uncertainty` appear in
`paper_index.json`. Use the indexed tab-delimited rows, JSON records or extracted TeX text for quotations.
Encrypted, unreadable and textless pages receive individual warnings. Other usable material remains available.
`paper_digest.md` summarizes physical locations, design information and warnings.
Caption detection recognizes lines beginning with common figure, table, plate and scheme labels.
The generated `talk.starter.json` uses the actual source filenames. Review the chosen passages and template.
The reader cannot identify every wrapped caption or recover text from a scanned image.

Both inspection and planning extract suggestions from optional `task.md` into `brief_constraints`.
Review exact slide counts, ceilings, seconds, audience and filename. Ambiguous hints cannot override
structured constraints. The starter can use these suggestions. Confirm the intended output name in
`output_contract` or the plan's `output_filename` before building. Explicit `language` (`zh` or `en`)
takes precedence over the task and the main paper. This selects system labels, notes and footers.
Author the scientific content in the requested language. Extra annotation keys in plans and nested
objects are allowed. Closed result schemas govern the receipt separately.

Check the root, `output_contract` and `constraints` for `slide_count`, `page_count`, `num_slides`
or the existing `page_target`. Each exact target includes the opening page.
If several `max_slides` values apply, use their minimum. A shorter talk can satisfy a maximum.
The total time may be `talk_seconds`, `duration_seconds` or `duration_minutes`.
Minutes must convert to whole seconds. Conflicting exact limits or an overfull plan stop publication.
If all page times are supplied, their sum can supply a missing total.

## Templates and adaptation

`template` accepts local PPTX and POTX files. The POTX content type is converted in memory.
The design lock covers both XML and relationship parts under the slide masters, layouts and theme.
A frozen AutoFit declaration appears as a warning. The master remains byte-identical.
Generated slide text, notes and native chart text have independent checks for automatic resizing.
Set `east_asian_font` to an installed family for CJK runs. The default is Microsoft YaHei.
Font matching is advisory. The dark-background flag identifies solid direct or resolved theme colors.
The inspector resolves `schemeClr` through the theme and color map. It identifies cover and
content layouts and records their normalized `safe_region` rectangles. Static logos and decorations
reserve space. Layouts and masters keep their backgrounds. Opaque light panels protect content on
complex fills. Review the result visually, especially grouped artwork and substituted fonts.

`starting_deck` adapts an existing presentation. With no separate template, shared page slots keep
their original layouts while the scientific shapes, timing and notes are rebuilt from the plan.
Additional sections receive new slides. Surplus original slides are removed from the new deck.
A separate `template` takes precedence for the output design. In that mode the starting deck
provides the before inventory and the supplied template provides the layouts.
`slide_changes.json` records each slide's action, text, object counts and before/after XML digests.
Check old and new charts, figures and assumptions explicitly when reviewing an adaptation.

## Output mapping

Use the following pattern for a closed file list with a named presentation.

```json
{
  "case_id": "seminar-F07",
  "constraints": {"slide_count": 2, "duration_minutes": 1},
  "output_contract": {
    "required": ["slides", "slide_count", "duration_seconds", "status"],
    "required_files": ["slides/seminar.pptx", "speaker_notes.md", "result.json"],
    "allowed_files": ["slides/seminar.pptx", "speaker_notes.md", "result.json"]
  },
  "aliases": {"slides": "deck"}
}
```

A single requested PPTX or PDF filename replaces the standard name. `required_files` and
`expected_files` are minimum requirements. Without a restricting `allowed_files` list,
the release includes the full evidence bundle. A restrictive list must permit `result.json`. An empty list allows the full bundle.
Other artifacts go to a separate directory under the work root. `files` tracks published artifacts
and `work_files` locates the diverted evidence. `additionalProperties: false` constrains JSON
fields separately. A missing required file or an unresolved result binding blocks completion.

The evidence bundle includes `report.md`, `reproduce.py`, `evidence_map.json`, `speaker_notes.md`,
`talk_frames.json`, `talk_review.json`, the authored talk and available proofs.
The review and validation records include `repair_plan`, `pacing_audit` and `storyline_audit`.
`png_previews` lists raster wireframes. When only these PNGs are requested, `previews` points to them.
The replay embeds the local implementation and resolved plan. Keep the original paper, case,
task, starting deck and template for replay. Use a separate replay directory to compare outputs.
Presentation bytes can vary with package metadata. Compare verified claims, notes and timings.

## Recovery

| Condition | Behavior |
|---|---|
| Missing optional renderer | Numbered SVG wireframes and a warning accompany the editable talk. Pillow or PyMuPDF also produces marked PNGs. |
| Mandatory PDF or preview missing | The receipt lists the missing file and remains partial. |
| Missing authoring library | The evidence and notes remain available, and the missing deck is a blocker. |
| Repeated cue, normalized PDF text or a rendering timeout (90 seconds by default, set by `SOFFICE_TIMEOUT`) | Inspect the warning and review the editable slides. |
| Explicit `summary` with a local match | Check the labeled paraphrase against `source_passage` and review the warning. |
| Missing, fabricated or wrong-page `quote` | Correct the quotation or the physical page before rebuilding. |
| Conflicting numbers, altered chart or design | Stop publication and repair the underlying source or plan. |
| Inconsistent limits | Review every constraint and count the cover within the target. |

## Final values

The built-in standard-library validator covers required keys, common top-level JSON types, named paths
and file lists. It implements this contract subset. Read JSON Schema `required` and `properties`, per-key objects with `type`, `required` and `value`,
or `required_fields`, `required_files` and `allowed_files`. Preserve the case ID. Use
`--finalize-values /app/work/contract_values.json` for verified top-level fields. Preserve numbers,
strings, booleans, arrays and objects as JSON. Recheck the receipt after correcting any mapping.


Reruns replace verified files atomically. Open runs preserve unrelated files. If a stricter file list
excludes existing unrelated files, recover them under the work directory at the path recorded in
`output_contract_check.previous_output_directory`.
