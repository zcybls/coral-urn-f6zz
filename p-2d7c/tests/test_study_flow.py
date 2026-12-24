import sys; sys.dont_write_bytecode = True

import argparse
import contextlib
import copy
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
try:
    import study_files as files
    import test_contrasts as study
except ImportError:
    raise
finally:
    sys.path.pop(0)
try:
    from scipy.stats.contingency import odds_ratio
    from matplotlib.backends.backend_agg import FigureCanvasAgg
except ImportError:
    FigureCanvasAgg = None


class StudyFlow(unittest.TestCase):
    def setUp(self):
        run = tempfile.TemporaryDirectory()
        self.addCleanup(run.cleanup)
        self.root = Path(run.name).resolve()
        self.input, self.bench, self.out = [self.root / k for k in ("materials", "bench", "output")]
        self.input.mkdir()
        self.bench.mkdir()
        self.options = argparse.Namespace(inbox=self.input, release=self.out, bench=self.bench, plan=None)
        files.publish(self.input / "task.md", "Summarize the recorded assay measurements.")
        files.publish(self.input / "assay.csv", "strain,titer,hours,detected\n" + "\n".join(
            f"{k % 3 + 1},{(k * 13 % 23) / 37 + k / 2:.3f},{k + 1},{int(k % 5 > 2)}" for k in range(21)))
        semantics = {name: dict(confirmed=True, meaning=meaning, role=role) for name, role, meaning in [
            ("strain", "category", "Strain label"), ("titer", "quantitative", "Titer in g/L"),
            ("hours", "quantitative", "Elapsed time in hours"), ("detected", "binary", "Detection flag")]}
        self.design = dict(mode="groups", outcome="titer", independent=True, alpha=0.05,
                           group="strain", levels=["2", "1", "3"])
        self.job = dict(case_id="00-F7", source="assay.csv", design=self.design, semantics=semantics,
                        output_contract=dict(required=["review", "analysis", "checks"],
                                             expected_files=["diagnostics.svg", "interpretation.md"]),
                        result_keys=dict(review="gate", checks="verification"))

    def perform(self, worker=study.study):
        files.publish(self.input / "case.json", self.job)
        original = files.inventory(self.input)
        with contextlib.redirect_stderr(io.StringIO()):
            code = files.transact(self.options, worker, study.verify)
        result = files.parse(self.out / "result.json")
        self.assertEqual(0 if result["status"] == "completed" else 2, code)
        self.assertEqual(result["case_id"], "00-F7")
        self.assertEqual(original, files.inventory(self.input))
        return result

    def require_analysis(self, result):
        if FigureCanvasAgg is None:
            self.assertEqual(result["status"], "partial")
            self.assertTrue(result["uncertainty"])
            self.assertFalse((self.out / "diagnostics.svg").exists())
            return False
        self.assertEqual(result["status"], "completed", result)
        self.assertEqual(result["findings"], files.parse(self.out / "inference.json"))
        self.assertTrue(files.parse(self.out / "recalculation.json")["verified"])
        audit = files.parse(self.out / "geometry.json")
        self.assertGreater(audit["attempts"][audit["chosen"]]["measured_labels"], 5)
        self.assertFalse(audit["issues"])
        return True

    def test_all_pairs_and_diagnostic_sheet(self):
        result = self.perform()
        if not self.require_analysis(result):
            return
        findings = result["findings"]
        self.assertEqual(len(findings["pairs"]), 3)
        self.assertEqual(findings["pairs"][0]["a"], "2")
        self.assertEqual(findings["rank_test"]["method"], "Kruskal-Wallis")
        report = (self.out / "interpretation.md").read_text(encoding="utf-8")
        for phrase in ("Holm interval", "Kruskal-Wallis", "Brown-Forsythe", "do not establish causation"):
            self.assertIn(phrase, report)
        self.assertIn(b"Normal quantile check", (self.out / "diagnostics.svg").read_bytes())

    def test_confirmed_numeric_regression(self):
        self.job["design"] = dict(mode="regression", outcome="titer", predictors=["hours"],
                                  independent=True, alpha=0.10)
        result = self.perform()
        if self.require_analysis(result):
            self.assertEqual(len(result["findings"]["cooks_d"]), 21)
            self.assertEqual(result["findings"]["alpha"], 0.10)
            self.assertIn("reset2", files.parse(self.out / "recalculation.json")["verified"])
            self.assertIn(b"Residual pattern", (self.out / "diagnostics.svg").read_bytes())

    def test_two_by_two_with_zero_cell_and_exact_inversion(self):
        files.publish(self.input / "assay.csv", "strain,detected\n" +
                      "2,0\n" * 8 + "1,1\n" * 6 + "1,0\n" * 4)
        self.design.update(mode="binary", outcome="detected", event="1", levels=["1", "2"])
        result = self.perform()
        if self.require_analysis(result):
            stats = result["findings"]
            self.assertEqual(stats["odds_ratio_status"], "infinite")
            self.assertEqual(stats["table"], [[6, 4], [0, 8]])
            self.assertAlmostEqual(stats["risk_difference"], 0.6)
            stats["fisher_p"] = 0.5
            with self.assertRaisesRegex(ValueError, "Fisher"):
                study.check_numbers("binary", {"table": stats["table"]}, 0.05, stats)

    def test_unconfirmed_predictor_cannot_reach_a_fit(self):
        self.job["design"] = dict(mode="regression", outcome="titer", predictors=["strain"],
                                  independent=True, alpha=0.05)
        self.job["semantics"]["strain"] = dict(confirmed=True, meaning="Strain ID",
                                               role="quantitative", numeric_basis="Integers")
        with patch.object(study, "execute_design") as attempt:
            result = self.perform()
        attempt.assert_not_called()
        self.assertFalse(result["confirmed"])
        self.assertIsNone(result["analysis"])
        self.assertIn("category codes", str(result["uncertainty"]))
        self.assertEqual(set(files.inventory(self.out)), {"column_review.json", "result.json",
                                                           "missing.json", "duplicates.json", "outliers.json", "mismatches.json"})

    def test_no_outcome_driven_method_selection(self):
        self.job["select_by_p"] = True
        result = self.perform()
        self.assertIn("fixed methods", str(result["uncertainty"]))
        self.assertNotIn("inference.json", result["files"])
        for bad in (dict(alpha=0), dict(independent=False), dict(primary="smallest_p")):
            with self.assertRaises(ValueError):
                study.predeclare(dict(design=dict(self.design, **bad)))

    def test_partial_receipt_precedes_inference_and_missing_runtime(self):
        initial = []
        self.options.plan = "confirmed.json"
        files.publish(self.bench / self.options.plan, {"semantics": self.job.pop("semantics")})

        def inspect(job, source, work, stage):
            initial.append(files.parse(self.out / "result.json"))
            return study.study(job, source, work, stage)
        with patch.object(study, "execute_design", side_effect=ImportError("No SciPy")):
            result = self.perform(inspect)
        self.assertEqual(initial[0]["status"], "partial")
        self.assertIsNone(initial[0]["checks"])
        self.assertTrue(result["confirmed"])
        self.assertIn("No SciPy", str(result["uncertainty"]))
        self.assertTrue((self.out / "analysis_plan.json").exists())
        self.assertIsNone(result["analysis"])

    def test_missing_renderer_cannot_certify_an_svg(self):
        with patch.object(study, "illustrate", side_effect=ImportError("No plotting backend")):
            result = self.perform()
        self.assertEqual(result["status"], "partial")
        self.assertFalse((self.out / "diagnostics.svg").exists())
        if FigureCanvasAgg is not None:
            self.assertIn("No plotting backend", str(result["uncertainty"]))
            self.assertTrue((self.out / "inference.json").exists())

    def test_recomputation_detects_changed_rank_effect_and_holm_interval(self):
        result = self.perform()
        if not self.require_analysis(result):
            return
        _, data = study.screen(self.job, self.input)
        for field in ("rank", "holm", "effect", "anova"):
            corrupt = copy.deepcopy(result["findings"])
            if field == "rank":
                corrupt["rank_test"]["statistic"] += 0.1
            elif field == "holm":
                corrupt["pairs"][0]["holm_ci"][1] += 1
            elif field == "effect":
                corrupt["pairs"][1]["hedges_g"] += 0.5
            else:
                corrupt["parametric"]["p"] += 0.2
            with self.assertRaises(ValueError):
                study.check_numbers("groups", data, 0.05, corrupt)

    def test_saved_report_and_svg_cannot_be_substituted(self):
        result = self.perform()
        if not self.require_analysis(result):
            return
        for name in ("interpretation.md", "diagnostics.svg", "inference.json", "analysis_plan.json"):
            path = self.out / name
            before = path.read_bytes()
            path.write_bytes(b"{}")
            with self.assertRaises(ValueError):
                study.verify(self.job, self.input, self.out)
            path.write_bytes(before)

    def test_tied_two_group_ranks_and_unequal_variance(self):
        self.design.update(levels=["1", "2"])
        files.publish(self.input / "assay.csv", "strain,titer\n1,2\n1,3\n1,3\n1,4\n2,3\n2,7\n2,8\n2,10\n")
        result = self.perform()
        if self.require_analysis(result):
            self.assertEqual(result["findings"]["parametric"]["method"], "Welch t")
            self.assertEqual(result["findings"]["rank_test"]["method"], "Mann-Whitney U")

    def test_unreadable_geometry_stays_partial_after_bounded_retry(self):
        names = ["Fermentation batch " + str(i) + " A" * 80 for i in (1, 2)]
        self.design.update(levels=names)
        files.publish(self.input / "assay.csv", "strain,titer\n" + "\n".join(
            f"{name},{x}" for name in names for x in (0.4, 0.5, 0.8, 0.3)))
        result = self.perform()
        self.assertEqual(result["status"], "partial")
        if FigureCanvasAgg is not None:
            geometry = files.parse(self.out / "geometry.json")
            self.assertEqual(len(geometry["attempts"]), 2)
            self.assertTrue(geometry["issues"])
            self.assertEqual(len(geometry["issues"]), min(len(t["issues"]) for t in geometry["attempts"]))
        else:
            self.assertTrue(result["uncertainty"])


