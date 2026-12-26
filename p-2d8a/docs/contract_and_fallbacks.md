# Delivery contract and recovery

## Case and paths

Use three distinct directories. The default roots are `/input`, `/app/work` and `/app/output`.
The source contains `case.json` with a case identifier, `task.md`, and an editable PPTX or POTX master.
The optional `--plan` file lives under the work root. It can add missing fields without overriding
the input contract, case identifier or existing choices. Use UTF-8 or BOM-marked UTF-16 for instructions.

```json
{
  "case_id": "review-F07",
  "starting": "assays.pptx",
  "edits": [
    {"page": 1, "action": "paragraph", "shape": "Heading",
     "paragraph": 1, "new": "Final titer by strain"}
  ],
  "result_keys": {"presentation": "deck"},
  "output_contract": {
    "required": ["presentation", "unchanged_verified", "warnings"],
    "required_files": ["revised.pptx", "result.json"],
    "allowed_files": ["revised.pptx", "result.json"]
  }
}
```

`required`, `required_fields` and `properties` describe result fields. Use `result_keys` to map a
custom key to a calculated field. Set `additionalProperties` to false for a closed result schema.
The receipt keeps the standard provenance and validation fields. Common fields include `deck`, `deck_sha256`,
`mode`, `versions`, `source_pages`, `revised_pages`, `unchanged_verified`, `untouched_verified`,
`source_hashes`, `rolled_back`, `template_autofit_conflicts`, `warnings` and `files`.

`expected_files` and `required_files` specify minimum artifacts. List their paths relative to the release.
Without an explicit restriction the release contains the full evidence bundle, including native version
snapshots and rendered previews when available. An empty `allowed_files` list allows the full bundle.
Include `result.json` and the desired deck name in a restricted list. Other files go to
`<bench>/evidence/`. See `evidence_directory` and `work_files` for their locations.
A literal wildcard `*` leaves the bundle unrestricted. Keep nested paths exact.

## Failure and fallback

| Situation | Consequence |
|---|---|
| Missing source, unsafe path or conflicting supplemental setting | Correct the case and retry in the same destination. |
| A named object is absent, ambiguous or shared | Stop the edit and verify the original object identity. |
| The old value disagrees or a workbook target contains a formula | The transaction withholds the inconsistent deck. |
| Optional renderer unavailable | Completed numerical and XML evidence remains usable with a warning. |
| A required PDF or other mandatory artifact is missing | The receipt stays partial. |
| Active AutoFit exists inside a protected master | Preserve the part and report the conflict explicitly. |
| A rendered page is newly blank or missing after a surgical edit | Restore the original bytes and retain the attempted version with a partial receipt. |
| Low contrast, possible overlap, font reflow or optional export timeout | Retain the verified revision and list the warnings for visual review. |
| A planned update fails verification after reopening | Withhold the proposed release and inspect the reported mismatch. |

## Standalone replay

Each program contains the original plan, source digests and local script implementation.
No installed copy of the skill is required. Run from the directory containing the replay file and `versions/`.
For a restricted release, use the work evidence directory or point to the original input with `--inbox`.

```sh
python3 -B reproduce.py --release /app/replayed
sh reproduce.sh --inbox /input --release /app/replayed-shell
```

Use a separate replay destination to compare releases. Override the deck location with `--source PATH`.
Provide `--inbox` when the revision uses replacement images. The program validates their original digests.
Optional `--bench` selects a scratch directory. The default is a sibling of the replay output.
For backward compatibility the shell launcher also accepts the previous three positional arguments.

A surgical replay can preserve the entire PPTX byte sequence with matching local libraries.
A template build may regenerate archive timestamps, drawing identifiers and chart metadata.
Compare the reopened content and template hashes when assessing a regenerated build.
A rollback remains documented separately from the planned revisions.

## Final values

Read JSON Schema `required` and `properties`, per-key objects with `type`, `required` and `value`,
or `required_fields`, `required_files` and `allowed_files`. Preserve the case ID. Use
`--finalize-values /app/work/contract_values.json` for verified top-level fields. Preserve numbers,
strings, booleans, arrays and objects as JSON. Recheck the receipt after correcting any mapping.


Version snapshots under `versions/` are evidence. A single required PPTX or PDF filename outside
that folder takes precedence over the default name. If no name is required,
the runner uses a single allowed filename of that type. Use output-relative paths for nested folders.


Reruns replace verified files atomically. Open runs preserve unrelated files. If a stricter file list
excludes existing unrelated files, recover them under the work directory at the path recorded in
`output_contract_check.previous_output_directory`.
