"""Tests for published summary cleaning, unit math, precision audit, and merge proofs."""
import sys
sys.dont_write_bytecode = True

import argparse
from contextlib import redirect_stderr
import copy
import csv
import io
import json
from pathlib import Path
import subprocess
import unittest

if __package__:
    from .fixture_workspace import workspace
else:
    from fixture_workspace import workspace

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
try:
    import repair_cells as cells
    import repair_records as pipeline
    import repair_workspace as fs
except ImportError as exc:
    raise ImportError("Keep the culture table modules together") from exc
finally:
    sys.path.pop(0)


def _write_csv(path, rows, encoding="utf-8"):
    buf = io.StringIO(newline="")
    csv.writer(buf, lineterminator="\n").writerows(rows)
    path.write_bytes(buf.getvalue().encode(encoding))


def _read_dict_csv(path):
    with path.open("r", encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


class SummaryCleaningTests(unittest.TestCase):
    def setUp(self):
        root = workspace(self)
        self.inbox, self.bench, self.release = (root / d for d in ("input", "work", "output"))
        self.inbox.mkdir()
        self.bench.mkdir()
        self.opts = argparse.Namespace(inbox=self.inbox, bench=self.bench, release=self.release,
                                       plan=None, finalize_values=None, register_artifacts=[])
        fs.publish(self.inbox / "task.md", "Clean published bioprocess summary records without imputation.")

    def run_case(self, job, expected_code=0):
        fs.publish(self.inbox / "case.json", job)
        before = fs.inventory(self.inbox)
        with redirect_stderr(io.StringIO()):
            code = fs.process_case(self.opts, pipeline.clean, pipeline.confirm)
        self.assertEqual(fs.inventory(self.inbox), before)
        receipt = fs.parse(self.release / "result.json")
        self.assertEqual(code, expected_code, receipt)
        return receipt

    def test_eight_row_published_summary_preserves_granularity_sd_and_replay(self):
        rows = [
            ["group", "visit", "n", "titer", "titer_unit", "pH", "mean_temp", "sd_temp", "temp_unit"],
            ["001", "D1", "20", "500", "ug/L", "６．９", "25 ± 2 °C", "2", "°C"],
            ["001", "D1", "20", "0.5", "ug/mL", "6.9", "25 ± 2 °C", "2", "°C"],
            ["002", "D1", "18", "0", "mg/L", "16.8", "20 – 30 °C", "1.5", "°C"],
            ["003", "D1", "15", "", "mg/L", "7.1", "[20, 30] °C", "1.2", "°C"],
            ["004", "D1", "12", "-999", "mg/L", "7.2", "20 °C – 30 °C", "0.8", "°C"],
            ["005", "D1", "10", "ND", "mg/L", "7.3", "25 °C ± 2 °C", "0.5", "°C"],
            ["006", "D1", "14", "<0.50 mg/L", "mg/L", "7.0", "25", "1.8", "°F"],
            ["007", "D1", "16", ">100 mg/L", "mg/L", "7.4", "32", "3.6", "°F"],
        ]
        _write_csv(self.inbox / "ferment_summary.csv", rows, encoding="utf-8-sig")
        job = {
            "case_id": "FERM-SUM-08",
            "source": "ferment_summary.csv",
            "output_filename": "cleaned/ferment_summary_clean.csv",
            "mapping": {
                "layout": "summary_table",
                "key_columns": ["group", "visit"],
                "missing_codes": ["-999"],
                "measurements": {
                    "n": {"name": "SampleCount", "dimensionless": True, "unit": "count"},
                    "titer": {"name": "Titer", "unit_column": "titer_unit", "unit": "mg/L"},
                    "pH": {"name": "pH", "dimensionless": True, "unit": "pH", "range": [0, 14]},
                    "mean_temp": {"name": "MeanTemp", "unit_column": "temp_unit", "unit": "K"},
                    "sd_temp": {"name": "SDTemp", "unit_column": "temp_unit", "unit": "K", "scale_only": True},
                },
            },
        }
        receipt = self.run_case(job, expected_code=0)
        self.assertEqual(receipt["status"], "completed")
        self.assertIs(receipt["expanded"], False)
        self.assertEqual(receipt["row_accounting"], {
            "raw_rows": 8, "cleaned_rows": 7, "duplicate_rows": 1, "quarantined_rows": 0, "conflict_rows": 0,
        })

        cleaned = _read_dict_csv(self.release / "cleaned/ferment_summary_clean.csv")
        self.assertEqual(len(cleaned), 7)
        by_key = {(r["group"], r["visit"]): r for r in cleaned}

        # Row 001 merged 500 ug/L with equivalent 0.5 ug/mL (= 0.5 mg/L), SD stayed 2 (never 275.15!)
        r1 = by_key[("001", "D1")]
        self.assertEqual((r1["titer"], r1["titer_unit"], r1["pH"]), ("0.500", "mg/L", "6.9"))
        self.assertEqual((r1["mean_temp"], r1["mean_temp_uncertainty"], r1["sd_temp"], r1["temp_unit"]),
                         ("298.15", "2", "2", "K"))

        # Row 002: true zero kept, pH 16.8 retained & flagged out_of_bounds, interval endpoints shifted
        r2 = by_key[("002", "D1")]
        self.assertEqual((r2["titer"], r2["titer_status"], r2["pH"], r2["pH_qc_flag"]),
                         ("0", "zero", "16.8", "out_of_bounds"))
        self.assertEqual((r2["mean_temp"], r2["sd_temp"]), ("[293.15, 303.15]", "1.5"))

        # Missing / sentinel / ND / censored left blank with explicit status & bounds
        self.assertEqual((by_key[("003", "D1")]["titer"], by_key[("003", "D1")]["titer_status"]), ("", "blank"))
        self.assertEqual((by_key[("004", "D1")]["titer"], by_key[("004", "D1")]["titer_status"]), ("", "invalid_sentinel"))
        self.assertEqual((by_key[("005", "D1")]["titer"], by_key[("005", "D1")]["titer_status"]), ("", "not_detected"))
        self.assertEqual((by_key[("006", "D1")]["titer"], by_key[("006", "D1")]["titer_censor_direction"],
                          by_key[("006", "D1")]["titer_value_bound"], by_key[("006", "D1")]["sd_temp"]),
                         ("", "<", "0.50", "1"))
        self.assertEqual((by_key[("007", "D1")]["titer"], by_key[("007", "D1")]["titer_censor_direction"],
                          by_key[("007", "D1")]["titer_value_bound"], by_key[("007", "D1")]["mean_temp"],
                          by_key[("007", "D1")]["sd_temp"]),
                         ("", ">", "100", "273.15", "2"))

        # Per-analyte metrics verified
        tm = receipt["channel_metrics"]["Titer"]
        self.assertEqual((tm["observations"], tm["true_zero"], tm["blank"], tm["invalid_sentinel"],
                          tm["not_detected"], tm["left_censored"], tm["right_censored"], tm["duplicates"]),
                         (8, 1, 1, 1, 1, 1, 1, 1))
        self.assertEqual(receipt["channel_metrics"]["pH"]["range_outliers"], 1)

        # Independent replay matches byte-for-byte under the same runtime
        replay_out = self.release.with_name("replayed_out")
        replay_work = self.bench.with_name("replayed_work")
        proc = subprocess.run(
            [sys.executable, "-B", str(self.release / "reproduce.py"),
             "--inbox", str(self.inbox), "--bench", str(replay_work), "--release", str(replay_out)],
            capture_output=True, timeout=45,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(
            (self.release / "cleaned/ferment_summary_clean.csv").read_bytes(),
            (replay_out / "cleaned/ferment_summary_clean.csv").read_bytes(),
        )
        self.assertEqual((self.release / "report.md").read_bytes(), (replay_out / "report.md").read_bytes())

    def test_boundary_dedup_display_ties_censor_conflicts_and_order_invariance(self):
        base_rows = [
            ["C", "1.23456", "mg/L"],
            ["D", "1.241", "mg/L"],
            ["D", "1.244", "mg/L"],
            ["E", "1.241", "mg/L"],
            ["E", "1.264", "mg/L"],
            ["F", "<0.50", "mg/L"],
            ["F", "<0.80", "mg/L"],
            ["G", "2.50", "mg/L"],
            ["G", "2.50", "mg/L"],
            ["H", "<=500", "ug/L"],
            ["H", "≤0.50", "mg/L"],
            ["I", "<0.50", "mg/L"],
            ["I", "≤0.50", "mg/L"],
        ]
        snapshots = []
        for idx, ordered in enumerate((base_rows, list(reversed(base_rows)))):
            self.release = self.release.with_name(f"out_order_{idx}")
            self.opts.release = self.release
            _write_csv(self.inbox / "edges.csv", [["strain", "conc", "unit"]] + ordered)
            job = {
                "case_id": f"EDGE-{idx}",
                "source": "edges.csv",
                "mapping": {
                    "layout": "summary_table",
                    "key_columns": ["strain"],
                    "measurements": {
                        "conc": {"name": "Conc", "unit_column": "unit", "unit": "mg/L", "significant_digits": 3},
                    },
                },
            }
            receipt = self.run_case(job, expected_code=0)
            # 13 raw rows -> G merges 1, H merges 1 -> 11 delivered rows (D=2, E=2, F=2, I=2 conflicts; C,G,H kept)
            self.assertEqual(receipt["row_accounting"], {
                "raw_rows": 13, "cleaned_rows": 11, "duplicate_rows": 2, "quarantined_rows": 0, "conflict_rows": 8,
            })
            cleaned = _read_dict_csv(self.release / "cleaned.csv")
            counts_by_key = {k: sum(r["strain"] == k for r in cleaned) for k in "CDEFGHI"}
            self.assertEqual(counts_by_key, {"C": 1, "D": 2, "E": 2, "F": 2, "G": 1, "H": 1, "I": 2})
            # Check D displays 1.24 for both yet stays conflict
            d_rows = [r for r in cleaned if r["strain"] == "D"]
            self.assertEqual([r["conc"] for r in d_rows], ["1.24", "1.24"])
            self.assertEqual([r["reconciliation_status"] for r in d_rows], ["conflict", "conflict"])
            # Check C three-state reversibility audit
            accepted = fs.parse(self.release / "accepted.json")
            c_rec = next(r for r in accepted if r["id"] == "C")
            self.assertEqual((c_rec["value"], c_rec["exact_value"]), ("1.23", "1.23456"))
            self.assertEqual((c_rec["conversion_exact"], c_rec["display_rounded"], c_rec["recoverable_from_display"]),
                             (True, True, False))
            snapshots.append(sorted((r["strain"], r["conc"], r["conc_value_bound"], r["reconciliation_status"]) for r in cleaned))
        self.assertEqual(snapshots[0], snapshots[1])

    def test_unit_conflict_preserves_both_units_and_warns(self):
        rows = [
            ["strain", "conc", "unit"],
            ["A", "<0.50 mg/L", "ug/L"],
            ["B", "<0.50 mg/L", "mg/L"],
            ["C", "500", "ug/L"],
        ]
        _write_csv(self.inbox / "uconflict.csv", rows)
        job = {
            "case_id": "UCONF-01",
            "source": "uconflict.csv",
            "mapping": {
                "layout": "summary_table",
                "key_columns": ["strain"],
                "measurements": {"conc": {"name": "Conc", "unit_column": "unit", "unit": "mg/L"}},
            },
        }
        receipt = self.run_case(job, expected_code=0)
        self.assertEqual(receipt["channel_metrics"]["Conc"]["unit_conflicts"], 1)
        cleaned = _read_dict_csv(self.release / "cleaned.csv")
        row_a = next(r for r in cleaned if r["strain"] == "A")
        # Must NOT silently erase unit conflict into blank below_LOD; unit_column retains 'ug/L' & qc_flag='unit_conflict'
        self.assertEqual((row_a["conc"], row_a["unit"], row_a["conc_qc_flag"]), ("", "ug/L", "unit_conflict"))
        report = (self.release / "report.md").read_text(encoding="utf-8")
        self.assertIn("Unit conflict review", report)
        self.assertIn("&lt;0.50 mg/L", report)
        self.assertIn("ug/L", report)

    def test_tampered_display_tie_merge_and_forged_recoverability_rejected(self):
        sheet = {"headers": ["lot", "id", "conc"], "rows": [["B1", "D", "1.241"], ["B1", "D", "1.244"]]}
        spec = {
            "batch": "lot", "id": "id",
            "measurements": {"conc": {"name": "Conc", "unit": "mg/L", "significant_digits": 3}},
        }
        parts = pipeline.reshape(spec, sheet)
        self.assertEqual(len(parts["quarantine"]), 2)
        # Forge a display-tie merge where 1.241 and 1.244 both display as 1.24
        forged = copy.deepcopy(parts)
        first_rec = copy.deepcopy(forged["quarantine"][0])
        second_rec = copy.deepcopy(forged["quarantine"][1])
        first_rec.pop("reason", None)
        second_rec.update(reason="equivalent_reading", kept_row=first_rec["row"], kept_column=first_rec["column"])
        forged["accepted"] = [first_rec]
        forged["duplicates"] = [second_rec]
        forged["quarantine"] = []
        with self.assertRaisesRegex(ValueError, "Illegal merge|conflict"):
            cells.reconcile(sheet, spec, forged)

        # Forge recoverable_from_display=True on rounded reading 1.23456 -> 1.23
        sheet2 = {"headers": ["lot", "id", "conc"], "rows": [["B1", "C", "1.23456"]]}
        parts2 = pipeline.reshape(spec, sheet2)
        self.assertIs(parts2["accepted"][0]["recoverable_from_display"], False)
        parts2["accepted"][0]["recoverable_from_display"] = True
        with self.assertRaisesRegex(ValueError, "recoverable_from_display|Audit flag|changed"):
            cells.reconcile(sheet2, spec, parts2)

    def test_extended_units_custom_affine_negative_slope_and_molar_mass(self):
        # Cross-family concentration with ug/mL == mg/L and molar_mass conversion
        r_ugml = cells.converted_reading("25 ug/mL", unit="mg/L", convert_units=True)
        self.assertEqual(r_ugml["value"], "25")
        r_molar = cells.converted_reading("2 mM", unit="mg/L", molar_mass="180.156", convert_units=True)
        self.assertEqual(r_molar["value"], "360.312")
        # Mass fraction stays distinct from mg/L
        r_ppm = cells.converted_reading("2.5 %", unit="mg/kg", convert_units=True)
        self.assertEqual(r_ppm["value"], "25000")
        with self.assertRaises(ValueError):
            cells.converted_reading("5 ppm", source_unit="ppm", unit="mg/L")
        # Pressure, time, energy
        self.assertEqual(cells.converted_reading("1.5 bar", unit="kPa", convert_units=True)["value"], "150")
        self.assertEqual(cells.converted_reading("2 h", unit="s", convert_units=True)["value"], "7200")
        self.assertEqual(cells.converted_reading("500 mJ", unit="J", convert_units=True)["value"], "0.500")
        # Repeating °F -> °C opt-in rounding
        rep = cells.converted_reading("33 °F", unit="°C", convert_units=True,
                                      decimal_places=2, allow_rounded_repeating=True)
        self.assertEqual((rep["value"], rep["exact_value"]), ("0.56", "5/9"))
        self.assertEqual((rep["conversion_exact"], rep["display_rounded"], rep["recoverable_from_display"]),
                         (False, True, False))
        # Custom negative affine map reverses interval endpoints and comparison direction while scaling uncertainty positively
        umap = {"sensor": {"factor": "-2", "offset": "10"}}
        neg_val = cells.converted_reading("3 ± 0.5 sensor", unit="cal", unit_map=umap)
        self.assertEqual((neg_val["value"], neg_val["uncertainty"]), ("4", "1"))
        neg_int = cells.converted_reading("1 sensor – 3 sensor", unit="cal", unit_map=umap)
        self.assertEqual((neg_int["lower"], neg_int["upper"]), ("4", "8"))
        neg_lim = cells.converted_reading("<= 2 sensor", unit="cal", unit_map=umap)
        self.assertEqual((neg_lim["censor_operator"], neg_lim["lower_bound"]), ("≥", "6"))

    def test_thousands_extended_missing_dates_approx_keys_and_iqr_mad(self):
        rows = [
            ["strain", "sampled", "titer", "unit"],
            ["Strain  A", "25-Mar-2026", "1,250.5", "mg/L"],
            ["strain a", "Mar 25, 2026", "1.2505", "g/L"],
            ["Strain B", "2026/03/26 08:30+08:00", "1,240", "mg/L"],
            ["Strain C", "2026-03-27", "1,245", "mg/L"],
            ["Strain D", "2026-03-28", "1,255", "mg/L"],
            ["Strain E", "2026-03-29", "1,260", "mg/L"],
            ["Strain F", "2026-03-30", "9,800", "mg/L"],
            ["Strain G", "2026-03-31", "N.D.", "mg/L"],
            ["Strain H", "2026-04-01", "NR", "mg/L"],
            ["Strain I", "2026-04-02", "BDL", "mg/L"],
            ["Strain J", "2026-04-03", "<MDL", "mg/L"],
            ["Strain K", "2026-04-04", "[1,000, 2,000]", "mg/L"],
        ]
        _write_csv(self.inbox / "approx.csv", rows)
        job = {
            "case_id": "APPROX-01",
            "source": "approx.csv",
            "mapping": {
                "layout": "summary_table",
                "key_columns": ["strain", "sampled"],
                "date_columns": ["sampled"],
                "normalize_keys": True,
                "case_insensitive_keys": True,
                "measurements": {
                    "titer": {"name": "Titer", "unit_column": "unit", "unit": "mg/L", "outlier_method": "iqr"},
                },
            },
        }
        receipt = self.run_case(job, expected_code=0)
        # Strain  A + strain a merged (same normalized date 2026-03-25, same normalized key, same 1250.5 mg/L!)
        self.assertEqual(receipt["row_accounting"]["duplicate_rows"], 1)
        self.assertEqual(receipt["row_accounting"]["cleaned_rows"], 11)
        self.assertEqual(receipt["distribution_diagnostics"]["Titer"]["flagged"], 1)
        cleaned = _read_dict_csv(self.release / "cleaned.csv")
        by_s = {r["strain"]: r for r in cleaned}
        self.assertEqual(by_s["Strain B"]["sampled"], "2026-03-26T08:30+08:00")
        self.assertEqual((by_s["Strain F"]["titer"], by_s["Strain F"]["titer_qc_flag"]), ("9800", "iqr_outlier"))
        self.assertEqual(by_s["Strain G"]["titer_status"], "not_detected")
        self.assertEqual(by_s["Strain H"]["titer_status"], "invalid_sentinel")
        self.assertEqual((by_s["Strain I"]["titer_status"], by_s["Strain I"]["titer_censor_direction"]), ("censored", "<"))
        self.assertEqual((by_s["Strain J"]["titer_status"], by_s["Strain J"]["titer_censor_direction"]), ("censored", "<"))
        self.assertEqual(by_s["Strain K"]["titer"], "[1000, 2000]")

    def test_long_dispersion_column_spares_sd_from_temperature_offset(self):
        rows = [
            ["batch", "sample", "analyte", "stat", "val", "unit"],
            ["B1", "001", "Temp", "mean", "25", "°C"],
            ["B1", "001", "Temp", "SD", "2", "°C"],
            ["B1", "002", "Temp", "mean", "32", "°F"],
            ["B1", "002", "Temp", "SE", "1.8", "°F"],
        ]
        _write_csv(self.inbox / "long_disp.csv", rows)
        job = {
            "case_id": "DISP-LONG-01",
            "source": "long_disp.csv",
            "mapping": {
                "batch": "batch", "id": "sample", "analyte": "analyte", "value": "val",
                "unit_column": "unit", "dispersion_column": "stat", "dispersion_values": ["SD", "SE"],
                "units": {"Temp": "K"},
            },
        }
        receipt = self.run_case(job, expected_code=0)
        self.assertEqual(receipt["disposition"], {"accepted": 4, "quarantine": 0, "duplicates": 0})
        acc = fs.parse(self.release / "accepted.json")
        self.assertEqual([r["value"] for r in acc], ["298.15", "2", "273.15", "1"])

    def test_annotation_modes_and_column_collision_avoidance(self):
        rows = [
            ["group", "pH", "pH_status"],
            ["G1", "7.2", "manual_ok"],
            ["G2", "15.1", "manual_check"],
        ]
        _write_csv(self.inbox / "collide.csv", rows)
        job = {
            "case_id": "COLLIDE-01",
            "source": "collide.csv",
            "mapping": {
                "layout": "summary_table",
                "key_columns": ["group"],
                "column_annotations": "full",
                "annotation_prefix": "audit_",
                "measurements": {"pH": {"name": "pH", "dimensionless": True, "unit": "pH", "range": [0, 14]}},
            },
        }
        self.run_case(job, expected_code=0)
        cleaned = _read_dict_csv(self.release / "cleaned.csv")
        self.assertIn("pH_status", cleaned[0])
        self.assertIn("audit_pH_status", cleaned[0])
        self.assertEqual(cleaned[0]["pH_status"], "manual_ok")
        self.assertEqual(cleaned[1]["pH_qc_flag"], "out_of_bounds")

    def test_mad_outlier_diagnostics_flag_without_modifying_values(self):
        rows = [["group", "yield"]] + [[f"G{i}", v] for i, v in enumerate(["10.0", "10.1", "9.9", "10.2", "9.8", "10.0", "42.5"], 1)]
        _write_csv(self.inbox / "mad.csv", rows)
        job = {
            "case_id": "MAD-01",
            "source": "mad.csv",
            "mapping": {
                "layout": "summary_table",
                "key_columns": ["group"],
                "measurements": {"yield": {"name": "Yield", "unit": "g/L", "outlier_method": "mad"}},
            },
        }
        receipt = self.run_case(job, expected_code=0)
        self.assertEqual(receipt["distribution_diagnostics"]["Yield"]["flagged"], 1)
        cleaned = _read_dict_csv(self.release / "cleaned.csv")
        self.assertEqual((cleaned[-1]["yield"], cleaned[-1]["yield_qc_flag"]), ("42.5", "mad_outlier"))
        self.assertEqual(receipt["channel_metrics"]["Yield"]["stat_outliers"], 1)


if __name__ == "__main__":
    unittest.main()