class OutputChecks(unittest.TestCase):
    def test_presence_tracks_real_files_and_does_not_override_review(self):
        case = {"case_id": "F07", "output_contract": {"required": ["all_present", "record"],
                "required_files": [{"path": "/app/output/assay/result.csv"}, "result.json"]}}
        facts = {"table": "assay/result.csv"}
        aliases = {"record": "table"}
        pending = files.delivery_result(case, {}, ["Inspecting"], aliases)
        self.assertFalse(pending["all_present"])
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            path = root / "assay" / "result.csv"
            path.parent.mkdir()
            for empty in (False, True):
                if empty:
                    path.touch()
                state = files.delivery_result(case, facts, [], aliases, root)
                self.assertEqual(state["status"], "partial")
                self.assertFalse(state["all_present"])
                self.assertEqual(state["missing_files"], ["assay/result.csv"])
            path.write_bytes(b"strain,titer\nF07,0\n")
            state = files.delivery_result(case, facts, [], aliases, root)
            self.assertTrue(state["all_present"])
            self.assertEqual(state["status"], "completed")
            review = files.delivery_result(case, facts, ["Review OD600"], aliases, root)
            self.assertTrue(review["all_present"])
            self.assertEqual(review["status"], "partial")

    def test_closed_schema_rejects_escape_and_missing_fields(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            (root / "counts.csv").write_bytes(b"strain,OD600\nF07,0.6\n")
            spec = {"required": ["all_present", "report"], "additionalProperties": False,
                    "expected_files": ["../counts.csv"]}
            case = {"case_id": "F08", "output_contract": spec}
            facts = {"report": "counts.csv"}
            state = files.delivery_result(case, facts, [], {}, root)
            self.assertFalse(state["all_present"])
            self.assertEqual(set(state), {"report", "status", "case_id", "all_present"})
            spec["expected_files"] = ["counts.csv"]
            spec["required"].append("unknown")
            self.assertFalse(files.delivery_result(case, facts, [], {}, root)["all_present"])

    def test_named_artifacts_and_optional_schema_fields(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            (root / "strain.csv").write_bytes(b"strain,titer\nF07,0\n")
            contract = {"required": ["all_present", "n"], "properties": {"optional": {"type": "string"}},
                        "files": [{"filename": "strain.csv"}, {"path": "fit.svg", "required": False}]}
            case = {"case_id": "F07", "output_contract": contract}
            good = files.delivery_result(case, {"n": 1}, [], {}, root)
            self.assertEqual(good["status"], "completed")
            self.assertTrue(good["all_present"])
            contract["required_artifacts"] = {"plot": "fit.svg"}
            bad = files.delivery_result(case, {"n": 1}, [], {}, root)
            self.assertFalse(bad["all_present"])
            self.assertEqual(bad["missing_files"], ["fit.svg"])

    def test_bad_contract_data_never_confirms_an_empty_delivery(self):
        for malformed in (None, 8, {"required": [None]}, {"properties": None}):
            case = {"case_id": "F08", "output_contract": malformed}
            with tempfile.TemporaryDirectory() as name:
                state = files.delivery_result(case, {"n": 0}, [], {}, Path(name))
                self.assertFalse(state["all_present"])
                self.assertEqual(state["status"], "partial")


if __name__ == "__main__":
    unittest.main()
