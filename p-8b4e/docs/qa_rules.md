# Cell accounting, exact conversion and quality diagnostics

## Intake, formats and structural resilience

- **Delimited text (CSV/TSV)**: Supports UTF-8, BOM-marked UTF-16/32, UTF-16 byte-lane detection, and explicit legacy encodings. When auto-probing legacy bytes, GB2312 high-high pairs distinguish Chinese GB18030 tables from Windows-1252 scientific files containing `°C`, `µg/L`, `±` or `×10`. Reversible mojibake (up to double encoding), BOMs, invisible format characters and fullwidth ASCII/ideographic spaces are logged in `repairs.json`.
- **SQLite**: Opens one ordinary table per closed immutable snapshot (`mode=ro&immutable=1`, `query_only=ON`, `trusted_schema=OFF`), rejecting pending WAL/journal sidecars and BLOB columns.
- **OOXML Excel (`.xlsx`)**: Pure standard-library `zipfile` + `xml.etree.ElementTree` reader. Rejects symlinks, ZIP path traversal, encrypted entries, external workbook relationships, XML `<!DOCTYPE`/`<!ENTITY>` declarations and oversized dense grids. Reads shared/inline strings, stored values and Excel date-formatted serial numbers (via `xl/styles.xml` and `date1904` -> ISO-8601) while preserving leading zeros. Formula cells fail closed by default; setting `allow_cached_formulas: true` reads cached `<v>` values and logs sheet + coordinate warnings without evaluating formulas.
- **Opt-in dirty-table switches**: On any source entry, `skip_preamble_rows` (int or `"auto"`), `skip_blank_rows`, `skip_repeated_headers`, `skip_footer_prefixes`, `ragged_rows` (`"retain"`, `"quarantine"` or `"pad"`) and `allow_replacement_char` handle real transcription faults cleanly. Every skipped row is logged in `skipped_records.csv` and verified against `physical_records == header_records + data_records + skipped_records`.

## Reading states and censoring

`state` preserves the detailed source token; `quality_state` standardizes review categories.

| Input | quality_state | Numeric output |
|---|---|---|
| `0`, `0.0`, `1,250.5`, `4.20 ± 0.03` | measured | Exact value and optional uncertainty |
| Empty or whitespace | blank | Null |
| `NA`, `N/A`, `-999`, `NR`, `not reported`, `-`, `--`, `—`, configured sentinel | invalid_sentinel | Null |
| `ND`, `N.D.`, `not detected`, `undetected`, `trace` | not_detected | Null |
| `<LOD`, `BDL`, `<LOQ`, `BLQ`, `<LLOQ`, `<DL`, `<MDL`, `<RL`, `<MQL`, `>ULOQ`, `>ULOD`, `<0.010`, `<=0.50`, `≤0.50`, `>12`, `>=100`, `≥100` | censored | Null point value with separate `censor_direction`, `censor_operator` and converted `value_bound` when numeric or declared in `limits` |
| `[2 ; 3]`, `[20, 30] °C`, `20 °C – 30 °C`, `20-30 °C`, `[1,000, 2,000]` | interval | Null point value with separate converted `lower` and `upper` endpoints |

- True zero stays measured even when listed in `missing_codes` unless `allow_zero_as_missing: true` is explicitly declared (always logged as a warning).
- Standard thousands grouping commas (`1,250.5`, `12,000`) are accepted when `decimal_mark` is `"."`, without misreading European decimal commas.

## Units, dispersion columns, display precision and three-state audit

