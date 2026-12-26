import sys; sys.dont_write_bytecode = True

import json
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile


def main():
    runner = Path(__file__).resolve().parents[1] / "scripts" / "plot_assays.py"
    home = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
    home.mkdir(parents=True, exist_ok=True)
    try:
        inbox, work, out = [home / part for part in ("input", "work", "output")]
        inbox.mkdir()
        work.mkdir()
        (inbox / "task.md").write_bytes(b"Compare recorded titers and inspect their association with density.")
        case = {"case_id": "offline-F07", "source": "assays.csv",
                "dictionary": {"strain":"nominal", "density":"continuous", "titer":"continuous"},
                "panels": [
                    {"goal":"compare", "family":"dot", "x":"strain", "y":"titer", "error":"ci95",
                     "significance":True, "title":"Titer by strain", "x_label":"Strain", "y_label":"Titer (g/L)"},
                    {"goal":"relationship", "family":"scatter", "x":"density", "y":"titer", "regression":"ols",
                     "title":"Titer and density", "x_label":"OD600", "y_label":"Titer (g/L)"}]}
        (inbox / "case.json").write_bytes(json.dumps(case).encode())
        rows = ["strain,density,titer"]
        for i, value in enumerate([2.1,2.4,2.2,2.3,2.5,3.2,3.8,3.4,3.5,3.7]):
            rows.append(f"F{7+i//5:02},{.5+i*.08:.2f},{value}")
        (inbox / "assays.csv").write_bytes(("\n".join(rows)+"\n").encode())
        command = [sys.executable, "-B", str(runner), "--inbox", str(inbox),
                   "--bench", str(work), "--release", str(out)]
        advice = subprocess.run(command+["--advise"], check=True, capture_output=True)
        assert json.loads(advice.stdout)["columns"]["strain"]["type"] == "nominal"
        subprocess.run(command, check=True)
        subprocess.run(command+["--review"], check=True)
        result = json.loads((out/"result.json").read_bytes())
        assert result["status"] == "completed" and result["panel_count"] == 2 and result["n"] == 10
        assert result["contract_valid"] and not result["output_contract_check"]["needs_agent_mapping"]
        assert all((out / name).stat().st_size for name in ("figure.svg", "figure.pdf", "figure.png", "caption.md"))
        replayed = home / "replayed"
        subprocess.run([sys.executable, "-B", str(out/"reproduce.py"), "--inbox", str(inbox),
                        "--release", str(replayed)], check=True)
        assert (out/"plotted.json").read_bytes() == (replayed/"plotted.json").read_bytes()
        print("PASS: Reopened and replayed two panels from ten synthetic observations.")
    finally:
        shutil.rmtree(home, ignore_errors=True)


if __name__ == "__main__":
    main()
