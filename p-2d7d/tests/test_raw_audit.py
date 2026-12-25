import sys; sys.dont_write_bytecode = True

import argparse
from contextlib import redirect_stderr
import io
import json
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
try:
    import test_contrasts as study
    import study_files as files
    import cross_check_stats as checker
except ImportError:
    raise
finally:
    sys.path.pop(0)
try:
    from scipy.stats.contingency import odds_ratio
except ImportError:
    odds_ratio = None


class StatisticalAudit(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        base = Path(folder.name).resolve()
        self.raw, self.work, self.out = (base / p for p in ("observations", "work", "release"))
        self.raw.mkdir()
        self.opts = argparse.Namespace(inbox=self.raw, bench=self.work, release=self.out, plan=None)
        self.job = dict(source="fermentation.csv", case_id="008-\u5b9e\u9a8c",
                        design=dict(mode="groups", outcome="titer g/L", group="\u83cc\u682a\u7f16\u53f7",
                                    levels=["01", "02"], independent=True, alpha=0.05),
                        semantics={"titer g/L": dict(role="quantitative", confirmed=True, meaning="\u53d1\u9175\u6ef4\u5ea6"),
                                   "\u83cc\u682a\u7f16\u53f7": dict(role="category", confirmed=True, meaning="\u83cc\u682a\u4ee3\u7801")})
        self.data = self.raw / self.job["source"]
        self.header = "\u83cc\u682a\u7f16\u53f7,titer g/L,\u5bb9\u5668\u53f7\n"
        self.observations = "01,1.0,F01\n01,1.2,F02\n01,1.3,F03\n01,1.5,F04\n01,8.0,F05\n"
        self.observations += "02,2.4,F06\n02,2.8,F07\n02,2.1,F08\n02,2.3,F09\n02,2.2,F10\n"
        self.data.write_bytes((self.header + self.observations).encode("utf-16"))
        files.publish(self.raw / "task.md", "Compare observed titers and report both declared analyses.")

    def execute(self):
        files.publish(self.raw / "case.json", self.job)
        original = files.inventory(self.raw)
        with redirect_stderr(io.StringIO()):
            code = files.transact(self.opts, study.study, study.verify)
        result = files.parse(self.out / "result.json")
        self.assertEqual(code, 0 if result["status"] == "completed" else 2)
        self.assertEqual(original, files.inventory(self.raw))
        return result

    def test_raw_audits_written_even_when_a_measurement_blocks_inference(self):
        self.data.write_bytes((self.header + self.observations + "01,ND,F11\n03,2,F12\n02,2.2,F10\n").encode("utf-16"))
        self.job["record_key"] = "\u5bb9\u5668\u53f7"
        with patch.object(study, "execute_design") as fit:
            record = self.execute()
        fit.assert_not_called()
        self.assertEqual(record["status"], "partial")
        self.assertEqual(files.parse(self.out / "duplicates.json")[0]["first_row"], 10)
        self.assertEqual(files.parse(self.out / "missing.json")[0]["raw"], "ND")
        self.assertEqual(files.parse(self.out / "outliers.json")[0]["row"], 5)
        self.assertEqual(files.parse(self.out / "mismatches.json")[0]["reason"], "unknown_level")
        self.assertFalse((self.out / "inference.json").exists())

    def test_utf16_unusual_columns_and_replication_of_saved_intervals(self):
        self.data.chmod(stat.S_IREAD)
        self.addCleanup(self.data.chmod, stat.S_IWRITE | stat.S_IREAD)
        result = self.execute()
        self.assertTrue(result["confirmed"], result)
        if odds_ratio is None:
            self.assertEqual(result["status"], "partial")
            self.assertTrue((self.out / "descriptive.json").is_file())
            return
        details = result["findings"]
        self.assertEqual(details["diagnostic_route"], "rank_first")
        self.assertLessEqual(details["eta_squared_ci"][0], details["eta_squared_ci"][1])
        pair = details["pairs"][0]
        self.assertLess(pair["hedges_g_ci"][0], pair["hedges_g"])
        self.assertGreater(pair["hedges_g_ci"][1], pair["hedges_g"])
        self.assertIn("| Group | N | Mean | Mean CI |", (self.out / "interpretation.md").read_text(encoding="utf-8"))
        with patch.object(study, "execute_design", side_effect=AssertionError("No primary re-fit")):
            self.assertIn("hedges_g_ci", checker.review_case(self.opts))
        for field in ("eta_squared_ci", "hedges_g_ci", "mean_ci"):
            saved = files.parse(self.out / "inference.json")
            target = (saved if field == "eta_squared_ci" else saved["pairs"][0]
                      if field == "hedges_g_ci" else saved["summaries"]["01"])
            target[field][0] += 0.01
            files.publish(self.out / "inference.json", saved)
            with self.assertRaises(ValueError, msg=field):
                checker.recompute(self.job, self.raw, self.out)
            files.publish(self.out / "inference.json", details)

    def test_standalone_checker_reopens_the_original_source(self):
        result = self.execute()
        args = [sys.executable, "-B"] + (["-S"] if sys.flags.no_site else [])
        args += [str(SCRIPTS / "cross_check_stats.py"), "--inbox", str(self.raw), "--release", str(self.out)]
        first = subprocess.run(args, capture_output=True, timeout=30)
        if odds_ratio is None:
            self.assertEqual(first.returncode, 2)
            self.assertEqual(result["status"], "partial")
            return
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn("eta_squared", json.loads(first.stdout)["verified"])
        self.data.write_bytes((self.header + self.observations.replace("1.2,", "3.7,")).encode("utf-16"))
        changed = subprocess.run(args, capture_output=True, timeout=30)
        self.assertEqual(changed.returncode, 2)
        self.assertIn(b"Source files changed", changed.stderr)

    def test_zero_variance_and_missing_runtime_retain_a_descriptive_report(self):
        self.data.write_bytes((self.header + "01,0,F01\n01,0,F02\n02,1,F03\n02,1,F04\n").encode())
        record = self.execute()
        self.assertEqual(record["status"], "partial")
        self.assertFalse((self.out / "inference.json").exists())
        self.assertTrue(all(row["zero_variance"] for row in files.parse(self.out / "descriptive.json")["vectors"]))
        self.assertIn("zero variance", (self.out / "interpretation.md").read_text(encoding="utf-8"))

    def test_raw_audit_scales_to_thousand_row_three_level_input(self):
        self.job["design"]["levels"].append("03")
        records = "".join(f"{i % 3 + 1:02},{i % 113 / 100:.2f},F{i:04}\n" for i in range(1200))
        self.data.write_bytes((self.header + records).encode("utf-8-sig"))
        profile, data = study.screen(self.job, self.raw)
        self.assertEqual(profile["n"], 1200)
        self.assertEqual([len(row) for row in data["groups"].values()], [400] * 3)
        self.assertTrue(profile["columns"]["\u83cc\u682a\u7f16\u53f7"]["ambiguous_integer"])
        self.assertEqual(profile["audits"]["duplicates"], [])


if __name__ == "__main__":
    unittest.main()
