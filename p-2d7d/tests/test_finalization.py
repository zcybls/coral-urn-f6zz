import sys; sys.dont_write_bytecode = True

import argparse
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
try:
    import cross_check_stats as checker
    import study_files as files
    import test_contrasts as study
finally:
    sys.path.pop(0)


class Finalization(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.gettempdir()).resolve() / ("study-" + secrets.token_hex(6))
        root.mkdir()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        self.raw, self.work, self.out = (root / name for name in ("input", "work", "output"))
        self.raw.mkdir()
        self.work.mkdir()
        self.opts = argparse.Namespace(inbox=self.raw, bench=self.work, release=self.out, plan=None,
                                       finalize=None, finalize_values=None)
        self.job = dict(case_id="batch-42", output_contract=dict(allowed_files=[], required=["report"]))
        files.publish(self.raw / "task.md", "Review the recorded batch measurements.")
        files.publish(self.raw / "tank.csv", "strain,titer,hours\n" + "\n".join(
            f"{i % 2 + 1},{1.3 + i * 0.31 + (i % 3) / 7:.4f},{i + 1}" for i in range(14)))
        files.publish(self.work / "study.json", dict(source="tank.csv", analyses=[
            dict(analysis_id="time", method="pearson", x="hours", y="titer")]))

    def execute(self, expected, worker=study.study, recheck=study.verify):
        files.publish(self.raw / "case.json", self.job)
        messages = StringIO()
        with redirect_stderr(messages):
            code = files.transact(self.opts, worker, recheck)
        self.assertEqual(code, expected, messages.getvalue())
        return files.parse(self.out / "result.json")

    def overlay(self, values, expected):
        self.opts.plan = None
        self.opts.finalize_values = "contract_values.json"
        files.publish(self.work / self.opts.finalize_values, values)
        trap = Mock(side_effect=AssertionError("Standalone finalization must reuse the saved evidence"))
        result = self.execute(expected, trap, trap)
        trap.assert_not_called()
        return result

    def test_exploratory_to_prespecified_rerun_replaces_only_the_old_artifacts(self):
        draft = self.execute(0)
        self.assertTrue(draft["exploratory"])
        self.assertIn("column_review.json", draft["files"])
        self.opts.plan = "study.json"
        result = self.execute(0)
        self.assertEqual(result["method"], "pearson")
        self.assertFalse((self.out / "column_review.json").exists())
        self.assertEqual(set(files.inventory(self.out)), set(result["files"]) | {"result.json"})
        self.assertIn("time", checker.review_case(self.opts))
        self.assertEqual(self.execute(0)["findings"], result["findings"])

    def test_open_contract_partial_then_typed_values_without_refitting(self):
        required = ["fields", "artifacts", "report", "n_rows", "key_findings", "report_path", "sources",
                    "batch_count", "interpretation_text", "decision", "zero_count", "status", "uncertainty"]
        self.job["output_contract"]["required"] = required
        self.opts.plan = "study.json"
        draft = self.execute(2)
        self.assertFalse(draft["contract_valid"])
        self.assertEqual(draft["output_contract_check"]["needs_agent_mapping"],
                         ["batch_count", "decision", "fields", "interpretation_text", "zero_count"])
        self.assertEqual(draft["n_rows"], 14)
        self.assertEqual(draft["key_findings"], draft["findings"])
        self.assertEqual(draft["sources"], files.inventory(self.raw))
        self.assertEqual(draft["report_path"], "report.md")
        self.assertEqual(draft["files"], draft["artifacts"])
        before = files.inventory(self.out)
        values = dict(case_id="batch-42", fields=["strain", "titer"], batch_count=draft["n"],
                      interpretation_text="Measured association", zero_count=0,
                      decision=dict(review=True, estimates=[1.75, -0.5]), status="completed")
        result = self.overlay(values, 0)
        self.assertTrue(result["contract_valid"])
        self.assertEqual(result["output_contract_check"]["needs_agent_mapping"], [])
        self.assertEqual(result["batch_count"], 14)
        for name in ("fields", "interpretation_text", "decision", "zero_count"):
            self.assertEqual(result[name], values[name])
        after = files.inventory(self.out)
        self.assertEqual([key for key in before if before[key] != after[key]], ["result.json"])
        self.assertFalse((self.work / "evidence").exists())
        job = files.saved_job(self.job, self.out)
        files.verify_canonical(job, self.raw, self.out)
        self.assertIn("time", checker.review_case(self.opts))
        result["decision"]["review"] = False
        files.publish(self.out / "result.json", result)
        with self.assertRaisesRegex(ValueError, "output_contract_check"):
            files.verify_canonical(job, self.raw, self.out)

    def test_reject_identifier_mismatch_incomplete_claim_and_canonical_replacement(self):
        self.job["output_contract"]["required"] += ["custom", "n"]
        self.execute(2)
        before = files.inventory(self.out)
        for values in (dict(case_id="other", custom=0), dict(status="completed"), dict(custom=None),
                       dict(n=0, custom="partial"), dict(unknown=1)):
            with self.subTest(values=values):
                self.overlay(values, 2)
                self.assertEqual(files.inventory(self.out), before)
        files.publish(self.out / "report.md", "Corrupt report")
        self.overlay(dict(custom=12), 2)
        self.assertEqual(files.hashed(self.out / "result.json"), before["result.json"])

    def test_combined_plan_bindings_and_concrete_values_with_restricted_release(self):
        self.job["output_contract"] = dict(allowed_files=["report.md", "result.json"],
                                           required=["batch_count", "reading", "effect_size", "caption", "symbol"])
        self.opts.plan = "study.json"
        self.opts.finalize, self.opts.finalize_values = "keys.json", "values.json"
        files.publish(self.work / "keys.json", {"batch_count": "n", "caption": "Observed batches"})
        files.publish(self.work / "values.json", {"reading": [3.5, 6.25], "symbol": "n"})
        result = self.execute(0)
        self.assertEqual(result["batch_count"], 14)
        self.assertEqual(result["caption"], "Observed batches")
        self.assertEqual(result["symbol"], "n")
        self.assertEqual(result["effect_size"], result["analyses"]["time"]["primary"]["effect_size"])
        self.assertEqual(set(files.inventory(self.out)), {"report.md", "result.json"})
        private = files.inventory(self.work / "evidence")
        self.assertIn("analysis_evidence.json", private)
        self.opts.finalize = None
        self.assertEqual(self.overlay({"reading": {"average": 3.9}}, 0)["reading"], {"average": 3.9})
        self.assertEqual(files.inventory(self.work / "evidence"), private)
        self.assertIn("time", checker.review_case(self.opts))

    def test_closed_schema_respects_bindings_and_rejects_incomplete_claims(self):
        required = ["case_id", "status", "report", "fields", "artifacts", "decision", "batch_count"]
        self.job["output_contract"] = dict(required=required, additionalProperties=False)
        self.job["result_keys"] = dict(batch_count="n")
        draft = self.execute(2)
        self.assertEqual(set(draft), set(required))
        self.assertEqual(draft["batch_count"], 14)
        before = files.inventory(self.out)
        self.overlay(dict(case_id="batch-42", status="completed", decision="review"), 2)
        self.overlay(dict(case_id="batch-42", fields=["titer"], decision="review", batch_count=17), 2)
        self.assertEqual(files.inventory(self.out), before)
        result = self.overlay(dict(case_id="batch-42", status="completed", fields=["titer"],
                                   decision={"estimate": 3.2, "units": "g/L"}), 0)
        self.assertEqual(set(result), set(required))
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["decision"]["units"], "g/L")
        self.assertTrue(checker.review_case(self.opts))

    def test_legacy_wrapped_alias_requires_a_canonical_source(self):
        self.job["output_contract"]["required"].append("batch_count")
        self.opts.finalize = "keys.json"
        files.publish(self.work / "keys.json", {"result_keys": {"batch_count": "n"}})
        self.assertEqual(self.execute(0)["batch_count"], 14)
        before = files.inventory(self.out)
        files.publish(self.work / "keys.json", {"result_keys": {"batch_count": "absent"}})
        self.execute(2)
        self.assertEqual(files.inventory(self.out), before)

    def test_failed_staging_and_foreign_files_preserve_the_last_good_release(self):
        self.execute(0)
        original = files.inventory(self.out)
        self.opts.plan = "study.json"
        self.execute(2, recheck=Mock(side_effect=ValueError("Injected verification failure")))
        self.assertEqual(files.inventory(self.out), original)
        files.publish(self.out / "foreign.txt", "Keep this separate")
        with self.assertRaisesRegex(ValueError, "empty release"):
            self.execute(2)
        self.assertEqual((self.out / "foreign.txt").read_text().strip(), "Keep this separate")

    def test_receipt_commit_failure_rolls_back_all_published_files(self):
        self.execute(0)
        original = files.inventory(self.out)
        self.opts.plan = "study.json"
        replace = Path.replace

        def fail_receipt(source, target):
            if target == self.out / "result.json" and source.parent.name == "new":
                raise PermissionError("Injected write failure")
            return replace(source, target)

        with patch.object(Path, "replace", fail_receipt):
            self.execute(2)
        self.assertEqual(files.inventory(self.out), original)
        self.assertFalse(any(p.name.startswith(".study-") for p in self.out.rglob("*")))

    def test_standard_fields_have_direct_evidence_and_cannot_be_fabricated(self):
        facts = dict(n=20, row_quality="row_quality.csv", assumptions={"row_independence": "unverified"},
                     variables=["batch", "titer"], cleaned_data="cleaned.csv", files=["report.md"],
                     report="report.md", source_hashes={"tank.csv": "digest"}, findings={"n": 20},
                     analyses={"time": {"primary": {"effect_size": 0.53, "p": 0.1, "ci": [-0.1, 1.2]}}})
        fields = ["n_rows", "variables", "key_findings", "assumptions", "cleaned_data", "report_path",
                  "p_value", "effect_size", "confidence_interval", "sources", "change_record", "artifacts"]
        self.job["output_contract"]["required"] = fields
        files.standard_facts(self.job, facts)
        self.assertTrue(set(fields) <= set(facts))
        self.assertEqual(facts["p_value"], 0.1)
        self.assertEqual(facts["confidence_interval"], [-0.1, 1.2])
        self.assertEqual(facts["change_record"], "row_quality.csv")
        self.assertEqual(facts["effect_size"], 0.53)

    def test_standalone_finalize_preserves_prespecified_plan_without_refitting(self):
        self.job["output_contract"]["required"] = ["report", "batch_count", "note"]
        self.opts.plan = "study.json"
        draft = self.execute(2)
        self.assertEqual(draft["method"], "pearson")
        self.assertEqual(draft["output_contract_check"]["needs_agent_mapping"], ["batch_count", "note"])
        self.opts.plan = None
        self.opts.finalize = "keys.json"
        files.publish(self.work / "keys.json", {"batch_count": "n", "note": "Prespecified run"})
        trap = Mock(side_effect=AssertionError("Standalone --finalize must reuse saved canonical evidence"))
        result = self.execute(0, trap, trap)
        trap.assert_not_called()
        self.assertEqual(result["method"], "pearson")
        self.assertEqual(result["batch_count"], 14)
        self.assertEqual(result["note"], "Prespecified run")
        self.assertTrue(result["contract_valid"])
        self.assertIn("time", checker.review_case(self.opts))

    def test_cross_check_cli_accepts_finalize_values_flag(self):
        self.job["output_contract"]["required"] = ["report", "batch_count"]
        self.opts.plan = "study.json"
        self.execute(2)
        self.overlay({"case_id": "batch-42", "batch_count": 14, "status": "completed"}, 0)
        cmd = [sys.executable, "-B", str(SCRIPTS / "cross_check_stats.py"),
               "--inbox", str(self.raw), "--bench", str(self.work), "--release", str(self.out),
               "--plan", "study.json", "--finalize-values", "contract_values.json"]
        run = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn("time", run.stdout)
