import sys; sys.dont_write_bytecode = True

import secrets
import shutil
import json
from pathlib import Path
import subprocess
import tempfile
from zipfile import ZipFile


def example():
    return {
        "case_id": "offline-F07",
        "paper": "paper.txt",
        "constraints": {"slide_count": 2, "duration_minutes": 1},
        "opening": {
            "subject": "Recorded titer changes across strains", "credit": "Fermentation seminar",
            "speech": {"explain": "Introduce the measured endpoint.",
                       "qualify": "Keep the comparison within the reported batches.",
                       "bridge": "Begin with the direction of change."}},
        "sections": [{
            "assertion": "The reported changes differ by 2.0 g/L",
            "support": {"file": "paper.txt", "page": 2, "kind": "measured", "attribution": "Batch study",
                        "quote": "Titer change was -1.2 g/L for F07 and 0.8 g/L for F08."},
            "computed": {"formula": "0.8 - (-1.2)", "value": 2.0, "unit": "g/L"},
            "beats": ["F07 declined", "F08 rose above the reference"],
            "plot": {"categories": ["F07", "F08"], "values": [-1.2, 0.8], "unit": "g/L", "legend": "Titer change"},
            "speech": {"explain": "Read the two directions against the zero line.",
                       "qualify": "The passage gives no uncertainty estimate.",
                       "bridge": "Close by reviewing the comparison limits."}
        }]
    }


def main():
    script = Path(__file__).resolve().parents[1] / "scripts" / "assemble_briefing.py"
    tmp = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
    tmp.mkdir(parents=True, exist_ok=True)
    try:
        root = Path(tmp)
        inbox, work, out = (root / p for p in ("input", "work", "out"))
        inbox.mkdir()
        case = example()
        (inbox / "case.json").write_bytes(json.dumps(case).encode())
        (inbox / "task.md").write_bytes(b"Prepare a short evidence talk.")
        (inbox / "paper.txt").write_bytes(("Recorded observations.\fFigure 1. Signed changes\n"
                                           + case["sections"][0]["support"]["quote"]).encode())
        cmd = [sys.executable, "-B", str(script), "--inbox", str(inbox), "--bench", str(work), "--release", str(out)]
        subprocess.run(cmd + ["--inspect"], check=True)
        index = json.loads((work / "paper_index.json").read_bytes())
        assert index["papers"][0]["pages"][1]["captions"] == ["Figure 1. Signed changes"]
        plan = {key: value for key, value in case.items() if key not in ("case_id", "output_contract")}
        (work / "talk.json").write_bytes(json.dumps(plan).encode())
        subprocess.run(cmd + ["--plan", "talk.json"], check=True)
        check = subprocess.run(cmd + ["--verify", "--plan", "talk.json"], capture_output=True, check=True)
        assert json.loads(check.stdout)["contract_valid"]
        result = json.loads((out / "result.json").read_bytes())
        assert result["status"] == "completed" and result["page_count"] == 2 and result["duration"] == 60
        review = json.loads((out / result["review"]).read_bytes())
        validation = json.loads((out / result["validation"]).read_bytes())
        for key in ("storyline_audit", "pacing_audit", "repair_plan"):
            assert review[key] == validation[key]
        assert validation["wcag_contrast"]["minimum"] >= 4.5
        assert review["pacing_audit"]["budget_seconds"] == 60
        if result["render_mode"] == "wireframe":
            assert len(result["png_previews"]) == len(result["previews"]) == 2
            assert all((out / p).read_bytes().startswith(b"\x89PNG") for p in result["png_previews"])
        with ZipFile(out / result["deck"]) as book:
            assert b'val="autoZero"' in book.read("ppt/charts/chart1.xml")
            assert b'invertIfNegative val="0"' in book.read("ppt/charts/chart1.xml")
            assert case["case_id"].encode() not in book.read("ppt/slides/slide1.xml")
        rerun = root / "replayed"
        subprocess.run([sys.executable, "-B", str(out / "reproduce.py"),
                        "--inbox", str(inbox), "--release", str(rerun)], check=True)
        for name in ("speaker_notes.md", "evidence_map.json"):
            assert (out / name).read_bytes() == (rerun / name).read_bytes()
        print("Two slides and 60 seconds verified, including a standalone replay.")
        print("Proof mode:", result["render_mode"], "| WCAG minimum:", validation["wcag_contrast"]["minimum"])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