- **Built-in unit families** (exact rational `Fraction` / `Decimal` arithmetic; micro symbols `μ`/`µ` normalize to `u`; prefixes remain case-sensitive so `mW != MW` and `mw` is rejected):
  - Power: `nW`, `uW`, `mW`, `W`, `kW`, `MW`, `GW`
  - Mass: `pg`, `ng`, `ug`, `mg`, `g`, `kg`
  - Volume: `nL`, `uL`, `mm³`, `mL`, `cm³`, `cL`, `dL`, `L`, `dm³`, `m³`
  - Mass concentration / titer: `ng/L`, `ug/L`, `ng/mL`, `mg/L`, `ug/mL`, `g/L`, `mg/mL`, `kg/L`, `g/mL`
  - Molar concentration: `pM`/`pmol/L`, `nM`/`nmol/L`, `uM`/`umol/L`, `mM`/`mmol/L`, `M`/`mol/L` (cross-converts with mass concentration when positive `molar_mass` in g/mol is declared)
  - Mass fraction: `ppt`, `ng/kg`, `pg/g`, `ppb`, `ug/kg`, `ng/g`, `ppm`, `mg/kg`, `ug/g`, `‰`, `g/kg`, `mg/g`, `%` (kept strictly separate from `mg/L`)
  - Time (`ms`, `s`, `min`, `h`, `d`), Length (`nm`, `um`, `mm`, `cm`, `m`, `km`), Area (`mm²`, `cm²`, `m²`, `km²`), Inverse area (`mm⁻²`, `cm⁻²`, `m⁻²`), Mass per area (`ng/m²`..`kg/m²`, `ug/cm²`..`g/cm²`), Pressure (`Pa`, `hPa`, `mbar`, `kPa`, `bar`, `MPa`, `atm`), Energy (`mJ`, `J`, `kJ`, `MJ`)
  - Temperature: `°C`, `K`, `°F` (offsets apply to readings, limits and interval endpoints; never to uncertainties or dispersion columns)
  - Dimensionless: set `dimensionless: true` (or target in `pH`, `count`, `ratio`, `1`, `OD600`, `unitless`, `dimensionless`)
  - Custom affine maps: `unit_map` / `conversions` per measure (`{"src": "0.001", "probe": {"factor": "-2", "offset": "10"}}`); negative slopes automatically reverse interval endpoints and comparison operators (`<` ↔ `>`, `≤` ↔ `≥`) while scaling uncertainties by `abs(factor)`.
- **Independent dispersion columns**: Set `scale_only: true` (or `role: "dispersion"`) on wide/summary columns like `SD`, `SE`, `IQR`, or set `dispersion_column` + `dispersion_values` on long tables so temperature/affine conversions apply only the absolute scale factor.
- **Unit conflict preservation**: In `summary_table` mode, compatible inline units without a contradicting `unit_column` convert automatically to the declared target `unit`. Whenever an inline unit (e.g. `<0.50 mg/L`) disagrees with `unit_column` (`ug/L`), conflicts in strict `wide`/`long` mode, or is dimensionally incompatible with the target unit, the cell is flagged `unit_conflict` with both units and raw text preserved in `warnings`, `cell_audit.csv` and `report.md` (`### Unit conflict review`).
- **Precision separation & three-state audit**: Optional `decimal_places` (0–2000) or `significant_digits` (1–2000) controls display rendering using exact rational half-up rounding only after physical bounds (`range`) and exact unrounded deduplication complete. Non-terminating conversions (e.g. `33 °F → °C`) fail closed unless `allow_rounded_repeating: true` is paired with an explicit display precision. Every converted record records three independent flags verified in `confirm()`:
  - `conversion_exact`: `true` iff every converted component is a finite exact decimal.
  - `display_rounded`: `true` iff formatting changed any numeric component from its exact value.
  - `recoverable_from_display`: `true` iff the exact source value can be losslessly recovered from the displayed value and unit rule alone (`false` whenever `display_rounded` is `true`).

## Dates, composite keys, deduplication and outlier diagnostics

- **Dates**: Unambiguous calendar dates (`YYYY-MM-DD`, `YYYY/M/D`, `DD/MM/YYYY` when unique, `25-Mar-2026`, `Mar 25, 2026`) and ISO timestamps with timezone offsets normalize to ISO-8601. Ambiguous (`03/04/2026`) or incomplete dates remain verbatim with a warning.
- **Keys & deduplication**: Supports `key_columns` (1..N columns, or `[]`/omitted in `summary_table` when every row is independent) or `batch` + `id`, plus optional `normalize_keys: true` and `case_insensitive_keys: true` (affects grouping only; original leading-zero text is preserved). Comparisons use exact unrounded values, uncertainties, interval endpoints, normalized censor operators (`<=` ↔ `≤`, `>=` ↔ `≥`, while `<` != `≤`) and exact bounds. In `summary_table`, whole rows are compared across all metrics and context: identical rows merge deterministically regardless of input row order; any difference retains all conflicting members with `reconciliation_status=conflict`.
- **Non-destructive outlier diagnostics**: Physical `range` (`[low, high]`) flags `out_of_bounds` on unrounded values. Optional `outlier_method: "iqr"` (1.5×IQR) or `"mad"` (3.5×MAD modified z-score) flags `stat_outlier_flag` on in-range scalar measurements (`n >= 5`) without deleting or modifying any data.
- **Per-analyte accounting**: `balance.json` (`channel_metrics`) and `report.md` independently recompute counts and rates per analyte with denominator equal to all incoming observations of that analyte prior to deduplication or quarantine.
