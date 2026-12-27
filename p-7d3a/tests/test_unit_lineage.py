import sys; sys.dont_write_bytecode = True

import argparse
from contextlib import closing, redirect_stderr
from decimal import Decimal, localcontext
import io
from itertools import permutations
from pathlib import Path
import sqlite3
import stat
import unittest

if __package__:
    from .fixture_workspace import workspace
else:
    from fixture_workspace import workspace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
try:
    import repair_records as pipeline
    import repair_workspace as fs
    from repair_cells import converted_reading
    import table_probe
except ImportError:
    raise
finally:
    sys.path.pop(0)


class CleanUnits(unittest.TestCase):
    def setUp(self):
        temp = workspace(self)
        root = temp.resolve()
        self.raw, self.work, self.out = (root / name for name in ("raw", "work", "release"))
        self.raw.mkdir()
        self.options = argparse.Namespace(inbox=self.raw, bench=self.work, release=self.out, plan=None)
        fs.publish(self.raw / "task.md", "Check temperature, instrument power and concentration units.")
        self.mapping = dict(batch="\u6279\u6b21", id="\u7f16\u53f7", analyte="\u6307\u6807", value="\u503c", unit_column="\u5355\u4f4d",
                            units={"\u6e29\u5ea6": "K", "\u529f\u7387": "W", "\u6ef4\u5ea6": "g/L"})
        self.job = dict(case_id="\u6e29\u5ea6-0008", source="\u539f\u59cb.csv", mapping=self.mapping)

    def execute(self):
        fs.publish(self.raw / "case.json", self.job)
        before = fs.inventory(self.raw)
        with redirect_stderr(io.StringIO()):
            code = fs.process_case(self.options, pipeline.clean, pipeline.confirm)
        self.assertEqual(before, fs.inventory(self.raw))
        record = fs.parse(self.out / "result.json")
        self.assertEqual(code, 0 if record["status"] == "completed" else 2)
        return record

    def test_affine_intervals_uncertainties_and_case_sensitive_prefixes(self):
        with localcontext() as context:
            context.prec = 2
            celsius = converted_reading("32.00 ± 1.80 °F", unit="K", source_unit="°F")
            self.assertEqual(Decimal(celsius["value"]), Decimal("273.15"))
            self.assertEqual(Decimal(celsius["uncertainty"]), Decimal("1"))
            interval = converted_reading("[20, 24] °C", unit="K", convert_units=True)
            self.assertEqual((interval["lower"], interval["upper"]), ("293.15", "297.15"))
            self.assertIsNone(interval["value"])
            rate = converted_reading("2.100 mW ± 0.20", unit="W", convert_units=True)
            self.assertEqual((rate["value"], rate["uncertainty"]), ("0.002100", "0.00020"))
            self.assertEqual(converted_reading("2.100 MW", unit="W", convert_units=True)["value"], "2100000")
            self.assertEqual(converted_reading("<0.020 mg/L", unit="g/L", convert_units=True)["limit"], "0.000020")
            self.assertEqual(converted_reading("-999 °C", unit="K", source_unit="°C")["state"], "-999")
            self.assertEqual(converted_reading("ND", unit="K", source_unit="°C")["state"], "ND")

    def test_bad_or_ambiguous_conversions_fail_closed(self):
        for text, source, target in (("0.5 mw", "mw", "W"), ("0.5 mW", "MW", "W"),
                                     ("20 K", "K", "mM"), ("30 °F", "°F", "°C"),
                                     ("[2 ; 1]", "g/L", "mg/L"), ("[-999 ; 1]", "g/L", "mg/L"),
                                     ("1 mW ± 2 MW", "mW", "W")):
            with self.assertRaises(ValueError, msg=text):
                converted_reading(text, source_unit=source, unit=target)

    def test_reordered_equivalent_readings_retain_one_precision_based_value(self):
        spec = dict(batch="B", id="ID", measurements={"OD": dict(name="OD600")})
        for entries in permutations(("1.10", "1.100", "1.1")):
            sheet = dict(headers=["B", "ID", "OD"], rows=[["F07", "007", n] for n in entries])
            result = pipeline.reshape(spec, sheet)
            self.assertEqual(result["accepted"][0]["value"], "1.100")
            self.assertEqual(len(result["duplicates"]), 2)
            sheet["rows"].append(["F07", "007", "1.2"])
            self.assertEqual(len(pipeline.reshape(spec, sheet)["quarantine"]), 4)

    def test_utf16_readonly_table_and_complete_cell_lineage(self):
        data = ("\u6279\u6b21,\u7f16\u53f7,\u6307\u6807,\u503c,\u5355\u4f4d\nF07,００１,\u6e29\u5ea6,[20 ; 21],°C\n"
                "F07,002,\u529f\u7387,1.25,mW\nF07,003,\u529f\u7387,1.25,MW\nF07,004,\u6ef4\u5ea6,0.6 ± 0.1,mg/L\n")
        path = self.raw / self.job["source"]
        path.write_bytes(data.encode("utf-16"))
        path.chmod(stat.S_IREAD)
        self.addCleanup(path.chmod, stat.S_IREAD | stat.S_IWRITE)
        result = self.execute()
        self.assertEqual(result["status"], "completed", result)
        self.assertEqual(result["states"]["interval"], 1)
        lineage = fs.parse(self.out / "lineage.json")
        self.assertEqual(len(lineage), 4)
        self.assertEqual(lineage[0]["cells"][1]["original"], "００１")
        self.assertEqual(len(lineage[0]["cells"]), 5)
        log = fs.parse(self.out / "repairs.json")
        self.assertEqual(sum(r["reason"] == "unit_conversion" for r in log), 4)
        self.assertEqual(fs.parse(self.out / "accepted.json")[3]["uncertainty"], "0.0001")
        fs.publish(self.out / "lineage.json", [])
        with self.assertRaisesRegex(ValueError, "lineage"):
            pipeline.confirm(self.job, self.raw, self.out)

    def test_database_snapshot_readback_and_honest_null(self):
        self.job.update(source="\u6d4b\u91cf.sqlite", table="\u53d1\u9175\u6837\u672c")
        path = self.raw / self.job["source"]
        with closing(sqlite3.connect(path)) as conn:
            conn.execute('CREATE TABLE \u53d1\u9175\u6837\u672c(\u6279\u6b21,\u7f16\u53f7 TEXT,\u6307\u6807,\u503c TEXT,\u5355\u4f4d)')
            conn.executemany('INSERT INTO \u53d1\u9175\u6837\u672c VALUES(?,?,?,?,?)',
                             [("F09", "007", "\u529f\u7387", "0", "mW"), ("F09", "008", "\u529f\u7387", None, "mW")])
            conn.execute("CREATE VIEW summary AS SELECT * FROM \u53d1\u9175\u6837\u672c")
            conn.commit()
        traces, openings = [], []
        connect = sqlite3.connect

        def trace(file, **kwargs):
            openings.append(file)
            db = connect(file, **kwargs)
            db.set_trace_callback(traces.append)
            return db
        with patch.object(table_probe.sqlite3, "connect", side_effect=trace):
            result = self.execute()
        self.assertEqual(result["status"], "completed", result)
        self.assertEqual(result["states"]["blank"], 1)
        self.assertEqual(result["measured_zeros"], 1)
        self.assertTrue(all("mode=ro&immutable=1" in uri for uri in openings))
        self.assertIn("PRAGMA query_only=ON", traces)
        self.assertEqual(fs.parse(self.out / "accepted.json")[0]["id"], "007")
        with self.assertRaises(ValueError):
            table_probe.decode_snapshot(path, "summary")

    def test_thousand_od_measurements_reconcile_without_imputation(self):
        self.job["mapping"] = dict(batch="batch", id="run", measurements={"OD": dict(name="OD600")})
        (self.raw / self.job["source"]).write_bytes(
            ("batch,run,OD\n" + "".join(f"F07,{i:05},{'ND' if i % 8 == 0 else '0.210'}\n"
                                        for i in range(1024))).encode())
        result = self.execute()
        self.assertEqual(result["status"], "completed", result)
        self.assertEqual(result["states"]["ND"], 128)
        self.assertEqual(result["states"]["measured"], 896)
        self.assertEqual(len(fs.parse(self.out / "lineage.json")), 1024)


if __name__ == "__main__":
    unittest.main()
