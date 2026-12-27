import sys; sys.dont_write_bytecode = True

import secrets
import shutil
import copy
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
try:
    from repair_records import reshape
except ImportError:
    raise
finally:
    sys.path.pop(0)


class AssayShape(unittest.TestCase):
    def setUp(self):
        self.long = dict(batch="lot", id="run", analyte="assay", value="signal",
                         units={"Titer": "g/L", "OD600": ""})
        self.wide = dict(batch="lot", id="run", measurements={
            "absorbance": {"name": "OD600"}, "product": {"name": "Titer", "unit": "g/L"}})
        self.lh = ["lot", "run", "assay", "signal"]
        self.wh = ["lot", "run", "product", "absorbance"]

    def clean(self, spec, header, rows):
        sheet = dict(headers=header, rows=rows)
        before = copy.deepcopy((spec, sheet))
        result = reshape(spec, sheet)
        self.assertEqual(before, (spec, sheet))
        dispositions = [record for field in ("accepted", "duplicates", "quarantine")
                        for record in result[field]]
        self.assertEqual(len(dispositions), result["observations"])
        self.assertEqual(len(set((r["column"], r["row"]) for r in dispositions)), len(dispositions))
        if result["layout"] != "aggregate":
            self.assertEqual(len(dispositions), len(rows) * len(spec.get("measurements", {"signal": 1})))
        return result

    def test_equivalent_long_and_wide_observations(self):
        long = self.clean(self.long, self.lh, [["F07", "004", "Titer", "1.300 ± 0.01 g/L"],
                                               ["F07", "004", "OD600", "0.5"]])
        wide = self.clean(self.wide, self.wh, [["F07", "004", "1.300 ± 0.01 g/L", "0.5"]])
        self.assertEqual([long["layout"], wide["layout"]], ["long", "wide"])
        for first, second in zip(long["accepted"], wide["accepted"]):
            self.assertEqual(first["id"], "004")
            for key in ("batch", "id", "analyte", "value", "state", "uncertainty", "unit", "raw"):
                self.assertEqual(first[key], second[key])
        self.assertEqual(wide["accepted"][0]["column"], "product")
        self.assertEqual(wide["accepted"][0]["value"], "1.300")

    def test_conflict_closure_is_local_to_batch_and_analyte(self):
        result = self.clean(self.wide, self.wh, [
            ["A", "001", "4.00", "0.1"], ["A", "001", "4", "0.10"], ["A", "001", "4.001", "0.1"],
            ["B", "001", "4.001", "ND"], ["B", "1", "4.2", "0"]])
        self.assertEqual([r["row"] for r in result["quarantine"]], [1, 2, 3])
        self.assertTrue(all(r["reason"] == "key_conflict" and r["column"] == "product"
                            for r in result["quarantine"]))
        self.assertEqual([(r["row"], r["kept_row"], r["kept_column"]) for r in result["duplicates"]],
                         [(1, 2, "absorbance"), (3, 2, "absorbance")])
        self.assertEqual([r["id"] for r in result["accepted"] if r["analyte"] == "Titer"],
                         ["001", "1"])

    def test_invalid_token_blocks_the_matching_valid_partner(self):
        result = self.clean(self.long, self.lh, [["F07", "07", "Titer", "2.6"],
                                                ["F07", "07", "Titer", "2.6 mg/L"],
                                                ["F07", "07", "OD600", "0.6"]])
        self.assertEqual([r["reason"] for r in result["quarantine"]], ["key_conflict"] * 2)
        self.assertEqual(result["quarantine"][1]["cell_issue"], "invalid_reading")
        self.assertEqual(result["accepted"][0]["analyte"], "OD600")

    def test_missingness_never_equals_zero_or_another_class(self):
        for a, b in (("0", "-999"), ("ND", "NA"), ("<LOD", "<LOQ"), ("", "0"),
                     ("<0.5", "<0.1"), ("0", "0 ± 0"), ("1 ± 0.01", "1 ± 0.1")):
            with self.subTest(first=a, second=b):
                result = self.clean(self.long, self.lh, [["A", "01", "Titer", x] for x in (a, b)])
                self.assertEqual(len(result["quarantine"]), 2)
                self.assertFalse(result["duplicates"])

    def test_summary_signals_preempt_even_a_forced_raw_layout(self):
        for headings in (["strain", "Titer_mean", "SD", "n"], ["strain", "median (g/L)"],
                         ["\u83cc\u682a", "\u5747\u503c", "\u6807\u51c6\u5dee"], ["strain", "N", "OD600_SD"]):
            data = [["F07"] + ["9"] * (len(headings) - 1)]
            result = self.clean(dict(self.wide, layout="wide"), headings, data)
            self.assertEqual(result["layout"], "aggregate")
            self.assertEqual(result["observations"], 0)
            self.assertEqual(result["accepted"], [])
        result = self.clean({"layout": "aggregate"}, ["strain", "titer"], [["F07", "8 ± 1"]])
        self.assertEqual(result["layout"], "aggregate")

    def test_repair_coordinates_are_in_source_order(self):
        data = [[" F07 ", " 005 ", " Titer ", " 03,500 +/- 0,10 g/L "]]
        result = self.clean(dict(self.long, decimal_mark=","), self.lh, data)
        self.assertEqual(result["accepted"][0]["id"], "005")
        self.assertEqual(result["accepted"][0]["uncertainty"], "0.10")
        self.assertEqual([r["column"] for r in result["repairs"]], [1, 2, 3, 4])
        self.assertEqual(result["repairs"][-1]["after"], "3.500 ± 0.10")
        self.assertEqual([r["before"] for r in result["repairs"]], data[0])

    def test_missing_keys_width_and_unknown_measurements_are_accounted(self):
        result = self.clean(self.long, self.lh, [
            ["", "002", "OD600", ".9"], ["F07", "004", "Km", ".09"],
            ["F07", "003", "Titer"], ["F07", "005", "Titer", "1.0", "extra"],
            ["F07", "006", "Titer", ""]])
        self.assertEqual([r["reason"] for r in result["quarantine"]],
                         ["invalid_key", "unmapped_analyte", "row_width", "row_width"])
        self.assertEqual(result["quarantine"][2]["source_cells"], ["F07", "003", "Titer"])
        self.assertEqual(result["accepted"][0]["state"], "blank")
        self.assertIsNone(result["accepted"][0]["value"])

    def test_invalid_or_mixed_mappings_are_not_guessed(self):
        for mapping in ({}, dict(self.long, layout="wide"), dict(self.long, layout="transpose"),
                        dict(self.long, id="lot"), dict(self.long, batch="study"), dict(self.long, units=[]),
                        dict(self.long, measurements=self.wide["measurements"]), dict(self.long, decimal_mark=";"),
                        dict(self.long, value="no_column"), dict(batch="lot", id="run", measurements={}),
                        dict(batch="lot", id="run", measurements={"assay": {"name": "Titer"},
                                                                   "signal": {"name": "Titer"}})):
            with self.subTest(mapping=mapping), self.assertRaises(ValueError):
                reshape(mapping, {"headers": self.lh, "rows": []})
        for sheet in (dict(headers=["OD600", "OD600"], rows=[]), dict(headers=self.lh, rows=[[1, 2]])):
            with self.assertRaises(ValueError):
                reshape(self.long, sheet)

    def test_exact_decimal_equivalence_prefers_more_precision(self):
        data = [["A", "007", "Titer", t] for t in ("2.500e-4", "0.00025", "0.0002500 g/L")]
        result = self.clean(self.long, self.lh, data)
        self.assertEqual(result["accepted"][0]["raw"], "2.500e-4")
        self.assertEqual(len(result["duplicates"]), 2)
        self.assertFalse(result["quarantine"])

    def test_cli_routes_a_decoded_table_without_site_packages(self):
        name = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
        name.mkdir(parents=True, exist_ok=True)
        try:
            mapping, table = [Path(name) / file for file in ("view.json", "readings.json")]
            mapping.write_bytes(json.dumps(self.long).encode())
            table.write_bytes(json.dumps(dict(headers=self.lh, rows=[["A", "001", "Titer", "2.008"]])).encode())
            proc = subprocess.run([sys.executable, "-B", "-S", str(SCRIPTS / "repair_records.py"), "--reshape",
                                   str(mapping), str(table)], capture_output=True, timeout=20)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(json.loads(proc.stdout)["accepted"][0]["id"], "001")
        finally:
            shutil.rmtree(name, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
