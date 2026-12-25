import sys; sys.dont_write_bytecode = True

from argparse import Namespace
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
try:
    import analysis_plan as plan
    import cross_check_stats as checker
    import study_files as files
    import test_contrasts as runner
finally:
    sys.path.pop(0)


class PlanIntake(unittest.TestCase):
    def setUp(self):
        scratch = plan.scratch_directory()
        root = scratch.__enter__()
        self.addCleanup(scratch.__exit__, None, None, None)
        self.inbox, self.work, self.release = (root / part for part in ("input", "work", "output"))
        self.inbox.mkdir()
        self.work.mkdir()
        self.opts = Namespace(inbox=self.inbox, bench=self.work, release=self.release, plan=None)
        files.publish(self.inbox / "task.md", "Review recorded measurements and confirm the source rows.")
        self.source = self.inbox / "assay.csv"
        files.publish(self.source, "strain,titer\n1,1.1\n1,2.4\n1,3.7\n1,2.2\n2,4.1\n2,3.8\n2,2.7\n2,4.5\n")

    def run_case(self, **job):
        files.publish(self.inbox / "case.json", dict(case_id="recorded", **job))
        before = files.inventory(self.inbox)
        status = files.transact(self.opts, runner.study, runner.verify)
        result = files.parse(self.release / "result.json")
        self.assertEqual(status, 0, result.get("uncertainty"))
        self.assertEqual(files.inventory(self.inbox), before)
        self.assertTrue(checker.review_case(self.opts))
        return result

    def test_schema_reads_allow_only_five_pragmas_and_preserve_database(self):
        db = self.inbox / "assays.db"
        with closing(sqlite3.connect(db)) as connection:
            connection.executescript('CREATE TABLE lot(id INTEGER PRIMARY KEY);'
                                     'CREATE TABLE reading(run INTEGER REFERENCES lot(id), value REAL);'
                                     'CREATE INDEX by_run ON reading(run);')
            connection.commit()
        before = files.inventory(self.inbox)
        for sql, field, value in (("PRAGMA main.table_info('reading');", "name", "value"),
                                  ("pragma table_list", "name", "lot"),
                                  ("PRAGMA index_list([reading])", "name", "by_run"),
                                  ('PRAGMA foreign_key_list("reading")', "table", "lot"),
                                  ("PRAGMA database_list;", "name", "main")):
            with self.subTest(sql=sql):
                self.assertIn(value, [r[field] for r in plan.records(db, sql=sql)[1]])
        for sql in ("PRAGMA user_version", "PRAGMA query_only=OFF", "PRAGMA table_info=reading",
                    "PRAGMA writable_schema(ON)", "PRAGMA journal_mode(WAL)", "ATTACH ':memory:' AS aux",
                    "DROP TABLE lot", "UPDATE reading SET value=0", "CREATE TABLE bad(x)",
                    "WITH f AS (SELECT 1) DELETE FROM lot", "SELECT load_extension('blocked')",
                    "PRAGMA table_info(lot); DELETE FROM reading"):
            with self.subTest(sql=sql), self.assertRaises(ValueError):
                plan.records(db, sql=sql)
        self.assertEqual(files.inventory(self.inbox), before)

    def test_case_plan_aliases_and_role_confirmation(self):
        question = dict(id="contrast", type="group_comparison", method="auto", group="strain", outcome="titer")
        roles = dict(strain="categorical_coded", titer="numeric")
        first = self.run_case(source=self.source.name, column_roles=roles, analysis_plan=[question])
        nested = dict(source=self.source.name, column_roles=roles, questions=[question])
        for key in ("plan", "analysis_plan"):
            second = self.run_case(**{key: nested})
            self.assertEqual(first["analyses"], second["analyses"])
            self.assertEqual(second["analyses"]["contrast"]["primary"]["requested_method"], "auto")
        legacy = self.run_case(source=self.source.name, column_roles=roles, design=dict(
            mode="groups", independent=True, alpha=.05, group="strain", outcome="titer", levels=["1", "2"]))
        self.assertTrue(legacy["confirmed"])
        self.assertTrue((self.release / "raw_snapshot.csv").is_file())
        self.assertFalse((self.release / "plot_contrast.svg").exists())

    def test_lossless_numeric_gate_and_duplicate_policy_preserve_row_identity(self):
        files.publish(self.source, "titer\n2.0\n2.0\n1_0\nNA\n3\n9007199254740993\n4\n")
        job = dict(source=self.source.name, column_roles=dict(titer="numeric"),
                   analyses=[dict(method="describe", outcome="titer")])
        result = self.run_case(**job)
        self.assertEqual(result["included_keys"], ["1", "2", "5", "7"])
        self.assertEqual(result["quality_summary"]["invalid_numeric_cells"], 2)
        self.assertEqual(result["quality_summary"]["missing_cells"], 1)
        job["cleaning"] = dict(duplicate_policy="drop_exact", justification="Duplicate export confirmed")
        result = self.run_case(**job)
        self.assertEqual(result["included_keys"], ["1", "5", "7"])
        self.assertEqual(result["quality_summary"]["dropped_exact"], 1)
        self.assertEqual(result["mean"], 3.)

    def test_single_design_uses_dataset_local_roles_and_cleaning(self):
        self.source.write_bytes(self.source.read_bytes() + b"2,4.5\n")
        settings = dict(source=self.source.name, column_roles=dict(strain="categorical_coded", titer="numeric"),
                        cleaning=dict(duplicate_policy="drop_exact", justification="Repeated export confirmed"))
        result = self.run_case(datasets={"assay": settings}, design=dict(
            dataset="assay", mode="groups", independent=True, alpha=.05,
            group="strain", outcome="titer", levels=["1", "2"]))
        self.assertEqual(result["n"], 8)
        self.assertEqual(result["quality_summary"]["retained_rows"], 8)
        self.assertEqual(result["quality_summary"]["dropped_exact"], 1)
        self.assertEqual(result["group_statistics"]["2"]["n"], 4)

    def test_confirmed_but_unestimable_design_preserves_descriptive_evidence(self):
        files.publish(self.source, "strain,titer\n1,2\n1,2\n1,2\n2,5\n2,5\n2,5\n")
        job = dict(case_id="recorded", source=self.source.name,
                   column_roles={"strain": "categorical_coded", "titer": "numeric"},
                   design=dict(mode="groups", independent=True, alpha=.05,
                               group="strain", outcome="titer", levels=["1", "2"]))
        files.publish(self.inbox / "case.json", job)
        self.assertEqual(files.transact(self.opts, runner.study, runner.verify), 2)
        result = files.parse(self.release / "result.json")
        self.assertEqual(result["status"], "partial")
        self.assertTrue(result["confirmed"])
        self.assertFalse((self.release / "inference.json").exists())
        self.assertIn("zero variance", (self.release / "report.md").read_text(encoding="utf-8"))
        for name in ("raw_snapshot.csv", "cleaned.csv", "row_quality.csv", "descriptives.csv",
                     "posthoc.csv", "assumptions.json", "analysis_evidence.json"):
            self.assertIn(name, result["files"])
        runner.verify(job, self.inbox, self.release)

    def test_mixed_open_contract_preserves_named_fields_until_mapping(self):
        contract = dict(required=["n"], fields="object", report="string", artifacts="array", allowed_files=[])
        job = dict(case_id="recorded", source=self.source.name, output_contract=contract,
                   analyses=[dict(method="describe", outcome="titer")])
        files.publish(self.inbox / "case.json", job)
        self.assertEqual(files.transact(self.opts, runner.study, runner.verify), 2)
        result = files.parse(self.release / "result.json")
        self.assertIsNone(result["fields"])
        self.assertEqual(result["report"], "report.md")
        self.assertIn("analysis_evidence.json", result["artifacts"])
        self.assertFalse(result["contract_valid"])
        self.assertEqual(result["output_contract_check"]["needs_agent_mapping"], ["fields"])
        self.opts.finalize_values = "values.json"
        files.publish(self.work / self.opts.finalize_values, {"fields": {"count": result["n"]}})
        self.assertEqual(files.transact(self.opts, runner.study, runner.verify), 0)
        completed = files.parse(self.release / "result.json")
        self.assertEqual(completed["fields"], {"count": 8})
        self.assertTrue(completed["contract_valid"])
        self.assertTrue(checker.review_case(self.opts))

    def test_documented_plan_and_report_survive_replay_and_detect_changes(self):
        skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        example = json.loads(re.search(r"\x60{3}json\n(.*?)\n\x60{3}", skill, re.S).group(1))
        path = self.inbox / example["source"]
        path.parent.mkdir(parents=True, exist_ok=True)
        rows = ["run,strain,hours,ph,titer,detected"]
        for i in range(36):
            strain, hours, ph = 1 + i//12, 12 + i%8, 6 + (7*i%11)/10
            titer = round(3 + strain + hours*.7 + ph*.3 + (i*19%23)*.1, 4)
            rows.append(f"run-{i},{strain},{hours},{ph},{titer},{'Y' if i%12 < strain*2 else 'N'}")
        files.publish(path, "\n".join(rows))
        self.opts.plan = "study.json"
        files.publish(self.work / self.opts.plan, example)
        result = self.run_case()
        self.assertEqual(len(result["analyses"]), 4)
        report = (self.release / "report.md").read_text(encoding="utf-8")
        for phrase in (files.hashed(path), "Row quality", "Exact duplicates | 0", "Invalid numeric values | 0",
                       "Missing values | 0", "Cramér's V", "Holm p", "RESET-2", "Cook's D", "Brown-Forsythe",
                       "Shapiro-Wilk", "Breusch-Pagan", "HC3 SE", "Non-significance", "individual range",
                       "stochastic ordering", "Row independence", "causality", "outlier sensitivity"):
            self.assertIn(phrase, report)
        self.assertNotIn("{'", report)
        for file in ("raw_snapshot.csv", "cleaned.csv", "row_quality.csv", "descriptives.csv",
                     "posthoc.csv", "assumptions.json", "analysis_evidence.json", "report.md"):
            location = self.release / file
            original = location.read_bytes()
            location.write_bytes(original + b" ")
            with self.assertRaises(ValueError, msg=file):
                checker.review_case(self.opts)
            location.write_bytes(original)
        for name, field in (("strains", "eta_squared"), ("events", "cramers_v"),
                            ("trend", "holm_p"), ("model", "adjusted_r_squared")):
            record = self.release / "analyses.json"
            original = record.read_bytes()
            altered = json.loads(original)
            altered[name]["primary"][field] += .01
            files.publish(record, altered)
            with self.assertRaisesRegex(ValueError, "Raw recomputation"):
                checker.review_case(self.opts)
            record.write_bytes(original)
