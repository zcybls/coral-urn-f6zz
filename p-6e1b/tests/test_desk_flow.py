import sys; sys.dont_write_bytecode = True

import argparse
import contextlib
from fractions import Fraction
import io
from pathlib import Path
import random
import sqlite3
import subprocess
from contextlib import ExitStack
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
try:
    from analysis_plan import scratch_directory
    import desk_case as desk
    import estimate_plate
    import reconcile_runs as station
    import verify_release as audit
    from reconcile_runs import summarize
except ImportError:
    raise
finally:
    sys.path.pop(0)


class BatchWorkstation(unittest.TestCase):
    def setUp(self):
        contexts = ExitStack()
        self.addCleanup(contexts.close)
        base = contexts.enter_context(scratch_directory())
        self.data, self.work, self.out = [base / p for p in ("materials", "working", "delivery")]
        self.attachments = self.data / "attachments"
        self.attachments.mkdir(parents=True)
        self.work.mkdir()
        self.options = argparse.Namespace(inbox=self.data, bench=self.work, release=self.out, plan=None)
        self.sheet = self.attachments / "measurements.csv"
        self.database = self.attachments / "review.sqlite"
        self.case = {
            "case_id": "0008-OD", "csv": "attachments/measurements.csv",
            "database": "attachments/review.sqlite", "table": "readings",
            "columns": {"id": "run", "group": "strain", "value": "density", "qc": "decision"},
            "measure": "Optical density", "unit": "OD600", "places": 3,
            "output_contract": {"required": ["cohort_size", "stats", "report", "figure", "numeric_check"],
                                "expected_files": ["exclusions.json", "comparison.png", "estimates.csv"]},
            "result_keys": {"cohort_size": "n", "stats": "statistics"}}
        desk.put(self.data / "task.md", "Compare OD600 by strain. Review exclusions and sensitivity.")
        desk.put(self.data / "case.json", self.case)
        rows = [(f"{i:03}", "F07", value, "pass")
                for i, value in enumerate(("0.1", "0.2", "0.3", "0.4", "0.9"), 1)]
        rows += [("006", "F08|A&B", "0.0", "pass"), ("007", "F08", "0.9", "reject")]
        desk.put(self.sheet, "run,strain,density,decision\n" + "\n".join(",".join(r)
                 for r in rows + [("008", "F07", "0.33", "pass")]))
        with contextlib.closing(sqlite3.connect(self.database)) as db:
            db.execute("CREATE TABLE readings(run TEXT, strain TEXT, density TEXT, decision TEXT)")
            db.executemany("INSERT INTO readings VALUES (?, ?, ?, ?)",
                           rows + [("009", "F07", "0.43", "pass")])
            db.commit()
        try:
            estimate_plate._libraries()
            self.has_fonts = True
        except ImportError:
            self.has_fonts = False

    def operate(self, process=station.analyze):
        before = desk.snapshot(self.data)
        with contextlib.redirect_stderr(io.StringIO()):
            code = desk.transaction(self.options, process, audit.audit)
        record = desk.read(self.out / "result.json")
        self.assertEqual(desk.snapshot(self.data), before)
        self.assertEqual(record["case_id"], "0008-OD")
        self.assertEqual(code, 2 if record["status"] == "partial" else 0)
        return record

    def test_mirrored_workflow_and_saved_recheck(self):
        result = self.operate()
        self.assertEqual(result["cohort_size"], 6, result)
        self.assertEqual(result["source_hashes"], desk.snapshot(self.data))
        self.assertEqual(result["stats"], result["statistics"])
        self.assertEqual(result["statistics"][0],
                         dict(analysis="primary", group="F07", n=5, mean="0.380", median="0.300", sd="0.311"))
        self.assertEqual(result["statistics"][1]["mean"], "0.250")
        self.assertEqual(result["sensitivity_omissions"], [dict(id="005", group="F07", value="0.9")])
        decisions = desk.read(self.out / "exclusions.json")
        dropped = [item for item in decisions if item["scope"] == "intake"]
        self.assertEqual([item["id"] for item in decisions if item["scope"] == "sensitivity"], ["005"])
        self.assertEqual([r["id"] for r in dropped], ["007", "008", "009"])
        self.assertEqual([r["source"] for r in dropped], ["both", "csv", "database"])
        evidence = desk.read(self.out / "numeric_check.json")
        self.assertEqual(evidence, audit.audit(self.case, self.data, self.out))
        self.assertEqual(evidence["complete"], self.has_fonts)
        self.assertEqual(result["status"], "completed" if self.has_fonts else "partial", result)
        if self.has_fonts:
            self.assertTrue({"comparison.png", "comparison.svg", "result.json",
                             "report.md", "estimates.csv"}.issubset(evidence["verified"]))
        else:
            self.assertIn("Pillow", str(result["uncertainty"]))
        self.assertEqual(set(result["files"]) | {"result.json"}, set(desk.snapshot(self.out)))

    def test_single_entry_and_standalone_verifier(self):
        args = ["--inbox", str(self.data), "--bench", str(self.work), "--release", str(self.out)]
        for script in ("reconcile_runs.py", "verify_release.py"):
            cmd = [sys.executable, "-B"] + (["-S"] if sys.flags.no_site else []) + [str(SCRIPTS / script)]
            result = subprocess.run(cmd + args, capture_output=True, timeout=40)
            self.assertEqual(result.returncode, 0 if self.has_fonts else 2, result.stderr)
        self.assertEqual(desk.read(self.out / "numeric_check.json")["complete"], self.has_fonts)

    def test_exact_audit_catches_each_changed_numeric_channel(self):
        self.operate()
        for name, previous, new in [
            ("estimates.csv", b"0.380", b"0.381"), ("report.md", b"0.380", b"0.38"),
            ("report.md", b"6 unique", b"9 unique"), ("result.json", b"0.380", b"0.381"),
            ("exclusions.json", b"007", b"010"), ("run_ledger.json", b"005", b"004")]:
            file = self.out / name
            original = file.read_bytes()
            self.assertIn(previous, original)
            file.write_bytes(original.replace(previous, new, 1))
            with self.assertRaises(ValueError, msg=name):
                audit.audit(self.case, self.data, self.out)
            file.write_bytes(original)
        if self.has_fonts:
            for name in ("comparison.svg", "comparison.png"):
                file = self.out / name
                original = file.read_bytes()
                file.write_bytes(original[:100])
                with self.assertRaises(ValueError, msg=name):
                    audit.audit(self.case, self.data, self.out)
                file.write_bytes(original)
        else:
            self.assertFalse(audit.audit(self.case, self.data, self.out)["complete"])

    def test_early_checkpoint_and_no_backend_are_truthful(self):
        self.options.plan = "readings.json"
        desk.put(self.work / self.options.plan, {"measure": self.case.pop("measure")})
        desk.put(self.data / "case.json", self.case)
        marks = []

        def peek(job, source, stage):
            marks.append(desk.read(self.out / "result.json"))
            return station.analyze(job, source, stage)
        with patch.object(station, "render", side_effect=ImportError("Unavailable font backend")):
            result = self.operate(peek)
        self.assertEqual(marks[0]["status"], "partial")
        self.assertIsNone(marks[0]["stats"])
        self.assertEqual(result["measure"], "Optical density")
        self.assertEqual(result["status"], "partial")
        self.assertIn("Unavailable font backend", str(result["uncertainty"]))
        self.assertIsNone(result["figure"])
        self.assertFalse((self.out / "comparison.png").exists())
        self.assertFalse(desk.read(self.out / "numeric_check.json")["complete"])
        self.assertEqual(result["stats"][0]["n"], 5)

    def test_no_eligible_id_retains_ledger(self):
        self.case["pass_values"] = ["accepted"]
        desk.put(self.data / "case.json", self.case)
        result = self.operate()
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["n"], 0)
        self.assertEqual(result["statistics"], [])
        self.assertEqual(len(desk.read(self.out / "exclusions.json")), 9)
        self.assertEqual(desk.read(self.out / "numeric_check.json")["reason"], "No accepted IDs")
        self.assertFalse((self.out / "estimates.csv").exists())

    def test_corrupted_summary_withholds_release(self):
        def bug(job, incoming, stage):
            facts = station.analyze(job, incoming, stage)
            path = stage / "estimates.csv"
            path.write_bytes(path.read_bytes().replace(b"0.380", b"9.380"))
            return facts
        result = self.operate(bug)
        self.assertEqual(result["status"], "partial")
        self.assertIn("Table differs", str(result["uncertainty"]))
        self.assertEqual(set(desk.snapshot(self.out)), {"result.json"})

    def test_recheck_detects_an_input_change_even_when_numbers_agree(self):
        self.operate()
        desk.put(self.data / "task.md", "Review the OD600 endpoint by strain a second time.")
        with self.assertRaisesRegex(ValueError, "source_hashes"):
            audit.audit(self.case, self.data, self.out)

    def test_closed_contract_without_estimates_cannot_claim_numeric_agreement(self):
        self.case["output_contract"] = dict(additionalProperties=False, required=["cohort_size", "uncertainty"])
        desk.put(self.data / "case.json", self.case)
        result = self.operate()
        self.assertEqual(result["cohort_size"], 6)
        self.assertEqual(result["status"], "partial")
        self.assertIn("statistics", str(result["uncertainty"]))
        self.assertFalse(desk.read(self.out / "numeric_check.json")["complete"])

    def test_closed_contract_alias_and_unavailable_fields(self):
        fields = ["cohort_size", "stats", "uncertainty", "unknown"]
        self.case["output_contract"] = dict(additionalProperties=False, required=fields,
                                             properties={key: {} for key in fields})
        desk.put(self.data / "case.json", self.case)
        result = self.operate()
        self.assertTrue({"case_id", "cohort_size", "stats", "status", "uncertainty", "unknown",
                         "sources", "artifacts", "change_record", "contract_valid", "output_contract_check"} <= set(result))
        self.assertNotIn("statistics", result)
        self.assertIsNone(result.get("unknown"))
        self.assertIn("unknown", result["output_contract_check"]["needs_agent_mapping"])
        self.assertFalse(result["contract_valid"])
        self.assertEqual(result["stats"][0]["n"], 5)
        self.assertEqual(result["status"], "partial")

    def test_input_output_boundaries_and_case_integrity(self):
        self.options.plan = "other.json"
        desk.put(self.work / self.options.plan, {"case_id": "strain-X"})
        self.assertEqual(self.operate()["status"], "partial")
        self.options.plan = None
        desk.put(self.out / "report.md", "Exploratory note")
        refined = self.operate()
        self.assertEqual(refined["cohort_size"], 6)
        self.assertNotIn("Exploratory note", (self.out / "report.md").read_text(encoding="utf-8"))
        self.options.release = self.data / "derived"
        with self.assertRaisesRegex(ValueError, "Separate"):
            desk.transaction(self.options, station.analyze, audit.audit)

    def test_ledger_report_hydrates_from_independent_group_estimates(self):
        self.case["report_template"] = "Accepted {{n}}. F07 mean {{groups.F07.primary.mean}}."
        desk.put(self.data / "case.json", self.case)
        self.operate()
        report = self.out / "report.md"
        text = report.read_text(encoding="utf-8")
        self.assertIn("Accepted 6. F07 mean 0.380.", text)
        desk.put(report, text.replace("F07 mean 0.380", "F07 mean 0.381"))
        with self.assertRaisesRegex(ValueError, "Report metrics differ"):
            audit.audit(self.case, self.data, self.out)

    def test_independent_fraction_check_at_boundaries(self):
        rng = random.Random(600)
        for places in range(7):
            for n in (1, 2, 3, 4, 5, 9, 18):
                records = [dict(id=f"F07-{k}", group="F07", value=str(rng.randint(-9000, 9000)) + "e-4")
                           for k in range(n)]
                primary = summarize(records, places)
                independent, flags = audit.recalculate(records, places)
                self.assertEqual(primary["rows"], independent)
                self.assertEqual(primary["flags"], flags)
        self.assertEqual(audit.decimal_text(Fraction(25, 4), 0, root=True), "2")
        self.assertEqual(audit.decimal_text(Fraction(49, 4), 0, root=True), "4")
        self.assertEqual(audit.decimal_text(Fraction(-1, 2000), 3), "0.000")


    def test_five_checkpoints_replay_and_tampering(self):
        state = self.operate()
        files = state["checkpoints"]
        self.assertEqual(len(files), 5)
        self.assertEqual(state["replay_sha256"], desk.checksum(self.out / files[-1]))
        previous = None
        for index, leaf in enumerate(files, 1):
            path = self.out / leaf
            checkpoint = desk.read(path)
            self.assertEqual(checkpoint["step"], index)
            self.assertEqual(checkpoint["previous"], previous)
            self.assertEqual(checkpoint["payload_sha256"], desk.canonical_hash(checkpoint["payload"]))
            with self.assertRaises(FileExistsError):
                desk.checkpoint(self.out, index, checkpoint["payload"])
            previous = desk.checksum(path)
        changed = self.out / files[1]
        saved = desk.read(changed)
        saved["payload"]["accepted"][0]["value"] = "99"
        desk.put(changed, saved)
        with self.assertRaisesRegex(ValueError, "Checkpoint changed"):
            audit.audit(self.case, self.data, self.out)

    def test_bom_chinese_headers_readonly_and_zero_variance(self):
        import json
        self.case.pop("database")
        self.case.pop("table")
        self.case.update(columns={"id": "\u6279\u6b21 ID", "group": "\u83cc\u682a", "value": "\u8bfb\u6570 OD600"})
        (self.data / "case.json").write_bytes(json.dumps(self.case, ensure_ascii=False).encode("utf-16"))
        (self.data / "task.md").write_bytes("\u6838\u5bf9 OD600\u3002".encode("utf-16"))
        rows = ["\u6279\u6b21 ID,\u83cc\u682a,\u8bfb\u6570 OD600"] + [f"{i:05},F07,0.500" for i in range(1001)]
        self.sheet.write_bytes("\n".join(rows).encode("utf-16"))
        self.sheet.chmod(0o444)
        try:
            result = self.operate()
        finally:
            self.sheet.chmod(0o644)
        self.assertEqual(result["n"], 1001)
        self.assertEqual(result["statistics"][0]["sd"], "0.000")
        self.assertEqual(result["statistics"][1]["n"], 1001)
        self.assertEqual(desk.read(self.out / "run_ledger.json")["accepted"][0]["id"], "00000")

    def test_replay_is_deterministic_for_same_source_and_plan(self):
        first = self.operate()
        self.options.release = self.out = self.out.with_name("repeat")
        second = self.operate()
        self.assertEqual(first["replay_sha256"], second["replay_sha256"])
        self.assertEqual(first["statistics"], second["statistics"])


