import sys; sys.dont_write_bytecode = True

import json
import math
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
try:
    import cohort_tests as cohort
except ImportError:
    raise
finally:
    sys.path.pop(0)

try:
    from scipy import stats
    from scipy.stats.contingency import odds_ratio
except ImportError:
    stats = None


class StrainContrastTests(unittest.TestCase):
    def setUp(self):
        self.titers = {"F07": [1.0, 2.0, 3.0, 4.0], "F09": [2.0, 3.0, 4.0, 5.0]}
        self.counts = [[1, 9], [11, 3]]

    def available(self):
        if stats is not None:
            return True
        for function, data in ((cohort.compare, self.titers), (cohort.binary, self.counts)):
            with self.assertRaisesRegex(ImportError, "SciPy"):
                function(data)
        return False

    def test_welch_and_exact_gamma_correction(self):
        if not self.available():
            return
        result = cohort.compare(self.titers)
        pair, = result["pairs"]
        self.assertEqual(pair["difference"], -1)
        self.assertEqual(pair["df"], 6)
        self.assertAlmostEqual(pair["se"], math.sqrt(5 / 6))
        j = math.gamma(3) / (math.sqrt(3) * math.gamma(2.5))
        self.assertAlmostEqual(pair["hedges_g"], -j / math.sqrt(5 / 3))
        self.assertAlmostEqual(result["eta_squared"], 2 / 12)
        self.assertAlmostEqual(result["parametric"]["p"], 0.3153335962012299)
        self.assertEqual(result["rank_test"]["statistic"], 4.5)
        self.assertEqual(pair["ci"], pair["holm_ci"])
        self.assertFalse(pair["holm_reject"])
        self.assertAlmostEqual(result["assumptions"]["brown_forsythe"]["p"], 1)
        self.assertGreater(result["assumptions"]["shapiro"]["F07"]["statistic"], 0.9)

    def test_unequal_replication_keeps_both_channels(self):
        if not self.available():
            return
        od = {"A": [0.101, 0.102, 0.103, 1.52], "B": [0.03, 0.09, 0.16, 0.2, 0.11]}
        data = cohort.compare(od, 0.01)
        self.assertLess(data["assumptions"]["shapiro"]["A"]["p"], 0.01)
        expected = stats.ttest_ind(*od.values(), equal_var=False)
        self.assertAlmostEqual(data["parametric"]["statistic"], expected.statistic)
        self.assertAlmostEqual(data["parametric"]["p"], expected.pvalue)
        self.assertEqual(data["rank_test"]["method"], "Mann-Whitney U")
        reverse = cohort.compare(dict(reversed(list(od.items()))), 0.01)
        self.assertAlmostEqual(reverse["pairs"][0]["hedges_g"], -data["pairs"][0]["hedges_g"])
        self.assertAlmostEqual(reverse["pairs"][0]["ci"][1], -data["pairs"][0]["ci"][0])

    def test_anova_rank_and_family_adjustments(self):
        if not self.available():
            return
        result = cohort.compare(dict(self.titers, F15=[7, 8, 9, 10]))
        self.assertAlmostEqual(result["parametric"]["statistic"], 24.8)
        self.assertAlmostEqual(result["rank_test"]["statistic"], 7.939045936395763)
        self.assertEqual([(p["a"], p["b"]) for p in result["pairs"]],
                         [("F07", "F09"), ("F07", "F15"), ("F09", "F15")])
        ordered = sorted(result["pairs"], key=lambda p: p["p"])
        self.assertAlmostEqual(ordered[0]["holm_p"], 3 * ordered[0]["p"])
        self.assertAlmostEqual(ordered[1]["holm_p"], 2 * ordered[1]["p"])
        self.assertEqual([p["holm_reject"] for p in ordered], [True, True, False])
        self.assertEqual([p["holm_alpha"] for p in ordered], [0.025, 0.025, 0.05])
        for pair in ordered:
            self.assertLessEqual(pair["ci"][0], pair["holm_ci"][0])
            self.assertGreaterEqual(pair["ci"][1], pair["holm_ci"][1])
            low, high = pair["holm_ci"]
            self.assertEqual(pair["holm_reject"], not low <= 0 <= high)
            cutoff = stats.t.ppf(1 - 0.05 / 6, pair["df"])
            self.assertAlmostEqual(pair["ci"][1], pair["difference"] + cutoff * pair["se"])

    def test_step_down_inversion_against_direct_removal(self):
        if not self.available():
            return
        samples = dict(self.titers, F15=[3.3, 4, 5, 7], F17=[12, 13, 14], F19=[11, 12, 13])
        pairs = cohort.compare(samples)["pairs"]
        n = len(pairs)
        for selected in pairs:
            others = sorted(row["p"] for row in pairs if row is not selected)
            remaining = n
            for p in others:
                if p > 0.05 / remaining:
                    break
                remaining -= 1
            self.assertAlmostEqual(selected["holm_alpha"], 0.05 / remaining)

    def test_small_groups_and_constant_readings_are_explicit(self):
        if not self.available():
            return
        result = cohort.compare({"OD600-1": [1, 1], "OD600-2": [2, 4]})
        self.assertIsNone(result["assumptions"]["shapiro"]["OD600-2"]["p"])
        self.assertIsNone(result["assumptions"]["brown_forsythe"]["p"])
        self.assertTrue(math.isfinite(result["pairs"][0]["hedges_g"]))
        with self.assertRaisesRegex(ValueError, "constant"):
            cohort.compare({"OD600-1": [1, 1], "OD600-2": [2, 2]})

    def test_fisher_exact_and_newcombe_limits(self):
        if not self.available():
            return
        result = cohort.binary(self.counts)
        support = [math.comb(12, x) * math.comb(12, 10 - x) for x in range(11)]
        self.assertAlmostEqual(result["fisher_p"], sum(v for v in support if v <= support[1]) / sum(support))
        self.assertAlmostEqual(result["odds_ratio"], 3 / 99)
        self.assertAlmostEqual(result["risk_difference"], 0.1 - 11 / 14)
        self.assertAlmostEqual(result["risk_difference_ci"][0], -0.8467933756068067)
        self.assertAlmostEqual(result["risk_difference_ci"][1], -0.2845344662345413)
        self.assertLess(result["conditional_or_ci"][1], 1)
        self.assertEqual(result["odds_ratio_status"], "finite")

    def test_zero_cells_and_degenerate_event_column(self):
        if not self.available():
            return
        for table, value, status in (([[5, 0], [0, 5]], None, "infinite"),
                                     ([[0, 5], [5, 0]], 0, "finite"),
                                     ([[0, 5], [0, 8]], None, "undefined")):
            result = cohort.binary(table)
            self.assertEqual(result["odds_ratio_status"], status)
            self.assertEqual(result["odds_ratio"], value)
            self.assertEqual(result["upper_or_unbounded"], status != "finite")
            self.assertEqual(result["risk_difference"],
                             table[0][0] / sum(table[0]) - table[1][0] / sum(table[1]))
            json.dumps(result, allow_nan=False)
        self.assertEqual(cohort.binary([[0, 5], [0, 8]])["fisher_p"], 1)

    def test_reject_ambiguous_cells_and_nonfinite_titers(self):
        for invalid in [[[1, 2]], [[True, 2], [1, 2]], [[0, 0], [2, 4]],
                        [[-1, 4], [1, 3]], [[1.5, 1], [2, 4]], [[1, 2, 3], [1, 2]]]:
            with self.assertRaises(ValueError):
                cohort.binary(invalid)
        for values in ([1], [1, float("inf")], [True, 1], ["3", 1], [math.nan, 1], []):
            with self.assertRaises(ValueError):
                cohort.compare(dict(self.titers, F07=values))
        for alpha in (0, -1, 1, True, "0.05", math.nan):
            with self.assertRaises(ValueError):
                cohort.compare(self.titers, alpha)

    def test_optional_backend_and_minimal_help(self):
        with patch.dict(sys.modules, {"scipy": None}):
            with self.assertRaisesRegex(ImportError, "SciPy"):
                cohort.compare(self.titers)
            with self.assertRaisesRegex(ImportError, "SciPy"):
                cohort.binary(self.counts)
        command = [sys.executable, "-B", "-S", str(SCRIPTS / "cohort_tests.py"), "--help"]
        proc = subprocess.run(command, capture_output=True, timeout=20)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn(b"usage:", proc.stdout)
        listing = subprocess.run(command[:-1] + ["--section", "events"], capture_output=True, timeout=20)
        self.assertIn("Two-sided Fisher exact", json.loads(listing.stdout))
        direct = subprocess.run(command[:-1] + ["titers.json"], capture_output=True, timeout=20)
        self.assertEqual(direct.returncode, 2)
        self.assertFalse(direct.stdout)


if __name__ == "__main__":
    unittest.main()
