"""Tests for dirty-table resilience, OOXML .xlsx, multi-table jobs, extra artifacts, survey, and ablation."""
import sys
sys.dont_write_bytecode = True

import argparse
from contextlib import closing, redirect_stderr
import csv
import io
import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from zipfile import ZipFile, ZipInfo

if __package__:
    from .fixture_workspace import temporary_workspace, workspace
else:
    from fixture_workspace import temporary_workspace, workspace

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
try:
    import repair_records as pipeline
    import repair_workspace as fs
    import table_probe
except ImportError as exc:
    raise ImportError("Keep the culture table modules together") from exc
finally:
    sys.path.pop(0)


def _make_ooxml(path, sheet_specs, *, fault=""):
    """Build a minimal OOXML .xlsx workbook for offline testing."""
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    pkg = "http://schemas.openxmlformats.org/package/2006/relationships"
    shared = []

    def add_shared(text):
        shared.append(text)
        return len(shared) - 1

    with ZipFile(path, "w") as zf:
        sheet_tags, rel_tags = [], []
        for idx, spec in enumerate(sheet_specs, 1):
            name = spec["name"]
            sheet_tags.append(f'<sheet name="{name}" sheetId="{idx}" r:id="rId{idx}"/>')
            target = f"worksheets/sheet{idx}.xml"
            rel_target = "../" + target if fault == "relationship" else target
            rel_mode = ' TargetMode="External"' if fault == "external_rel" else ""
            rel_tags.append(f'<Relationship Id="rId{idx}" Type="{rel}/worksheet" Target="{rel_target}"{rel_mode}/>')
            row_xml = []
            for r_num, cells_in_row in spec["rows"]:
                c_xml = []
                for col_letter, val in cells_in_row:
                    ref = f"{col_letter}{r_num}"
                    if isinstance(val, tuple) and val[0] == "formula":
                        _, expr, cached = val
                        v_tag = f"<v>{cached}</v>" if cached is not None else ""
                        c_xml.append(f'<c r="{ref}"><f>{expr}</f>{v_tag}</c>')
                    elif isinstance(val, tuple) and val[0] == "shared":
                        s_idx = add_shared(val[1])
                        c_xml.append(f'<c r="{ref}" t="s"><v>{s_idx}</v></c>')
                    else:
                        esc = str(val).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                        c_xml.append(f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{esc}</t></is></c>')
                row_xml.append(f'<row r="{r_num}">{"".join(c_xml)}</row>')
            doctype = '<!DOCTYPE worksheet [<!ENTITY xxe "leak">]>' if fault == "entity" else ""
            zf.writestr("xl/" + target, doctype + f'<worksheet xmlns="{ns}"><sheetData>{"".join(row_xml)}</sheetData></worksheet>')
        zf.writestr("xl/workbook.xml", f'<workbook xmlns="{ns}" xmlns:r="{rel}"><sheets>{"".join(sheet_tags)}</sheets></workbook>')
        zf.writestr("xl/_rels/workbook.xml.rels",
                    f'<Relationships xmlns="{pkg}">{"".join(rel_tags)}'
                    f'<Relationship Id="rIdS" Type="{rel}/sharedStrings" Target="sharedStrings.xml"/></Relationships>')
        si_xml = "".join(f"<si><t>{s}</t></si>" for s in shared)
        zf.writestr("xl/sharedStrings.xml", f'<sst xmlns="{ns}">{si_xml}</sst>')
        if fault == "traversal":
            zf.writestr("../escape.xml", "<bad/>")
        if fault == "symlink":
            zi = ZipInfo("xl/badlink")
            zi.create_system = 3
            zi.external_attr = 0o120777 << 16
            zf.writestr(zi, "workbook.xml")


def _read_dict_csv(path):
    with path.open("r", encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def run_ablation_suite():
    """Run controlled offline ablations comparing naive/rule-off vs full culture-table-repair."""
    results = {}
    with temporary_workspace() as root:
        # Scenario 1: Dirty CP1252 summary CSV with preamble, blank rows, repeated header, footer, SD offset, approx keys, ties, censoring
        dirty_text = (
            "Table S1. Fermentor thermal and titer summary (published)\r\n"
            "\r\n"
            "strain,date,mean_temp,sd_temp,temp_unit,titer,titer_unit\r\n"
            "S-01,2026/03/25,25,2,°C,500,µg/L\r\n"
            "s-01,25-Mar-2026,25,2,°C,0.5,mg/L\r\n"
            "\r\n"
            "strain,date,mean_temp,sd_temp,temp_unit,titer,titer_unit\r\n"
            "S-02,2026-03-26,30,1.5,°C,1.241,mg/L\r\n"
            "S-02,2026-03-26,30,1.5,°C,1.244,mg/L\r\n"
            "S-03,2026-03-27,28,1.0,°C,<0.50,mg/L\r\n"
            "S-03,2026-03-27,28,1.0,°C,<0.80,mg/L\r\n"
            "Note: Values transcribed from supplementary PDF.\r\n"
        )
        dirty_bytes = dirty_text.encode("cp1252")

        def run_variant(tag, source_cfg, mapping_cfg):
            area = root / tag
            inbox, work, out = area / "in", area / "work", area / "out"
            inbox.mkdir(parents=True)
            work.mkdir()
            (inbox / "task.md").write_bytes(b"Clean supplementary summary.")
            (inbox / "dirty.csv").write_bytes(dirty_bytes)
            job = {"case_id": "ABL-" + tag, "source": source_cfg, "mapping": mapping_cfg}
            fs.publish(inbox / "case.json", job)
            opts = argparse.Namespace(inbox=inbox, bench=work, release=out, plan=None,
                                      finalize_values=None, register_artifacts=[])
            with redirect_stderr(io.StringIO()):
                code = fs.process_case(opts, pipeline.clean, pipeline.confirm)
            return code, fs.parse(out / "result.json"), out

        base_mapping = {
            "layout": "summary_table",
            "key_columns": ["strain", "date"],
            "date_columns": ["date"],
            "normalize_keys": True,
            "case_insensitive_keys": True,
            "measurements": {
                "mean_temp": {"name": "MeanTemp", "unit_column": "temp_unit", "unit": "K"},
                "sd_temp": {"name": "SDTemp", "unit_column": "temp_unit", "unit": "K", "scale_only": True},
                "titer": {"name": "Titer", "unit_column": "titer_unit", "unit": "mg/L", "significant_digits": 3},
            },
        }
        full_src = {
            "file": "dirty.csv", "skip_preamble_rows": "auto", "skip_blank_rows": True,
            "skip_repeated_headers": True, "skip_footer_prefixes": ["Note:"],
        }

        # 1a. Strict intake vs resilient intake
        c_strict, r_strict, _ = run_variant("strict_intake", "dirty.csv", base_mapping)
        c_full, r_full, out_full = run_variant("full_v2", full_src, base_mapping)
        full_rows = _read_dict_csv(out_full / "cleaned.csv")
        results["dirty_csv_survival"] = {
            "rule_off_status": r_strict["status"],
            "full_status": r_full["status"],
            "full_intake": r_full["intake_accounting"],
            "full_row_accounting": r_full["row_accounting"],
        }

        # 1b. UTF-8 forced vs auto cp1252 detection
        _, r_utf8, _ = run_variant("utf8_forced", dict(full_src, encoding="utf-8"), base_mapping)
        results["western_encoding"] = {
            "forced_utf8_status": r_utf8["status"],
            "auto_cp1252_status": r_full["status"],
        }

        # 1c. Independent SD without scale_only vs with scale_only
        no_scale_map = json.loads(json.dumps(base_mapping))
        no_scale_map["measurements"]["sd_temp"].pop("scale_only")
        _, _, out_nosd = run_variant("no_scale_only", full_src, no_scale_map)
        nosd_s01 = next(r for r in _read_dict_csv(out_nosd / "cleaned.csv") if r["strain"].upper() == "S-01")
        full_s01 = next(r for r in full_rows if r["strain"].upper() == "S-01")
        results["independent_sd_affine"] = {
            "rule_off_sd_K": nosd_s01["sd_temp"],
            "full_sd_K": full_s01["sd_temp"],
            "full_mean_K": full_s01["mean_temp"],
        }

        # 1d. Approximate keys & date normalization off vs on
        no_norm_map = json.loads(json.dumps(base_mapping))
        no_norm_map.pop("normalize_keys")
        no_norm_map.pop("case_insensitive_keys")
        no_norm_map.pop("date_columns")
        _, r_nonorm, _ = run_variant("no_key_norm", full_src, no_norm_map)
        results["date_and_approx_keys"] = {
            "rule_off_duplicates": r_nonorm["row_accounting"]["duplicate_rows"],
            "rule_off_cleaned_rows": r_nonorm["row_accounting"]["cleaned_rows"],
            "full_duplicates": r_full["row_accounting"]["duplicate_rows"],
            "full_cleaned_rows": r_full["row_accounting"]["cleaned_rows"],
        }

        # 1e. Naive display-string dedup on S-02 (1.241 vs 1.244 both display 1.24) & S-03 (<0.50 vs <0.80 both blank value)
        s02_rows = [r for r in full_rows if r["strain"] == "S-02"]
        s03_rows = [r for r in full_rows if r["strain"] == "S-03"]
        results["display_tie_collision"] = {
            "naive_distinct_displayed_values": len({r["titer"] for r in s02_rows}),
            "full_retained_conflict_rows": len(s02_rows),
        }
        results["censor_bound_conflict"] = {
            "naive_distinct_point_values": len({r["titer"] for r in s03_rows}),
            "full_retained_conflict_rows": len(s03_rows),
            "full_preserved_bounds": sorted(r["titer_value_bound"] for r in s03_rows),
        }

        # 1f. XLSX sparse rows + cached formula off vs on
        xlsx_dir = root / "xlsx_ablation"
        for mode, allow_f in (("formula_off", False), ("formula_on", True)):
            area = xlsx_dir / mode
            inbox, work, out = area / "in", area / "work", area / "out"
            inbox.mkdir(parents=True)
            work.mkdir()
            (inbox / "task.md").write_bytes(b"Read workbook with cached formula.")
            _make_ooxml(inbox / "book.xlsx", [{
                "name": "Batch",
                "rows": [
                    (1, [("A", "strain"), ("B", "titer")]),
                    (3, [("A", ("shared", "001")), ("B", ("formula", "A1*2", "25.5"))]),
                ],
            }])
            job = {
                "case_id": "ABL-XLSX-" + mode,
                "source": {"file": "book.xlsx", "sheet": "Batch", "skip_blank_rows": True, "allow_cached_formulas": allow_f},
                "mapping": {"layout": "summary_table", "key_columns": ["strain"],
                            "measurements": {"titer": {"name": "Titer", "unit": "g/L"}}},
            }
            fs.publish(inbox / "case.json", job)
            opts = argparse.Namespace(inbox=inbox, bench=work, release=out, plan=None,
                                      finalize_values=None, register_artifacts=[])
            with redirect_stderr(io.StringIO()):
                fs.process_case(opts, pipeline.clean, pipeline.confirm)
            res = fs.parse(out / "result.json")
            if allow_f:
                val = _read_dict_csv(out / "cleaned.csv")[0]["titer"]
                results.setdefault("xlsx_cached_formula", {})["full_status"] = res["status"]
                results["xlsx_cached_formula"]["cached_value_read"] = val
                results["xlsx_cached_formula"]["formula_warning_logged"] = any("Cached formula" in w for w in res["warnings"])
            else:
                results.setdefault("xlsx_cached_formula", {})["rule_off_status"] = res["status"]
    return results


class ResilienceAndMultiTableTests(unittest.TestCase):
    def setUp(self):
        root = workspace(self)
        self.inbox, self.bench, self.release = (root / d for d in ("input", "work", "output"))
        self.inbox.mkdir()
        self.bench.mkdir()
        self.opts = argparse.Namespace(inbox=self.inbox, bench=self.bench, release=self.release,
                                       plan=None, finalize_values=None, register_artifacts=[])
        fs.publish(self.inbox / "task.md", "Audit multi-format fermentation records.")

    def run_case(self, job, expected_code=0):
        fs.publish(self.inbox / "case.json", job)
        before = fs.inventory(self.inbox)
        with redirect_stderr(io.StringIO()):
            code = fs.process_case(self.opts, pipeline.clean, pipeline.confirm)
        self.assertEqual(fs.inventory(self.inbox), before)
        receipt = fs.parse(self.release / "result.json")
        self.assertEqual(code, expected_code, receipt)
        return receipt

    def test_dirty_cp1252_csv_preamble_blanks_repeated_headers_footer_ragged_corrupt(self):
        # Include preamble banner, blank row, repeated header, ragged row, U+FFFD replacement char, and footer note
        dirty = (
            "Supplementary Table 2 - Batch Fermentation Log\n"
            "\n"
            "strain,titer,unit,note\n"
            "001,500,µg/L,ok\n"
            "\n"
            "strain,titer,unit,note\n"
            "002,bad\ufffd,mg/L,corrupt_val\n"
            "003,1.2,mg/L,ok\n"
            "004,broken_short\n"
            "Note: Exported from legacy LIMS.\n"
        )
        (self.inbox / "dirty_lims.csv").write_bytes(dirty.encode("utf-8"))
        mapping = {
            "layout": "summary_table",
            "key_columns": ["strain"],
            "measurements": {"titer": {"name": "Titer", "unit_column": "unit", "unit": "mg/L"}},
        }
        # Strict mode rejects replacement char / preamble
        bad = self.run_case({"case_id": "DIRTY-STRICT", "source": "dirty_lims.csv", "mapping": mapping}, expected_code=2)
        self.assertEqual(bad["status"], "partial")

        # Resilient mode recovers cleanly and conserves all physical records
        self.release = self.release.with_name("out_resilient")
        self.opts.release = self.release
        src = {
            "file": "dirty_lims.csv",
            "skip_preamble_rows": "auto",
            "skip_blank_rows": True,
            "skip_repeated_headers": True,
            "skip_footer_prefixes": ["Note:"],
            "ragged_rows": "quarantine",
            "allow_replacement_char": True,
        }
        good = self.run_case({"case_id": "DIRTY-OK", "source": src, "mapping": mapping}, expected_code=0)
        self.assertEqual(good["status"], "completed")
        self.assertEqual(good["intake_accounting"], {
            "physical_records": 10, "header_records": 1, "data_records": 3, "skipped_records": 6,
        })
        skipped = _read_dict_csv(self.release / "skipped_records.csv")
        self.assertEqual(len(skipped), 6)
        self.assertEqual({r["reason"] for r in skipped}, {"preamble", "blank_row", "repeated_header", "ragged_row", "footer_note"})
        cleaned = _read_dict_csv(self.release / "cleaned.csv")
        by_s = {r["strain"]: r for r in cleaned}
        self.assertEqual(by_s["001"]["titer"], "0.500")
        self.assertEqual((by_s["002"]["titer"], by_s["002"]["titer_qc_flag"]), ("", "encoding_corrupt"))
        self.assertEqual(by_s["003"]["titer"], "1.2")

        # Replay matches byte-for-byte
        replay_out = self.release.with_name("replayed_dirty")
        replay_work = self.bench.with_name("replayed_dirty_w")
        proc = subprocess.run(
            [sys.executable, "-B", "-S", str(self.release / "reproduce.py"),
             "--inbox", str(self.inbox), "--bench", str(replay_work), "--release", str(replay_out)],
            capture_output=True, timeout=45,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual((self.release / "skipped_records.csv").read_bytes(),
                         (replay_out / "skipped_records.csv").read_bytes())

    def test_xlsx_cached_formulas_sparse_rows_and_security_blocks(self):
        # Security faults must fail closed immediately
        for fault in ("traversal", "symlink", "relationship", "external_rel", "entity"):
            with self.subTest(fault=fault):
                bad_book = self.inbox / f"bad_{fault}.xlsx"
                _make_ooxml(bad_book, [{"name": "Data", "rows": [(1, [("A", "id"), ("B", "val")]), (2, [("A", "1"), ("B", "2")])]}], fault=fault)
                with self.assertRaises(ValueError):
                    table_probe.decode_workbook(bad_book, "Data")

        # Formula + sparse skipped row fails strict, succeeds with explicit opt-in
        wb = self.inbox / "assay_book.xlsx"
        _make_ooxml(wb, [{
            "name": "Titers",
            "rows": [
                (1, [("A", "strain"), ("B", "titer")]),
                (3, [("A", ("shared", "0007")), ("B", ("formula", "10+5", "15.25"))]),
                (4, [("A", "0008"), ("B", "<０．５０ mg/L")]),
            ],
        }])
        with self.assertRaisesRegex(ValueError, "Formula|skipped"):
            table_probe.decode_workbook(wb, "Titers")

        job = {
            "case_id": "XLSX-01",
            "source": {"file": "assay_book.xlsx", "sheet": "Titers",
                       "skip_blank_rows": True, "allow_cached_formulas": True},
            "mapping": {
                "layout": "summary_table",
                "key_columns": ["strain"],
                "measurements": {"titer": {"name": "Titer", "unit": "mg/L", "convert_units": True}},
            },
        }
        receipt = self.run_case(job, expected_code=0)
        self.assertTrue(any("Cached formula" in w for w in receipt["warnings"]))
        cleaned = _read_dict_csv(self.release / "cleaned.csv")
        self.assertEqual([(r["strain"], r["titer"], r["titer_value_bound"]) for r in cleaned],
                         [("0007", "15.25", ""), ("0008", "", "0.50")])

    def test_multitable_heterogeneous_xlsx_sheets_cross_checks_and_subdirs(self):
        wb = self.inbox / "study.xlsx"
        _make_ooxml(wb, [
            {
                "name": "Thermal",
                "rows": [
                    (1, [("A", "group"), ("B", "n"), ("C", "mean_temp"), ("D", "sd_temp"), ("E", "unit")]),
                    (2, [("A", "G1"), ("B", "20"), ("C", "25"), ("D", "2"), ("E", "°C")]),
                    (3, [("A", "G2"), ("B", "18"), ("C", "30"), ("D", "1.5"), ("E", "°C")]),
                ],
            },
            {
                "name": "Chemistry",
                "rows": [
                    (1, [("A", "group"), ("B", "date"), ("C", "pH")]),
                    (2, [("A", "G1"), ("B", "2026/03/25"), ("C", "7.1")]),
                    (3, [("A", "G3"), ("B", "2026-03-26"), ("C", "15.2")]),
                ],
            },
        ])
        job = {
            "case_id": "MULTI-01",
            "tables": [
                {
                    "id": "thermal",
                    "source": {"file": "study.xlsx", "sheet": "Thermal"},
                    "output_filename": "cleaned/thermal.csv",
                    "mapping": {
                        "layout": "summary_table",
                        "key_columns": ["group"],
                        "measurements": {
                            "n": {"name": "N", "dimensionless": True, "unit": "count"},
                            "mean_temp": {"name": "MeanTemp", "unit_column": "unit", "unit": "K"},
                            "sd_temp": {"name": "SDTemp", "unit_column": "unit", "unit": "K", "scale_only": True},
                        },
                    },
                },
                {
                    "id": "chemistry",
                    "source": {"file": "study.xlsx", "sheet": "Chemistry"},
                    "output_filename": "cleaned/chemistry.csv",
                    "mapping": {
                        "layout": "summary_table",
                        "key_columns": ["group", "date"],
                        "date_columns": ["date"],
                        "measurements": {
                            "pH": {"name": "pH", "dimensionless": True, "unit": "pH", "range": [0, 14]},
                        },
                    },
                },
            ],
            "cross_table_checks": [{"left": "thermal", "right": "chemistry", "keys": ["group"]}],
            "delivery_names": {"report": "reports/quality_summary.md"},
            "output_contract": {
                "required_files": ["cleaned/thermal.csv", "cleaned/chemistry.csv", "reports/quality_summary.md"],
            },
        }
        receipt = self.run_case(job, expected_code=0)
        self.assertEqual(receipt["status"], "completed")
        self.assertTrue(receipt["all_present"])
        self.assertEqual(receipt["cleaned_tables"], {
            "thermal": "cleaned/thermal.csv", "chemistry": "cleaned/chemistry.csv",
        })
        t_rows = _read_dict_csv(self.release / "cleaned/thermal.csv")
        self.assertEqual((t_rows[0]["mean_temp"], t_rows[0]["sd_temp"]), ("298.15", "2"))
        c_rows = _read_dict_csv(self.release / "cleaned/chemistry.csv")
        self.assertEqual(c_rows[0]["date"], "2026-03-25")
        self.assertEqual(c_rows[1]["pH_qc_flag"], "out_of_bounds")
        chk = receipt["cross_table_checks"][0]
        self.assertEqual((chk["shared_count"], chk["left_only_count"], chk["right_only_count"]), (1, 1, 1))
        report = (self.release / "reports/quality_summary.md").read_text(encoding="utf-8")
        self.assertIn("Cross-table key reconciliation", report)

        # Replay reproduces both subdirectory CSVs and custom report
        replay_out = self.release.with_name("replayed_multi")
        replay_work = self.bench.with_name("replayed_multi_w")
        proc = subprocess.run(
            [sys.executable, "-B", "-S", str(self.release / "reproduce.py"),
             "--inbox", str(self.inbox), "--bench", str(replay_work), "--release", str(replay_out)],
            capture_output=True, timeout=45,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for rel in ("cleaned/thermal.csv", "cleaned/chemistry.csv", "reports/quality_summary.md"):
            self.assertEqual((self.release / rel).read_bytes(), (replay_out / rel).read_bytes())

    def test_register_artifacts_and_replay_preserves_supplementary_deliverable(self):
        (self.inbox / "simple.csv").write_bytes(b"group,titer\nG1,2.5\n")
        extra_rel = "reports/downstream_stats.json"
        self.release.mkdir(parents=True, exist_ok=True)
        extra_path = self.release / extra_rel
        extra_path.parent.mkdir(parents=True, exist_ok=True)
        extra_payload = b'{"groups": 1, "note": "computed externally"}\n'
        extra_path.write_bytes(extra_payload)

        job = {
            "case_id": "REG-01",
            "source": "simple.csv",
            "mapping": {
                "layout": "summary_table",
                "key_columns": ["group"],
                "measurements": {"titer": {"name": "Titer", "unit": "g/L"}},
            },
            "output_contract": {"required_files": ["cleaned.csv", extra_rel]},
        }
        fs.publish(self.inbox / "case.json", job)
        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS / "repair_records.py"),
             "--inbox", str(self.inbox), "--bench", str(self.bench), "--release", str(self.release),
             "--register-artifacts", extra_rel],
            capture_output=True, timeout=45,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        receipt = fs.parse(self.release / "result.json")
        self.assertEqual(receipt["status"], "completed")
        self.assertTrue(receipt["all_present"])
        self.assertIn(extra_rel, receipt["artifacts"])

        # Replay into fresh directory restores and verifies the registered artifact too
        replay_out = self.release.with_name("replayed_reg")
        replay_work = self.bench.with_name("replayed_reg_w")
        rproc = subprocess.run(
            [sys.executable, "-B", "-S", str(self.release / "reproduce.py"),
             "--inbox", str(self.inbox), "--bench", str(replay_work), "--release", str(replay_out)],
            capture_output=True, timeout=45,
        )
        self.assertEqual(rproc.returncode, 0, rproc.stderr)
        self.assertEqual((replay_out / extra_rel).read_bytes(), extra_payload)

    def test_table_probe_survey_and_starter_plan_generation(self):
        (self.inbox / "summary.csv").write_bytes(
            "Title Banner\n\ngroup,mean_temp,sd_temp,unit,pH\nG1,25,2,°C,7.1\nG2,30,1.5,°C,7.2\n".encode("utf-8")
        )
        with closing(sqlite3.connect(self.inbox / "ferm.sqlite")) as db:
            db.execute("CREATE TABLE Runs(strain TEXT, OD600 TEXT)")
            db.execute("INSERT INTO Runs VALUES ('F01', '0.85')")
            db.commit()
        starter_path = self.bench / "columns.starter.json"
        # Default real preview
        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS / "table_probe.py"), str(self.inbox),
             "--survey", "--starter-out", str(starter_path)],
            capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("summary.csv", proc.stdout)
        self.assertIn("ferm.sqlite [table=Runs]", proc.stdout)
        self.assertIn("dispersion(scale_only)", proc.stdout)
        self.assertIn("G1", proc.stdout)
        starter = fs.parse(starter_path)
        self.assertIn("tables", starter)
        self.assertEqual(len(starter["tables"]), 2)
        # Redacted mode masks cell values
        proc_r = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS / "table_probe.py"), str(self.inbox), "--survey", "--redact"],
            capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        self.assertEqual(proc_r.returncode, 0, proc_r.stderr)
        self.assertIn("redacted shapes", proc_r.stdout)
        self.assertNotIn("| G1 |", proc_r.stdout)

    def test_ablation_experiment_proves_every_rule_gain(self):
        res = run_ablation_suite()
        self.assertEqual(res["dirty_csv_survival"]["rule_off_status"], "partial")
        self.assertEqual(res["dirty_csv_survival"]["full_status"], "completed")
        self.assertEqual(res["dirty_csv_survival"]["full_intake"]["skipped_records"], 5)
        self.assertEqual(res["western_encoding"]["forced_utf8_status"], "partial")
        self.assertEqual(res["western_encoding"]["auto_cp1252_status"], "completed")
        self.assertEqual(res["independent_sd_affine"]["rule_off_sd_K"], "275.15")
        self.assertEqual(res["independent_sd_affine"]["full_sd_K"], "2")
        self.assertEqual(res["date_and_approx_keys"]["rule_off_duplicates"], 0)
        self.assertEqual(res["date_and_approx_keys"]["full_duplicates"], 1)
        self.assertEqual(res["display_tie_collision"]["naive_distinct_displayed_values"], 1)
        self.assertEqual(res["display_tie_collision"]["full_retained_conflict_rows"], 2)
        self.assertEqual(res["censor_bound_conflict"]["naive_distinct_point_values"], 1)
        self.assertEqual(res["censor_bound_conflict"]["full_retained_conflict_rows"], 2)
        self.assertEqual(res["censor_bound_conflict"]["full_preserved_bounds"], ["0.500", "0.800"])
        self.assertEqual(res["xlsx_cached_formula"]["rule_off_status"], "partial")
        self.assertEqual(res["xlsx_cached_formula"]["full_status"], "completed")
        self.assertEqual(res["xlsx_cached_formula"]["cached_value_read"], "25.5")
        self.assertTrue(res["xlsx_cached_formula"]["formula_warning_logged"])

    def test_ragged_pad_mode_repairs_short_rows_and_quarantines_overwide_rows(self):
        (self.inbox / "short.csv").write_bytes(b"group,titer,note\nG1,2.5\nG2,3.0,ok\nG3,4.0,ok,extra\n")
        job = {
            "case_id": "PAD-01",
            "source": {"file": "short.csv", "ragged_rows": "pad"},
            "mapping": {
                "layout": "summary_table",
                "key_columns": ["group"],
                "measurements": {"titer": {"name": "Titer", "unit": "g/L"}},
            },
        }
        receipt = self.run_case(job, expected_code=0)
        cleaned = _read_dict_csv(self.release / "cleaned.csv")
        self.assertEqual([r["group"] for r in cleaned], ["G1", "G2"])
        self.assertEqual(cleaned[0]["note"], "")
        skipped = _read_dict_csv(self.release / "skipped_records.csv")
        self.assertEqual(len(skipped), 1)
        self.assertEqual(skipped[0]["reason"], "ragged_row")

    def test_xlsx_excel_serial_date_styles_decode_to_iso(self):
        ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
        rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
        pkg = "http://schemas.openxmlformats.org/package/2006/relationships"
        book_path = self.inbox / "dated.xlsx"
        with ZipFile(book_path, "w") as zf:
            zf.writestr("xl/workbook.xml",
                        f'<workbook xmlns="{ns}" xmlns:r="{rel}"><sheets>'
                        f'<sheet name="Runs" sheetId="1" r:id="rId1"/></sheets></workbook>')
            zf.writestr("xl/_rels/workbook.xml.rels",
                        f'<Relationships xmlns="{pkg}">'
                        f'<Relationship Id="rId1" Type="{rel}/worksheet" Target="worksheets/sheet1.xml"/>'
                        f'<Relationship Id="rId2" Type="{rel}/styles" Target="styles.xml"/></Relationships>')
            zf.writestr("xl/styles.xml",
                        f'<styleSheet xmlns="{ns}"><cellXfs count="2">'
                        f'<xf numFmtId="0"/><xf numFmtId="14"/></cellXfs></styleSheet>')
            zf.writestr("xl/worksheets/sheet1.xml",
                        f'<worksheet xmlns="{ns}"><sheetData>'
                        f'<row r="1"><c r="A1" t="inlineStr"><is><t>group</t></is></c>'
                        f'<c r="B1" t="inlineStr"><is><t>sampled</t></is></c>'
                        f'<c r="C1" t="inlineStr"><is><t>titer</t></is></c></row>'
                        f'<row r="2"><c r="A2" t="inlineStr"><is><t>001</t></is></c>'
                        f'<c r="B2" s="1"><v>46082</v></c>'
                        f'<c r="C2"><v>12.5</v></c></row>'
                        f'</sheetData></worksheet>')
        job = {
            "case_id": "XLSX-DATE-01",
            "source": {"file": "dated.xlsx", "sheet": "Runs"},
            "mapping": {
                "layout": "summary_table",
                "key_columns": ["group"],
                "date_columns": ["sampled"],
                "measurements": {"titer": {"name": "Titer", "unit": "g/L"}},
            },
        }
        receipt = self.run_case(job, expected_code=0)
        self.assertEqual(receipt["status"], "completed")
        rows = _read_dict_csv(self.release / "cleaned.csv")
        self.assertEqual((rows[0]["group"], rows[0]["sampled"], rows[0]["titer"]), ("001", "2026-03-01", "12.5"))

    def test_survey_excludes_reference_dictionary_and_pairs_multiple_unit_columns(self):
        (self.inbox / "data_dictionary.csv").write_bytes(
            b"column,description,rule\ntiter,Product titer,convert to mg/L\ntemp,Temperature,convert to K\n"
        )
        (self.inbox / "ferment_trial.csv").write_bytes(
            "group,mean_temp,sd_temp,temp_unit,titer,titer_unit\nG1,25,2,°C,500,ug/L\nG2,30,1.5,°C,1.2,mg/L\n".encode("utf-8")
        )
        starter_path = self.bench / "columns.starter.json"
        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS / "table_probe.py"), str(self.inbox),
             "--survey", "--starter-out", str(starter_path)],
            capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("data_dictionary.csv", proc.stdout)
        self.assertIn("reference/dictionary table", proc.stdout)
        starter = fs.parse(starter_path)
        # Single real data table stays top-level (NOT polluted by data_dictionary.csv into tables[]!)
        self.assertNotIn("tables", starter)
        self.assertEqual(starter["source"], "ferment_trial.csv")
        ms = starter["mapping"]["measurements"]
        self.assertEqual(ms["mean_temp"]["unit_column"], "temp_unit")
        self.assertEqual(ms["sd_temp"]["unit_column"], "temp_unit")
        self.assertIs(ms["sd_temp"]["scale_only"], True)
        self.assertEqual(ms["titer"]["unit_column"], "titer_unit")


if __name__ == "__main__":
    if "--ablation" in sys.argv:
        print(json.dumps(run_ablation_suite(), indent=2, ensure_ascii=False))
        sys.exit(0)
    unittest.main()
