import sys; sys.dont_write_bytecode = True

from argparse import Namespace
from contextlib import redirect_stderr
import io
from itertools import permutations
from pathlib import Path
import subprocess
import unittest

if __package__:
    from .fixture_workspace import workspace
else:
    from fixture_workspace import workspace
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
try:
    import repair_records as pipeline
    import repair_workspace as fs
    import repair_cells as cells
    from audit_tables import normalize_date
except ImportError as exc:
    raise ImportError("Keep the table modules together") from exc
finally:
    sys.path.pop(0)


class PrecisionChecks(unittest.TestCase):
    def test_five_categories_and_never_impute_a_limit(self):
        tokens = ["0.0", "", "NA", "−999", "ND", "<LOD", ">ULOQ", "<0.25", ">100"]
        records = [cells.converted_reading(s, source_unit="mg/L", unit="g/L",
                                          limits={"LOD": "0.010", "ULOQ": "200"}) for s in tokens]
        self.assertEqual([r["quality_state"] for r in records],
                         ["measured", "blank", "invalid_sentinel", "invalid_sentinel", "not_detected"]
                         + ["censored"] * 4)
        self.assertTrue(all(r["value"] is None for r in records[1:]))
        self.assertEqual([r["value_bound"] for r in records[-4:]], ["0.000010", "0.200", "0.00025", "0.100"])
        self.assertEqual(records[5]["upper_bound"], "0.000010")
        self.assertEqual(records[6]["lower_bound"], "0.200")
        unknown = cells.converted_reading(">ULOQ", unit="g/L")
        self.assertIsNone(unknown["value_bound"])
        self.assertEqual(unknown["censor_direction"], ">")

    def test_zero_policy_requires_a_boolean_and_a_matching_code(self):
        for token in ("0", "-0.0", "0e-3", "0.000 W"):
            for allow, state in ((True, "invalid_sentinel"), (False, "measured"), ("true", "measured")):
                row = cells.converted_reading(token, unit="W", missing_codes=[0, "NA", "-888"],
                                              allow_zero_as_missing=allow)
                self.assertEqual(row["quality_state"], state)
                self.assertIn("zero_policy", row)
        row = cells.converted_reading("0", missing_codes=["-888"], allow_zero_as_missing=True)
        self.assertEqual(row["value"], "0")
        self.assertEqual(cells.converted_reading("-888.0", missing_codes=["-888"])["state"], "sentinel")
        self.assertEqual(cells.converted_reading("ND", missing_codes=["ND"])["quality_state"], "not_detected")

    def test_exponents_units_and_affine_bounds(self):
        for value, expected in (("1.20×10⁻³ mW", "0.00000120"), ("1.20 × 10⁻³ MW", "1200"),
                                ("0.2×10⁺² W", "20"), ("3×10^-2 W", "0.03")):
            row = cells.converted_reading(value, unit="W", convert_units=True)
            self.assertEqual(row["value"], expected)
        for label in ("m²", "cm⁻²"):
            row = cells.converted_reading("1.20×10⁻³ " + label, unit=label, convert_units=True)
            self.assertEqual((row["unit"], row["value"]), (label, "0.00120"))
        self.assertEqual(cells.converted_reading("2 cm⁻²", unit="m⁻²", convert_units=True)["value"], "20000")
        row = cells.converted_reading("25 ± 0.3 °C", unit="K", source_unit="°C")
        self.assertEqual((row["value"], row["uncertainty"]), ("298.15", "0.3"))
        row = cells.converted_reading(">ULOQ °C", unit="K", source_unit="°C", limits={"ULOQ": "30"})
        self.assertEqual(row["lower_bound"], "303.15")
        self.assertIsNone(row["value"])
        with self.assertRaises(ValueError):
            cells.converted_reading("2.1×10⁻³ MW", unit="W", source_unit="mW")

    def test_calendar_is_locale_independent(self):
        for raw in ("03/04", " 04/05/2025 ", "31/02/2025", "2023-02-29"):
            value, warning = normalize_date(raw)
            self.assertEqual(raw, value)
            self.assertIn("preserved verbatim", warning)
        for raw in ("2024-02-29", "2024/2/29", "29/02/2024", "02/29/2024"):
            self.assertEqual(normalize_date(raw), ("2024-02-29", None))

    def test_strategies_and_ties_do_not_depend_on_input_order(self):
        spec = dict(batch="lot", id="sample", measurements={"signal": {"name": "Power", "unit": "W"}})
        header = ["lot", "sample", "signal", "note", "authority"]
        rows = [["X", "001", "1.1", "ok", "local"], ["X", "001", "1.2", "ok", "local"],
                ["X", "001", "2.1", "", "central"]]
        for order in permutations(rows):
            sheet = dict(headers=header, rows=list(order))
            for method, expected in (("richest", "1.1"), ("priority", "2.1")):
                mapping = dict(spec, duplicate_strategy=method, authority_column="authority",
                               priority_order=["central", "local"])
                parts = pipeline.reshape(mapping, sheet)
                self.assertEqual([r["value"] for r in parts["accepted"]], [expected])
                self.assertEqual(len(parts["duplicates"]), 2)
                self.assertEqual(cells.reconcile(sheet, mapping, parts)["source_cells"], 3)
            self.assertEqual(len(pipeline.reshape(dict(spec, duplicate_strategy="exact"), sheet)["quarantine"]), 3)
        sheet = dict(headers=header, rows=[rows[0], rows[0]])
        self.assertEqual(len(pipeline.reshape(spec, sheet)["duplicates"]), 1)
        self.assertEqual(len(pipeline.reshape(dict(spec, duplicate_strategy="quarantine"), sheet)["quarantine"]), 2)
        sheet = dict(headers=header, rows=[rows[0][:-1] + ["4"], rows[1][:-1] + ["9"]])
        ranked = pipeline.reshape(dict(spec, duplicate_strategy="priority", authority_column="authority"), sheet)
        self.assertEqual(ranked["accepted"][0]["value"], "1.2")

    def test_invalid_plan_fails_before_any_cells_are_classified(self):
        sheet = {"headers": ["lot", "sample", "signal"], "rows": [["X", "001", "0"]]}
        for change in ({"duplicate_strategy": "latest"}, {"duplicate_strategy": "priority"},
                       {"date_column": "unknown"}, {"allow_zero_as_missing": "true"},
                       {"missing_codes": "0"}, {"ranges": {"Power": [2, 1]}}):
            with self.assertRaises(ValueError):
                pipeline.reshape(dict(batch="lot", id="sample", measurements={"signal": {"name": "Power"}},
                                      **change), sheet)


