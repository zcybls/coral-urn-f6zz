import sys; sys.dont_write_bytecode = True

from decimal import Decimal, localcontext
import json
from pathlib import Path
import subprocess
import unittest

LIB = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(LIB))
try:
    from repair_cells import fingerprint, parse_reading
except ImportError:
    raise
finally:
    sys.path.pop(0)


class AssayReadings(unittest.TestCase):
    def test_fermentation_zero_is_distinct_from_all_missing_states(self):
        entries = ["0", "ND", "<LOD", "<LOQ", "NA", "-999", "", "<0.02"]
        parsed = [parse_reading(v, unit="g/L") for v in entries]
        self.assertEqual([r["state"] for r in parsed],
                         ["measured", "ND", "<LOD", "<LOQ", "NA", "-999", "blank", "below_limit"])
        self.assertEqual(len({fingerprint(r) for r in parsed}), len(entries))
        self.assertEqual(parsed[0]["value"], "0")
        self.assertTrue(all(row["value"] is None for row in parsed[1:]))
        self.assertTrue(all(row["uncertainty"] is None for row in parsed))
        self.assertEqual(parsed[-1]["limit"], "0.02")

    def test_titer_precision_survives_short_decimal_context(self):
        raw = "  +012345678901234567890123456789.0001200 ± 0.0000100 g/L  "
        with localcontext() as context:
            context.prec = 3
            parsed = parse_reading(raw, unit="g/L")
        self.assertEqual(parsed, dict(state="measured", value="12345678901234567890123456789.0001200",
                                      uncertainty="0.0000100", unit="g/L", raw=raw, limit=None))
        self.assertEqual(Decimal(parsed["value"]), Decimal("12345678901234567890123456789.00012"))

    def test_kinetic_rate_exponents_and_matching_unit_on_each_part(self):
        data = parse_reading("−1.020E-2 μmol/min +/- 4.00e-5 μmol/min", unit="μmol/min")
        self.assertEqual((data["value"], data["uncertainty"]), ("-0.01020", "0.0000400"))
        self.assertEqual(parse_reading(".03100E+1")["value"], "0.3100")
        self.assertEqual(parse_reading("-0.000±0.00")["value"], "0.000")
        self.assertEqual(parse_reading("0.51", unit="1")["value"], "0.51")
        self.assertEqual(parse_reading("0.51 1", unit="1")["value"], "0.51")

    def test_km_decimal_comma_and_censor_bound(self):
        row = parse_reading("1,200±0,0030 mM", decimal_mark=",", unit="mM")
        self.assertEqual((row["value"], row["uncertainty"]), ("1.200", "0.0030"))
        row = parse_reading("< 0,00100 mM", decimal_mark=",", unit="mM")
        self.assertEqual((row["state"], row["value"], row["limit"]), ("below_limit", None, "0.00100"))
        for raw in ("1,000.5", "12.3", "1,2,3", "1 200,0"):
            with self.assertRaises(ValueError, msg=raw):
                parse_reading(raw, decimal_mark=",")

    def test_od600_sentinel_spellings_record_raw_code(self):
        for raw, state in [(" nd ", "ND"), ("n/a", "NA"), ("< loq", "<LOQ"), ("<lod", "<LOD"),
                           ("−999.0", "-999"), ("-9.99e2", "-999"), ("   ", "blank")]:
            row = parse_reading(raw, unit="OD600")
            self.assertEqual(row["raw"], raw)
            self.assertEqual(row["state"], state)
            self.assertIsNone(row["value"])
        self.assertEqual(parse_reading("-999.001")["state"], "measured")
        self.assertEqual(parse_reading("N/A", unit="A")["state"], "NA")

    def test_malformed_values_and_unconfirmed_titer_units_cannot_pass(self):
        for raw in ("n.d.?", "NA±1", "<LOD +/- 0.3", "-999±0", "<0.1±0.01", "0.4±", "±0.01",
                    "1±0.1±0.2", "0.2±-0.1", "3 +/- +/− 4", "Nan", "-Inf", "2e", "2e-100000000",
                    "-0e-100000000", "1,234", "1_000", "3 mg/L", "3 g/l", "g/L", "<-999", "<=0.03"):
            with self.assertRaises(ValueError, msg=raw):
                parse_reading(raw, unit="g/L")
        for value in (None, 0, 0.25, False):
            with self.assertRaises(ValueError):
                parse_reading(value)
        for options in [dict(decimal_mark=":"), dict(unit=" g/L"), dict(unit="g/L\n"), dict(unit="±")]:
            with self.assertRaises(ValueError):
                parse_reading("2.00", **options)

    def test_conflict_key_ignores_spelling_only(self):
        def key(raw, unit="g/L"):
            return fingerprint(parse_reading(raw, unit=unit))
        self.assertEqual(key("1.500 ± .200 g/L"), key("15e-1 +/- 2e-1"))
        self.assertEqual(key("<.000300"), key("<3e-4"))
        self.assertNotEqual(key("1.50"), key("1.5±0"))
        self.assertNotEqual(key("1.50"), key("1.5", "mg/L"))
        self.assertNotEqual(key("0.00"), key("<0.00"))
        self.assertNotEqual(key("1.00000000000000000000000000004"), key("1.00000000000000000000000000003"))

    def test_single_cell_cli_in_minimal_python(self):
        command = [sys.executable, "-B", "-S", str(LIB / "repair_cells.py")]
        for args, status in [(["--help"], 0), (["--unit", "g/L", "--cell", "8.10+/-0.4 g/L"], 0),
                             (["--unit", "g/L", "--cell", "5 mg/L"], 2)]:
            completed = subprocess.run(command + args, capture_output=True, timeout=15)
            self.assertEqual(completed.returncode, status, completed.stderr)
            if status == 0 and "--unit" in args:
                self.assertEqual(json.loads(completed.stdout)["value"], "8.10")


if __name__ == "__main__":
    unittest.main()
