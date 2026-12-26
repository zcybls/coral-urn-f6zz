# Contract handling and fallbacks

## Input and output

The input root contains `task.md`, `case.json` and input-relative attachments. The case must contain `case_id`. Select `source` or `sources` once, in the case or in the supplemental plan. The plan cannot override case settings, identifiers or contracts. Use three disjoint roots. The release directory can contain an earlier run. Absolute attachment paths, parent traversal, symlinks and repeated source files are rejected.

An example contract and field mapping follow.

```json
{
  "case_id": "fermentation-17",
  "output_contract": {
    "required": ["records", "cell_count", "warnings", "all_present"],
    "required_files": ["cleaned.csv", "cell_audit.csv", "report.md"]
  },
  "result_keys": {"records": "cleaned", "cell_count": "source_cells"}
}
```

The mapping translates requested result names into computed facts. Standard facts include `layout`, `source_rows`, `source_cells`, `states`, `quality_states`, `measured_zeros`, `disposition`, `duplicate_strategy`, `change_count`, `source_hashes` and `files`. Artifact references include `cleaned`, `accepted`, `quarantine`, `duplicates`, `lineage`, `row_lineage`, `cell_audit`, `inspection`, `repairs`, `balance`, `report` and `reproduce`. Aggregate cases supply `summary` and `expanded: false`. They have no individual observation count.

- `required` and `required_fields` identify result keys. Artifact names can also be listed under `required_files`, `expected_files` or `required_artifacts`. A missing or empty required file fails verification.
- A closed JSON schema still retains the standard receipt and validation fields. Check the report for measurement warnings.
- A missing, empty, null or wildcard `allowed_files` releases the full bundle. A restrictive list must include `result.json`. Paths can use the `/app/output/` prefix. A required-file list never filters the bundle.
- A restricted release puts the remaining verified files in the `evidence/` directory below the work root. The receipt includes `evidence_directory` and points diverted fields to their actual paths. A required artifact excluded by the allowlist remains missing. A receipt-only contract is supported.
- `files` lists published evidence separately from the receipt itself. `all_present` measures file and field availability. Review `status` for failed scientific checks and `warnings` for preserved exceptions.

## Failure handling

| Event | Outcome |
|---|---|
| No readable source, conflicting mapping or missing task | A partial receipt records the failure when the case and output root are usable. |
| Unusable roots, unreadable case or a list forbidding the receipt | Exit 2 before publishing an invalid receipt. |
| Summary headers with a forced individual layout | Keep the summary and report the incompatible request. |
| Compatible records plus invalid units or duplicate holds | Retain the valid records and audit every hold with a warning. |
| All mapped observations held | Exit 2. Review the mapping, units and complete key groups. |
| Optional pixel check unavailable | Verify the saved vector counts and positions. Record the fallback. |
| Evidence differs on reopen or input bytes change during a run | Stop publication. Inspect the discrepancy before repeating. |

## Replay

Run the generated file from any directory with the original input tree and separate replay paths for comparison.

```sh
python3 -B /app/output/reproduce.py --inbox /input --bench /app/replay-work --release /app/replay-output
```

The script embeds the local modules as text, the merged plan and the original input hashes. It reconstructs the modules in a temporary directory and compares the entire source inventory before cleaning. A changed attachment, task or case invalidates this replay. The original data remain external. Use the absolute evidence path from the receipt if publication was restricted. Compare exact ledgers and audit tables across runs. Optional rendering information can vary with installed dependencies.

## Final values

Read JSON Schema `required` and `properties`, per-key objects with `type`, `required` and `value`,
or `required_fields`, `required_files` and `allowed_files`. Preserve the case ID. Use
`--finalize-values /app/work/contract_values.json` for verified top-level fields. Preserve numbers,
strings, booleans, arrays and objects as JSON. Recheck the receipt after correcting any mapping.


Reruns replace verified files atomically. Open runs preserve unrelated files. If a stricter file list
excludes existing unrelated files, recover them under the work directory at the path recorded in
`output_contract_check.previous_output_directory`.
