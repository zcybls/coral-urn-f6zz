import sys; sys.dont_write_bytecode = True

import secrets
import shutil
import tempfile
from pathlib import Path
from unittest import TestCase

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
try:
    import analysis_plan as plan
    import cohort_tests as stats
    import cross_check_stats as audit
    import test_contrasts as gate
finally:
    sys.path.pop(0)

check = TestCase()


def codes_as_slope(root):
    plan.put(root / "readings.csv", "strain,reading\n01,1.2\n02,1.5\n03,1.4\n01,1.1\n02,1.3\n03,1.6\n")
    job = dict(source="readings.csv", design=dict(mode="regression", predictors=["strain"], outcome="reading"),
               semantics={"strain": dict(role="quantitative", confirmed=True, meaning="Strain identifier",
                                         numeric_basis="Stored as integers"),
                          "reading": dict(role="quantitative", confirmed=True, meaning="Observed reading")})
    profile, selected = gate.screen(job, root)
    check.assertIsNone(selected)
    check.assertIn("identifier or category", str(profile["issues"]))


def pair_by_key(root):
    # Row order would pair the extreme baseline for X with an unrelated endpoint.
    plan.put(root / "visits.csv", "id,visit,value\nX,start,900\nC,end,8\nA,start,2\nD,end,8\n"
             "B,start,5\nB,end,5\nA,end,3\nC,start,4\nD,start,5\n")
    spec = dict(analysis_id="paired", method="paired_t", subject="id", condition="visit",
                levels=["start", "end"], outcome="value")
    result = plan.calculate(dict(case_id="visits", source="visits.csv", analyses=[spec]), root)
    estimate = result["analyses"]["paired"]["primary"]
    check.assertEqual(estimate["included_keys"], list("ABCD"))
    check.assertEqual(estimate["marginal_means"]["start"]["n"], 5)
    check.assertAlmostEqual(estimate["mean_difference"], 2.0)
    check.assertIn("X", [row["key"] for row in result["exclusions"]])


def repeated_endpoint(root):
    path = root / "paired.csv"
    plan.put(path, "id,visit,value\nA,pre,2\nA,post,4\nB,pre,2\nB,post,5\nC,pre,5\nC,post,6\n")
    spec = dict(analysis_id="change", method="paired_t", subject="id", condition="visit",
                levels=["pre", "post"], outcome="value")
    job = dict(case_id="duplicate", source=path.name, analyses=[spec])
    check.assertEqual(plan.calculate(job, root)["analyses"]["change"]["primary"]["n"], 3)
    with path.open("a", encoding="utf-8") as stream:
        stream.write("B,post,7\n")
    with check.assertRaisesRegex(ValueError, "Duplicate subject"):
        plan.calculate(job, root)


def false_significance(root):
    table = [[3, 7], [4, 6]]
    result = stats.binary(table)
    audit.event_check(table, 0.05, result)
    check.assertGreater(result["fisher_p"], 0.05)
    result["fisher_p"] = 0.001
    with check.assertRaisesRegex(ValueError, "Fisher two-sided probability"):
        audit.event_check(table, 0.05, result)


def omitted_correction(root):
    samples = {"A": [2, 3, 5, 6, 4], "B": [4, 6, 8, 5, 9], "C": [7, 9, 8, 11, 10]}
    result = stats.compare(samples)
    audit.group_check(samples, 0.05, result)
    pair = min(result["pairs"], key=lambda p: p["p"])
    check.assertGreater(pair["holm_p"], pair["p"])
    pair["holm_p"] = pair["p"]
    with check.assertRaisesRegex(ValueError, "Holm p"):
        audit.group_check(samples, 0.05, result)


def deflated_uncertainty(root):
    predictors = {"hours": list(range(12))}
    outcome = [2, 2.5, 3.4, 3.1, 4.7, 4.2, 5.5, 6.8, 7.8, 6.9, 8.2, 11.4]
    result = stats.fit(predictors, outcome)
    audit.verify_fit(predictors, outcome, 0.05, result)
    result["coefficients"][1]["hc3_se"] *= 0.5
    with check.assertRaisesRegex(ValueError, r"Numeric mismatch at coefficients\[1\]\.hc3_se"):
        audit.verify_fit(predictors, outcome, 0.05, result)


PROBES = (
    ("Numeric identifiers cannot stand in for a measured predictor", codes_as_slope),
    ("Shuffled observations and a missing endpoint cannot distort the paired effect", pair_by_key),
    ("A conflicting repeat visit cannot be silently averaged", repeated_endpoint),
    ("An invented significant Fisher p-value fails exact recalculation", false_significance),
    ("A raw probability cannot replace a Holm-adjusted probability", omitted_correction),
    ("Understated regression uncertainty fails an independent HC3 refit", deflated_uncertainty),
)


def main():
    passed = 0
    for label, probe in PROBES:
        root = Path(tempfile.gettempdir()).resolve() / ("inference-probe-" + secrets.token_hex(6))
        root.mkdir()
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