class ReleaseChecks(unittest.TestCase):
    def setUp(self):
        area = workspace(self)
        root = area.resolve()
        self.inbox, self.work, self.out = (root / d for d in ("input", "work", "out"))
        self.inbox.mkdir()
        self.work.mkdir()
        self.opts = Namespace(inbox=self.inbox, bench=self.work, release=self.out, plan=None)
        self.data = self.inbox / "power.csv"
        self.data.write_bytes(("lot,id,day,reading\nA,001,2024/3/1,0.0\nA,002,03/04,3 mW\n"
                               "A,003,2024-03-02,2 MW\nA,004,2024-03-03,4 mW\n"
                               "A,004,2024-03-03,8 mW\n").encode())
        self.job = dict(case_id="Power-01", source=self.data.name,
                        mapping=dict(batch="lot", id="id", date_column="day", missing_codes=["0"],
                                     measurements={"reading": dict(name="Power", unit="W", source_unit="mW",
                                                                    range=[0, 0.002])}))
        fs.publish(self.inbox / "task.md", "Check the synthetic fermenter power log.")

    def execute(self, expected=0):
        fs.publish(self.inbox / "case.json", self.job)
        with redirect_stderr(io.StringIO()):
            code = fs.process_case(self.opts, pipeline.clean, pipeline.confirm)
        result = fs.parse(self.out / "result.json")
        self.assertEqual(code, expected, result)
        self.assertEqual(result["status"], "completed" if expected == 0 else "partial")
        return result

    def test_warnings_complete_release_and_reopen_both_audit_tables(self):
        with patch.object(cells, "proof_pixels", return_value={"method": "geometry", "reason": "No renderer"}):
            result = self.execute()
            self.assertEqual(result["disposition"], {"accepted": 2, "quarantine": 3, "duplicates": 0})
            self.assertEqual(result["uncertainty"], [])
            report = (self.out / "report.md").read_text(encoding="utf-8")
            for message in ("Out of bounds", "Zero in missing_codes", "Ambiguous date", "key conflict",
                            "conflicts with the declared source unit", "No renderer"):
                self.assertTrue(any(message in w for w in result["warnings"]), message)
                self.assertIn(message, report)
            self.assertNotIn("{'", report)
            self.assertEqual(cells.read_csv(self.out / "row_lineage.csv")[1][4], "1")
            self.assertEqual(len(cells.read_csv(self.out / "cell_audit.csv")), 21)
            rows = fs.parse(self.out / "accepted.json")
            self.assertEqual([r["date"] for r in rows], ["2024-03-01", "03/04"])
            for filename in ("cell_audit.csv", "row_lineage.csv", "report.md", "reproduce.py"):
                path = self.out / filename
                original = path.read_bytes()
                path.write_bytes(original + b"artifact changed\n")
                with self.assertRaises(ValueError, msg=filename):
                    pipeline.confirm(self.job, self.inbox, self.out)
                path.write_bytes(original)

    def test_explicit_zero_override_is_visible_and_soft(self):
        self.job["mapping"]["allow_zero_as_missing"] = True
        result = self.execute()
        self.assertEqual(result["measured_zeros"], 0)
        self.assertTrue(any("explicitly marked missing" in w for w in result["warnings"]))
        row = fs.parse(self.out / "accepted.json")[0]
        self.assertIsNone(row["value"])
        self.assertEqual(row["quality_state"], "invalid_sentinel")

    def test_allowlist_diverts_evidence_and_required_files_are_still_checked(self):
        self.job["output_contract"] = {"allowed_files": ["result.json", "/app/output/cleaned.csv"],
                                       "required_files": ["cleaned.csv"]}
        result = self.execute()
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ["cleaned.csv", "result.json"])
        self.assertEqual(result["files"], ["cleaned.csv"])
        evidence = Path(result["evidence_directory"])
        self.assertEqual(evidence.parent, self.work)
        for name in ("cell_audit.csv", "report.md", "reproduce.py", "balance.json"):
            self.assertTrue((evidence / name).is_file())
        self.opts.release = self.out = self.out.with_name("restricted")
        self.job["output_contract"]["required_files"].append("report.md")
        self.assertEqual(self.execute(2)["missing_files"], ["report.md"])

    def test_result_only_release_and_unrestricted_required_files(self):
        self.job["output_contract"] = {"allowed_files": ["result.json"]}
        self.assertEqual(self.execute()["files"], [])
        self.assertEqual(list(self.out.iterdir()), [self.out / "result.json"])
        self.opts.release = self.out = self.out.with_name("free")
        self.job["output_contract"] = {"required_files": ["cleaned.csv"]}
        self.assertIn("reproduce.py", self.execute()["files"])
        self.assertTrue((self.out / "cell_audit.csv").is_file())

    def test_replay_restores_plan_and_rejects_changed_originals(self):
        self.opts.plan = "columns.json"
        fs.publish(self.work / self.opts.plan, {"mapping": self.job.pop("mapping")})
        self.execute()
        for tampered in (False, True):
            if tampered:
                self.data.write_bytes(self.data.read_bytes().replace(b"3 mW", b"5 mW"))
            output = self.out.with_name("bad" if tampered else "rerun")
            call = subprocess.run([sys.executable, "-B", "-S", str(self.out / "reproduce.py"),
                                   "--inbox", str(self.inbox), "--bench", str(self.work), "--release", str(output)],
                                  capture_output=True, timeout=30)
            self.assertEqual(call.returncode, 2 if tampered else 0, call.stderr)
            if tampered:
                self.assertIn(b"Original input bytes changed", call.stderr)
                self.assertFalse((output / "cleaned.csv").exists())
            else:
                self.assertEqual((output / "cleaned.csv").read_bytes(), (self.out / "cleaned.csv").read_bytes())

    def test_no_valid_readings_and_missing_required_file_block_release(self):
        self.data.write_bytes(b"lot,id,day,reading\nA,001,2024-02-01,1 MW\n")
        self.assertIn("No readings could be released", self.execute(2)["uncertainty"])
        self.opts.release = self.out = self.out.with_name("missing")
        self.job["source"] = "missing.csv"
        self.assertEqual(self.execute(2)["status"], "partial")
        self.assertEqual(list(self.out.iterdir()), [self.out / "result.json"])


if __name__ == "__main__":
    unittest.main()
