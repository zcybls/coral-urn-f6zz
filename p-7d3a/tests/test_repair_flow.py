import sys; sys.dont_write_bytecode = True

import secrets
import shutil
import argparse
import contextlib
import copy
import csv
from decimal import localcontext
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

if __package__:
    from .fixture_workspace import workspace
else:
    from fixture_workspace import workspace

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
try:
    import repair_records as repair
    import repair_workspace as fs
    import repair_cells as balance
    import repair_cells as graph
except ImportError:
    raise
finally:
    sys.path.pop(0)


class CleanCultureTables(unittest.TestCase):
    def setUp(self):
        area = workspace(self)
        root = area.resolve()
        self.source, self.bench, self.folder = (root / s for s in ("raw", "scratch", "release"))
        self.opts = argparse.Namespace(inbox=self.source, bench=self.bench, release=self.folder, plan=None)
        self.bench.mkdir()
        (self.source / "attachments").mkdir(parents=True)
        (self.source / "environment").mkdir()
        fs.publish(self.source / "task.md", "Reconcile batch titers and preserve detection limits.")
        fs.publish(self.source / "environment" / "resources.yaml", "measure: Titer")
        self.file = self.source / "attachments" / "titers.csv"
        self.header = "batch,run,product,OD600,comment\n"
        text = self.header + (
            "F07,００１,4.200 Â± 0.030 g/L,0,control\n"
            "F07,0\u200b02,ND,<LOD,early\nF07,003,<LOQ,NA,late\n"
            "F07,004,-999,,late\nF07,005,<0.010,0.810,final\n")
        self.file.write_bytes(text.encode("utf-8-sig"))
        self.mapping = dict(batch="batch", id="run", measurements={
            "product": {"name": "Titer", "unit": "g/L"}, "OD600": {"name": "OD600"}})
        self.job = dict(case_id="000-07", source="attachments/titers.csv", mapping=self.mapping,
                        output_contract={"required": ["records", "review", "metadata", "total"],
                                         "expected_files": ["balance.json", "disposition.svg"]},
                        result_keys={"records": "cleaned", "review": "repairs", "metadata": "inspection",
                                     "total": "source_cells"})
        fs.publish(self.source / "case.json", self.job)

    def execute(self, worker=repair.clean):
        fs.publish(self.source / "case.json", self.job)
        before = fs.inventory(self.source)
        with contextlib.redirect_stderr(io.StringIO()):
            code = fs.process_case(self.opts, worker, repair.confirm)
        result = fs.parse(self.folder / "result.json")
        self.assertEqual(result["case_id"], "000-07")
        self.assertEqual(code, 0 if result["status"] == "completed" else 2)
        self.assertEqual(fs.inventory(self.source), before)
        return result

    def test_missingness_uncertainty_and_repair_chain(self):
        result = self.execute()
        self.assertEqual(result["status"], "completed", result)
        self.assertEqual(result["total"], 10)
        self.assertEqual(result["measured_zeros"], 1)
        self.assertEqual(result["states"], dict(measured=3, ND=1, NA=1, blank=1, below_limit=1,
                                                **{"-999": 1, "<LOD": 1, "<LOQ": 1}))
        self.assertEqual(result["source_hashes"], fs.inventory(self.source))
        self.assertEqual(result["split_uncertainties"], 1)
        with (self.folder / result["records"]).open(encoding="utf-8", newline="") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(rows[0]["value"], "4.200")
        self.assertEqual(rows[0]["uncertainty"], "0.030")
        self.assertEqual([r["id"] for r in rows[:3]], ["001", "001", "002"])
        self.assertEqual(rows[1]["value"], "0")
        self.assertEqual(rows[8]["limit"], "0.010")
        self.assertTrue(all(r["value"] == "" for r in rows[2:9]))
        log = fs.parse(self.folder / result["review"])
        self.assertTrue({"bom", "mojibake", "fullwidth_ascii", "zero_width_space", "split_uncertainty"}
                        <= {item["reason"] for item in log})
        self.assertEqual(fs.parse(self.folder / result["decoded"])["rows"][0][-1], "control")
        self.assertFalse(fs.parse(self.folder / "geometry.json")["issues"])

    def test_two_dialects_share_conflicts_only_within_batch(self):
        other = self.file.with_name("late.tsv")
        other.write_bytes(("batch\trun\tproduct\tOD600\tcomment\n"
                           "F07\t001\t5.1\t0.00\tfinal\nF08\t001\t9.2\t0.00\tfinal\n").encode("utf-16"))
        self.job["sources"] = [self.job.pop("source"), dict(file="attachments/late.tsv")]
        result = self.execute()
        self.assertEqual(result["status"], "completed", result)
        self.assertTrue(any("key conflict" in w for w in result["warnings"]))
        self.assertEqual(result["conflict_keys"], 1)
        self.assertEqual(result["disposition"], dict(accepted=11, duplicates=1, quarantine=2))
        rejected = fs.parse(self.folder / "quarantine.json")
        self.assertEqual([r["source_row"] for r in rejected], [1, 1])
        self.assertEqual({r["batch"] for r in rejected}, {"F07"})
        self.assertEqual(len({r["source"] for r in rejected}), 2)
        self.assertEqual({r["reason"] for r in rejected}, {"key_conflict"})
        duplicates = fs.parse(self.folder / "duplicates.json")
        self.assertEqual(duplicates[0]["kept_source"], "attachments/late.tsv")
        self.assertEqual(duplicates[0]["source"], "attachments/titers.csv")
        self.assertEqual(duplicates[0]["source_row"], 1)
        self.assertEqual(duplicates[0]["kept_source_row"], 1)

    def test_summary_has_no_manufactured_population(self):
        self.file.write_bytes("Strain;Mean titer;SD;N\nF07;8.20;0.10;9999\n".encode("utf-8"))
        self.job.pop("mapping")
        self.job["output_contract"] = ["summary", "source_rows", "expanded"]
        result = self.execute()
        self.assertEqual(result["status"], "completed", result)
        self.assertEqual(result["layout"], "aggregate")
        self.assertFalse(result["expanded"])
        self.assertEqual(result["source_rows"], 1)
        self.assertNotIn("source_cells", result)
        self.assertFalse((self.folder / "cleaned.csv").exists())
        self.assertEqual(balance.read_csv(self.folder / "summary.csv")[1], ["F07", "8.20", "0.10", "9999"])

    def test_long_decimal_comma_and_unknown_analytes(self):
        self.file.write_bytes(("lot;vessel;assay;v\nA;002;Titer;2,700 ± 0,060 g/L\n"
                               "B;002;OD600;1,20\nB;002;Km;0,17\n").encode())
        self.job["mapping"] = dict(batch="lot", id="vessel", analyte="assay", value="v",
                                   decimal_mark=",", units={"Titer": "g/L", "OD600": ""})
        result = self.execute()
        self.assertEqual(result["layout"], "long")
        self.assertEqual(result["total"], 3)
        first = fs.parse(self.folder / "accepted.json")[0]
        self.assertEqual((first["value"], first["uncertainty"]), ("2.700", "0.060"))
        self.assertEqual(fs.parse(self.folder / "quarantine.json")[0]["reason"], "unmapped_analyte")

    def test_exact_checksums_even_under_low_decimal_precision(self):
        self.file.write_bytes((self.header + "F07,01,10000000000000000000.0001,0,A\n"
                               "F07,02,-10000000000000000000,0.020,B\n"
                               "F07,03,0.00009,ND,C\n").encode())
        with localcontext() as context:
            context.prec = 2
            result = self.execute()
        self.assertEqual(result["status"], "completed", result)
        totals = fs.parse(self.folder / "balance.json")["decimal_checksums"]
        self.assertEqual({r["analyte"]: r["checksum"] for r in totals},
                         {"Titer": "0.00019", "OD600": "0.020"})

    def test_malformed_width_retained_for_review(self):
        self.file.write_bytes((self.header + "F07,01,5.20\nF08,01,4.30,,Titer\n").encode())
        result = self.execute()
        self.assertEqual(result["disposition"], dict(accepted=2, quarantine=2, duplicates=0))
        self.assertEqual(result["states"]["blank"], 1)
        log = fs.parse(self.folder / "quarantine.json")
        self.assertEqual(log[1]["source_cells"], ["F07", "01", "5.20"])
        self.assertEqual(log[1]["reason"], "row_width")

    def test_ambiguous_legacy_decoder_preserves_warning(self):
        self.file.write_bytes((self.header + "F07,01,5.3,0.8,37 °C\n").encode("cp1252"))
        result = self.execute()
        self.assertEqual(result["status"], "completed", result)
        self.assertIn("Confirm the selected encoding", str(result["warnings"]))
        self.assertEqual(result["uncertainty"], [])
        self.assertEqual(result["disposition"]["accepted"], 2)

    def test_coordinate_set_and_key_checks_reject_omissions(self):
        sheet, spec, parts, _, _ = repair.load_inputs(self.job, self.source)
        for mutation in ("duplicate", "lost", "new_id", "bound", "state"):
            altered = copy.deepcopy(parts)
            accepted = altered["accepted"]
            if mutation == "duplicate":
                accepted.append(accepted[0])
            elif mutation == "lost":
                accepted.pop()
            elif mutation == "new_id":
                accepted[0]["id"] = "1"
            elif mutation == "bound":
                accepted[8]["limit"] = "0.1"
            else:
                accepted[2]["state"] = "measured"
            with self.assertRaises(ValueError, msg=mutation):
                balance.reconcile(sheet, spec, altered)

    def test_saved_evidence_is_reopened(self):
        self.assertEqual(self.execute()["status"], "completed")
        for name, original, changed in [
            ("balance.json", b'"measured_zeros": 1', b'"measured_zeros": 0'),
            ("cleaned.csv", b'"001"', b'"1"'), ("accepted.json", b'"4.200"', b'"4.2"'),
            ("repairs.json", b"mojibake", b"unknown"), ("disposition.svg", b">ND<", b">NA<"),
            ("source_cells.json", b"control", b"review"), ("result.json", b'"total": 10', b'"total": 20')]:
            path = self.folder / name
            data = path.read_bytes()
            self.assertIn(original, data)
            path.write_bytes(data.replace(original, changed, 1))
            with self.assertRaises(ValueError, msg=name):
                repair.confirm(self.job, self.source, self.folder)
            path.write_bytes(data)

    def test_checkpoint_plan_and_closed_result(self):
        self.opts.plan = "mapping.json"
        fs.publish(self.bench / self.opts.plan, {"mapping": self.job.pop("mapping")})
        self.job["output_contract"] = dict(required=["total", "records"], additionalProperties=False)
        first = []

        def watch(job, source, work, stage):
            first.append(fs.parse(self.folder / "result.json"))
            return repair.clean(job, source, work, stage)
        result = self.execute(watch)
        self.assertEqual(first[0]["status"], "partial")
        self.assertFalse(first[0]["contract_valid"])
        self.assertEqual(first[0]["output_contract_check"]["needs_agent_mapping"], ["records", "total"])
        self.assertTrue(result["contract_valid"])
        self.assertEqual([result[k] for k in ("case_id", "status", "total", "records")],
                         ["000-07", "completed", 10, "cleaned.csv"])

    def test_wrong_output_and_input_aliases_block_publication(self):
        self.job["source"] = "../attachments/titers.csv"
        self.assertEqual(self.execute()["status"], "partial")
        self.assertEqual(list(self.folder.iterdir()), [self.folder / "result.json"])
        self.opts.release = self.source / "derived"
        with self.assertRaisesRegex(ValueError, "disjoint"):
            fs.process_case(self.opts, repair.clean, repair.confirm)

    def test_minimal_runtime_cli_and_svg_reinspection(self):
        run = subprocess.run([sys.executable, "-B", "-S", str(SCRIPTS / "repair_records.py"),
                              "--inbox", str(self.source), "--bench", str(self.bench),
                              "--release", str(self.folder)], timeout=30, capture_output=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        totals = subprocess.run([sys.executable, "-B", "-S", str(SCRIPTS / "repair_cells.py"),
                                 str(self.folder / "accepted.json")], capture_output=True, timeout=20)
        self.assertEqual(totals.returncode, 0, totals.stderr)
        self.assertEqual(json.loads(totals.stdout), fs.parse(self.folder / "balance.json")["decimal_checksums"])
        check = subprocess.run([sys.executable, "-B", "-S", str(SCRIPTS / "repair_cells.py"), "--chart",
                                str(self.folder)], capture_output=True, timeout=20)
        self.assertEqual(check.returncode, 0, check.stderr)
        self.assertIn(b'"issues": []', check.stdout)

    def test_preview_uses_a_wider_count_column_when_needed(self):
        bands = graph.strips({"measured": 123456789}, {"duplicates": 11, "quarantine": 4})
        result = graph.render(self.bench / "counts.svg", bands)
        self.assertEqual(result["chosen"], 1)
        self.assertTrue(result["attempts"][0]["issues"])
        self.assertFalse(result["issues"])


class OutputChecks(unittest.TestCase):
    def test_presence_tracks_real_files_and_does_not_override_review(self):
        case = {"case_id": "F07", "output_contract": {"required": ["all_present", "record"],
                "required_files": [{"path": "/app/output/assay/result.csv"}, "result.json"]}}
        facts = {"table": "assay/result.csv"}
        aliases = {"record": "table"}
        pending = fs.delivery_result(case, {}, ["Inspecting"], aliases)
        self.assertFalse(pending["all_present"])
        name = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
        name.mkdir(parents=True, exist_ok=True)
        try:
            root = Path(name)
            path = root / "assay" / "result.csv"
            path.parent.mkdir()
            for empty in (False, True):
                if empty:
                    path.touch()
                state = fs.delivery_result(case, facts, [], aliases, root)
                self.assertEqual(state["status"], "partial")
                self.assertFalse(state["all_present"])
                self.assertEqual(state["missing_files"], ["assay/result.csv"])
            path.write_bytes(b"strain,titer\nF07,0\n")
            state = fs.delivery_result(case, facts, [], aliases, root)
            self.assertTrue(state["all_present"])
            self.assertEqual(state["status"], "completed")
            review = fs.delivery_result(case, facts, ["Review OD600"], aliases, root)
            self.assertTrue(review["all_present"])
            self.assertEqual(review["status"], "partial")
        finally:
            shutil.rmtree(name, ignore_errors=True)

    def test_closed_schema_rejects_escape_and_missing_fields(self):
        name = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
        name.mkdir(parents=True, exist_ok=True)
        try:
            root = Path(name)
            (root / "counts.csv").write_bytes(b"strain,OD600\nF07,0.6\n")
            spec = {"required": ["all_present", "report"], "additionalProperties": False,
                    "expected_files": ["../counts.csv"]}
            case = {"case_id": "F08", "output_contract": spec}
            facts = {"report": "counts.csv"}
            state = fs.delivery_result(case, facts, [], {}, root)
            self.assertFalse(state["all_present"])
            self.assertEqual(set(state), {"report", "status", "case_id", "all_present"})
            spec["expected_files"] = ["counts.csv"]
            spec["required"].append("unknown")
            self.assertFalse(fs.delivery_result(case, facts, [], {}, root)["all_present"])
        finally:
            shutil.rmtree(name, ignore_errors=True)

    def test_named_artifacts_and_optional_schema_fields(self):
        name = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
        name.mkdir(parents=True, exist_ok=True)
        try:
            root = Path(name)
            (root / "strain.csv").write_bytes(b"strain,titer\nF07,0\n")
            contract = {"required": ["all_present", "n"], "properties": {"optional": {"type": "string"}},
                        "files": [{"filename": "strain.csv"}, {"path": "fit.svg", "required": False}]}
            case = {"case_id": "F07", "output_contract": contract}
            good = fs.delivery_result(case, {"n": 1}, [], {}, root)
            self.assertEqual(good["status"], "completed")
            self.assertTrue(good["all_present"])
            contract["required_artifacts"] = {"plot": "fit.svg"}
            bad = fs.delivery_result(case, {"n": 1}, [], {}, root)
            self.assertFalse(bad["all_present"])
            self.assertEqual(bad["missing_files"], ["fit.svg"])
        finally:
            shutil.rmtree(name, ignore_errors=True)

    def test_bad_contract_data_never_confirms_an_empty_delivery(self):
        for malformed in (None, 8, {"required": [None]}, {"properties": None}):
            case = {"case_id": "F08", "output_contract": malformed}
            name = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
            name.mkdir(parents=True, exist_ok=True)
            try:
                state = fs.delivery_result(case, {"n": 0}, [], {}, Path(name))
                self.assertFalse(state["all_present"])
                self.assertEqual(state["status"], "partial")
            finally:
                shutil.rmtree(name, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
