import sys; sys.dont_write_bytecode = True

import json
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile


def main():
    scripts = Path(__file__).resolve().parents[1] / "scripts"
    root = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
    root.mkdir(parents=True, exist_ok=True)
    try:
        raw, work, out = (root / p for p in ("input", "work", "output"))
        raw.mkdir()
        (raw / "task.md").write_bytes(b"Summarize paired titer readings and their association.")
        (raw / "runs.csv").write_bytes(b"run,before,after\nR3,2,3.8\nR2,3,3.3\nR4,4,6\nR5,7,\nR1,1,1.4\nR6,5,5.2\n")
        job = dict(case_id="synthetic-series", source="runs.csv", record_key="run",
                   question="How did the observed titer change across recorded visits?",
                   derive={"change": "after - before"},
                   analyses=[dict(analysis_id="change", type="paired_compare", method="paired_t",
                                  subject="run", before="before", after="after"),
                             dict(analysis_id="association", type="correlation", method="spearman",
                                  x="before", y="after")])
        (raw / "case.json").write_bytes(json.dumps(job).encode())
        args = ["--inbox", str(raw), "--bench", str(work), "--release", str(out)]
        for script in ("reconcile_runs.py", "verify_release.py"):
            subprocess.run([sys.executable, "-B", str(scripts / script), *args], check=True)
        record = json.loads((out / "result.json").read_bytes())
        pairs = record["analyses"]["change"]["primary"]
        assert record["status"] == "completed" and pairs["n"] == 5
        assert "R5" not in pairs["included_keys"] and pairs["marginal_means"]["before"]["n"] == 6
        replay = root / "replayed"
        subprocess.run([sys.executable, "-B", str(out / "reproduce.py"),
                        "--inbox", str(raw), "--release", str(replay)], check=True)
        assert (out / "analyses.json").read_bytes() == (replay / "analyses.json").read_bytes()
        print("PASS: Verified five complete pairs and a standalone replay in temporary storage.")
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    main()
