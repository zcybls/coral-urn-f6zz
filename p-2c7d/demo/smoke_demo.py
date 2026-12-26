import sys; sys.dont_write_bytecode = True

import secrets
import shutil
import json
from pathlib import Path
import subprocess
import tempfile

try:
    from pptx import Presentation
    from pptx.util import Pt
except ImportError:
    Presentation = None


def main():
    if Presentation is None:
        print("The editable slide demo requires python-pptx.", file=sys.stderr)
        return 2
    lib = Path(__file__).resolve().parents[1] / "scripts"
    temp = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
    temp.mkdir(parents=True, exist_ok=True)
    try:
        home = Path(temp)
        inbox, bench, release = (home / key for key in ("input", "work", "output"))
        inbox.mkdir()
        design = Presentation()
        design.slide_width, design.slide_height = Pt(960), Pt(540)
        design.save(str(inbox / "seminar.pptx"))
        quote = "The archive contains 6 batches. The observed median was 8.20 g/L."
        (inbox / "article.txt").write_bytes(quote.encode())
        case = {
            "case_id": "example-archive",
            "canvas": "seminar.pptx",
            "leaves": [
                {"form": "opening", "headline": "Fermentation records", "byline": "Batch archive"},
                {"form": "stages", "headline": "How the records were reviewed",
                 "steps": [{"title": "Source", "detail": "Review the archive"},
                           {"title": "Coverage", "detail": "Check the 6 batches"},
                           {"title": "Summary", "detail": "Read the reported median"}],
                 "notes": "The observed median was 8.20 g/L.",
                 "evidence": [{"source": "article.txt", "page": 1, "quote": quote}]}]}
        (inbox / "case.json").write_bytes(json.dumps(case).encode())
        (inbox / "task.md").write_bytes(b"Adapt the synthetic record summary to the seminar template.")
        args = ["--inbox", str(inbox), "--bench", str(bench), "--release", str(release)]
        subprocess.run([sys.executable, "-B", str(lib / "fit_master.py"), *args], check=True)
        subprocess.run([sys.executable, "-B", str(lib / "fit_master.py"), "review", *args], check=True)
        result = json.loads((release / "result.json").read_bytes())
        assert result["status"] == "completed" and result["page_count"] == 2
        replay = home / "replayed"
        subprocess.run([sys.executable, "-B", str(release / "reproduce.py"), "--inbox", str(inbox),
                        "--release", str(replay)], check=True)
        assert (release / "page_diff.json").read_bytes() == (replay / "page_diff.json").read_bytes()
        print("Two synthetic slides, their evidence and a standalone replay passed review.")
    finally:
        shutil.rmtree(temp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
