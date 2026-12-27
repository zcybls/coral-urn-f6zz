import sys; sys.dont_write_bytecode = True

"""Exercise the table reader and reconciliation checks on offline synthetic data."""

from contextlib import closing
from pathlib import Path
import secrets
import shutil
import sqlite3
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
try:
    import repair_cells as cells
    import repair_records as records
    import table_probe
except ImportError as exc:
    raise ImportError("Keep the table repair scripts together") from exc
finally:
    sys.path.pop(0)


MAPPING = {"batch": "lot", "id": "sample", "missing_codes": [0, "NA"],
           "measurements": {"reading": {"name": "Signal", "unit": "W"}}}


def check(condition, reason):
    if not condition:
        raise AssertionError(reason)


def partition(rows):
    table = {"headers": ["lot", "sample", "reading"], "rows": rows}
    parts = records.reshape(MAPPING, table)
    cells.reconcile(table, MAPPING, parts)
    return table, parts


def missing_values():
    tokens = ["0.00", "", "NA", "ND", "2.0 +/- -0.1"]
    _, parts = partition([["A", str(i), value] for i, value in enumerate(tokens)])
    kept = [(r["quality_state"], r["value"]) for r in parts["accepted"]]
    check(kept == [("measured", "0.00"), ("blank", None), ("invalid_sentinel", None),
                   ("not_detected", None)], "Zero or missingness changed")
    held = [(r["raw"], r["reason"]) for r in parts["quarantine"]]
    check(held == [(tokens[-1], "invalid_reading")], "Invalid uncertainty escaped quarantine")


def censored_bounds():
    known = cells.converted_reading("<LOD", source_unit="mg/L", unit="g/L", limits={"LOD": "0.50"})
    unknown = cells.converted_reading(">ULOQ", unit="g/L")
    check(known["value"] is None and known["upper_bound"] == "0.00050",
          "The converted upper bound became a reading or lost precision")
    check(unknown["value"] is None and unknown["value_bound"] is None and unknown["censor_direction"] == ">",
          "An unknown limit was filled or lost its direction")


def uncertainty_offset():
    row = cells.converted_reading("25 +/- 0.3", source_unit="°C", unit="K")
    check((row["value"], row["uncertainty"]) == ("298.15", "0.3"),
          "The Celsius offset must apply only to the reading")


def conflicting_copies():
    _, parts = partition([["A", "007", "1.2"], ["B", "007", "1.20"], ["A", "007", "1.3"]])
    check([(r["batch"], r["value"]) for r in parts["accepted"]] == [("B", "1.20")],
          "Conflicting copies leaked into the release or displaced another batch")
    check([(r["row"], r["reason"]) for r in parts["quarantine"]] == [(1, "key_conflict"), (3, "key_conflict")],
          "Both conflicting source rows must remain traceable")


def tampered_ledger():
    table, parts = partition([["A", "007", "2.300"]])
    parts["accepted"][0]["id"] = "7"
    try:
        cells.reconcile(table, MAPPING, parts)
    except ValueError as exc:
        check("identifier" in str(exc), str(exc))
    else:
        raise AssertionError("A stripped identifier passed reconciliation")


def readonly_snapshot(root):
    path = root / "readings.sqlite"
    connect = sqlite3.connect
    with closing(connect(path)) as db:
        db.execute("CREATE TABLE readings(sample TEXT, reading REAL)")
        db.execute("INSERT INTO readings VALUES ('007', NULL)")
        db.commit()
    original = path.read_bytes()
    blocked = []

    def attempt_write(*args, **kwargs):
        # Inject a write on the reader's actual connection before its extra query-only pragma.
        connection = connect(*args, **kwargs)
        try:
            connection.execute("UPDATE readings SET reading=0")
        except sqlite3.OperationalError as exc:
            blocked.append("readonly" in str(exc).lower())
        return connection

    with patch.object(table_probe.sqlite3, "connect", attempt_write):
        decoded = table_probe.decode_snapshot(path, "readings")
    check(blocked == [True] and path.read_bytes() == original, "The snapshot admitted a write")
    check(decoded["rows"] == [["007", ""]], "A SQL null became a measurement")


def main():
    root = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
    root.mkdir(parents=True, exist_ok=True)
    root = root.resolve()
    probes = [
        ("Missing and invalid cells stay distinct from zero", missing_values),
        ("Censoring limits stay separate from readings", censored_bounds),
        ("Temperature offsets spare uncertainty widths", uncertainty_offset),
        ("Conflicting copies stay isolated by batch", conflicting_copies),
        ("Reconciliation detects a stripped identifier", tampered_ledger),
        ("SQLite rejects a write to the input snapshot", lambda: readonly_snapshot(root)),
    ]
    passed = 0
    try:
        for name, probe in probes:
            try:
                probe()
            except Exception as exc:
                print(f"FAIL  {name} ({exc})", file=sys.stderr)
            else:
                passed += 1
                print(f"PASS  {name}")
    finally:
        shutil.rmtree(root, ignore_errors=True)
    print(f"GUARDRAIL PROBES: {passed}/{len(probes)} passed")
    return 0 if passed == len(probes) == 6 and not root.exists() else 1


if __name__ == "__main__":
    sys.exit(main())
