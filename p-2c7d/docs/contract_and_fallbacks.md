# Contracts and fallbacks

## Case and migration settings

The input case owns `case_id` and `output_contract`. Keep the task in `task.md`. A supplemental work-relative worksheet can fill missing fields. Conflicting values, path escapes, input symlinks and overlapping directories block the run.

Run `fit_master.py --inspect` for the selected design, prior slides and source pages in `input_inventory.json` and `input_inventory.md`. The same command writes `pages.starter.json` with actual input paths. Run it with `--worksheet pages.starter.json`. Use `canvas` or `template` for the design and `prior_deck` or `starting_deck` for the draft. Omitting `slides` or setting it to `[]` migrates all pages in order. Use the one-based page numbers below only when requesting changes.

```json
{
  "canvas": "seminar.pptx",
  "prior_deck": "archive.pptx",
  "slides": [
    {"page": 1, "mode": "keep"},
    {
      "page": 2,
      "mode": "edit",
      "updates": [
        {"placeholder": "title", "old": "Earlier heading", "text": "Archive review"},
        {"placeholder": 1, "text": "Readings from the audited source"}
      ]
    }
  ]
}
```

Slides retain their order. Each unspecified slide defaults to `keep`. A text target is a placeholder index, unique name or `title`. The name `body` selects index 1 when it is a body placeholder. A repeated target, stale `old` value, dynamic field, unapproved shape or unbound index blocks editing. Placeholder replacements overwrite the selected text. All other text and table values are checked against the original presentation.

Migration matches cover, body, picture, chart and table slots when all active shapes fit. Dense pages scale as a group within the available target region. Check `slot_matches` and `contrasts` in `fit_audit.json` for object placement and changes to text color. Empty placeholders are removed. Pictures retain their crop and payload. Tables retain native cells and merged regions. The source slide links are copied with their original IDs. The new layout and notes-master links resolve to target parts. Embedded workbooks, charts, images, notes and other reachable scientific dependencies are compared by SHA-256 along each relationship path. Separate review rereads the original archive before comparing those hashes. The semantic audit covers object IDs, text, table cells, picture bytes and cropping. Inspect unusual grouped geometry, animation timing, custom extensions and font substitution in the target application.

For a paper-only presentation omit `prior_deck` and use `leaves`. See [QA rules](qa_rules.md) for evidence and forms. The legacy route using `prior_deck` with a separate full form plan also checks the original numerical inventory. For faithful migration omit the separate `leaves` plan. A migration page or update can include `evidence`. Omitting the evidence page selects the first physical page for a paper or the corresponding source slide for a draft. A weak match retains the edit and records a warning. The original slide supports existing readings. The cited page must support new measurements.

## Contract mapping

Use `required`, `required_fields` or `properties` for receipt fields and `required_files` or `expected_files` for mandatory files. Paths can be relative to the release or start with `/app/output/`. Bind custom names with `bindings`.

```json
{
  "output_contract": {
    "required": ["presentation", "page_count", "protected_exact"],
    "required_files": ["adapted.pptx", "result.json"],
    "allowed_files": ["adapted.pptx", "result.json"]
  },
  "bindings": {"presentation": "deck"}
}
```

The full bundle includes `adapted.pptx`, `template_probe.json`, `slide_frames.json`, `fit_audit.json`, `page_diff.json`, `object_audit.csv`, `validation.json`, `evidence_map.json`, `speaker_notes.md`, `report.md`, `reproduce.py` and `result.json`. Real rendering also supplies `proof.pdf` and `slide-001.png` onward. Receipt fields include `deck`, `audit`, `layout_probe`, `frame_file`, `page_diff`, `report`, `reproduce`, `object_audit`, `page_count`, `numeric_coverage`, `protected_exact`, `layouts`, `pdf`, `previews`, `renderer`, `warnings`, `source_hashes` and `artifacts`.

Only a nonempty `allowed_files` list can limit the release. It must allow `result.json` and all required files. Unlisted evidence goes to `<bench>/evidence/`. Use a separate work folder for each case and retain it for review. A wildcard permits the full bundle. The receipt retains standard provenance and validation fields even with a closed schema.

## Recovery

- If LibreOffice or PyMuPDF is unavailable, inspect the geometric estimates. A required missing proof or preview blocks completion. Missing optional proof tools produce warnings.
- If python-pptx is unavailable, only template inspection can proceed. Restore the authoring dependency before retrying.
- A failed render trial cannot replace the best saved candidate. Remaining fit concerns appear in `warnings`. Review the affected pages and shorten text if needed.
- A missing scientific token, changed source, substituted picture or modified protected part requires a fresh build. Keep all supporting files until review finishes.
- Run `reproduce.py` with the original `--inbox` and a separate `--release` for comparison. Supply a persistent `--bench` if a restricted replay must retain its extra evidence. Replay embeds the reviewed implementation and settings. It needs the original files and compatible local dependencies.

## Final values

Read JSON Schema `required` and `properties`, per-key objects with `type`, `required` and `value`,
or `required_fields`, `required_files` and `allowed_files`. Preserve the case ID. Use
`--finalize-values /app/work/contract_values.json` for verified top-level fields. Preserve numbers,
strings, booleans, arrays and objects as JSON. Recheck the receipt after correcting any mapping.


A single required PPTX or PDF filename takes precedence over the default name. If no name is required,
the runner uses a single allowed filename of that type. Use output-relative paths for nested folders.


Reruns replace verified files atomically. Open runs preserve unrelated files. If a stricter file list
excludes existing unrelated files, recover them under the work directory at the path recorded in
`output_contract_check.previous_output_directory`.
