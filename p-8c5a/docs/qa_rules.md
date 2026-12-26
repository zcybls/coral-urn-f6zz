# Cell accounting and exact conversion

## Intake and lineage

Choose a strict decoder per source. UTF-8, BOM-marked UTF-16/32 and explicit legacy encodings are supported. A tied legacy probe records the selected decoder and a review warning. A delimiter tie needs an explicit delimiter. SQLite intake accepts one ordinary table per closed immutable snapshot. SQL NULL produces an empty field and a separate repair entry.

Batch and sample IDs retain leading zeros. Header fixes use row zero. Logical data records and columns are one-based. Quoted newlines stay inside one record. Each mapped observation in `lineage.json` identifies the original fields and zero-based indices into `repairs.json`. `row_lineage.csv` counts dispositions per input row. `cell_audit.csv` covers measured fields, metadata, missing positions and unexpected trailing cells. Its row number indexes the combined table. `source_row` identifies the local record.

## Reading states

The detailed `state` preserves marker identity. `quality_state` groups readings for review.

| Input | quality_state | Numeric output |
|---|---|---|
| `0`, `0.0`, `4.20 ± 0.03` | measured | Exact value and optional uncertainty |
| Empty or whitespace | blank | Null |
| `NA`, `N/A`, `-999`, configured sentinel | invalid_sentinel | Null |
| `ND` | not_detected | Null |
| `<LOD`, `<LOQ`, `<LLOQ`, `>ULOQ`, `<0.010`, `>12` | censored | Null value with a separate bound if known |

A separate `interval` category retains both endpoints for closed intervals such as `[2 ; 3]`. No midpoint is inferred. For censoring, `value_bound` and `limit` hold the same converted number. A less-than sign fills `upper_bound` and a greater-than sign fills `lower_bound`. Supply `limits` in source units using decimal-point numbers keyed by marker name. In a long table, nest limits by analyte. An unknown symbolic threshold remains null with its original label and direction.

`missing_codes` may contain text or numbers. Numeric comparisons use decimal equality. Even if zero is listed, the default keeps zero measured and warns. Only a matching code plus `allow_zero_as_missing: true` converts it to a sentinel, also with a warning. A wide binding can override the mapping defaults.

## Units, ranges and dates

- Wide columns declare `source_unit` and target `unit`. Long rows use `source_units` and `units` by analyte or a `unit_column` for the source. With `convert_units: true`, a recognized suffix can select a compatible source when none is declared. A bare number uses the declared source or the target.
- Supported conversions include power, titer, volume, concentration, temperature, area and inverse area. Prefixes are case-sensitive. `mW` and `MW` differ by nine powers of ten. Numeric exponents such as `1.20×10⁻³` are translated only after separating units. Labels such as `m²` and `cm⁻²` retain their powers.
- Apply affine offsets to measurements, numeric limits and interval endpoints. Scale uncertainty widths without any offset. Reject negative widths and hold conflicting suffixes, incompatible dimensions or repeating conversions that need rounding.
- Use `"range": [0, 4]` in a wide binding or `"ranges": {"OD600": [0, 4]}` in the mapping. A null endpoint is open. Flag measured values outside the inclusive target-unit bounds without discarding them.
- Map `date_column` or a list of `date_columns`. A complete numeric year-first date or a year-last date with a unique valid interpretation becomes ISO format. Preserve incomplete, ambiguous and invalid text with a warning. The first mapped date appears in `cleaned.csv`. Every mapped date remains in the JSON records and audit.

## Duplicate decisions

Group by batch, sample ID and analyte. A malformed member holds the entire matching group. Each remaining group follows `duplicate_strategy`.

| Policy | Decision |
|---|---|
| `exact` (default) | Compare normalized decimal values, units, bounds, missing marker and uncertainty. Retain the most precise equivalent copy and hold disagreements. |
| `richest` | Prefer informative measurements, then more populated fields, a reported uncertainty and finer precision. Break ties by complete row text and source before coordinates. |
| `priority` | Use the highest numeric `authority_column` or the first matching label in `priority_order`. Break ties using the richest policy. |
| `quarantine` | Hold every member of a repeated key, including equivalent copies. |

A superseded record points to the retained row and source. No values are averaged. Review the original rows before relying on a resolution that selected among different reported values.

## Release checks

Count each mapped cell once across the three ledgers. Recompute decimal checksums by batch, analyte and target unit using measured values only. Inspect the saved SVG against its counts and check optional rendered margins. Reopen the audit tables, report and replay script. For summary exports, compare every row to the decoded source without inferring a population.