class OutputChecks(unittest.TestCase):
    def test_presence_tracks_real_files_and_does_not_override_review(self):
        case = {"case_id": "F07", "output_contract": {"required": ["all_present", "record"],
                "required_files": [{"path": "/app/output/assay/result.csv"}, "result.json"]}}
        facts = {"table": "assay/result.csv"}
        aliases = {"record": "table"}
        pending = desk.delivery_result(case, {}, ["Inspecting"], aliases)
        self.assertFalse(pending["all_present"])
        with scratch_directory() as root:
            path = root / "assay" / "result.csv"
            path.parent.mkdir()
            for empty in (False, True):
                if empty:
                    path.touch()
                state = desk.delivery_result(case, facts, [], aliases, root)
                self.assertEqual(state["status"], "partial")
                self.assertFalse(state["all_present"])
                self.assertEqual(state["missing_files"], ["assay/result.csv"])
            path.write_bytes(b"strain,titer\nF07,0\n")
            state = desk.delivery_result(case, facts, [], aliases, root)
            self.assertTrue(state["all_present"])
            self.assertEqual(state["status"], "completed")
            review = desk.delivery_result(case, facts, ["Review OD600"], aliases, root)
            self.assertTrue(review["all_present"])
            self.assertEqual(review["status"], "partial")

    def test_closed_schema_rejects_escape_and_missing_fields(self):
        with scratch_directory() as root:
            (root / "counts.csv").write_bytes(b"strain,OD600\nF07,0.6\n")
            spec = {"required": ["all_present", "report"], "additionalProperties": False,
                    "expected_files": ["../counts.csv"]}
            case = {"case_id": "F08", "output_contract": spec}
            facts = {"report": "counts.csv"}
            state = desk.delivery_result(case, facts, [], {}, root)
            self.assertFalse(state["all_present"])
            self.assertTrue({"report", "status", "case_id", "all_present"} <= set(state))
            self.assertEqual(state["status"], "partial")
            spec["expected_files"] = ["counts.csv"]
            spec["required"].append("unknown")
            self.assertFalse(desk.delivery_result(case, facts, [], {}, root)["all_present"])

    def test_named_artifacts_and_optional_schema_fields(self):
        with scratch_directory() as root:
            (root / "strain.csv").write_bytes(b"strain,titer\nF07,0\n")
            contract = {"required": ["all_present", "n"], "properties": {"optional": {"type": "string"}},
                        "files": [{"filename": "strain.csv"}, {"path": "fit.svg", "required": False}]}
            case = {"case_id": "F07", "output_contract": contract}
            good = desk.delivery_result(case, {"n": 1}, [], {}, root)
            self.assertEqual(good["status"], "completed")
            self.assertTrue(good["all_present"])
            contract["required_artifacts"] = {"plot": "fit.svg"}
            bad = desk.delivery_result(case, {"n": 1}, [], {}, root)
            self.assertFalse(bad["all_present"])
            self.assertEqual(bad["missing_files"], ["fit.svg"])

    def test_bad_contract_data_never_confirms_an_empty_delivery(self):
        for malformed in (None, 8, {"required": [None]}, {"properties": None}):
            case = {"case_id": "F08", "output_contract": malformed}
            with scratch_directory() as root:
                state = desk.delivery_result(case, {"n": 0}, [], {}, root)
                self.assertFalse(state["all_present"])
                self.assertEqual(state["status"], "partial")


if __name__ == "__main__":
    unittest.main()
