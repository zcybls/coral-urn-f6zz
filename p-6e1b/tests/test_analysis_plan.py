import sys; sys.dont_write_bytecode = True

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
from contextlib import ExitStack
import unittest

LIB = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(LIB))
try:
    from analysis_plan import scratch_directory
    import analysis_plan as plan
    import desk_case as files
    import reconcile_runs as station
    import verify_release as checker
finally:
    sys.path.pop(0)


class AnalysisPlan(unittest.TestCase):
    def setUp(self):
        contexts = ExitStack()
        self.addCleanup(contexts.close)
        root = contexts.enter_context(scratch_directory())
        self.raw, self.work, self.out = [root / p for p in ("raw", "work", "out")]
        self.raw.mkdir()
        self.work.mkdir()
        self.opts = argparse.Namespace(inbox=self.raw, bench=self.work, release=self.out, plan=None)
        self.db = self.raw / "assays.sqlite"
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript("CREATE TABLE readings(run TEXT, titer REAL);"
                               "INSERT INTO readings VALUES ('01',1),('02',2),('03',3),('04',4);"
                               "CREATE TABLE codes(run TEXT, code INTEGER);"
                               "INSERT INTO codes VALUES ('01',1),('02',2),('03',1),('04',2);")
            conn.commit()
        plan.put(self.raw / "task.md", "Check the observed batch differences.")
        self.sheet = self.raw / "runs.csv"
        plan.put(self.sheet, "run,pre,post,strain,event\n01,1,3,A,Y\n02,2,4.5,A,N\n03,3,3,A,Y\n"
                 "04,4,5,B,Y\n05,5,5.7,B,N\n06,6,9,B,N\n07,7,,C,N\n08,8,10,C,Y\n09,9,10.2,C,N\n")
        self.paired = dict(analysis_id="paired", method="paired_t", subject="run", before="pre", after="post")
        self.job = dict(case_id="series", source="runs.csv", record_key="run", analyses=[self.paired])

    def execute(self):
        plan.put(self.raw / "case.json", self.job)
        code = files.transaction(self.opts, station.analyze, checker.audit)
        record = plan.read(self.out / "result.json")
        self.assertEqual(code, 0, record)
        self.assertEqual(record["status"], "completed")
        return record

    def test_read_only_cte_and_authorizer(self):
        before = self.db.read_bytes()
        _, rows = plan.records(self.db, sql="WITH a AS (SELECT * FROM readings) SELECT sum(titer) AS total FROM a")
        self.assertEqual(rows, [{"total": 10.}])
        for sql in ("DELETE FROM readings", "WITH t AS (SELECT 1) DELETE FROM readings",
                    "SELECT load_extension('example')", "SELECT 1; DELETE FROM readings", "PRAGMA user_version=2"):
            with self.assertRaises(ValueError):
                plan.records(self.db, sql=sql)
        self.assertEqual(before, self.db.read_bytes())
        self.db.with_name(self.db.name+"-wal").write_bytes(b"pending")
        with self.assertRaisesRegex(ValueError, "pending"):
            plan.records(self.db, sql="SELECT 1")

    def test_ast_numeric_transforms_and_domain_errors(self):
        rows = [{"a": "4", "b": 2}, {"a": 2, "b": 0}]
        plan.derive(rows, {"ratio": "a/b", "change": "a-b", "power": "log2(a) + b**2",
                           "group": dict(column="a", bins=[3], labels=["low", "high"])})
        self.assertEqual([rows[0][k] for k in ("ratio", "change", "power", "group")], [2, 2, 6, "high"])
        self.assertIsNone(rows[1]["ratio"])
        for expr in ("open('bad')", "a.__class__", "a[1]", "unknown + 1", "[v for v in a]", "2 ** (2**1000) if a else b"):
            with self.assertRaises(ValueError):
                plan.derive(rows, {"new": expr})

    def test_subject_matching_margins_and_wilcoxon(self):
        plan.put(self.sheet, "id,visit,value\nB,end,11\nA,start,1\nX,start,30\nC,end,3\nB,start,7\n"
                 "C,start,2\nA,end,3\nD,start,6\nD,end,9\n")
        spec = dict(method="wilcoxon", subject="id", condition="visit", levels=["start","end"], outcome="value")
        data = plan.calculate(dict(case_id="paired", source="runs.csv", analyses=[spec]), self.raw)
        primary = data["analyses"]["analysis_1"]["primary"]
        self.assertEqual(primary["included_keys"], list("ABCD"))
        self.assertEqual(primary["marginal_means"]["start"]["n"], 5)
        self.assertEqual(primary["mean_difference"], 2.5)
        self.assertEqual(data["exclusions"][0]["key"], "X")
        self.sheet.write_bytes(self.sheet.read_bytes()+b"A,end,2\n")
        with self.assertRaisesRegex(ValueError, "Duplicate subject"):
            plan.calculate(dict(source="runs.csv", analyses=[spec]), self.raw)

    def test_correlations_fisher_limits_and_holm(self):
        self.job["analyses"] = [dict(method=m, x="pre", y="post") for m in ("pearson","spearman")]
        record = self.execute()
        estimates = [v["primary"] for v in record["analyses"].values()]
        for item in estimates:
            self.assertEqual(item["n"], 8)
            self.assertLess(item["ci"][0], item["r"])
            self.assertGreater(item["ci"][1], item["r"])
        self.assertAlmostEqual(min(p["holm_p"] for p in estimates), min(1., 2*min(p["p"] for p in estimates)))

    def test_complete_pairs_only_in_plot_and_external_recheck(self):
        record = self.execute()
        pair = record["analyses"]["paired"]["primary"]
        self.assertEqual(pair["n"], 8)
        self.assertNotIn("07", pair["included_keys"])
        self.assertEqual(pair["marginal_means"]["pre"]["n"], 9)
        chart = (self.out / "plot_paired.svg").read_text(encoding="utf-8")
        self.assertEqual(chart.count("<circle "), 8)
        self.assertNotIn('data-member="07"', chart)
        self.assertTrue(plan.check_outputs(self.job, self.raw, self.out)["complete"])
        self.assertNotIn("{'", (self.out / "report.md").read_text(encoding="utf-8"))
        with scratch_directory() as folder:
            p = folder / "release"
            cmd = [sys.executable, "-B", str(self.out / "reproduce.py"), "--inbox", str(self.raw), "--release", str(p)]
            subprocess.run(cmd, check=True, capture_output=True, timeout=45)
            self.assertEqual(plan.read(p / "analyses.json"), record["analyses"])

    def test_raw_recheck_rejects_denominator_p_interval_and_member_edits(self):
        self.execute()
        for filename, field in (("result.json", "n"), ("analyses.json", "p"), ("analyses.json", "ci_half_width"),
                                ("analyses.json", "mean_difference"), ("analyses.json", "n"),
                                ("plot_data.json", "included_keys"), ("members.json", "paired")):
            path = self.out / filename
            original = path.read_bytes()
            data = json.loads(original)
            if filename == "analyses.json":
                data["paired"]["primary"][field] += .01
            elif filename == "result.json":
                data[field] += 1
            elif filename == "plot_data.json":
                data["paired"][field].append("07")
            else:
                data[field].remove("01")
            plan.put(path, data)
            with self.assertRaises(ValueError, msg=field):
                plan.check_outputs(self.job, self.raw, self.out)
            path.write_bytes(original)
        plot = self.out / "plot_paired.svg"
        plot.write_bytes(plot.read_bytes().replace(b'data-member="01"', b'data-member="07"'))
        with self.assertRaisesRegex(ValueError, "Plot changed"):
            plan.check_outputs(self.job, self.raw, self.out)

    def test_allowed_files_divert_and_keep_verifiable_evidence(self):
        self.job["output_contract"] = {"allowed_files": ["result.json", "report.md"], "required": ["sample_size"]}
        record = self.execute()
        self.assertEqual(record["sample_size"], 8)
        self.assertEqual(record["files"], ["report.md"])
        self.assertTrue(Path(record["figure"]).is_file())
        self.assertEqual(set(plan.snapshot(self.out)), {"result.json", "report.md"})
        self.assertTrue((self.work / "evidence" / "reproduce.py").is_file())
        self.assertNotIn("](plot_paired.svg)", (self.out / "report.md").read_text(encoding="utf-8"))
        with plan.evidence(self.job, self.work, self.out) as stage:
            self.assertTrue(plan.check_outputs(self.job, self.raw, stage)["complete"])
        cmd = [sys.executable, "-B", str(LIB / "verify_release.py"), "--inbox", str(self.raw),
               "--bench", str(self.work), "--release", str(self.out)]
        run = subprocess.run(cmd, capture_output=True, timeout=45)
        self.assertEqual(run.returncode, 0, run.stderr)

    def test_sql_derived_inference(self):
        self.job = dict(case_id="sql", source=self.db.name, sql="SELECT * FROM readings ORDER BY run",
                        derive={"square": "titer**2"}, analyses=[dict(method="pearson", x="titer", y="square")])
        self.assertEqual(self.execute()["sample_size"], 4)

    def test_tsv_bom_and_gb18030(self):
        path = self.raw / "record.tsv"
        for encoding in ("utf-8-sig", "utf-16", "utf-16-le", "utf-16-be", "gb18030"):
            path.write_bytes("id\tlabel\n01\t\u6d4b\u8bd5\n".encode(encoding))
            self.assertEqual(plan.records(path)[1], [{"id": "01", "label": "\u6d4b\u8bd5"}])

    def test_many_to_many_and_declared_cardinality(self):
        rule = dict(on="run", validate="one_to_one")
        left = [dict(run=1, x=5)]
        right = [dict(run=1, y=8)]
        for a, b in ((2,1), (1,2), (2,2)):
            with self.assertRaises(ValueError):
                plan.join(left*a, right*b, rule, [])
        self.assertEqual(len(plan.join(left*2, right, dict(rule, validate="many_to_one"), [])), 2)
        with self.assertRaises(ValueError):
            plan.join(left, right, dict(on="run"), [])

    def test_cardinality_shorthand_checks_the_declared_unique_side(self):
        left, right = [dict(id="01", x=2)], [dict(id="01", y=3)]
        for cardinality, a, b in (("1:1", 1, 1), ("1:m", 1, 2), ("m:1", 2, 1)):
            for key in ("validate", "cardinality"):
                rule = {"on": "id", key: cardinality}
                self.assertEqual(len(plan.join(left*a, right*b, rule, [])), a*b)
                with self.assertRaisesRegex(ValueError, "join keys repeat"):
                    plan.join(left*2, right*2, rule, [])
        for rule in (dict(on="id", validate="m:m"), dict(on="id", validate="1:m", cardinality="m:1"),
                     dict(on=["id", "id"], cardinality="1:1"), dict(on="id", cardinality="many_to_many")):
            with self.assertRaises(ValueError):
                plan.join(left, right, rule, [])

    def test_undeclared_binary_predictor_keeps_the_model_and_flags_reset(self):
        plan.put(self.sheet, "run,level,value\n" + "\n".join(
            f"{i},{i//4},{v}" for i, v in enumerate([1.3, 1.5, 1.7, 1.2, 2.1, 2.2, 2.8, 2.7])))
        self.job["analyses"] = [dict(method="ols", predictors=["level"], outcome="value")]
        record = self.execute()
        estimate = record["analyses"]["analysis_1"]["primary"]
        self.assertEqual(estimate["n"], 8)
        self.assertAlmostEqual(estimate["coefficients"][1]["estimate"], 1.025)
        self.assertIsNone(estimate["reset2"]["p"])
        self.assertIn("RESET-2", estimate["reset2"]["reason"])
        self.assertIn("level has 2 integer levels", str(record["warnings"]))
        self.job["column_roles"] = {"level": "continuous"}
        self.assertNotIn("integer levels", str(plan.calculate(self.job, self.raw)["warnings"]))

    def test_low_integer_cardinality_boundaries_and_declared_roles(self):
        self.job["analyses"] = [dict(method="describe", outcome="post")]
        for levels in (1, 2, 3, 4, 5, 6, 7):
            plan.put(self.sheet, "run,post\n" + "\n".join(f"{i},{i%levels}" for i in range(14)))
            result = plan.calculate(self.job, self.raw)
            self.assertEqual(bool(result["warnings"]), 2 <= levels <= 6)
        for role in ("categorical", "identifier"):
            with self.assertRaisesRegex(ValueError, "explicitly categorical or an identifier"):
                plan.calculate(dict(self.job, column_roles={"post": role}), self.raw)
        self.job["analyses"] = [dict(method="describe", outcome="run")]
        with self.assertRaisesRegex(ValueError, "identifier"):
            plan.calculate(self.job, self.raw)

    def test_hydration_uses_verified_metrics_and_rejects_unresolved_values(self):
        self.job["report_template_file"] = "note.md"
        self.job["metric_bindings"] = {"pair_count": "paired.primary.n"}
        plan.put(self.raw / "note.md", "Pairs {{pair_count}} of {{n}}. Mean change {{ paired.mean_difference }}.")
        record = self.execute()
        note = self.out / "report.md"
        text = note.read_text(encoding="utf-8")
        self.assertIn(f'Pairs 8 of 9. Mean change {record["mean_difference"]}.', text)
        self.assertNotIn("{{", text)
        plan.put(note, text.replace("Pairs 8", "Pairs 9"))
        with self.assertRaisesRegex(ValueError, "Report changed"):
            plan.check_outputs(self.job, self.raw, self.out)
        for template in ("{{absent}}", "{{wrong + 1}}", "{{series}}", "{{n"):
            with self.assertRaises(ValueError):
                plan.hydrate_report(template, {"series": [1, 2]})

    def test_missing_mapping_is_only_valid_in_a_declared_partial_receipt(self):
        job = dict(self.job, output_contract={"required_fields": ["decision"]})
        record = dict(status="partial", output_contract_check={"needs_agent_mapping": ["decision"]})
        plan.verify_mappings(job, record)
        with self.assertRaises(ValueError):
            plan.verify_mappings(job, dict(record, status="completed"))
        with self.assertRaises(ValueError):
            plan.verify_mappings(job, dict(status="partial"))
        plan.verify_mappings(job, dict(status="completed", decision=False))

    def test_named_sql_mirror_join_and_derive(self):
        self.job = dict(case_id="mirror", csv="runs.csv", database=self.db.name, record_key="run",
                        sql_queries={"mirror":"SELECT run,titer AS pre FROM readings", "codes":"SELECT * FROM codes"},
                        reconcile={"right":"mirror","on":"run","metrics":["pre"]},
                        joins=[dict(right="codes", on="run", validate="one_to_one")],
                        derive={"ratio":"post/pre"}, analyses=[dict(method="describe", outcome="ratio", group="code")])
        record = self.execute()
        self.assertEqual(record["n"], 4)
        self.assertEqual(len(plan.read(self.out/"exclusions.json")), 5)
        self.assertEqual(plan.read(self.out/"observations.json")["01"]["ratio"], 3.)
        self.assertIn("Full eligible descriptive population", (self.out/"plot_analysis_1.svg").read_text(encoding="utf-8"))

    def test_prespecified_omnibus_and_pairwise_families(self):
        self.job["analyses"] = [dict(type="group_compare", method=m, outcome="pre", group="strain")
                                for m in ("anova", "welch_anova", "kruskal")]
        for result in self.execute()["analyses"].values():
            pairs = result["primary"]["pairs"]
            self.assertEqual(len(pairs), 3)
            self.assertTrue(all(pair["holm_p"] >= pair["p"] for pair in pairs))

    def test_two_group_methods_sparse_guard_and_iqr(self):
        self.job["analyses"] = [dict(method=m, outcome="post", group="strain", levels=["A","B"])
                                for m in ("student_t","welch_t","mann_whitney")]
        self.job["analyses"] += [dict(method=m, event="Y", outcome="event", group="strain", levels=["A","B"])
                                 for m in ("fisher", "chi_square")]
        record = self.execute()
        self.assertEqual(record["analyses"]["analysis_5"]["primary"]["method"], "fisher")
        self.assertTrue(record["warnings"])
        points = [{"key": str(i), "y": v} for i, v in enumerate([1,2,3,4,50])]
        self.assertEqual(plan.sensitivity_keys(points, {}, "describe"), {"4"})

    def test_dense_chi_square_and_robust_multivariable_refit(self):
        plan.put(self.sheet, "run,x,z,y,group,event\n" + "\n".join(
            f"{i},{i},{i%7},{3*i+2*(i%7)+(i*i%13)+(85 if i==47 else 0)},{i%2},{i%5<2}" for i in range(48)))
        self.job["analyses"] = [dict(method="ols", predictors=["x","z"], outcome="y"),
                                dict(method="chi_square", group="group", outcome="event", event="True")]
        analyses = self.execute()["analyses"]
        self.assertEqual(analyses["analysis_2"]["primary"]["method"], "chi_square")
        primary = analyses["analysis_1"]["primary"]
        self.assertEqual(len(primary["coefficients"]), 3)
        self.assertIn("normality", primary["assumptions"])
        self.assertIn("reset2", primary)
        self.assertIn("47", primary["included_keys"])
        self.assertNotIn("47", analyses["analysis_1"]["sensitivity"]["included_keys"])

    def test_optional_legacy_renderer_is_an_advisory(self):
        from unittest.mock import patch
        self.job = dict(case_id="descriptive", csv="runs.csv", unit="g/L",
                        columns=dict(id="run", group="strain", value="pre"))
        with patch.object(station, "render", side_effect=ImportError("Optional renderer missing")):
            record = self.execute()
        self.assertTrue(record["warnings"])
        self.assertTrue((self.out/"reproduce.py").exists())

    def test_right_only_ledger_is_sorted_across_processes(self):
        skipped = []
        left = [{"id": "a"}]
        right = [{"id": k, "value": 1} for k in "phadofwbgceklm"]
        plan.join(left, right, dict(on="id", validate="one_to_one"), skipped)
        self.assertEqual([e["key"][0] for e in skipped], sorted(set("phdo fwbgceklm".replace(" ", ""))))
