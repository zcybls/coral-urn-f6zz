import sys; sys.dont_write_bytecode = True

import secrets
import shutil
import csv
import json
from pathlib import Path
import subprocess
import tempfile


def main():
    entry = Path(__file__).resolve().parents[1] / "scripts" / "repair_records.py"
    name = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
    name.mkdir(parents=True, exist_ok=True)
    try:
        root = Path(name)
        inbox, work, output = (root / n for n in ("input", "work", "output"))
        inbox.mkdir()
        case = {
            "case_id": "offline-titer-01", "source": "readings.csv",
            "mapping": {"batch": "batch", "id": "sample", "date_column": "day",
                        "missing_codes": [0, "NA"], "duplicate_strategy": "exact",
                        "measurements": {"product": {"name": "Titer", "unit": "g/L",
                                                     "source_unit": "mg/L", "limits": {"LOD": "0.50"}}}},
            "output_contract": {"required": ["report", "measured_zeros", "warnings"],
                                "required_files": ["cleaned.csv", "row_lineage.csv", "cell_audit.csv"]}
        }
        (inbox / "case.json").write_bytes(json.dumps(case).encode())
        (inbox / "task.md").write_bytes(b"Reconcile the synthetic fermentation table.")
        (inbox / "readings.csv").write_bytes((
            "batch,sample,day,product\n"
            "F01,001,2024/03/01,0.0\nF01,002,03/04/2024,ND\n"
            "F01,003,2024/03/03,<LOD\nF01,004,2024/03/04,1.20×10⁻³ mg/L\n"
            "F01,005,2024/03/05,NA\nF01,006,2024/03/06,\n").encode())
        for script, target in ((entry, output), (output / "reproduce.py", root / "replayed")):
            subprocess.run([sys.executable, "-B", "-S", str(script), "--inbox", str(inbox),
                            "--bench", str(work), "--release", str(target)], check=True, timeout=30)
            receipt = json.loads((target / "result.json").read_bytes())
            assert receipt["status"] == "completed" and receipt["measured_zeros"] == 1
            assert len(receipt["quality_states"]) == 5 and receipt["warnings"]
            with (target / "cleaned.csv").open(encoding="utf-8", newline="") as stream:
                rows = list(csv.DictReader(stream))
            assert rows[2]["value_bound"] == "0.00050" and rows[2]["value"] == ""
            assert rows[3]["value"] == "0.00000120"
        for filename in ("cleaned.csv", "cell_audit.csv", "report.md", "row_lineage.csv"):
            assert (output / filename).read_bytes() == (root / "replayed" / filename).read_bytes()
        print("Offline replay matched six source readings, five quality states and one measured zero.")
    finally:
        shutil.rmtree(name, ignore_errors=True)


if __name__ == "__main__":
    main()
