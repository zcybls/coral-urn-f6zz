import sys; sys.dont_write_bytecode = True

import copy
from decimal import ROUND_UP, localcontext
import json
from pathlib import Path
import subprocess
import unittest


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
try:
    from analysis_plan import scratch_directory
    from reconcile_runs import summarize
except ImportError:
    raise
finally:
    sys.path.pop(0)


def titers(numbers, strain="F07"):
    return [{"id": f"{strain}-{index:03}", "group": strain, "value": str(value)}
            for index, value in enumerate(numbers, 1)]


class StrainEstimates(unittest.TestCase):
    def test_primary_contains_every_qc_pass_and_sensitivity_removes_only_flag(self):
        ledger = titers([1, 2, 3, 4, "9.00"])
        before = copy.deepcopy(ledger)
        result = summarize(ledger)
        self.assertEqual(ledger, before)
        self.assertEqual(result["rows"], [
            dict(group="F07", analysis="primary", n=5, mean="3.800", median="3.000", sd="3.114"),
            dict(group="F07", analysis="sensitivity", n=4, mean="2.500", median="2.500", sd="1.291")])
        self.assertEqual(result["flags"], [{"id": "F07-005", "group": "F07", "value": "9.00"}])

    def test_both_fences_are_inclusive_even_before_display_rounding(self):
        for sign in ("", "-"):
            for extra, expected in (("", 4), (".0000001", 3)):
                ledger = titers([0, sign + "1", sign + "2", sign + "7" + extra])
                result = summarize(ledger, places=0)
                self.assertEqual(result["rows"][1]["n"], expected, ledger)
                self.assertEqual(len(result["flags"]), 4 - expected)

    def test_identical_quartiles_do_not_erase_rare_extremes_from_primary(self):
        ledger = titers(["18.2", "6", "6", "6", "6", "6", "-0.1"])
        result = summarize(ledger)
        self.assertEqual(result["rows"][0]["n"], 7)
        self.assertEqual(result["rows"][1]["n"], 5)
        self.assertEqual(result["rows"][1]["sd"], "0.000")
        self.assertEqual([point["id"] for point in result["flags"]], ["F07-001", "F07-007"])

    def test_groups_are_independent_and_rows_reproducible(self):
        first = titers([0, 1, 2, 3, 25], "F18")
        second = titers([98, 99, 100, 101, 10], "F05")
        result = summarize(first + second)
        self.assertEqual(result, summarize(list(reversed(second + first))))
        self.assertEqual([(row["group"], row["analysis"]) for row in result["rows"]],
                         [("F05", "primary"), ("F05", "sensitivity"),
                          ("F18", "primary"), ("F18", "sensitivity")])
        self.assertEqual(result["flags"], [second[-1], first[-1]])

    def test_small_od600_groups_and_undefined_singleton_sd(self):
        result = summarize(titers(["0.000", "0.002", "1.870"]) + titers([".350"], "F08"))
        self.assertFalse(result["flags"])
        self.assertEqual([r["n"] for r in result["rows"]], [3, 3, 1, 1])
        self.assertIsNone(result["rows"][2]["sd"])
        self.assertEqual(result["rows"][3]["median"], "0.350")

    def test_half_even_rounding_and_positive_rounded_zero(self):
        batches = titers(["-0.0005"], "F01") + titers(["2.3335"], "F02") + titers(["2.3345"], "F03")
        with localcontext() as context:
            context.prec = 2
            context.rounding = ROUND_UP
            rows = summarize(batches)["rows"]
        self.assertEqual([r["mean"] for r in rows[::2]], ["0.000", "2.334", "2.334"])
        self.assertEqual(summarize(titers([2, 3]), 0)["rows"][0]["median"], "2")
        self.assertEqual(summarize(titers([3, 4]), 0)["rows"][0]["mean"], "4")

    def test_large_enzyme_activity_offset_preserves_small_sample_variance(self):
        vmax = titers(["9999999999999.00000000001", "9999999999999.00000100001",
                       "9999999999999.00000200001"])
        primary = summarize(vmax, 6)["rows"][0]
        self.assertEqual(primary["sd"], "0.000001")
        self.assertEqual(primary["mean"], "9999999999999.000001")
        self.assertEqual(primary["median"], primary["mean"])
        balanced = titers(["1e12", "-1e12", "1e-12"])
        self.assertEqual(summarize(balanced, 6)["rows"][0]["sd"], "1000000000000.000000")

    def test_reject_illegal_precision_tokens_and_duplicate_ids(self):
        for place in (True, 2.5, "2", -1, 7, None):
            with self.assertRaises(ValueError):
                summarize(titers([3]), place)
        for value in ("", "1_0", "ND", "1e13", "1e-13", "1.000000000000000000000000",
                      "nan", "-Infinity", " 2", "1\n2", "3 g/L"):
            with self.assertRaises(ValueError, msg=repr(value)):
                summarize(titers([value]))
        for ledger in ([], {}, [None], [{}], [dict(group="F07", value=0.2, id="004")],
                       [dict(group="", value="1", id="004")], titers([0]) + titers([2]),
                       [dict(id="007", group=group, value="0.6") for group in ("F07", "F15")]):
            with self.assertRaises(ValueError, msg=repr(ledger)):
                summarize(ledger)

    def test_standalone_ledger_readback_without_site_packages(self):
        with scratch_directory() as area:
            path = area / "od600.json"
            ledger = titers(["0.09", "0.10", "0.11"])
            path.write_bytes(json.dumps(ledger).encode("utf-8"))
            command = [sys.executable, "-B", "-S", str(SCRIPTS / "reconcile_runs.py"), "--ledger",
                       str(path), "--places", "2"]
            run = subprocess.run(command, capture_output=True, timeout=20)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(json.loads(run.stdout), summarize(ledger, 2))


if __name__ == "__main__":
    unittest.main()
