import sys; sys.dont_write_bytecode = True

import csv
import json
from pathlib import Path
import secrets
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
try:
    import analysis_plan as plan
    import study_evidence as evidence
    import study_report
    from study_files import hashed
finally:
    sys.path.pop(0)

try:
    from scipy import stats
except ImportError:
    stats = None


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.gettempdir()) / ("evidence-test-" + secrets.token_hex(6))
        root.mkdir()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        self.incoming, self.stage = root / "materials", root / "release"
        self.incoming.mkdir()
        self.stage.mkdir()
        self.source = self.incoming / "readings.csv"
        self.source.write_text(
            "strain,titer,hours\n"
            "1,1.100,01\n1,2.2,2\n1,3.3,3\n1,4.4,4\n"
            "2,4.1,5\n2,4.1,5\n2,5.2,6\n2,6.3,7\n"
            "3,7.2,8\n3,8.3,9\n3,9.4,10\n3,99,11\n"
            "3,NA,12\n3,bad,13\n", encoding="utf-8")

    def read(self, name):
        with (self.stage / name).open(encoding="utf-8", newline="") as handle:
            return list(csv.DictReader(handle))

    def test_ledgers_clean_without_rewriting_source_or_deleting_outliers(self):
        original = hashed(self.source)
        job = dict(source="readings.csv", column_roles={"titer": "numeric"},
                   analyses=[dict(method="describe", outcome="titer")])
        facts = dict(analyses={"yield": {"primary": {"n": 12}}})
        update = evidence.emit(job, self.incoming, self.stage, facts)
        self.assertEqual(hashed(self.source), original)
        self.assertEqual(hashed(self.stage / "raw_snapshot.csv"), original)
        self.assertTrue(all((self.stage / f).is_file() for f in evidence.FILES.values()))
        raw, cleaned, audit = [self.read(name) for name in ("raw_snapshot.csv", "cleaned.csv", "row_quality.csv")]
        self.assertEqual(raw[0]["titer"], "1.100")
        self.assertEqual(cleaned[0]["titer"], "1.1")
        self.assertEqual(len(cleaned), len(raw))
        self.assertEqual([r["titer"] for r in cleaned[-3:]], ["99", "", ""])
        self.assertEqual(audit[-2]["missing_cols"], "titer")
        self.assertEqual(audit[-1]["invalid_numeric_cols"], "titer")
        self.assertEqual(audit[-1]["missing_cols"], "")
        self.assertTrue(audit[4]["exact_duplicate_group"])
        self.assertEqual(audit[4]["exact_duplicate_group"], audit[5]["exact_duplicate_group"])
        self.assertIn("Tukey", audit[-3]["outlier_flags"])
        self.assertIn("Modified-Z", audit[-3]["outlier_flags"])
        self.assertEqual(update["quality_summary"]["duplicate_groups"], 1)
        readings = [r for r in self.read("descriptives.csv") if r["column"] == "titer"]
        self.assertEqual([r["n"] for r in readings], ["12", "4", "4", "4"])
        self.assertEqual(readings[0]["missing"], "1")
        self.assertAlmostEqual(float(readings[1]["mean"]), 2.75)
        self.assertTrue(all(readings[0][k] for k in ("q1", "q3", "iqr", "sd", "skewness")))
        self.assertEqual(evidence.verify(job, self.incoming, self.stage, facts), update)
        if "diagnostics.svg" in update["figure_hashes"]:
            self.assertEqual(update["figure_hashes"]["diagnostics.svg"], hashed(self.stage / "diagnostics.svg"))
        else:
            self.assertTrue(update["warnings"])
        (self.stage / "cleaned.csv").write_text("tampered", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "cleaned.csv"):
            evidence.verify(job, self.incoming, self.stage, facts)

    def test_duplicate_justification_and_optional_plot_warning(self):
        job = dict(datasets={"readings": {"source": "readings.csv", "cleaning": {"duplicate_policy": "drop_exact"}}},
                   analyses=[dict(dataset="readings", method="describe", outcome="titer")])
        with self.assertRaisesRegex(ValueError, "justification"):
            evidence.emit(job, self.incoming, self.stage, {})
        job["datasets"]["readings"]["cleaning"]["justification"] = "The export repeated one source record."
        with patch.dict(sys.modules, {"matplotlib": None}):
            result = evidence.emit(job, self.incoming, self.stage, {})
        self.assertIn("Matplotlib", result["warnings"][0])
        self.assertEqual(len(self.read("cleaned.csv")), 13)
        self.assertEqual(result["quality_summary"]["dropped_exact"], 1)
        self.assertEqual(self.read("row_quality.csv")[5]["retained"], "False")

    @unittest.skipUnless(stats, "SciPy is required to estimate the exploratory screen")
    def test_disclosed_exploration_group_screen_correlations_and_holm(self):
        result = evidence.emit({}, self.incoming, self.stage, {})
        screen = result["exploratory_screen"]
        self.assertEqual(result["analysis_mode"], "exploratory")
        self.assertIn("Exploratory", screen["caveat"])
        self.assertEqual(screen["family_size"], 3, screen["issues"])
        ordered = sorted(screen["tests"], key=lambda row: row["p"])
        self.assertEqual({r["type"] for r in ordered}, {"group_comparison", "correlation"})
        previous = 0
        for i, result in enumerate(ordered):
            previous = min(1, max(previous, result["p"] * (3-i)))
            self.assertAlmostEqual(result["holm_p"], previous)
        self.assertEqual(len(self.read("posthoc.csv")), 6)
        for pair in self.read("posthoc.csv"):
            self.assertTrue(all(pair[k] for k in ("p", "holm_p", "difference", "ci_low", "ci_high", "effect_size")))
        checks = json.loads((self.stage / "assumptions.json").read_text(encoding="utf-8"))
        self.assertEqual(checks["row_independence"], "unverified_from_table_alone")
        self.assertTrue(any("brown_forsythe" in d and len(d["shapiro_wilk"]) == 3
                            for d in checks["analyses"].values()))
        original_holm = plan.holm

        def tamper(rows):
            original_holm(rows)
            if rows:
                rows[0]["holm_p"] = -0.5

        with patch.object(plan, "holm", tamper), self.assertRaisesRegex(ValueError, "Holm"):
            evidence.verify({}, self.incoming, self.stage, {})

    def test_multiple_tables_keep_provenance_and_declared_identifier(self):
        (self.incoming / "batch.csv").write_text("run_id,reading\n0001,7.60\n0002,NA\n", encoding="utf-8")
        job = dict(datasets={"A": "readings.csv", "B": "batch.csv"},
                   analyses=[{"dataset": "A", "outcome": "titer", "method": "describe"},
                             {"dataset": "B", "outcome": "reading", "method": "describe"}])
        result = evidence.emit(job, self.incoming, self.stage, {})
        rows = self.read("cleaned.csv")
        self.assertEqual({r["_source"] for r in rows}, {"A", "B"})
        self.assertEqual(rows[-2]["run_id"], "0001")
        self.assertEqual(rows[-2]["reading"], "7.6")
        self.assertEqual(result["quality_summary"]["total_rows"], 16)

    def test_sql_snapshot_and_primary_view_use_declared_query_and_derived_values(self):
        database = self.incoming / "readings.db"
        db = sqlite3.connect(database)
        try:
            db.execute("CREATE TABLE runs(code TEXT, value REAL, qc TEXT)")
            db.executemany("INSERT INTO runs VALUES (?,?,?)",
                           [("01", 1.25, "pass"), ("02", 1.5, "fail"), ("03", 2, "pass"), ("04", 5, "pass")])
            db.commit()
        finally:
            db.close()
        before = hashed(database)
        job = dict(source="readings.db", sql="SELECT * FROM runs WHERE code < '04' ORDER BY code",
                   columns={"id": "code", "qc": "qc"}, derive={"scaled": "value * 2"},
                   analyses=[dict(id="summary", method="describe", outcome="scaled")])
        base = plan.calculate(job, self.incoming)
        facts = {"analyses": base["analyses"]}
        result = evidence.emit(job, self.incoming, self.stage, facts)
        raw, clean = self.read("raw_snapshot.csv"), self.read("cleaned.csv")
        self.assertEqual([r["code"] for r in raw], ["01", "02", "03"])
        self.assertNotIn("scaled", raw[0])
        self.assertEqual([(r["code"], r["scaled"]) for r in clean], [("01", "2.5"), ("03", "4")])
        self.assertEqual(hashed(database), before)
        self.assertEqual(evidence.verify(job, self.incoming, self.stage, facts), result)

    def test_report_and_cleaned_rows_match_each_dataset_policy(self):
        datasets = {"full": {"source": "readings.csv"},
                    "deduplicated": {"source": "readings.csv",
                                     "cleaning": {"duplicate_policy": "drop_exact",
                                                  "justification": "One record was copied in the export."}}}
        job = dict(datasets=datasets, analyses=[dict(dataset=key, id=key + "_summary", method="describe",
                                                     outcome="hours") for key in datasets])
        data = plan.calculate(job, self.incoming)
        base = plan.report(job, data)
        (self.stage / "report.md").write_bytes(base.encode())
        facts = plan.analysis_facts(data)
        study_report.render(job, self.incoming, self.stage, facts)
        report = (self.stage / "report.md").read_text(encoding="utf-8")
        for key, n in (("full", 14), ("deduplicated", 13)):
            self.assertIn(f"| {key}_summary | {key} | hours | describe | {n} |", report)
            self.assertEqual(sum(r["_source"] == key for r in self.read("cleaned.csv")), n)
            self.assertEqual(sum(r["dataset"] == key and r["retained"] == "True"
                                 for r in self.read("row_quality.csv")), n)
        self.assertEqual(facts["quality_summary"]["retained_rows"], data["n"])
        verified = plan.analysis_facts(plan.calculate(job, self.incoming))
        study_report.render(job, self.incoming, self.stage, verified, base)
        self.assertEqual(verified, facts)

    def test_legacy_geometry_remains_owned_by_the_declared_design(self):
        job = dict(source="readings.csv", design={"mode": "groups", "group": "strain", "outcome": "titer"})
        facts = dict(visual="geometry.json", findings={"assumptions": {"shapiro": {}}})
        evidence.emit(job, self.incoming, self.stage, facts)
        figure = self.stage / "diagnostics.svg"
        self.assertFalse(figure.exists())
        figure.write_text("<svg/>", encoding="utf-8")
        original = hashed(figure)
        update = evidence.emit(job, self.incoming, self.stage, facts)
        self.assertEqual(update["figure_hashes"]["diagnostics.svg"], original)
        self.assertEqual(evidence.verify(job, self.incoming, self.stage, facts), update)


if __name__ == "__main__":
    unittest.main()

