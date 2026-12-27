"""Offline integration checks using generated observations and disposable releases."""
import sys
sys.dont_write_bytecode = True

import argparse
import csv
import html
import json
import random
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
try:
    import analysis_plan as plan
    import cross_check_stats as checker
    import study_charts as charts
    import study_files as files
    import test_contrasts as station
finally:
    sys.path.pop(0)


class Hardening(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.raw, self.work, self.out = (root / name for name in ("input", "work", "output"))
        self.raw.mkdir()
        self.work.mkdir()
        self.options = argparse.Namespace(inbox=self.raw, bench=self.work, release=self.out,
                                          plan="study.json", finalize=None, finalize_values=None)
        self.case = dict(case_id="synthetic", output_contract={})
        self.job = dict(source="measure.csv", record_key="id",
                        analyses=[dict(id="diff", method="welch_t", group="batch", outcome="reading")])
        files.publish(self.raw / "task.md", "Report the estimate and 95% CI.")
        self.sheet(["id", "batch", "tier", "age", "prior", "reading", "event"],
                   ((f"k{i:02}", "AB"[i % 2], "LMH"[i % 3], 28 + i % 3, i + 1,
                     round(0.5 + i * 0.86 + (i % 5) * 1.1 - 0.3 * (i % 2), 3),
                     "Y" if i % 5 < 2 else "N") for i in range(24)))

    def sheet(self, names, rows):
        with (self.raw / "measure.csv").open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(names)
            writer.writerows(rows)

    def prepare(self):
        files.publish(self.raw / "case.json", self.case)
        files.publish(self.work / "study.json", self.job)

    def run_plan(self, expected=0):
        self.prepare()
        errors = StringIO()
        with redirect_stderr(errors):
            code = files.transact(self.options, station.study, station.verify)
        self.assertEqual(code, expected, errors.getvalue())
        return files.parse(self.out / "result.json")

    def cli(self, *args, check=False, expected=0):
        script = "cross_check_stats.py" if check else "test_contrasts.py"
        roots = ["--bench", str(self.work)]
        if "--profile" not in args:
            roots += ["--inbox", str(self.raw), "--release", str(self.out)]
        proc = subprocess.run([sys.executable, "-B", str(SCRIPTS / script), *roots, *args],
                              capture_output=True, timeout=120)
        self.assertEqual(proc.returncode, expected, (proc.stdout + proc.stderr).decode("utf-8", "replace"))
        return proc.stdout

    def reject_change(self, filename, path, value):
        target = self.out / filename
        original = target.read_bytes()
        doc = json.loads(original)
        node = doc
        for key in path[:-1]:
            node = node[key]
        self.assertNotEqual(node[path[-1]], value)
        node[path[-1]] = value
        files.publish(target, doc)
        try:
            with self.assertRaises(ValueError, msg=str(path)):
                checker.review_case(self.options)
        finally:
            target.write_bytes(original)

    def test_ols_compact_receipt_and_cli(self):
        rng = random.Random(711)
        predictors = [f"x{i}" for i in range(8)]

        def rows():
            for i in range(1030):
                x = [rng.uniform(-2, 2) for _ in predictors]
                y = 1 + sum((j + 1) * v / 35 for j, v in enumerate(x)) + rng.gauss(0, 1)
                yield [f"r{i:04}", *x, y]

        self.sheet(["id", *predictors, "y"], rows())
        self.job["analyses"] = [dict(id="model", method="ols", predictors=predictors, outcome="y")]
        self.prepare()
        profile = self.cli("--profile", str(self.raw))
        self.assertLess(len(profile), 4096)
        digest = json.loads(profile)
        self.assertTrue({"ready", "tables", "issues", "required_fields", "required_files", "digest_file",
                         "starter_file"} <= digest.keys())
        self.assertEqual((digest["table_count"], digest["row_count"]), (1, 1030))
        self.assertIn("measure.csv", digest["tables"])
        detail = files.parse(self.work / "profile_full.json")
        self.assertEqual(len(detail["tables"]["measure.csv"]["columns"]), 10)
        for name in ("input_digest.md", "study.starter.json"):
            self.assertGreater((self.work / name).stat().st_size, 0)
        stdout = self.cli("--plan", "study.json").decode("utf-8")
        self.assertTrue(10 <= len(stdout.splitlines()) <= 22, stdout)
        for token in ("case_id", "status", "contract_valid", "result_bytes", "model", "ols", "1030"):
            self.assertIn(token, stdout)
        receipt = self.out / "result.json"
        self.assertLess(receipt.stat().st_size, 28 * 1024)
        self.assertIn(str(receipt.stat().st_size), stdout)
        result = files.parse(receipt)
        self.assertTrue(result["contract_valid"])
        self.assertFalse({"statistics", "summary", "results", "included_keys"} & result.keys())
        full = files.parse(self.out / "analyses.json")
        self.assertEqual(files.parse(self.out / "analysis_evidence.json")["facts"]["analyses"], full)
        self.assertEqual(result["analyses"], result["findings"])
        for scope in ("primary", "sensitivity"):
            raw = full["model"][scope]
            compact = result["analyses"]["model"][scope]
            for key in ("fitted", "residuals", "leverage", "cooks_d", "included_keys"):
                self.assertEqual(len(raw[key]), raw["n"])
                self.assertNotIn(key, compact)
            for key in ("hc3_covariance", "ols_covariance"):
                self.assertEqual(len(raw[key]), 9)
                self.assertNotIn(key, compact)
            self.assertEqual(compact["included_count"], raw["n"])
            self.assertEqual(compact["max_cooks_d"], max(raw["cooks_d"]))
            self.assertEqual(compact["flagged_cooks_count"], sum(d > 4 / raw["n"] for d in raw["cooks_d"]))
            self.assertEqual(compact["full_evidence_file"], "analyses.json")
            self.assertEqual(compact["r_squared"], raw["r_squared"])
        self.assertEqual(full["model"]["primary"]["n"], 1030)
        self.cli("--plan", "study.json", check=True)
        self.reject_change("result.json", ["p_value"], 0.4321)
        self.reject_change("result.json", ["p"], 0.4321)
        self.reject_change("result.json", ["analyses", "model", "primary", "coefficients", 1, "p"], 0.4321)

    def test_confirmed_regression_receipt_and_duplicate_refit(self):
        rng = random.Random(711)
        predictors = [f"x{i}" for i in range(8)]
        rows = []
        for _ in range(1029):
            x = [rng.uniform(-2, 2) for name in predictors]
            y = 1 + sum((j + 1) * v / 35 for j, v in enumerate(x)) + rng.gauss(0, 1)
            rows.append([*x, y])
        names = [*predictors, "y"]
        self.sheet(names, [*rows, rows[0]])
        self.job = dict(source="measure.csv", column_roles=dict.fromkeys(names, "numeric"),
                        design=dict(mode="regression", predictors=predictors, outcome="y",
                                    independent=True, alpha=.05))
        result = self.run_plan()
        self.assertLess((self.out / "result.json").stat().st_size, 35000)
        self.assertFalse({"statistics", "summary", "results"} & result.keys())
        full = files.parse(self.out / "inference.json")
        saved = files.verify_canonical({**self.case, **self.job}, self.raw, self.out)["facts"]
        for name in ("findings", "summary", "statistics", "results"):
            self.assertEqual(saved[name], full)
        self.assertEqual(result["full_evidence_file"], "inference.json")
        model = result["findings"]
        self.assertEqual(model["n"], 1030)
        self.assertEqual(model["full_evidence_file"], "inference.json")
        for key in ("reset2", "r_squared", "alpha", "residual_df"):
            self.assertEqual(model[key], full[key])
        self.assertEqual(model["coefficients"], result["coefficients"])
        self.assertEqual(len(model["coefficients"]), 9)
        for term, source in zip(model["coefficients"], full["coefficients"]):
            self.assertEqual({k: term[k] for k in source}, source)
            for kind in ("ols", "hc3"):
                self.assertAlmostEqual(term[kind + "_t"], term["estimate"] / term[kind + "_se"])
                self.assertEqual(len(term[kind + "_ci"]), 2)
                self.assertTrue(0 <= term[kind + "_p"] <= 1)
        refit = result["duplicate_sensitivity"]["findings"]
        self.assertEqual(refit["n"], 1029)
        self.assertEqual(refit["full_evidence_file"], "duplicate_sensitivity.json")
        for compact, raw in ((model, full), (refit, saved["duplicate_sensitivity"]["findings"])):
            for key in ("fitted", "residuals", "leverage", "cooks_d"):
                self.assertNotIn(key, compact)
                self.assertEqual(len(raw[key]), raw["n"])
            self.assertEqual(compact["max_cooks_d"], max(raw["cooks_d"]))
            self.assertEqual(compact["assumptions"]["influential_count"],
                             len(raw["assumptions"]["influential_rows"]))
        cooks = result["assumptions"]["analyses"]["design"]["cooks_d"]
        self.assertNotIn("distances", cooks)
        self.assertEqual(cooks["flagged_cooks_count"], sum(d > 4 / 1030 for d in full["cooks_d"]))
        self.assertEqual(saved["assumptions"]["analyses"]["design"]["cooks_d"]["distances"], full["cooks_d"])
        self.cli("--plan", "study.json", check=True)
        self.reject_change("result.json", ["findings", "coefficients", 1, "ols_p"], -1)
        self.reject_change("result.json", ["duplicate_sensitivity", "findings", "r_squared"], -1)
        self.reject_change("recalculation.json", ["coefficients", 1, "ols_t"], 999)
        self.reject_change("inference.json", ["residuals", 0], 999)

    def test_exploratory_receipt_preserves_the_entire_holm_family(self):
        self.options.plan = None
        rng = random.Random(711)
        columns = ["batch0", *[f"reading{j}" for j in range(13)]]
        self.sheet(columns, (["ABC"[i % 3], *[rng.gauss(0, 1) for _ in range(13)]] for i in range(60)))
        result = self.run_plan()
        self.assertLess((self.out / "result.json").stat().st_size, 35000)
        self.assertFalse({"profile", "summary", "findings"} & result.keys())
        self.assertEqual(result["tables"], files.parse(self.out / "column_review.json"))
        facts = files.verify_canonical(self.case, self.raw, self.out)["facts"]
        screen = result["exploratory_screen"]
        self.assertEqual(screen["full_evidence_file"], "analysis_evidence.json")
        self.assertEqual(screen["family_size"], 91)
        tests = facts["exploratory_screen"]["tests"]
        self.assertEqual(len(tests), len(screen["tests"]))
        self.assertIn("pairs", tests[0])
        self.assertIn("summaries", tests[0])
        keys = {"id", "dataset", "type", "group", "x", "outcome", "y", "method", "n",
                "estimate", "r", "effect_size", "p", "holm_p", "selection_reason"}
        for summary, source in zip(screen["tests"], tests):
            self.assertIn("assumptions", source)
            self.assertEqual(summary, {k: v for k, v in source.items() if k in keys})
        self.cli(check=True)
        self.reject_change("result.json", ["exploratory_screen", "tests", 0, "holm_p"], -1)
        self.reject_change("analysis_evidence.json", ["facts", "exploratory_screen", "tests", 0,
                                                     "pairs", 0, "p"], -1)
        self.reject_change("column_review.json", ["measure.csv", "columns", "reading0", "distinct"], -1)
        bound = dict(self.case, output_contract={"required": ["overview", "profile", "key_findings"]},
                     result_keys={"overview": "summary"})
        supplied = files.envelope(bound, files.receipt_facts(bound, facts), [], self.out)
        self.assertEqual(supplied["overview"], supplied["profile"])
        self.assertEqual(supplied["profile"], result["tables"])
        self.assertEqual(supplied["key_findings"], screen)

    def test_receipt_thresholds_and_explicit_regression_aliases(self):
        job = dict(self.case, output_contract={"required": ["summary", "model", "statistics", "key_findings"]},
                   result_keys={"model": "results", "key_findings": "findings"})
        for n in (50, 51):
            raw = dict(n=n, cooks_d=[.01] * n, residuals=list(range(n)))
            facts = dict(mode="regression", findings=raw, summary=raw, results=raw, statistics=raw)
            issues = []
            result = files.envelope(job, files.receipt_facts(job, facts), issues, self.raw)
            self.assertEqual(issues, [])
            for key in ("model", "summary", "statistics", "key_findings"):
                self.assertEqual(result[key], result["findings"])
            self.assertEqual("residuals" in result["model"], n == 50)
            if n == 50:
                self.assertEqual(files.receipt_facts(self.case, facts), facts)
        many_copies = dict(mode="regression", findings={"n": 55, "cooks_d": [.01] * 55},
                           duplicate_sensitivity={"omitted_rows": list(range(5, 56)), "reason": "Too few rows"})
        refit = files.receipt_facts(self.case, many_copies)["duplicate_sensitivity"]
        self.assertEqual(refit, {"omitted_count": 51, "reason": "Too few rows"})
        screen = {"tests": [{"id": i, "assumptions": {"test": i}} for i in range(10)]}
        self.assertEqual(files.receipt_facts(self.case, {"exploratory_screen": screen})["exploratory_screen"], screen)

    def test_mupdf_import_noise_does_not_reach_stdout(self):
        original = __import__
        for fallback in (False, True):
            stdout, stderr = StringIO(), StringIO()

            def noisy_import(name, *args, **kwargs):
                if name in ("pymupdf", "fitz"):
                    print(name)
                    if fallback and name == "pymupdf":
                        raise ImportError(name)
                    raise RuntimeError("stop after import")
                return original(name, *args, **kwargs)

            with patch("builtins.__import__", noisy_import), redirect_stdout(stdout), redirect_stderr(stderr):
                with self.assertRaisesRegex(RuntimeError, "stop after import"):
                    charts._mupdf(b"", self.out / "unused.png", "png")
            self.assertEqual(stdout.getvalue(), "")
            self.assertEqual(stderr.getvalue().splitlines(), ["pymupdf", "fitz"] if fallback else ["pymupdf"])

    def test_units_and_missing_cells_do_not_come_from_the_prompt(self):
        self.sheet(["id", "reading", "strength (MPa)", "temp", "duration", "dose", "u", "mass"],
                   ((i, v, i + 10, i + 15, i + 20, i + 25, "µg / L" if i % 2 else "μg/L", i + 2)
                    for i, v in enumerate([0, "?", "#N/A", "missing", "none", 12, 18, 21])))
        self.job.update(units={"temp": "K"}, column_roles={"reading": "numeric",
                        "dose": {"role": "numeric", "unit_column": "u"},
                        "mass": {"role": "numeric", "unit": "kg"}},
                        analyses=[dict(id=f"q{i}", method="describe", outcome=col)
                                  for i, col in enumerate(["reading", "strength (MPa)", "temp", "duration",
                                                           "dose", "mass"])])
        self.job["analyses"][3]["unit"] = "s"
        items = self.run_plan()["analyses"]
        self.assertEqual(items["q0"]["unit"], "unit unspecified")
        self.assertNotIn("%", items["q0"]["unit"])
        self.assertEqual(items["q0"]["primary"]["n"], 4)
        self.assertEqual(items["q0"]["primary"]["mean"], 12.75)
        self.assertEqual([items[i]["unit"] for i in ("q1", "q2", "q3", "q5")], ["MPa", "K", "s", "kg"])
        self.assertEqual(items["q4"]["unit"].replace("µ", "μ").replace(" ", ""), "μg/L")
        with (self.out / "row_quality.csv").open(encoding="utf-8-sig", newline="") as handle:
            ledger = list(csv.DictReader(handle))
        self.assertEqual(ledger[0]["missing_cols"], "")
        for row in ledger[1:5]:
            self.assertEqual(row["missing_cols"], "reading")
            self.assertEqual(row["invalid_numeric_cols"], "")
        report = (self.out / "report.md").read_text(encoding="utf-8")
        for label in ("unit unspecified", "MPa", "kg"):
            self.assertIn(label, report)
        self.assertTrue(checker.review_case(self.options))

    def test_declared_units_override_header_and_recheck(self):
        units = {"Age (day)": "days", "Cement (kg/m^3)": "kg/m3",
                 "Strength (MPa)": "megapascals", "Metric (A)": "score"}
        self.sheet(["id", *units], ((i, i + 1, 100 + i, 20 + i, i / 2) for i in range(12)))
        self.job.update(units=units, analyses=[dict(id=f"q{i}", method="describe", outcome=name)
                                              for i, name in enumerate(units)])
        items = self.run_plan()["analyses"]
        for i, mean in enumerate((6.5, 105.5, 25.5, 2.75)):
            item = items[f"q{i}"]
            self.assertEqual(item["status"], "completed")
            self.assertEqual((item["primary"]["n"], item["primary"]["mean"]), (12, mean))
            self.assertNotEqual(item["unit"], "unit unspecified")
        self.assertEqual(items["q3"]["unit"], "score")
        self.assertTrue(checker.review_case(self.options))

    def test_header_fallback_and_equivalent_units_do_not_rescale(self):
        for label in ("Group (A)", "Score (N)", "Ratio (M)", "Grade (C)", "Value (V)"):
            self.assertFalse(plan.column_units([{label: "1"}], [label], {}, label), label)
        for unit in ("MPa", "cm", "kg", "g/L", "kg/m^3", "day", "%", "°C"):
            label = f"Reading ({unit})"
            self.assertTrue(plan.column_units([{label: "1"}], [label], {}, label), label)
        label = "Index (day)"
        for config, spec in (({"units": {label: "score"}}, {}),
                             ({"column_roles": {label: {"role": "numeric", "unit": "score"}}}, {}),
                             ({}, {"unit": "score"})):
            self.assertEqual(plan.column_units([{label: "1"}], [label], config, label, spec), {"score"})
        for spellings in (("kg/m^3", "kg/m3", "kg/m³"), ("m^-3", "m⁻³"), ("cm^2", "cm2", "cm²"),
                          ("day", "days", "d"), ("h", "hr", "hour", "hours"),
                          ("min", "mins", "minute", "minutes"), ("s", "sec", "second", "seconds"),
                          ("°C", "degC"), ("%", "percent"), ("MPa", "megapascals")):
            with self.subTest(spellings=spellings):
                rows = {i: {"y": f"{i + 1} {unit}", "y_unit": unit} for i, unit in enumerate(spellings)}
                view, _, conflicts = plan.unit_view(rows, rows[0], {"units": {"y": spellings[0]}},
                                                     {"outcome": "y"}, "describe")
                self.assertFalse(conflicts)
                self.assertEqual([float(r["y"]) for r in view.values()], list(range(1, len(rows) + 1)))

    def test_sampling_unit_codes_allow_welch_but_physical_units_block(self):
        def measurements(labels, column="unit"):
            self.sheet(["id", "batch", "reading", column],
                       ((i, "AB"[i % 2], i + i % 3 / 3, labels[i % 2]) for i in range(12)))

        measurements(("U1", "U2"))
        item = self.run_plan()["analyses"]["diff"]
        self.assertEqual(item["unit"], "unit unspecified")
        self.assertEqual((item["primary"]["method"], item["primary"]["n"]), ("welch_t", 12))
        self.assertTrue(checker.review_case(self.options))
        for labels in (("lab1", "lab2"), ("plant_A", "plant_B"), ("Pa", "lab1")):
            measurements(labels)
            self.assertEqual(plan.calculate(self.job, self.raw)["analyses"]["diff"]["unit"], "unit unspecified")
        for role in ("identifier", {"role": "categorical_coded"}):
            measurements(("Pa", "pA"), "units")
            job = dict(self.job, column_roles={"units": role})
            self.assertEqual(plan.calculate(job, self.raw)["analyses"]["diff"]["unit"], "unit unspecified")
        for column, labels in (("unit", ("mg/m3", "ug/m3")), ("units", ("Pa", "pA")),
                               ("reading_unit", ("m", "M")), ("reading_unit", ("U1", "U2")),
                               ("reading_unit", ("mg/kg", "ug/kg"))):
            with self.subTest(column=column, labels=labels):
                measurements(labels, column)
                with self.assertRaisesRegex(ValueError, "Mixed units in reading") as caught:
                    plan.calculate(self.job, self.raw)
                message = str(caught.exception)
                self.assertTrue(message.isascii())
                for unit in labels:
                    self.assertIn(unit, message)
        measurements(("U1", "U2"))
        self.job["analyses"][0]["unit_column"] = "unit"
        with self.assertRaisesRegex(ValueError, "Mixed units in reading"):
            plan.calculate(self.job, self.raw)

    def test_python3_documentation_and_receipt_continuation(self):
        root = SCRIPTS.parent
        bare = r"\bpython\s+(?:-B\b|scripts/)"
        for path in [*root.glob("*.md"), *(root / "docs").glob("*.md"), *SCRIPTS.glob("*.py")]:
            self.assertNotRegex(path.read_text(encoding="utf-8"), bare, path.name)
        skill = (root / "SKILL.md").read_text(encoding="utf-8")
        for command in ("test_contrasts.py --profile /input", "test_contrasts.py --plan study.json",
                        "cross_check_stats.py --plan study.json", "test_contrasts.py --finalize-values contract_values.json"):
            self.assertIn("python3 -B scripts/" + command, skill)
        self.case["output_contract"] = {"required_files": ["custom_memo.txt"]}
        self.prepare()
        stdout = self.cli("--plan", "study.json", expected=2).decode("utf-8")
        self.assertIn("Next: python3 -B scripts/test_contrasts.py ", stdout)
        self.assertIn("--finalize-values contract_values.json", stdout)
        self.assertNotRegex(stdout, bare)

    def test_mixed_unit_column_and_suffixes_block_estimation(self):
        self.job["analyses"] = [dict(id="one", method="describe", outcome="reading")]
        for column, values, expected_units in (
                ("unit", [(1, "mg/m3"), (2, "ug/m3")], ("mg/m3", "ug/m3")),
                ("units", [(1, "Pa"), (2, "pA")], ("Pa", "pA")),
                ("note", [("1 mg/kg", ""), ("2ug/kg", "")], ("mg/kg", "ug/kg"))):
            with self.subTest(column=column):
                self.sheet(["id", "reading", column], [(i, *pair) for i, pair in enumerate(values)])
                with self.assertRaises(ValueError) as caught:
                    plan.calculate(self.job, self.raw)
                for unit in expected_units:
                    self.assertIn(unit, str(caught.exception))

    def test_custom_files_and_explicit_binding_under_allowlist(self):
        names = ["analysis_report.md", "cleaned_data.csv", "quality_report.json", "figure.png",
                 "custom.md", "legend.md", "model.pdf", "fig.svg", "checks.json", "replay.py"]
        self.case["output_contract"] = dict(required_files=names, allowed_files=["result.json", *names])
        self.job["file_bindings"] = {"custom.md": "report.md", "checks.json": "assumptions.json"}
        result = self.run_plan()
        self.assertEqual(result["status"], "completed")
        self.assertTrue(result["contract_valid"])
        self.assertEqual(set(files.inventory(self.out)), {"result.json", *names})
        for alias, canonical in (("analysis_report.md", "report.md"), ("cleaned_data.csv", "cleaned.csv"),
                                 ("quality_report.json", "analysis_evidence.json"), ("custom.md", "report.md"),
                                 ("checks.json", "assumptions.json"), ("fig.svg", "plot_diff.svg"),
                                 ("replay.py", "reproduce.py")):
            self.assertEqual((self.out / alias).read_bytes(), (self.work / "evidence" / canonical).read_bytes())
        self.assertTrue((self.out / "legend.md").read_text(encoding="utf-8").strip())
        self.assertTrue((self.out / "figure.png").read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertTrue((self.out / "model.pdf").read_bytes().startswith(b"%PDF-"))
        self.assertTrue(checker.review_case(self.options))

    def test_missing_memo_then_finalize_and_reject_replacement(self):
        memo = self.out / "custom_memo.txt"
        self.case["output_contract"] = dict(required_files=[memo.name])
        self.prepare()
        stdout = self.cli("--plan", "study.json", expected=2).decode("utf-8")
        for token in ("needs_agent_mapping", "missing_files", memo.name, "--finalize-values"):
            self.assertIn(token, stdout)
        draft = files.parse(self.out / "result.json")
        self.assertEqual(draft["status"], "partial")
        self.assertFalse(draft["contract_valid"])
        self.assertEqual(draft["missing_files"], [memo.name])
        for name in ("analyses.json", "plot_diff.svg", "report.md", "reproduce.py", "analysis_evidence.json"):
            self.assertTrue((self.out / name).is_file())
        before = files.hashed(self.out / "analyses.json")
        files.publish(self.work / "values.json", {"case_id": self.case["case_id"]})
        files.publish(memo, "Reviewer checked the source units.")
        foreign = self.out / "unexpected.txt"
        files.publish(foreign, "Do not import this file.")
        self.cli("--finalize-values", "values.json", expected=2)
        self.assertEqual(files.parse(self.out / "result.json"), draft)
        foreign.unlink()
        stdout = self.cli("--finalize-values", "values.json")
        self.assertIn(b"completed", stdout)
        final = files.parse(self.out / "result.json")
        self.assertEqual(final["status"], "completed")
        self.assertTrue(final["contract_valid"])
        self.assertEqual(final["missing_files"], [])
        self.assertIn(memo.name, final["files"])
        self.assertEqual(files.hashed(self.out / "analyses.json"), before)
        self.assertTrue(checker.review_case(self.options))
        files.publish(memo, "Edited after verification.")
        with self.assertRaises(ValueError):
            checker.review_case(self.options)

    def test_partial_question_failures_keep_valid_statistics_and_recheck_reasons(self):
        self.sheet(["id", "batch", "reading", "flat", "dust", "dust_unit"],
                   ((i, "AB"[i % 2], i + (i % 3) / 4, 2 + i % 2, "?" if i == 0 else i,
                     "mg/m3" if i < 6 else "ug/m3") for i in range(12)))
        self.job["analyses"] = [dict(id=name, method="welch_t", group="batch", outcome=col)
                                for name, col in (("Q1", "reading"), ("Q2", "flat"), ("Q3", "dust"))]
        result = self.run_plan()
        items = result["analyses"]
        self.assertEqual(items["Q1"]["primary"]["n"], 12)
        self.assertTrue(0 <= items["Q1"]["primary"]["p"] <= 1)
        self.assertEqual(result["figure"], "plot_Q1.svg")
        report = html.unescape((self.out / "report.md").read_text(encoding="utf-8"))
        for name, n in (("Q2", 12), ("Q3", 11)):
            item = items[name]
            self.assertEqual(item["status"], "unavailable")
            self.assertTrue(item["reason"])
            self.assertIn(item["reason"], report)
            self.assertIn(name, " ".join(result["warnings"]))
            self.assertEqual(item["primary"]["n"], n)
            self.assertEqual(sum(item["primary"]["sizes"].values()), n)
            self.assertEqual(item["excluded_count"], 12 - n)
            self.assertNotIn("p", item["primary"])
            self.assertTrue((self.out / f"plot_{name}.svg").is_file())
        self.assertRegex(items["Q2"]["reason"].lower(), "varia|constant|方差")
        for unit in ("mg/m3", "ug/m3"):
            self.assertIn(unit, items["Q3"]["reason"])
        with (self.out / "row_quality.csv").open(encoding="utf-8-sig", newline="") as handle:
            first = next(csv.DictReader(handle))
        self.assertEqual((first["missing_cols"], first["invalid_numeric_cols"]), ("dust", ""))
        self.assertIn("Q1", checker.review_case(self.options))
        self.reject_change("analyses.json", ["Q3", "reason"], "unsupported")
        self.reject_change("analyses.json", ["Q2", "primary", "summaries", "A", "n"], 99)
        self.reject_change("result.json", ["analyses", "Q3", "status"], "completed")

    def test_all_unavailable_or_invalid_design_still_fails(self):
        bad = dict(id="constant", method="ols", outcome="reading", predictors=["fixed"])
        good = self.job["analyses"][0]
        self.sheet(["id", "batch", "reading", "fixed", "copy"],
                   ((i, "AB"[i % 2], i, 1, i * 2) for i in range(10)))
        singular = dict(id="singular", method="ols", outcome="fixed", predictors=["reading", "copy"])
        small = dict(good, id="tiny", where=[{"column": "reading", "op": "<", "value": 3}])
        mixed = plan.calculate(dict(self.job, analyses=[bad, good, singular, small]), self.raw)["analyses"]
        for name in ("constant", "singular", "tiny"):
            self.assertEqual(mixed[name]["status"], "unavailable")
        self.assertIn("p", mixed["diff"]["primary"])
        for specs in ([bad, singular], [good, dict(bad, predictors=["typo"])],
                      [good, dict(bad, method="new_method")],
                      [good, dict(bad, where=[{"column": "reading", "op": "eval", "value": 1}])]):
            with self.subTest(specs=specs), self.assertRaises((KeyError, ValueError)):
                plan.calculate(dict(self.job, analyses=specs), self.raw)

    def test_diagnostic_plots_include_all_members_and_rationales(self):
        self.case["output_contract"] = dict(required_files=["figure.png"])
        self.job.update(primary_analysis="ols", analyses=[
            self.job["analyses"][0], dict(id="overview", method="describe", outcome="reading"),
            dict(id="pair", method="paired_t", subject="id", before="prior", after="reading"),
            dict(id="assoc", method="pearson", x="prior", y="reading"),
            dict(id="ols", method="ols", predictors=["prior"], outcome="reading"),
            dict(id="cells", method="chi_square", group="batch", outcome="event")])
        result = self.run_plan()
        self.assertEqual(result["figure"], "plot_ols.svg")
        png = (self.out / "figure.png").read_bytes()
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertGreater(int.from_bytes(png[16:20], "big"), 500)
        report = html.unescape((self.out / "report.md").read_text(encoding="utf-8"))
        expected = {"diff": ["IQR", "95% CI"], "overview": ["IQR"], "pair": ["y = x"],
                    "assoc": ["least squares"], "ols": ["residual", "fitted", "Cook's D", "4/n"],
                    "cells": ["100%"]}
        members = files.parse(self.out / "members.json")
        for name, labels in expected.items():
            item = result["analyses"][name]
            self.assertTrue(item["chart_type"] and item["chart_rationale"])
            self.assertIn(item["chart_rationale"], report)
            svg = (self.out / f"plot_{name}.svg").read_bytes()
            tree = ElementTree.fromstring(svg)
            marked = [elem.get("data-member") for elem in tree.iter() if "data-member" in elem.attrib]
            self.assertCountEqual(marked, members[name])
            for label in labels:
                self.assertIn(label.lower(), html.unescape(svg.decode("utf-8")).lower(), name)
        self.assertTrue(checker.review_case(self.options))
        path = self.out / "plot_ols.svg"
        original = path.read_bytes()
        altered = original.replace(b'data-member="k00"', b'data-member="wrong"', 1)
        self.assertNotEqual(original, altered)
        path.write_bytes(altered)
        with self.assertRaises(ValueError):
            checker.review_case(self.options)

    def test_filters_aliases_primary_context_and_threshold(self):
        equality = {"age": 28, "batch": ["A", "B"]}
        comparisons = [{"column": "age", "op": ">=", "value": 29},
                       {"column": "tier", "op": "not_in", "value": ["L"]}]
        self.job.update(title="Synthetic comparison", study_context="Independent observations.",
                        conclusions="Review the decision before release.", practical_threshold=16.125,
                        primary_analysis="focus", analyses=[
                            dict(id="rank", method="mann_whitney_u", group="batch", outcome="reading",
                                 where=comparisons),
                            dict(id="focus", method="t_test", group="batch", outcome="reading", where=equality,
                                 question_text="How different are the batches?", narrative="Compare the two means.",
                                 practical_threshold=11.25),
                            dict(id="kw", method="kruskal_wallis", group="tier", outcome="reading"),
                            dict(id="chi", method="chi2", group="batch", outcome="event"),
                            dict(id="exact", method="fisher_exact", group="batch", outcome="event"),
                            dict(id="aov", method="oneway_anova", group="tier", outcome="reading"),
                            dict(id="reg", method="linear_regression", predictors=["prior"], outcome="reading")])
        result = self.run_plan()
        items = result["analyses"]
        for name, method in {"focus": "welch_t", "rank": "mann_whitney", "kw": "kruskal",
                             "chi": "chi_square", "exact": "fisher", "aov": "anova", "reg": "ols"}.items():
            self.assertEqual(items[name]["primary"]["method"], method)
        for name, remaining in (("focus", 0), ("rank", 1)):
            keys = [f"k{i:02}" for i in range(24) if int(i % 3 != 0) == remaining]
            self.assertEqual(items[name]["primary"]["included_keys"], keys)
            self.assertEqual(items[name]["filter_excluded_count"], 24 - len(keys))
            self.assertTrue(items[name]["filter"])
        p = items["focus"]["primary"]
        self.assertEqual(result["figure"], "plot_focus.svg")
        for top, key in (("sample_size", "n"), ("p_value", "p"), ("confidence_interval", "ci"),
                         ("effect_size", "effect_size")):
            self.assertEqual(result[top], p[key])
        report = html.unescape((self.out / "report.md").read_text(encoding="utf-8"))
        for text in (self.job["title"], self.job["study_context"], self.job["conclusions"],
                     "How different are the batches?", "Compare the two means.", "age", "11.25", "16.125"):
            self.assertIn(text, report)
        self.assertRegex(report.lower(), "above|below|cross|straddl|exceed|低于|高于|跨|超过")
        self.assertTrue(checker.review_case(self.options))
        self.reject_change("analyses.json", ["focus", "filter_excluded_count"], 0)
        self.reject_change("result.json", ["p"], 0.777)
        self.reject_change("result.json", ["confidence_interval", 0], -101)

    def test_requested_summary_aliases_and_short_receipt_keep_complete_data(self):
        self.case["output_contract"] = {"required": ["summary", "parallel", "statistics"]}
        self.job["result_keys"] = {"parallel": "results"}
        self.job["analyses"].append(dict(id="target", method="pearsonr", x="prior", y="reading", primary=True))
        result = self.run_plan()
        raw = files.parse(self.out / "analyses.json")
        for key in ("analyses", "findings", "summary", "statistics", "parallel"):
            self.assertEqual(result[key], raw)
        self.assertEqual(result["figure"], "plot_target.svg")
        self.assertEqual(result["p_value"], raw["target"]["primary"]["p"])
        self.assertTrue(checker.review_case(self.options))

    def test_filter_boundaries_and_non_model_compaction(self):
        self.sheet(["id", "age", "batch", "reading", "reading_unit"],
                   ((f"{i:03}", i, "A", i / 2, "mg/L" if i <= 50 else "ug/L") for i in range(52)))
        predicates = [("age", ">", -1), ("age", "<=", 50), ("batch", "==", "A"),
                      ("id", "!=", "000"), ("age", ">=", 0), ("age", "<", 51),
                      ("batch", "in", ["A", "B"]), ("age", "not_in", [99])]
        self.job.update(primary_question="fifty", analyses=[
            dict(id="fifty_one", method="summary", outcome="reading", where=[dict(column="age", op="<", value=51)]),
            dict(id="fifty", method="descriptives", outcome="reading",
                 where=[dict(column=k, op=op, value=v) for k, op, v in predicates])])
        data = plan.calculate(self.job, self.raw)
        self.assertEqual(data["primary_analysis"], "fifty")
        raw = data["analyses"]
        compact = plan.compact_for_receipt(raw)
        self.assertEqual(raw["fifty"]["primary"]["included_keys"], [f"{i:03}" for i in range(1, 51)])
        self.assertEqual(compact["fifty"], raw["fifty"])
        self.assertEqual(compact["fifty_one"]["primary"]["included_count"], 51)
        self.assertNotIn("included_keys", compact["fifty_one"]["primary"])
        self.assertEqual(len(raw["fifty_one"]["primary"]["included_keys"]), 51)
        self.assertEqual(raw["fifty_one"]["unit"], "mg/L")

    def test_suffixes_do_not_turn_corrupt_text_into_measurements(self):
        self.sheet(["id", "reading (baseline)", "dose"],
                   [(0, "12bad", "1.25 mg / kg"), (1, "99 measurement error", "3mg/kg"),
                    (2, "1.5", "2 mg/kg"), (3, "0", "4mg/kg")])
        self.job["analyses"] = [dict(id="reading", method="describe", outcome="reading (baseline)"),
                                dict(id="dose", method="describe", outcome="dose")]
        items = self.run_plan()["analyses"]
        self.assertEqual(items["reading"]["unit"], "unit unspecified")
        self.assertEqual(items["reading"]["primary"]["included_keys"], ["2", "3"])
        self.assertEqual(items["dose"]["unit"], "mg/kg")
        self.assertEqual(items["dose"]["primary"]["n"], 4)
        with (self.out / "row_quality.csv").open(encoding="utf-8", newline="") as handle:
            ledger = list(csv.DictReader(handle))
        self.assertEqual([r["invalid_numeric_cols"] for r in ledger], ["reading (baseline)"]*2 + [""]*2)
        self.assertTrue(checker.review_case(self.options))

    def test_legacy_and_question_local_units_protect_the_entire_audit(self):
        self.sheet(["id", "batch", "reading", "dose", "scale"],
                   [(i, "AB"[i % 2], i+1, i+2, "mg/m3" if i < 5 else "ug/m3") for i in range(10)])
        roles = {"batch": "categorical_coded", "dose": {"role": "numeric", "unit_column": "scale"}}
        design = dict(mode="groups", outcome="dose", group="batch", levels=["A", "B"], independent=True, alpha=.05)
        legacy = dict(source="measure.csv", column_roles=roles, design=design)
        profile, data = station.screen(legacy, self.raw)
        self.assertFalse(profile["confirmed"])
        self.assertIsNone(data)
        self.assertIn("mg/m3", str(profile["issues"]))
        self.assertIn("ug/m3", str(profile["issues"]))
        self.job["analyses"].append(dict(id="bad", method="describe", outcome="dose", column_roles=roles))
        result = self.run_plan()
        self.assertEqual(result["analyses"]["bad"]["status"], "unavailable")
        with (self.out / "descriptives.csv").open(encoding="utf-8", newline="") as handle:
            rows = [r for r in csv.DictReader(handle) if r["column"] == "dose"]
        self.assertTrue(rows)
        self.assertTrue(all(not r["mean"] and not r["sd"] for r in rows))
        self.assertTrue(checker.review_case(self.options))

    def test_required_memo_nested_path_with_closed_schema_and_alias_finalization(self):
        name = "review/memo.txt"
        self.case["output_contract"] = dict(required_files=[name, "quality.json"],
                                            allowed_files=["result.json", name, "quality.json"],
                                            required=["status", "sample_count", "contract_valid"],
                                            additionalProperties=False)
        draft = self.run_plan(2)
        self.assertEqual(draft["status"], "partial")
        memo = self.out / name
        memo.parent.mkdir()
        memo.touch()
        self.options.plan = None
        self.options.finalize = "keys.json"
        files.publish(self.work / "keys.json", {"result_keys": {"sample_count": "sample_size"}})
        with self.assertRaises(ValueError):
            files.transact(self.options, station.study, station.verify)
        files.publish(memo, "Reviewed source dictionary.")
        self.assertEqual(files.transact(self.options, station.study, station.verify), 0)
        result = files.parse(self.out / "result.json")
        self.assertTrue(result["contract_valid"])
        self.assertEqual(result["sample_count"], 24)
        self.assertEqual(set(files.inventory(self.out)), {"result.json", "quality.json", name})
        self.assertEqual(files.parse(self.out / "quality.json")["artifact_sha256"][name], files.hashed(memo))
        self.assertTrue(checker.review_case(self.options))
        files.publish(memo, "Changed")
        with self.assertRaises(ValueError):
            checker.review_case(self.options)
