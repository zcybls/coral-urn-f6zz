import sys; sys.dont_write_bytecode = True

from contextlib import closing
import csv
from pathlib import Path
import sqlite3
from contextlib import ExitStack
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
try:
    from analysis_plan import scratch_directory
    from desk_case import snapshot
    import desk_case as intake
except ImportError:
    raise
finally:
    sys.path.pop(0)


class AssayRegistry(unittest.TestCase):
    def setUp(self):
        contexts = ExitStack()
        self.addCleanup(contexts.close)
        self.root = contexts.enter_context(scratch_directory())
        self.sheet = self.root / "titer.csv"
        self.db = self.root / "assays #1.sqlite"
        self.fields = ["vessel", "strain", "titer", "release"]
        self.job = dict(csv=self.sheet.name, database=self.db.name, table="fermentation",
                        columns=dict(id="vessel", group="strain", value="titer", qc="release"))
        self.rows = [("001", "F07", "3.20", "pass"), ("002", "F07", "4.1", "Pass"),
                     ("010", "F08", "-0.0", " PASS "), ("100", "F10", "-2.0", "pass")]

    def write_sheet(self, rows, header=None):
        with self.sheet.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(header or self.fields)
            writer.writerows(rows)

    def write_db(self, rows):
        with closing(sqlite3.connect(self.db)) as connection:
            connection.execute("CREATE TABLE fermentation(vessel TEXT, strain TEXT, titer, release TEXT)")
            connection.executemany("INSERT INTO fermentation VALUES (?, ?, ?, ?)", rows)
            connection.execute("CREATE VIEW duplicated AS SELECT * FROM fermentation")
            connection.commit()

    def collect(self, case=None):
        before = snapshot(self.root)
        selection = intake.reconcile(case or self.job, self.root)
        self.assertEqual(snapshot(self.root), before)
        return selection

    def test_mirrored_rows_keep_exactly_one_text_id(self):
        self.write_sheet(self.rows)
        self.write_db(self.rows[1:] + [("001", "F07", 3.2, "pass")])
        data = self.collect()
        self.assertFalse(data["excluded"])
        self.assertEqual(data["counts"]["mirrored_ids"], 4)
        self.assertEqual([(row["id"], row["value"]) for row in data["accepted"]],
                         [("001", "3.2"), ("002", "4.1"), ("010", "0"), ("100", "-2")])

    def test_sqlite_live_read_only_and_no_mirror_required(self):
        self.write_db(self.rows)
        del self.job["csv"]
        connect = sqlite3.connect
        openings, queries = [], []

        def trace(filename, **kwargs):
            openings.append((filename, kwargs))
            db = connect(filename, **kwargs)
            db.set_trace_callback(queries.append)
            return db
        with patch.object(intake.sqlite3, "connect", side_effect=trace):
            data = self.collect()
        self.assertTrue(openings[0][1]["uri"])
        self.assertIn("mode=ro", openings[0][0])
        self.assertIn("PRAGMA query_only=ON", queries)
        self.assertEqual(data["counts"]["accepted_ids"], 4)
        self.assertEqual(data["counts"]["mirrored_ids"], 0)

    def test_unmatched_duplicate_and_disagreement_account_for_each_id(self):
        self.write_sheet(self.rows + [self.rows[0], ("016", "F04", "ND", "fail")])
        self.write_db([self.rows[0], ("002", "F09", "4.1", "pass"),
                       ("010", "F08", "0.01", "pass"), ("099", "F08", "4", "pass")])
        result = self.collect()
        self.assertEqual(result["accepted"], [])
        log = {r["id"]: r for r in result["excluded"]}
        self.assertEqual(set(log), {"001", "002", "010", "016", "099", "100"})
        self.assertEqual(log["001"]["rows"]["csv"], [1, 5])
        self.assertEqual(log["001"]["reason"], "duplicate_id")
        self.assertEqual(log["002"]["reason"], "group_mismatch")
        self.assertEqual(log["010"]["reason"], "value_mismatch")
        self.assertEqual(log["016"]["reasons"], ["unmatched_id", "invalid_value", "failed_qc"])
        self.assertEqual(log["099"]["source"], "database")
        self.assertEqual(result["counts"]["reason_counts"]["unmatched_id"], 3)

    def test_unknown_or_malformed_rows_are_auditable(self):
        self.write_sheet([("", "F07", "4", "pass"), (" 12", "F02", "3", "pass"),
                          ("[csv row 1]", "F07", "0", "pass"), ("09", "", "1", "pass"),
                          ("11", "F07", "1"), ("F4", "F07", "2", "pass", "extra")])
        self.job.pop("database")
        self.job.pop("table")
        data = self.collect()
        self.assertEqual(data["accepted"][0]["id"], "[csv row 1]")
        self.assertEqual(len(data["excluded"]), 5)
        self.assertEqual({r["reason"] for r in data["excluded"]},
                         {"missing_id", "invalid_id", "invalid_group", "row_width"})
        self.assertEqual(len({r["id"] for r in data["accepted"] + data["excluded"]}), 6)

    def test_sentinels_and_precision_limits_are_not_imputed(self):
        readings = ["ND", "<LOD", "NA", "", "nan", "Inf", "1e13", "1e-13", "1" * 25,
                    "1e12", "-1e-12", "0.00", "8.40"]
        self.write_sheet([(str(k), "F07", x, "ok") for k, x in enumerate(readings)])
        result = self.collect(dict(csv=self.sheet.name, columns=self.job["columns"], pass_values=["OK"]))
        self.assertEqual(result["counts"]["reason_counts"], {"invalid_value": 9})
        self.assertEqual({item["value"] for item in result["accepted"]},
                         {"1000000000000", "-0.000000000001", "0", "8.4"})

    def test_either_source_can_fail_qc(self):
        self.write_sheet(self.rows)
        self.write_db([self.rows[0][:-1] + ("reject",)] + self.rows[1:])
        result = self.collect()
        self.assertEqual(result["counts"]["accepted_ids"], 3)
        self.assertEqual(result["excluded"][0]["id"], "001")
        self.assertEqual(result["excluded"][0]["reasons"], ["failed_qc"])

    def test_reject_unsafe_tables_paths_and_sidecars(self):
        self.write_sheet(self.rows)
        self.write_db(self.rows)
        for table in ("sqlite_master", "duplicated", "fermentation; DROP TABLE fermentation", ""):
            with self.assertRaises(ValueError):
                self.collect(dict(self.job, table=table))
        with self.assertRaises(ValueError):
            self.collect(dict(self.job, csv="../measure.csv"))
        self.db.with_name(self.db.name + "-wal").write_bytes(b"Pending fermentation measurements")
        with self.assertRaisesRegex(ValueError, "pending"):
            self.collect()

    def test_missing_duplicate_or_overlapping_fields_block_intake(self):
        self.write_db(self.rows)
        self.write_sheet(self.rows, ["vessel", "strain", "strain", "release"])
        with self.assertRaises(ValueError):
            self.collect()
        self.write_sheet(self.rows)
        for columns in ({"id": "vessel"}, dict(self.job["columns"], value="substrate"),
                        dict(self.job["columns"], group="vessel")):
            with self.assertRaises(ValueError):
                self.collect(dict(self.job, columns=columns))
        with self.assertRaises(ValueError):
            self.collect(dict(self.job, pass_values=[]))


if __name__ == "__main__":
    unittest.main()
