import sys; sys.dont_write_bytecode = True

import secrets
import shutil
from pathlib import Path
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
try:
    from revision_room import delivery_result
except ImportError:
    raise
finally:
    sys.path.pop(0)


class OutputChecks(unittest.TestCase):
    def test_presence_tracks_real_files_and_does_not_override_review(self):
        case = {"case_id": "F07", "output_contract": {"required": ["all_present", "record"],
                "required_files": [{"path": "/app/output/assay/result.csv"}, "result.json"]}}
        facts = {"table": "assay/result.csv"}
        aliases = {"record": "table"}
        pending = delivery_result(case, {}, ["Inspecting"], aliases)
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
                state = delivery_result(case, facts, [], aliases, root)
                self.assertEqual(state["status"], "partial")
                self.assertFalse(state["all_present"])
                self.assertEqual(state["missing_files"], ["assay/result.csv"])
            path.write_bytes(b"strain,titer\nF07,0\n")
            state = delivery_result(case, facts, [], aliases, root)
            self.assertTrue(state["all_present"])
            self.assertEqual(state["status"], "completed")
            review = delivery_result(case, facts, ["Review OD600"], aliases, root)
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
            state = delivery_result(case, facts, [], {}, root)
            self.assertFalse(state["all_present"])
            self.assertEqual(set(state), {"report", "status", "case_id", "all_present"})
            spec["expected_files"] = ["counts.csv"]
            spec["required"].append("unknown")
            self.assertFalse(delivery_result(case, facts, [], {}, root)["all_present"])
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
            good = delivery_result(case, {"n": 1}, [], {}, root)
            self.assertEqual(good["status"], "completed")
            self.assertTrue(good["all_present"])
            contract["required_artifacts"] = {"plot": "fit.svg"}
            bad = delivery_result(case, {"n": 1}, [], {}, root)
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
                state = delivery_result(case, {"n": 0}, [], {}, Path(name))
                self.assertFalse(state["all_present"])
                self.assertEqual(state["status"], "partial")
            finally:
                shutil.rmtree(name, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
