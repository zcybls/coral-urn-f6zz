import sys; sys.dont_write_bytecode = True

import copy
import csv
import json
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile
import unittest

LIB = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(LIB))
try:
    import analysis_plan as plan
    import cross_check_stats
finally:
    sys.path.pop(0)


class StudyMethods(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.gettempdir()) / ("inference-" + secrets.token_hex(6))
        root.mkdir()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        self.raw, self.work, self.out = (root / p for p in ("raw", "work", "out"))
        self.raw.mkdir()
        self.work.mkdir()
        self.source = self.raw / "measurements.csv"
        self.dataset = dict(source=self.source.name, record_key="id",
                            column_roles=dict(code="categorical_coded", id="identifier", titer="numeric"))
        with self.source.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["id", "code", "x", "z", "titer", "event"])
            for i in range(36):
                code = i//12 + 1
                x, z = i % 11, (i*3) % 7
                y = 5 + code + x*.4 - z*.2 + ((i*5) % 13)*.11 + (6 if i == 35 else 0)
                writer.writerow([f"batch-{i}", code, x, z, round(y, 4), "Y" if i % 12 < 2*code else "N"])
        self.groups = dict(type="group_comparison", group="code", outcome="titer")
        self.paired = dict(type="paired_comparison", subject="id", before="x", after="titer")
        self.corr = dict(type="correlation", x="x", y="titer", family="recorded")
        self.cats = dict(type="categorical", group="code", outcome="event", event="Y")
        self.ols = dict(type="ols", predictors=["x", "z"], outcome="titer")

    def compute(self, specs):
        data = plan.calculate(dict(self.dataset, analyses=specs), self.raw)
        for name, item in data["analyses"].items():
            points = data["plot_data"][name]["points"]
            for field in ("primary", "sensitivity", "outlier_sensitivity"):
                if field in item and "reason" not in item[field]:
                    test = item[field]
                    eligible = set(test["included_keys"])
                    plan.independent_check(test, [p for p in points if p["key"] in eligible])
        plan.independent_families(data["analyses"])
        json.dumps(data, allow_nan=False)
        return data

    def test_all_methods_and_independent_effect_checks(self):
        specs = [dict(method="describe", outcome="titer", group="code")]
        specs.extend(dict(self.groups, method=m, levels=[1, 2]) for m in ("welch_t", "student_t", "mann_whitney"))
        specs.extend(dict(self.groups, method=m) for m in ("anova", "welch_anova", "kruskal"))
        specs.extend(dict(self.paired, method=m) for m in ("paired_t", "wilcoxon"))
        specs.extend(dict(self.corr, method=m) for m in ("pearson", "spearman"))
        specs.extend([dict(self.cats, method="chi_square"), dict(self.cats, method="fisher", levels=[1, 2]), self.ols])
        data = self.compute(specs)
        rows = [item["primary"] for item in data["analyses"].values()]
        self.assertEqual(len(rows), 14)
        for r in rows[1:7]:
            self.assertIn("shapiro_wilk", r["assumptions"])
            self.assertIn("brown_forsythe", r["assumptions"])
            self.assertIn(r["effect_name"], r)
            if "pairs" in r:
                self.assertEqual(len(r["pairs"]), 3)
                self.assertTrue(all(p["p"] <= p["holm_p"] <= 1 and len(p["ci"]) == 2 for p in r["pairs"]))
        self.assertIn("hodges_lehmann", rows[3])
        self.assertIn("cohens_dz", rows[7])
        self.assertIn("matched_rank_biserial", rows[8])
        self.assertEqual(rows[11]["table"], [[2, 10], [4, 8], [6, 6]])
        self.assertEqual(rows[11]["df"], 2)
        self.assertEqual(rows[11]["assumptions"]["expected_below_five"], 3)
        self.assertIn("conditional_or_ci", rows[12])
        self.assertIn("risk_difference_ci", rows[12])
        fit = rows[13]
        self.assertLess(fit["adjusted_r_squared"], fit["r_squared"])
        self.assertTrue(fit["assumptions"]["cooks_d"]["flagged_keys"])
        for field in ("ols_se", "ols_ci", "hc3_se", "hc3_ci"):
            self.assertIn(field, fit["coefficients"][1])
        for index, field in ((1, "hedges_g"), (3, "hodges_lehmann"), (5, "eta_squared"), (11, "cramers_v")):
            changed = copy.deepcopy(rows[index])
            changed[field] += .1
            with self.assertRaises(ValueError):
                plan.independent_check(changed, data["plot_data"][f"analysis_{index+1}"]["points"])
        rows[9]["holm_p"] += .2
        with self.assertRaises(ValueError):
            plan.independent_families(data["analyses"])

    def test_auto_estimates_both_methods_on_identical_members(self):
        specs = [self.groups, dict(self.groups, levels=[1, 2]), self.paired, self.corr,
                 self.cats, dict(self.cats, levels=[1, 2])]
        data = self.compute([dict(spec, method="auto") for spec in specs])
        for item in data["analyses"].values():
            primary, alternative = item["primary"], item["sensitivity"]
            self.assertTrue(primary["selection_reason"])
            self.assertEqual(primary["alternative_method"], alternative["method"])
            self.assertNotEqual(primary["method"], alternative["method"])
            self.assertEqual(primary["included_keys"], alternative["included_keys"])
            self.assertIn("p", alternative)
        self.assertEqual(data["analyses"]["analysis_5"]["primary"]["method"], "chi_square")
        self.assertEqual(data["analyses"]["analysis_6"]["primary"]["method"], "fisher")
        altered = copy.deepcopy(data["analyses"]["analysis_5"]["sensitivity"])
        altered["statistic"] += 1
        with self.assertRaises(ValueError):
            plan.independent_check(altered, data["plot_data"]["analysis_5"]["points"])

    def test_general_contingency_and_simple_regression(self):
        specs = [dict(method="chi_square", row="code", column="z"), dict(method="ols", x="x", y="titer")]
        data = self.compute(specs)
        table, model = [item["primary"] for item in data["analyses"].values()]
        self.assertEqual(table["df"], 12)
        self.assertEqual(len(table["categories"]), 7)
        self.assertNotIn("odds_ratio", table)
        self.assertEqual([r["term"] for r in model["coefficients"]], ["Intercept", "x"])
        self.assertIn("breusch_pagan", model["assumptions"])
        self.assertIn("residuals", model["assumptions"]["shapiro_wilk"])

    def test_pairwise_shift_order_statistics_with_ties(self):
        first = [i % 23 for i in range(325)]
        second = [i % 19 for i in range(330)]
        ordered = sorted(a-b for a in first for b in second)
        for position in (0, len(ordered)//2, len(ordered)-1):
            self.assertEqual(plan.shift_quantile(first, second, position), ordered[position])

    def test_role_safety_dataset_overrides_and_fisher_scope(self):
        with self.assertRaisesRegex(ValueError, "2 by 2"):
            self.compute([dict(self.cats, method="fisher")])
        with self.assertRaisesRegex(ValueError, "numeric"):
            self.compute([dict(self.corr, x="code")])
        plan.put(self.raw / "second.csv", "code,titer\n1,3\n2,5\n2,5\n3,7\n")
        second = dict(source="second.csv", column_roles={"code": "numeric"},
                      cleaning=dict(duplicate_policy="drop_exact", justification="Confirmed repeated row"))
        job = dict(datasets=dict(first=self.dataset, second=second), column_roles={"code": "categorical_coded"},
                   analyses=[dict(self.groups, dataset="first", method="kruskal"),
                             dict(dataset="second", method="describe", outcome="code")])
        data = plan.calculate(job, self.raw)
        self.assertEqual(data["n"], 39)
        self.assertEqual(data["analyses"]["analysis_2"]["primary"]["mean"], 2)
        self.assertEqual(data["analyses"]["analysis_1"]["primary"]["levels"], ["1", "2", "3"])

    def test_multi_question_cli_and_raw_replay(self):
        specs = [dict(self.groups, id="groups", method="welch_anova"), dict(self.cats, id="counts", method="chi_square"),
                 dict(self.ols, id="model"), dict(self.corr, id="rank", method="spearman"),
                 dict(self.corr, id="linear", method="pearson", x="z"),
                 dict(self.cats, id="choice", method="auto"), dict(self.paired, id="paired", method="auto")]
        plan.put(self.raw / "case.json", dict(case_id="mixed"))
        plan.put(self.raw / "task.md", "Analyze the recorded measurements.")
        plan.put(self.work / "study.json", dict(self.dataset, analyses=specs))
        args = ["--inbox", str(self.raw), "--bench", str(self.work), "--release", str(self.out), "--plan", "study.json"]
        for script in ("test_contrasts.py", "cross_check_stats.py"):
            run = subprocess.run([sys.executable, "-B", str(LIB / script), *args],
                                 capture_output=True, timeout=90, text=True)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        rows = plan.read(self.out / "analyses.json")
        self.assertIn("eta_squared", rows["groups"]["primary"])
        self.assertIn("cramers_v", rows["counts"]["primary"])
        self.assertIn("reset2", rows["model"]["primary"])
        self.assertIn("holm_p", rows["rank"]["primary"])
        self.assertEqual(rows["choice"]["sensitivity"]["method"], "likelihood_ratio")
        self.assertNotEqual(rows["paired"]["primary"]["method"], rows["paired"]["sensitivity"]["method"])
        with (self.out / "posthoc.csv").open(encoding="utf-8", newline="") as handle:
            self.assertEqual(len(list(csv.DictReader(handle))), 3)
        self.source.write_bytes(self.source.read_bytes()+b"batch-36,1,1,1,10,Y\n")
        run = subprocess.run([sys.executable, "-B", str(LIB / "cross_check_stats.py"), *args],
                             capture_output=True, timeout=90)
        self.assertNotEqual(run.returncode, 0)
