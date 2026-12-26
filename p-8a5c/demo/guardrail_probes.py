import sys; sys.dont_write_bytecode = True

import secrets
import shutil
import tempfile
from pathlib import Path
from unittest import TestCase
from argparse import Namespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
try:
    import assay_series
    import gallery_case as files
    import plot_assays as plot
finally:
    sys.path.pop(0)

check = TestCase()


def readings(root, **chart):
    files.save(root / "runs.csv", "strain,hours,reading\nA,1,2\nA,2,4\nA,3,3\nA,4,5\n"
               "B,5,6\nB,6,5\nB,7,7\nB,8,8\n")
    return dict(case_id="chart", source="runs.csv", chart=dict(y="reading", **chart))


def verified_model(job, root):
    model = assay_series.prepare(job, root)
    check.assertEqual(plot.verify_samples(job, root, model)["source_rows"], 8)
    return model


def truncated_origin(root):
    job = readings(root, family="bar", x="strain", baseline=0)
    verified_model(job, root)
    job["chart"]["baseline"] = 2
    with check.assertRaisesRegex(ValueError, "Only a zero baseline"):
        assay_series.prepare(job, root)


def invented_trend(root):
    job = readings(root, family="line", x="hours", x_kind="numeric")
    verified_model(job, root)
    job["chart"].update(x="strain", x_kind="nominal")
    with check.assertRaisesRegex(ValueError, "coordinate type conflicts with trend"):
        assay_series.prepare(job, root)


def mislabeled_error(root):
    job = readings(root, family="dot", x="strain", error="sd")
    model = verified_model(job, root)
    point = model["series"][0]["points"][0]
    point["err"] /= point["n"] ** 0.5
    with check.assertRaisesRegex(ValueError, "Cell uncertainty changed"):
        plot.verify_samples(job, root, model)


def shifted_histogram(root):
    job = readings(root, family="histogram", bins=3)
    model = verified_model(job, root)
    points = model["series"][0]["points"]
    # Move the maximum to the wrong bin while preserving the displayed total.
    for key in ("n", "y"):
        points[-1][key] -= 1
        points[-2][key] += 1
    with check.assertRaisesRegex(ValueError, "Histogram count changed"):
        plot.verify_samples(job, root, model)


def collapsed_band(root):
    job = readings(root, family="scatter", x="hours", regression="ols")
    model = verified_model(job, root)
    edge = model["series"][0]["regression"]["band"][-1]
    edge["upper"] = edge["mean"]
    with check.assertRaisesRegex(ValueError, "Regression uncertainty changed"):
        plot.verify_samples(job, root, model)


def relabeled_vector(root):
    raw, work, out = (root / name for name in ("input", "work", "release"))
    raw.mkdir()
    work.mkdir()
    job = readings(raw, family="dot", x="strain", error="sd", title="Readings by strain",
                   x_label="Strain", y_label="Reading (g/L)")
    files.save(raw / "task.md", "Compare recorded readings by strain.")
    files.save(raw / "case.json", job)
    opts = Namespace(inbox=raw, bench=work, release=out, plan=None)
    check.assertEqual(files.execute(opts, plot.compose, plot.confirm), 0)
    files.review(opts, plot.confirm)
    path = out / "figure.svg"
    original = path.read_bytes()
    check.assertIn(b"Readings by strain", original)
    path.write_bytes(original.replace(b"Readings by strain", b"Readings by site"))
    proof = files.load_json(out / "inspection.json")
    proof["hashes"][path.name] = files.digest(path)
    files.save(out / "inspection.json", proof)
    with check.assertRaisesRegex(ValueError, "Re-rendered marks differ in figure.svg"):
        files.review(opts, plot.confirm)


PROBES = (
    ("A truncated bar baseline cannot exaggerate the difference", truncated_origin),
    ("Unordered strain labels cannot form a time trend", invented_trend),
    ("Standard errors cannot be passed off as standard deviations", mislabeled_error),
    ("A shifted histogram count fails even when the total still agrees", shifted_histogram),
    ("A collapsed confidence band fails independent regression checks", collapsed_band),
    ("A false vector title fails re-rendering even after the digest is updated", relabeled_vector),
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
