# Output contract and fallbacks

## Case and worksheet

Keep `task.md`, `case.json` and the artwork inside the input tree. The case supplies `case_id` and may supply `output_contract`.
A work-folder worksheet can supply `artwork`, `edition`, `target_language`, `sequence`, `patches`, `avoid`, `glossary`, `deliver_as` and `bindings`.
Conflicts stop processing. Use one figure per case. Paths cannot escape their assigned roots.
The work folder contains the prompt, inspection index, candidate, paired views and reviewer-provided reading.

## Result fields and files

The runner accepts field lists, a flat field map, or a schema with `required` and `properties`.
Map custom keys with `"bindings": {"publication_panel": "edited_figure"}`.
The result retains `case_id` and `status`. With `additionalProperties: false` it emits only these and requested fields.
A missing mandatory field or file blocks finalization. Optional properties may be omitted.

| Fact | Meaning |
| --- | --- |
| `figure` and `edited_figure` | Use `deliver_as`, the requested or permitted figure name, or the default `figure.svg` or `figure.png`. |
| `labels_check` and `proof_sheet` | Label proof filename, normally `labels_check.json`. Includes observations, verification counts, tile evidence and source hashes. |
| `channel` | Editable vector, whole canvas, or isolated context edit. |
| `visual_verified` | True only after independent readback. Automatic verification keeps this false. |
| `verified_count` and `all_verified` | Coverage of the method recorded for each active label. Absent terms are listed separately. |
| `actual_text_source` | Origin of each label value. `validated_plan` indicates a semantic check with no bitmap observation. |
| `pixel_guard` | Exact pixel metrics, native comparison scores or a disclosed vector-only check. |
| `warnings` and `uncertainty` | Nonblocking observations and unresolved release blockers, respectively. |
| `fingerprint` | Digest bound to the complete input inventory, resolved job and candidate bytes. |
| `tile_proof`, `readings`, `source_hashes` | Per-tag evidence, observed text and input file digests. |
| `report`, `audit_table`, `replay_script` | `report.md`, `labels.csv` and `reproduce.py`. |
| `all_present` and `missing_files` | Verified availability and missing required artifacts. |

A named path contract supplies both the result key and its file. For example, use this object as `output_contract`.

```json
{
  "figure": {"type": "path", "required": true, "value": "figure.png"},
  "labels_check": {"type": "path", "required": true, "value": "labels_check.json"}
}
```

These keys need no manual bindings. The verifier accepts `path` and `filename` in place of `value`.
For this example it publishes only `figure.png`, `labels_check.json` and `result.json`.
The report, CSV and replay go to the work root unless explicitly requested. A custom proof name such as
`label_checks.json` is used consistently in the receipt and standalone replay.
A nonempty `allowed_files` list takes precedence. All required files must fit within it.
With an open contract the figure, proof, receipt, report, CSV and replay all go to output.
Legacy `expected_files` or `required_files` lists alone continue to set minimum requirements.
Use safe flat filenames, optionally prefixed with `/app/output/`.
Contradictory required and allowed names, unsupported output formats and multiple required figures are contract errors.

## Recovery and replay

Use `--audit-only` during iteration. The audit writes diagnostics in work and leaves the release directory unchanged even when a candidate fails.
A successful `--inspect` writes the digest, starter worksheet and prompt files in work.
Supply `--attest` for independent readings or `--prepare-only` to stage paired views for later review.
An ordinary release without an external transcript automatically checks the revised image even without a resource declaration.
Inspect `verification_method`, `observed_text` and `actual_text_source` in the label proof.
Correct the issue in work, then repeat the relevant command. A changed source, draft, tile or language requires a fresh review.
Keep the release folder empty or resume a partial run containing only its receipt. Preserve completed deliveries separately.

Run the emitted script with `python3 -B reproduce.py --inbox /input --release /app/output --bench /app/work`.
It reads the original files, attested figure and proof, reconstructs the edit plan, and repeats integrity checks in temporary storage.
The package directory is unnecessary. Use the same Pillow and renderer versions for byte-level tile comparisons.
Replay checks the reviewed response. It does not regenerate a model edit, recognize glyphs, or authenticate the identity of a reviewer.
