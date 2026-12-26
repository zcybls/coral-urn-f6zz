import sys; sys.dont_write_bytecode = True

from contextlib import closing
import json
import math
from pathlib import Path
import sqlite3
import subprocess
from contextlib import ExitStack
import unittest
from unittest.mock import patch

CODE = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(CODE))
try:
    from gallery_case import scratch_directory
    import assay_series as data
except ImportError:
    raise
finally:
    sys.path.pop(0)


class SeriesPreparation(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        directory = stack.enter_context(scratch_directory())
        self.box = directory
        (self.box / "attachments").mkdir()
        self.file = self.box / "attachments" / "growth.csv"
        self.write("strain,hour,OD600,titer\nBR2,8,0.9,3\nBR2,2,0.3,1\nBR1,8,1.2,2\n"
                   "BR1,2,0.4,4\nBR2,8,1.1,5\nBR1,8,1.4,6\n")

    def write(self, text):
        self.file.write_bytes(text.encode("utf-8-sig"))

    def plan(self, **options):
        settings = dict(goal="compare", x="strain", y="titer")
        settings.update(options)
        return dict(source="attachments/growth.csv", chart=settings)

    def read(self, **options):
        return data.prepare(self.plan(**options), self.box)

    def test_category_summary_preserves_order_n_and_sample_sd(self):
        plan = self.read(error="sd", y_label="Titer (g/L)")
        self.assertEqual((plan["family"], plan["n"], plan["y_label"]), ("bar", 6, "Titer (g/L)"))
        self.assertEqual(plan["series"], [dict(label="titer", points=[
            dict(x="BR2", y=3, n=3, err=2), dict(x="BR1", y=4, n=3, err=2)])])
        dot = self.read(family="dot", error="sem")
        self.assertAlmostEqual(dot["series"][0]["points"][1]["err"], 2 / math.sqrt(3))

    def test_time_mean_and_group_identity(self):
        chart = self.read(goal="trend", x="hour", group="strain", y="OD600")
        self.assertEqual([s["label"] for s in chart["series"]], ["BR2", "BR1"])
        self.assertEqual(chart["series"][0]["points"], [dict(x=2, y=0.3, n=1, err=None),
                                                         dict(x=8, y=1, n=2, err=None)])
        self.assertEqual(chart["family"], "line")
        self.assertAlmostEqual(chart["series"][1]["points"][1]["y"], 1.3)

    def test_numeric_relationship_keeps_replicates(self):
        chart = self.read(goal="relationship", x="hour")
        points = chart["series"][0]["points"]
        self.assertEqual(chart["family"], "scatter")
        self.assertEqual([p["y"] for p in points], [1, 4, 2, 3, 5, 6])
        self.assertTrue(all(p["n"] == 1 and p["err"] is None for p in points))

    def test_histogram_edges_shared_and_last_edge_included(self):
        job = self.plan(goal="distribution", group="strain", bins=5)
        del job["chart"]["x"]
        chart = data.prepare(job, self.box)
        self.assertEqual((chart["family"], chart["x_label"], chart["y_label"]),
                         ("histogram", "titer", "Count"))
        self.assertEqual(chart["edges"], [1, 2, 3, 4, 5, 6])
        self.assertEqual([[p["n"] for p in s["points"]] for s in chart["series"]],
                         [[1, 0, 1, 0, 1], [0, 1, 0, 1, 1]])

    def test_constant_distribution_has_a_finite_width(self):
        self.write("titer\n0\n0\n0\n")
        chart = self.read(goal="distribution", x=None)
        self.assertEqual(chart["edges"], [-0.5, 0, 0.5])
        self.assertEqual(sum(p["y"] for p in chart["series"][0]["points"]), 3)

    def test_decline_misleading_encodings(self):
        for options in (dict(family="pie"), dict(family="line"), dict(baseline=2.8),
                        dict(x_kind="numeric"), dict(error="range"), dict(goal="turnover"),
                        dict(goal="trend", x="hour", x_kind="category"),
                        dict(goal="distribution", x=None, bins=0),
                        dict(goal="relationship", x="OD600", error="sd"),
                        dict(goal="distribution", x=None, bins=True)):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.read(**options)

    def test_no_invented_singleton_uncertainty_or_trend(self):
        with self.assertRaisesRegex(ValueError, "at least two observations"):
            self.read(goal="trend", x="hour", group="strain", error="sem")
        self.write("hour,titer\n8,2\n8,3\n")
        with self.assertRaisesRegex(ValueError, "distinct"):
            self.read(goal="trend", x="hour")

    def test_no_dropped_bad_rows_or_ambiguous_headers(self):
        for content in ("", "strain,titer\n", "strain,titer,titer\nBR2,1,2\n", "strain,titer\n,7\n",
                        "strain,titer\nBR1,1,2\n", "strain,titer\nBR1,\n", "strain,titer\nBR1,<LOD\n",
                        "strain,titer\nBR1,inf\n", "strain,titer\nBR1,NaN\n", "strain,growth\nBR1,0\n"):
            self.write(content)
            with self.subTest(table=content), self.assertRaises(ValueError):
                self.read()

    def test_reject_series_beyond_encoding_capacity(self):
        self.write("day,strain,titer\n" + "".join("1,B%d,%d\n" % (i, i) for i in range(8)))
        with self.assertRaisesRegex(ValueError, "seven"):
            self.read(x="day", group="strain")

    def database(self):
        db = self.file.with_name("culture #1.sqlite")
        with closing(sqlite3.connect(db)) as connection:
            connection.executescript('CREATE TABLE "batch data" (strain TEXT, titer REAL);'
                                     'INSERT INTO "batch data" VALUES (\'001\', 5.1), (\'002\', 6.1);'
                                     'CREATE VIEW reading AS SELECT * FROM "batch data";')
        job = self.plan()
        job.update(source="attachments/" + db.name, table="batch data")
        return db, job

    def test_sqlite_uri_guard_pragma_hash_and_leading_zeros(self):
        db, job = self.database()
        before = db.read_bytes()
        trace = []
        real = sqlite3.connect

        def observe(location, **kw):
            self.assertIn("mode=ro", location)
            self.assertTrue(kw["uri"])
            connection = real(location, **kw)
            connection.set_trace_callback(trace.append)
            return connection

        with patch.object(data.sqlite3, "connect", side_effect=observe):
            model = data.prepare(job, self.box)
        self.assertEqual([p["x"] for p in model["series"][0]["points"]], ["001", "002"])
        self.assertEqual(trace[0], "PRAGMA query_only=ON")
        self.assertEqual(before, db.read_bytes())

    def test_sqlite_no_views_statements_or_unmerged_writes(self):
        db, job = self.database()
        for name in ("reading", "sqlite_master", 'batch data"; DROP TABLE "batch data', None):
            with self.subTest(name=name), self.assertRaises(ValueError):
                data.prepare(dict(job, table=name), self.box)
        db.with_name(db.name + "-wal").write_bytes(b"open")
        with self.assertRaisesRegex(ValueError, "checkpointed"):
            data.prepare(job, self.box)

    def test_standalone_preview_without_site_packages(self):
        (self.box / "case.json").write_bytes(json.dumps(self.plan()).encode())
        process = subprocess.run([sys.executable, "-B", "-S", str(CODE / "assay_series.py"),
                                  str(self.box)], capture_output=True, timeout=15)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(json.loads(process.stdout), self.read())


if __name__ == "__main__":
    unittest.main()
