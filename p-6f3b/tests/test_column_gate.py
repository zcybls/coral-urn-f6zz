import sys; sys.dont_write_bytecode = True

from contextlib import closing
from copy import deepcopy
import csv
import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

LIB = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(LIB))
try:
    import test_contrasts as gate
except ImportError:
    raise
finally:
    sys.path.pop(0)


def role(kind, meaning):
    return dict(role=kind, meaning=meaning, confirmed=True)


class RawColumns(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.home = Path(area.name).resolve()
        self.file = self.home / "growth.csv"
        self.headers = ["strain", "hours", "OD600", "detected", "note"]
        self.rows = [("01", 0, "0.04", "no", ""), ("02", 1, "0.09", "yes", "early"),
                     ("02", 2, "0.15", "yes", "late"), ("01", 0, "0.07", "yes", "early"),
                     ("01", 1, "0.10", "yes", ""), ("02", 2, "0.20", "no", "")]
        self.replace(self.headers, self.rows)
        self.job = dict(source=self.file.name,
                        design=dict(mode="groups", outcome="OD600", group="strain", levels=["02", "01"]),
                        semantics={"strain": role("category", "Strain code"),
                                   "OD600": role("quantitative", "Optical density at 600 nm")})

    def replace(self, header, rows):
        with self.file.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(header)
            writer.writerows(rows)

    def regression(self, predictor):
        job = deepcopy(self.job)
        job["design"] = dict(mode="regression", outcome="OD600", predictors=[predictor])
        job["semantics"][predictor] = role("quantitative", "Elapsed fermentation time")
        return job

    def test_group_labels_stay_exact_and_follow_declared_order(self):
        profile, selected = gate.screen(self.job, self.home)
        self.assertEqual(profile["issues"], [])
        self.assertTrue(profile["confirmed"])
        self.assertEqual(profile["n"], 6)
        self.assertEqual(profile["columns"]["strain"]["samples"], ["01", "02"])
        self.assertTrue(profile["columns"]["strain"]["ambiguous_integer"])
        self.assertEqual(profile["columns"]["note"]["missing_count"], 3)
        self.assertEqual(profile["columns"]["note"]["decision"], "unused")
        self.assertEqual(list(selected["groups"]), ["02", "01"])
        self.assertEqual(selected["groups"]["02"], [0.09, 0.15, 0.2])
        self.assertEqual(selected["groups"]["01"], [0.04, 0.07, 0.1])

    def test_no_inference_without_explicit_meaning_role_and_confirmation(self):
        for broken in (None, {}, dict(confirmed=True, role="quantitative"),
                       dict(confirmed="yes", role="quantitative", meaning="OD600"),
                       dict(confirmed=1, role="quantitative", meaning="OD600"),
                       role("category", "OD600"), role("quantitative", " ")):
            self.job["semantics"]["OD600"] = broken
            profile, selected = gate.screen(self.job, self.home)
            self.assertIsNone(selected)
            self.assertFalse(profile["confirmed"])
            self.assertEqual(profile["columns"]["OD600"]["decision"], "blocked")
            self.assertTrue(profile["issues"])

    def test_integer_strain_codes_cannot_become_continuous(self):
        for name in ("strain", "group", "strain_id", "isolateCode", "sample_ID", "batch_number"):
            self.replace([name, "OD600"], [(1, 0.2), (2, 0.4), (3, 0.9)])
            job = self.regression(name)
            job["semantics"][name]["numeric_basis"] = "Recorded as integers"
            profile, data = gate.screen(job, self.home)
            self.assertIsNone(data, name)
            self.assertIn("identifier or category", str(profile["issues"]))
        self.replace(["x", "OD600"], [(1, 0.2), (2, 0.4), (3, 0.9)])
        job = self.regression("x")
        job["semantics"]["x"].update(numeric_basis="Numeric labels", meaning="Group identifier")
        self.assertIsNone(gate.screen(job, self.home)[1])

    def test_integer_elapsed_hours_need_quantitative_basis(self):
        job = self.regression("hours")
        profile, data = gate.screen(job, self.home)
        self.assertIn("numeric_basis", str(profile["issues"]))
        self.assertIsNone(data)
        job["semantics"]["hours"]["numeric_basis"] = "Elapsed hours on a calibrated clock"
        profile, data = gate.screen(job, self.home)
        self.assertTrue(profile["confirmed"])
        self.assertEqual(data["predictors"]["hours"], [0, 1, 2, 0, 1, 2])
        self.assertEqual(data["outcome"], [0.04, 0.09, 0.15, 0.07, 0.10, 0.20])

    def test_binary_matching_and_event_orientation(self):
        self.job["design"].update(mode="binary", outcome="detected", event="yes")
        self.job["semantics"]["detected"] = role("binary", "Titer above reporting limit")
        self.rows[0] = ("01", 0, "0.04", "yes", "")
        self.replace(self.headers, self.rows)
        self.assertEqual(gate.screen(self.job, self.home)[1]["table"], [[2, 1], [3, 0]])
        self.job["design"]["event"] = "positive"
        self.assertIsNone(gate.screen(self.job, self.home)[1])
        self.job["design"]["event"] = "yes"
        self.rows[0] = ("01", 0, "0.04", "uncertain", "")
        self.replace(self.headers, self.rows)
        self.assertIsNone(gate.screen(self.job, self.home)[1])

    def test_unseen_groups_repeated_fields_and_unknown_design(self):
        for fields in ({"levels": ["01", "03"]}, {"levels": ["01", "02", "02"]},
                       {"levels": [1, 2]}, {"mode": "automatic"}, {"group": "OD600"},
                       {"outcome": "titer"}, {"predictors": ["hours"]}):
            case = dict(self.job, design=dict(self.job["design"], **fields))
            self.assertIsNone(gate.screen(case, self.home)[1])
        for names in ([], ["hours", "hours"], ["OD600"], "hours", [None]):
            case = self.regression("hours")
            case["design"]["predictors"] = names
            self.assertIsNone(gate.screen(case, self.home)[1])

    def test_missing_and_invalid_measurements_never_become_finite(self):
        for malformed in ("", "NaN", "Inf", "ND", "<LOD", "-999", "1e-999", "1e999",
                          "1_000", "2 g/L", " 2", "9007199254740993"):
            self.rows[0] = ("01", 0, malformed, "no", "")
            self.replace(self.headers, self.rows)
            profile, data = gate.screen(self.job, self.home)
            self.assertIsNone(data, malformed)
            self.assertEqual(profile["columns"]["OD600"]["numeric_count"], 5)
            json.dumps(profile, allow_nan=False)

    def test_sqlite_closed_read_only_snapshot(self):
        db = self.home / "growth #2.sqlite3"
        with closing(sqlite3.connect(db)) as connection:
            connection.execute("CREATE TABLE observations(strain TEXT, hours INT, OD600 REAL, detected, note)")
            connection.executemany("INSERT INTO observations VALUES(?, ?, ?, ?, ?)", self.rows)
            connection.execute("CREATE VIEW times AS SELECT * FROM observations")
            connection.commit()
        original = db.read_bytes()
        traces, openings = [], []
        connect = sqlite3.connect

        def record(filename, **options):
            openings.append((filename, options))
            reader = connect(filename, **options)
            reader.set_trace_callback(traces.append)
            return reader

        job = dict(self.job, source=db.name, table="observations")
        with patch.object(gate.sqlite3, "connect", side_effect=record):
            profile, data = gate.screen(job, self.home)
        self.assertEqual(data, gate.screen(self.job, self.home)[1])
        self.assertEqual(profile["source_type"], "sqlite")
        self.assertIn("mode=ro", openings[0][0])
        self.assertTrue(openings[0][1]["uri"])
        self.assertIn("PRAGMA query_only=ON", traces)
        self.assertEqual(original, db.read_bytes())
        self.assertEqual(set(self.home.iterdir()), {db, self.file})
        for table in ("times", "sqlite_master", "observations; SELECT 1", None):
            with self.assertRaises(ValueError):
                gate.screen(dict(job, table=table), self.home)
        db.with_name(db.name + "-wal").write_bytes(b"pending OD600 records")
        with self.assertRaisesRegex(ValueError, "pending"):
            gate.screen(job, self.home)

    def test_ambiguous_csv_sources_and_paths_stop_before_confirmation(self):
        for header, rows in ((["strain", "strain"], [["01", "02"]]),
                             (["strain", "OD600"], [["01"]]), ([], [])):
            self.replace(header, rows)
            with self.assertRaises(ValueError):
                gate.screen(self.job, self.home)
        with self.assertRaises(ValueError):
            gate.screen(dict(self.job, source="../growth.csv"), self.home)
        self.replace(self.headers, [])
        self.assertIsNone(gate.screen(self.job, self.home)[1])

    def profile_cli(self, bench):
        cli = [sys.executable, "-B", "-S", str(LIB / "test_contrasts.py"),
               "--bench", str(bench), "--profile", str(self.home)]
        result = subprocess.run(cli, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_standalone_raw_profile_minimal_runtime(self):
        self.job["design"].update(independent=True, alpha=0.05)
        for case, confirmed in ((self.job, True), (dict(self.job, semantics={}), False)):
            (self.home / "case.json").write_bytes(json.dumps(case).encode("utf-8"))
            with tempfile.TemporaryDirectory() as tmp:
                bench = Path(tmp)
                report = self.profile_cli(bench)
                self.assertEqual(report["confirmed"], confirmed)
                self.assertEqual(report["ready"], confirmed)
                self.assertEqual(bool(report["issues"]), not confirmed)
                self.assertEqual(gate.parse(bench / "study.starter.json")["design"], self.job["design"])
                self.assertIn("OD600", (bench / "input_digest.md").read_text(encoding="utf-8"))

    def test_profile_digest_lists_nested_sources_and_preserves_user_plan(self):
        folder = self.home / "inputs"
        folder.mkdir()
        (folder / "endpoints.tsv").write_bytes(b"code\treading\n01\t2.4\n02\tNA\n01\tbad\n02\t3.1\n")
        db = folder / "archive.sqlite3"
        with closing(sqlite3.connect(db)) as connection:
            connection.executescript("CREATE TABLE observations (run TEXT, hours REAL);"
                                     "INSERT INTO observations VALUES ('01', 1.25), ('02', 2.5);"
                                     "CREATE TABLE labels (code INTEGER); INSERT INTO labels VALUES (1);")
        contract = {"required": ["n", "summary"], "properties": {"n": {}, "optional": {}},
                    "required_files": ["result.json", "report.md"]}
        gate.publish(self.home / "case.json", dict(case_id="F07", output_contract=contract,
                                                  source="inputs/archive.sqlite3", table="observations"))
        original = gate.plan_tools.snapshot(self.home)
        with tempfile.TemporaryDirectory() as tmp:
            bench = Path(tmp) / "work"
            bench.mkdir()
            gate.publish(bench / "study.json", {"existing": True})
            report = self.profile_cli(bench)
            self.assertFalse(report["ready"])
            self.assertTrue(report["issues"])
            self.assertEqual(set(report["tables"]), {"growth.csv", "inputs/endpoints.tsv",
                             "inputs/archive.sqlite3/observations", "inputs/archive.sqlite3/labels"})
            columns = report["tables"]["inputs/endpoints.tsv"]["columns"]
            self.assertEqual((columns["reading"]["missing"], columns["reading"]["invalid"]), (1, 1))
            self.assertTrue(columns["code"]["categorical_candidate"])
            self.assertEqual(report["required_fields"], ["n", "summary"])
            digest = (bench / "input_digest.md").read_text(encoding="utf-8")
            for item in (*report["tables"], "report.md", "result.json", "n, summary",
                         "| reading | mixed | 3 | 1 | 1 | no |", "Rows — 4"):
                self.assertIn(item, digest)
            draft = gate.parse(bench / "study.starter.json")
            self.assertEqual(draft["source"], "inputs/archive.sqlite3")
            self.assertEqual(draft["table"], "observations")
            self.assertEqual(draft["analyses"][0]["outcome"], "hours")
            self.assertNotIn("case_id", draft)
            self.assertNotIn("output_contract", draft)
            self.assertEqual(gate.parse(bench / "study.json"), {"existing": True})
            self.assertEqual(set(p.name for p in bench.iterdir()),
                             {"study.json", "input_digest.md", "study.starter.json"})
        self.assertEqual(original, gate.plan_tools.snapshot(self.home))

    def test_profile_survives_bad_input_and_refuses_writes(self):
        db = self.home / "measurements.db"
        with closing(sqlite3.connect(db)) as connection:
            connection.executescript("CREATE TABLE data (id INTEGER); INSERT INTO data VALUES (2);")
        gate.publish(self.home / "case.json", dict(case_id="audit", source=db.name,
                                                  sql="WITH t AS (SELECT 1) DELETE FROM data"))
        (self.home / "short.csv").write_bytes(b"id,reading\n001\n")
        original = gate.plan_tools.snapshot(self.home)
        with tempfile.TemporaryDirectory() as tmp:
            bench = Path(tmp)
            result = self.profile_cli(bench)
            self.assertFalse(result["ready"])
            self.assertIn("unauthorized", str(result["issues"]))
            self.assertIn("short.csv", str(result["issues"]))
            self.assertEqual(result["tables"]["measurements.db/data"]["n"], 1)
            self.assertTrue((bench / "study.starter.json").exists())
        result = self.profile_cli(self.home / "work")
        self.assertIn("separate", str(result["issues"]))
        self.assertEqual(gate.plan_tools.snapshot(self.home), original)

    def test_profile_without_case_or_observations_still_writes_review(self):
        self.file.unlink()
        with tempfile.TemporaryDirectory() as tmp:
            bench = Path(tmp)
            result = self.profile_cli(bench)
            self.assertFalse(result["ready"])
            self.assertIn("case.json", str(result["issues"]))
            self.assertIn("No readable observations", (bench / "input_digest.md").read_text(encoding="utf-8"))
            self.assertEqual(gate.parse(bench / "study.starter.json")["source"], "")


if __name__ == "__main__":
    unittest.main()
