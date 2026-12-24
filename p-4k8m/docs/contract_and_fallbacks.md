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
| `edited_figure` | Use `deliver_as`, the requested or permitted figure name, or the default `figure.svg` or `figure.png`. |
| `proof_sheet` | `labels_check.json` with the source hashes, readings, approved edits, tile evidence and audit. |
| `channel` | Editable vector, whole canvas, or isolated context edit. |
| `visual_verified` | True only after strict read-back. A text-only native release records false and the warning `UNVERIFIABLE_BITMAP_OCR`. |
| `pixel_guard` | Exact pixel metrics, native comparison scores or a disclosed vector-only check. |
| `warnings` and `uncertainty` | Nonblocking observations and unresolved release blockers, respectively. |
| `fingerprint` | Digest bound to the complete input inventory, resolved job and candidate bytes. |
| `tile_proof`, `readings`, `source_hashes` | Per-tag evidence, observed text and input file digests. |
| `report`, `audit_table`, `replay_script` | `report.md`, `labels.csv` and `reproduce.py`. |
| `all_present` and `missing_files` | Verified availability and missing required artifacts. |

`expected_files`, `required_files` and similar artifact declarations set minimum requirements.
Only a nonempty `allowed_files` list limits the release. With no such list the figure, proof, receipt, report, CSV and replay script all go to output.
For a three-file delivery, set `"allowed_files": ["corrected.png", "labels_check.json", "result.json"]`.
Other evidence goes to the work root. Use safe flat filenames, optionally prefixed with `/app/output/`.
Contradictory required and allowed names, unsupported output formats and multiple required figures are contract errors.

## Recovery and replay

A successful `--inspect` writes the digest, starter worksheet and prompt files in work.
A native edit can include `--attest` immediately. Without a reading, text-only mode reports the visual limitation and can complete.
In vision-enabled mode an edit awaiting a reading produces a partial receipt.
Correct the issue in work, then repeat the relevant command. A changed source, draft, tile or language requires a fresh review.
Keep the release folder empty or resume a partial run containing only its receipt. Preserve completed deliveries separately.

Run the emitted script with `python3 -B reproduce.py --inbox /input --release /app/output --bench /app/work`.
It reads the original files, attested figure and proof, reconstructs the edit plan, and repeats integrity checks in temporary storage.
The package directory is unnecessary. Use the same Pillow and renderer versions for byte-level tile comparisons.
Replay checks the reviewed response. It does not regenerate a model edit, recognize glyphs, or authenticate the identity of a reviewer.
