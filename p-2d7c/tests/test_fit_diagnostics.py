import sys; sys.dont_write_bytecode = True

import copy
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
try:
    import cohort_tests as regression
    from cross_check_stats import verify_fit
except ImportError:
    raise
finally:
    sys.path.pop(0)


class FermentationModel(unittest.TestCase):
    def setUp(self):
        self.hours = {"elapsed_h": list(range(1, 10))}
        self.titer = [1.2, 1.45, 1.83, 1.90, 2.2, 2.39, 2.52, 3.1, 3.61]

    def libraries(self):
        try:
            return regression._runtime()
        except ImportError:
            with self.assertRaisesRegex(ImportError, "NumPy and SciPy"):
                regression.fit(self.hours, self.titer)
            with self.assertRaisesRegex(ImportError, "NumPy and SciPy"):
                verify_fit(self.hours, self.titer, 0.05, {})
            return None

    def test_titer_slope_hc3_and_residual_checks(self):
        if self.libraries() is None:
            return
        result = regression.fit(self.hours, self.titer)
        intercept, slope = result["coefficients"]
        self.assertEqual(intercept["term"], "Intercept")
        self.assertAlmostEqual(intercept["estimate"], 0.872777777777778)
        self.assertAlmostEqual(slope["estimate"], 0.274333333333333)
        self.assertAlmostEqual(slope["hc3_se"], 0.0320410111280)
        self.assertAlmostEqual(slope["ci"][0], 0.198568381374)
        self.assertAlmostEqual(slope["ci"][1], 0.350098285292)
        self.assertAlmostEqual(slope["p"], 5.89425804586e-5, places=10)
        self.assertAlmostEqual(result["reset2"]["f"], 4.1707064991)
        self.assertAlmostEqual(result["reset2"]["p"], 0.0871747128)
        self.assertEqual(result["reset2"]["df"], [1, 6])
        self.assertAlmostEqual(sum(result["leverage"]), 2)
        self.assertAlmostEqual(sum(result["residuals"]), 0)
        self.assertAlmostEqual(result["cooks_d"][-1], 1.27506179)
        checks = result["assumptions"]
        self.assertEqual(checks["influential_rows"], [9])
        self.assertAlmostEqual(checks["normality"]["statistic"], 0.98491763)
        self.assertAlmostEqual(checks["heteroskedasticity"]["lm"], 3.34530322)
        saved = json.loads(json.dumps(result, allow_nan=False))
        keys = verify_fit(self.hours, self.titer, 0.05, saved)
        self.assertEqual(set(keys), set(result))

    def test_multivariable_hc3_and_cooks_d_match_deleted_refits(self):
        libs = self.libraries()
        if libs is None:
            return
        np, _ = libs
        predictors = dict(self.hours, OD600=[0.14, 0.20, 0.31, 0.30, 0.49, 0.51, 0.72, 0.77, 0.85])
        result = regression.fit(predictors, self.titer, 0.10)
        x = np.column_stack((np.ones(9), *predictors.values()))
        y = np.array(self.titer)
        b = np.linalg.lstsq(x, y, rcond=None)[0]
        mse = np.sum((y - x @ b) ** 2) / 6
        robust = np.zeros((3, 3))
        for i in range(len(y)):
            mask = np.arange(len(y)) != i
            reduced = np.linalg.lstsq(x[mask], y[mask], rcond=None)[0]
            change = b - reduced
            robust += np.outer(change, change)
            self.assertAlmostEqual(result["cooks_d"][i], np.sum((x @ change) ** 2) / (3 * mse))
        np.testing.assert_allclose(robust, result["hc3_covariance"], rtol=1e-9)
        self.assertIn("reset2", verify_fit(predictors, self.titer, 0.10, result))

    def test_predeclared_alpha_changes_intervals_only(self):
        if self.libraries() is None:
            return
        first, second = (regression.fit(self.hours, self.titer, a) for a in (0.05, 0.01))
        self.assertEqual(first["reset2"], second["reset2"])
        self.assertEqual(first["cooks_d"], second["cooks_d"])
        for a, b in zip(first["coefficients"], second["coefficients"]):
            self.assertEqual(a["p"], b["p"])
            self.assertLess(b["ci"][0], a["ci"][0])
            self.assertGreater(b["ci"][1], a["ci"][1])

    def test_zero_variance_and_non_estimable_designs_are_rejected(self):
        if self.libraries() is None:
            return
        for predictors, response in [
            (self.hours, [0.3] * 9), ({"OD600": [0.3] * 9}, self.titer),
            (dict(self.hours, elapsed_min=[60 * x for x in range(1, 10)]), self.titer),
            ({"elapsed_h": [1, 2, 3]}, self.titer[:3]),
            (self.hours, [2 * i + 1 for i in range(9)]),
            (self.hours, [i ** 2 for i in range(9)]),
            ({"elapsed_h": [1, 1, 1, 1, 1, 1, 1, 1, 2]}, self.titer),
            ({"elapsed_h": [1, 1, 1, 1, 2, 2, 2, 2, 2]}, self.titer),
            (self.hours, [1, 2, 3, 4, 5, 4, 3, 2, 1])]:
            with self.assertRaises(ValueError, msg=repr((predictors, response))):
                regression.fit(predictors, response)

    def test_nonfinite_malformed_and_invalid_options_are_rejected(self):
        if self.libraries() is None:
            return
        for alpha in (True, -0.1, 0, 1, 1.1, float("nan")):
            with self.assertRaises(ValueError):
                regression.fit(self.hours, self.titer, alpha)
        for predictors in ({}, {"": [1] * 9}, {"Intercept": self.titer}, {"OD600": ["1"] * 9},
                           {"OD600": [1, 2]}, {"OD600": [1, 2, 3, 4, 5, 6, 7, 8, float("inf")]}):
            with self.assertRaises(ValueError):
                regression.fit(predictors, self.titer)

    def test_tampering_is_detected_without_calling_primary_fit(self):
        if self.libraries() is None:
            return
        fit = regression.fit(self.hours, self.titer)
        with patch.object(regression, "fit", side_effect=AssertionError("unexpected refit")):
            self.assertIn("coefficients", verify_fit(self.hours, self.titer, 0.05, fit))
            for path in (["coefficients", 1, "estimate"], ["coefficients", 0, "hc3_se"],
                         ["coefficients", 1, "ci", 0], ["coefficients", 0, "p"], ["cooks_d", 4],
                         ["leverage", 3], ["fitted", 1], ["residuals", 1], ["reset2", "f"],
                         ["reset2", "p"], ["hc3_covariance", 0, 1],
                         ["assumptions", "heteroskedasticity", "lm"]):
                altered = copy.deepcopy(fit)
                target = altered
                for key in path[:-1]:
                    target = target[key]
                target[path[-1]] += 0.01
                with self.assertRaisesRegex(ValueError, path[0]):
                    verify_fit(self.hours, self.titer, 0.05, altered)

    def test_design_scale_and_indexed_influence(self):
        if self.libraries() is None:
            return
        x = dict(elapsed_min=[60 * h for h in self.hours["elapsed_h"]])
        ordinary = regression.fit(self.hours, self.titer)
        changed = regression.fit(x, self.titer)
        for key in ("estimate", "hc3_se"):
            self.assertAlmostEqual(changed["coefficients"][1][key] * 60,
                                   ordinary["coefficients"][1][key])
        for a, b in zip(changed["cooks_d"], ordinary["cooks_d"]):
            self.assertAlmostEqual(a, b)
        self.assertEqual(changed["assumptions"]["influential_rows"], [9])

    def test_no_variation_in_squared_residuals_is_an_explicit_limit(self):
        if self.libraries() is None:
            return
        x = {"elapsed_h": list(range(1, 9))}
        outcome = [i + e * 0.25 for i, e in enumerate([1, -1, -1, 1, 1, -1, -1, 1], 1)]
        result = regression.fit(x, outcome)
        diagnostic = result["assumptions"]["heteroskedasticity"]
        self.assertIsNone(diagnostic["p"])
        self.assertIn("variation", diagnostic["reason"])
        self.assertIn("assumptions", verify_fit(x, outcome, 0.05, result))

    def test_cli_and_minimal_runtime(self):
        script = str(SCRIPTS / "cross_check_stats.py")
        bare = [sys.executable, "-B", "-S", script]
        usage = subprocess.run(bare + ["--help"], capture_output=True, timeout=25)
        self.assertEqual(usage.returncode, 0)
        with tempfile.TemporaryDirectory() as tmp:
            record = Path(tmp) / "titer_fit.json"
            data = dict(predictors=self.hours, outcome=self.titer, alpha=0.05, result={})
            record.write_bytes(json.dumps(data).encode("utf-8"))
            limited = subprocess.run(bare + [str(record)], capture_output=True, timeout=25)
            self.assertEqual(limited.returncode, 2)
            self.assertIn(b"NumPy and SciPy", limited.stderr)
            if self.libraries() is None:
                return
            data["result"] = regression.fit(self.hours, self.titer)
            record.write_bytes(json.dumps(data).encode("utf-8"))
            checked = subprocess.run([sys.executable, "-B", script, str(record)],
                                     capture_output=True, timeout=25)
            self.assertEqual(checked.returncode, 0, checked.stderr)
            self.assertIn("cooks_d", json.loads(checked.stdout)["verified"])


if __name__ == "__main__":
    unittest.main()
