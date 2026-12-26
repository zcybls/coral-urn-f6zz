import sys; sys.dont_write_bytecode = True

import secrets
import shutil
import tempfile
from pathlib import Path
from unittest import TestCase
import sqlite3
from argparse import Namespace
from contextlib import closing

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
try:
    import analysis_plan as plan
    import desk_case
    import reconcile_runs
    import verify_release
finally:
    sys.path.pop(0)

check = TestCase()


def unavailable_ratios(root):
    path = root / "readings.csv"
    plan.put(path, "total,volume\n0,2\n,2\ninvalid,2\n7,0\n6,2\n")
    _, rows = plan.records(path)
    plan.derive(rows, {"ratio": "total / volume"})
    check.assertEqual([row["ratio"] for row in rows], [0, None, None, None, 3])


def disguised_write(root):
    db = root / "snapshot.sqlite"
    with closing(sqlite3.connect(db)) as connection:
        connection.executescript("CREATE TABLE readings (id TEXT); INSERT INTO readings VALUES ('R1');")
        connection.commit()
    before = db.read_bytes()
    query = "WITH subset AS (SELECT id FROM readings) "
    check.assertEqual(plan.records(db, sql=query + "SELECT * FROM subset")[1], [{"id": "R1"}])
    with check.assertRaisesRegex(ValueError, "unauthorized SQLite query"):
        plan.records(db, sql=query + "DELETE FROM readings WHERE id IN (SELECT id FROM subset)")
    check.assertEqual(db.read_bytes(), before)


def multiplied_join(root):
    left = [{"run": "R1", "value": value} for value in (3.2, 3.5)]
    right = [{"run": "R1", "site": site} for site in ("North", "South")]
    rule = {"on": "run", "validate": "many_to_one"}
    check.assertEqual(len(plan.join(left, right[:1], rule, [])), 2)
    with check.assertRaisesRegex(ValueError, "Right join keys repeat"):
        plan.join(left, right, rule, [])


def conflicting_mirror(root):
    # A float comparison would round away the discrepancy in R2.
    records = [{"run": "R1", "total": "2.00"}, {"run": "R2", "total": "1.0000000000000001"}]
    mirror = [{"run": "R1", "total": "2"}, {"run": "R2", "total": "1"}]
    excluded = []
    kept = plan.reconcile_mirror(records, mirror, "run", ["total"], excluded)
    check.assertEqual(kept, records[:1])
    check.assertEqual([(item["key"], item["reason"]) for item in excluded], [("R2", "mirror conflict")])


def paired_release(root):
    raw, work, out = (root / name for name in ("input", "work", "release"))
    raw.mkdir()
    work.mkdir()
    spec = dict(analysis_id="change", method="paired_t", subject="run", before="start", after="end")
    job = dict(case_id="paired", source="runs.csv", record_key="run", analyses=[spec])
    plan.put(raw / "task.md", "Estimate the average change for complete pairs.")
    plan.put(raw / "case.json", job)
    plan.put(raw / "runs.csv", "run,start,end\nA,2,5\nB,4,5\nC,5,5\nD,4,6\nE,99,\n")
    opts = Namespace(inbox=raw, bench=work, release=out, plan=None)
    check.assertEqual(desk_case.transaction(opts, reconcile_runs.analyze, verify_release.audit), 0)
    check.assertTrue(plan.check_outputs(job, raw, out)["complete"])
    return job, raw, out


def forged_estimate(root):
    job, raw, out = paired_release(root)
    # Alter both saved copies so comparing one summary with the other would pass.
    for name in ("analyses.json", "result.json"):
        path = out / name
        data = plan.read(path)
        analyses = data if name == "analyses.json" else data["analyses"]
        analyses["change"]["primary"]["mean_difference"] += 0.5
        plan.put(path, data)
    with check.assertRaisesRegex(ValueError, "Raw recomputation differs in analyses"):
        plan.check_outputs(job, raw, out)


def unmatched_plot_member(root):
    job, raw, out = paired_release(root)
    path = out / "plot_data.json"
    data = plan.read(path)
    keys = data["change"]["included_keys"]
    check.assertEqual(set(keys), set("ABCD"))
    keys.append("E")
    plan.put(path, data)
    with check.assertRaisesRegex(ValueError, "Raw recomputation differs in plot_data"):
        plan.check_outputs(job, raw, out)


PROBES = (
    ("Missing, malformed and undefined ratios stay distinct from observed zero", unavailable_ratios),
    ("A write hidden behind a read-only query prefix leaves the database intact", disguised_write),
    ("Duplicate lookup keys cannot multiply observations", multiplied_join),
    ("A small but real discrepancy excludes only the conflicting record", conflicting_mirror),
    ("Matching edits to both estimates fail raw-data verification", forged_estimate),
    ("An unpaired record cannot enter the plotted cohort", unmatched_plot_member),
)


def main():
    passed = 0
    for label, probe in PROBES:
        root = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
        root.mkdir(parents=True, exist_ok=True)
        try:
            probe(root)
        except Exception as exc:
            print(f"FAIL  {label} ({type(exc).__name__}: {exc})", file=sys.stderr)
        else:
            passed += 1
            print(f"PASS  {label}")
        finally:
            shutil.rmtree(root, ignore_errors=True)
        if root.exists():
            raise RuntimeError(f"Could not clean up {root}")
    print(f"GUARDRAIL PROBES: {passed}/{len(PROBES)} passed")
    return 0 if passed == len(PROBES) == 6 else 1


if __name__ == "__main__":
    raise SystemExit(main())
