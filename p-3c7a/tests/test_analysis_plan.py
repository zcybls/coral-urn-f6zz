import sys; sys.dont_write_bytecode = True

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest

LIB = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(LIB))
try:
    import analysis_plan as plan
    import study_files as files
    import test_contrasts as station
    import cross_check_stats as checker
finally:
    sys.path.pop(0)


class AnalysisPlan(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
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
        code = files.transact(self.opts, station.study, station.verify)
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
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder) / "release"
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

    def test_empty_allowlist_keeps_open_fields_and_full_evidence(self):
        self.job["output_contract"] = dict(allowed_files=[], required=["fields", "report", "artifacts"])
        self.job["result_keys"] = {"fields": "analyses", "artifacts": "files"}
        record = self.execute()
        self.assertEqual(record["fields"], record["analyses"])
        self.assertEqual(record["artifacts"], record["files"])
        self.assertEqual(record["report"], "report.md")
        self.assertIn("reproduce.py", record["files"])
        self.assertEqual(set(plan.snapshot(self.out)), set(record["artifacts"]) | {"result.json"})
        self.assertFalse((self.work / "evidence").exists())
        self.assertTrue(checker.review_case(self.opts))
        plan.put(self.out / "result.json", dict(record, artifacts=["report.md"]))
        with self.assertRaisesRegex(ValueError, "artifacts"):
            checker.review_case(self.opts)
        for key in ("fields", "artifacts", "report"):
            altered = dict(record)
            del altered[key]
            plan.put(self.out / "result.json", altered)
            with self.assertRaisesRegex(ValueError, key):
                checker.review_case(self.opts)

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
        cmd = [sys.executable, "-B", str(LIB / "cross_check_stats.py"), "--inbox", str(self.raw),
               "--bench", str(self.work), "--release", str(self.out)]
        run = subprocess.run(cmd, capture_output=True, timeout=45)
        self.assertEqual(run.returncode, 0, run.stderr)

    def test_sql_derived_inference(self):
        self.job = dict(case_id="sql", source=self.db.name, sql="SELECT * FROM readings ORDER BY run",
                        derive={"square": "titer**2"}, analyses=[dict(method="pearson", x="titer", y="square")])
        self.assertEqual(self.execute()["sample_size"], 4)

    def test_exploratory_all_tables_and_overlay(self):
        self.job = dict(case_id="screen", output_contract=dict(required=["table_count","inventory","exploratory"]))
        self.opts.finalize = "bindings.json"
        plan.put(self.work / "bindings.json", {"inventory":"tables"})
        record = self.execute()
        self.assertEqual(record["table_count"], 3)
        self.assertTrue(record["exploratory"])
        self.assertTrue(record["inventory"]["assays.sqlite/codes"]["columns"]["code"]["categorical_candidate"])
        self.assertIn("Exploratory", (self.out / "report.md").read_text(encoding="utf-8"))
        self.assertEqual(len(checker.review_case(self.opts)), 3)

    def test_legacy_sql_bin_and_duplicate_refit(self):
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript("INSERT INTO readings VALUES ('05',5),('06',7),('07',9),('08',12),('08',12);")
            db.commit()
        self.job = dict(case_id="legacy", source=self.db.name, sql="SELECT * FROM readings",
                        derive={"band":dict(column="titer", bins=[5], labels=["early","late"]), "value":"titer*2"},
                        design=dict(mode="groups", outcome="value", group="band", levels=["early","late"],
                                    independent=True, alpha=.05),
                        semantics={"band":dict(role="category", meaning="Recorded band", confirmed=True),
                                   "value":dict(role="quantitative", meaning="Recorded value", confirmed=True)})
        record = self.execute()
        self.assertEqual(record["n"], 9)
        self.assertEqual(record["duplicate_sensitivity"]["n"], 8)
        self.assertIn("findings", record["duplicate_sensitivity"])
        self.assertIn("eta_squared", checker.review_case(self.opts))
        plan.put(self.out / "duplicate_sensitivity.json", {})
        with self.assertRaisesRegex(ValueError, "Duplicate refit"):
            checker.review_case(self.opts)

    def test_paired_design_alias_and_modified_interval(self):
        self.job.pop("analyses")
        self.job["design"] = dict(mode="paired", method="paired_t", subject="run", before="pre", after="post")
        self.assertEqual(self.execute()["sample_size"], 8)
        data = plan.read(self.out / "inference.json")
        data["analysis_1"]["primary"]["ci"][0] += .1
        plan.put(self.out / "inference.json", data)
        with self.assertRaisesRegex(ValueError, "Inference copy"):
            checker.review_case(self.opts)

    def test_optional_diagnostics_are_advisory(self):
        from unittest.mock import patch
        self.job.pop("analyses")
        self.job["design"] = dict(mode="groups", outcome="pre", group="strain", levels=["A","B","C"],
                                  independent=True, alpha=.05)
        self.job["semantics"] = dict(pre=dict(role="quantitative",meaning="Initial reading",confirmed=True),
                                     strain=dict(role="category",meaning="Strain group",confirmed=True))
        with patch.object(station, "illustrate", side_effect=ImportError("Optional renderer missing")):
            record = self.execute()
        self.assertTrue(record["warnings"])
        self.assertIn("eta_squared", checker.review_case(self.opts))

    def test_correlation_keeps_exact_copies_and_refits(self):
        self.sheet.write_bytes(self.sheet.read_bytes() + b"09,9,10.2,C,N\n")
        self.job.pop("record_key")
        self.job["analyses"] = [dict(method="pearson", x="pre", y="post")]
        item = self.execute()["analyses"]["analysis_1"]
        self.assertEqual(item["primary"]["n"], 9)
        self.assertEqual(item["duplicate_sensitivity"]["refit"]["n"], 8)
        self.assertEqual(item["duplicate_sensitivity"]["omitted_keys"], ["10"])
        self.assertEqual(checker.review_case(self.opts), ["analysis_1"])
