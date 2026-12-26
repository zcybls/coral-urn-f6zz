"""Exercise the same transaction as the command and finalize through its real CLI."""
import sys
sys.dont_write_bytecode = True

import json
from pathlib import Path
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import patch

if __package__:
    from .fixture_workspace import workspace
else:
    from fixture_workspace import workspace

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import delivery


class DeliveryValues(unittest.TestCase):
    def setUp(self):
        self.root = workspace(self)
        self.src, self.work, self.out = (self.root / p for p in ("input", "work", "output"))
        for folder in (self.src, self.work, self.out):
            folder.mkdir()
        self.opts = SimpleNamespace(inbox=self.src, bench=self.work, release=self.out)
        (self.src / "task.md").write_bytes(b"Check the measured values.")
        self.contract = {"allowed_files": [], "required_fields": ["ratio", "note"],
                         "required": ["values", "enabled"], "properties": {
                             "values": {"type": "array"}, "enabled": {"type": "boolean"},
                             "optional": {"type": "integer"}},
                         "details": {"required": True, "type": "object"},
                         "ratio": {"required": True, "type": "number"},
                         "record": {"required": True, "type": "file", "value": "/app/output/report.md"}}
        self.payload = {"ratio": 0, "note": "checked", "values": [1, 2], "enabled": False,
                        "details": {"units": "h"}}
        self.text = b"original"
        self.issues = []

    def build(self):
        (self.src / "case.json").write_bytes(delivery.encoded(
            {"case_id": "C-12", "output_contract": self.contract}))

        def worker(job, incoming, scratch, stage):
            (stage / "report.md").write_bytes(self.text)
            (stage / "data.csv").write_bytes(b"time\n1\n")
            return {"n": 1, "report": "report.md"}, self.issues

        def snapshot(folder):
            return {name: delivery.digest(p) for name, p in delivery.files(folder).items()}

        return delivery.run(self.opts, "paper-evidence-talk", lambda case, src, work: case,
                            worker, snapshot=snapshot)

    def result(self):
        return delivery.read_json(self.out / "result.json")

    def finalize(self, values, expected=0):
        path = self.work / "contract_values.json"
        path.write_bytes(delivery.encoded(values))
        run = subprocess.run([sys.executable, "-B", str(SCRIPTS / "assemble_briefing.py"), "--inbox", str(self.src),
                              "--bench", str(self.work), "--release", str(self.out),
                              "--finalize-values", str(path)], capture_output=True, timeout=45)
        self.assertEqual(run.returncode, expected, run.stderr)

    def test_open_draft_rerun_and_typed_finalize(self):
        (self.out / "other.txt").write_bytes(b"keep")
        self.assertEqual(self.build(), 2)
        result = self.result()
        self.assertEqual(result["output_contract_check"]["needs_agent_mapping"], sorted(self.payload))
        self.assertFalse(result["contract_valid"])
        self.assertEqual(result["record"], "report.md")
        self.assertEqual(result["sources"]["task.md"], delivery.digest(self.src / "task.md"))
        self.assertTrue({"fields", "report", "artifacts", "change_record"} <= result.keys())
        self.assertEqual(self.result()["status"], "partial")
        self.text = b"refined"
        self.assertEqual(self.build(), 2)
        self.assertEqual((self.out / "report.md").read_bytes(), self.text)
        self.assertEqual((self.out / "other.txt").read_bytes(), b"keep")
        self.finalize(dict(self.payload, status="completed", case_id="C-12"))
        result = self.result()
        self.assertEqual(result["status"], "completed")
        self.assertTrue(result["contract_valid"])
        self.assertEqual(result["output_contract_check"]["needs_agent_mapping"], [])
        self.assertEqual(result["uncertainty"], [])
        for key, value in self.payload.items():
            self.assertEqual(result[key], value)
        self.finalize({"ratio": 1.5})
        self.assertEqual(self.result()["ratio"], 1.5)

    def test_incomplete_claim_wrong_case_wrong_type_and_changed_artifact(self):
        self.assertEqual(self.build(), 2)
        before = self.result()
        for invalid in ({"status": "completed"}, {"case_id": "other"}, {"ratio": True}, {"n": 999}):
            self.finalize(invalid, 2)
            self.assertEqual(self.result(), before)
        (self.out / "report.md").write_bytes(b"changed")
        self.finalize(self.payload, 2)
        self.assertEqual(self.result(), before)

    def test_allowlist_reroute_and_non_mapping_issue(self):
        self.contract = {"required_files": ["report.md"]}
        self.assertEqual(self.build(), 0)
        (self.out / "old.txt").write_bytes(b"preserve me")
        self.contract.update(allowed_files=["result.json", "report.md"], required_fields=["ratio"])
        self.issues = ["Inspect unmatched rows"]
        self.assertEqual(self.build(), 2)
        self.assertEqual(set(delivery.files(self.out)), {"result.json", "report.md"})
        self.assertTrue((self.work / "evidence" / "data.csv").is_file())
        archive = Path(self.result()["output_contract_check"]["previous_output_directory"])
        self.assertEqual((archive / "old.txt").read_bytes(), b"preserve me")
        self.finalize({"ratio": 0}, 2)
        self.assertEqual(self.result()["uncertainty"], self.issues)
        self.assertEqual(self.result()["status"], "partial")

    def test_nested_defaults_dotted_fields_and_verified_type_conflict(self):
        self.contract = {"required": ["fit.p"], "properties": {"fit.p": {"type": "number"}},
                         "required_fields": ["policy.version"], "decision": {"type": "boolean",
                         "required": True, "value": False}}
        self.assertEqual(self.build(), 2)
        self.assertIs(self.result()["decision"], False)
        self.finalize({"fit.p": 0.032, "policy.version": "2.0"})
        self.assertTrue(self.result()["contract_valid"])
        self.contract = {"n": {"required": True, "type": "string"}}
        self.assertEqual(self.build(), 2)
        self.finalize({"n": "999"}, 2)
        self.assertEqual(self.result()["n"], 1)

    def test_mid_publish_error_restores_previous_artifacts_and_receipt(self):
        self.contract = {"required_files": ["report.md", "data.csv"]}
        self.assertEqual(self.build(), 0)
        before = {name: p.read_bytes() for name, p in delivery.files(self.out).items()}
        self.text = b"this revision must be rolled back"
        original = delivery.os.replace

        def interrupt(source, target):
            if target == self.out / "result.json":
                raise OSError("Simulated interruption")
            return original(source, target)

        with patch.object(delivery.os, "replace", side_effect=interrupt):
            self.assertEqual(self.build(), 2)
        self.assertEqual({name: p.read_bytes() for name, p in delivery.files(self.out).items()}, before)

    def test_linked_output_is_rejected_before_writing(self):
        leaf = self.out / "report.md"
        leaf.write_bytes(b"do not replace")
        linked = delivery.linked
        with patch.object(delivery, "linked", side_effect=lambda p: p == leaf or linked(p)):
            with self.assertRaises(ValueError):
                self.build()
        self.assertEqual(leaf.read_bytes(), b"do not replace")
        self.assertFalse((self.out / "result.json").exists())

    def test_parent_escape_rejected_before_writing(self):
        self.opts.release = self.root / "output" / ".." / "outside"
        with self.assertRaises(ValueError):
            self.build()
        self.assertFalse((self.root / "outside").exists())


if __name__ == "__main__":
    unittest.main()
