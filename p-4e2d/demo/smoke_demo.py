import sys; sys.dont_write_bytecode = True

import json
from pathlib import Path
import subprocess
import tempfile
import secrets
import shutil
import xml.etree.ElementTree as ET


def run():
    scripts = Path(__file__).resolve().parents[1] / "scripts"
    root = Path(tempfile.gettempdir()) / ("figure-" + secrets.token_hex(6))
    root.mkdir()
    try:
        inbox, work, output = (root / name for name in ("input", "work", "output"))
        inbox.mkdir()
        source = """<svg xmlns="http://www.w3.org/2000/svg" width="500" height="220">
<rect width="500" height="220" fill="white"/>
<text id="yield" x="50" y="42" font-size="18">Batch yeild (n = 6)</text>
<path d="M50 85 V190 H460 M80 155 L220 130 L420 100" fill="none" stroke="teal"/>
</svg>"""
        case = {"case_id": "pilot-batch-06", "artwork": "pilot.svg", "edition": "en",
                "patches": [{"tag": "yield", "zone": [25, 12, 360, 70],
                             "was": "Batch yeild (n = 6)", "copy": {"en": "Batch yield (n = 6)"}}]}
        (inbox / "pilot.svg").write_text(source, encoding="utf-8")
        (inbox / "case.json").write_text(json.dumps(case), encoding="utf-8")
        (inbox / "task.md").write_text("Correct the typo and preserve the sample size.", encoding="utf-8")
        paths = ["--inbox", str(inbox), "--bench", str(work), "--release", str(output)]

        def call(script, *args, expected=0):
            run = subprocess.run([sys.executable, "-B", str(script), *args], capture_output=True)
            if run.returncode != expected:
                raise RuntimeError(run.stderr.decode(errors="replace"))

        main = scripts / "proof_labels.py"
        call(main, *paths, "--inspect")
        call(main, *paths, "--prepare-only")
        call(scripts / "review_tiles.py", "--bench", str(work))
        index = json.loads((work / "inspection.json").read_bytes())
        draft = work / index["session"] / index["preview"]
        # Synthetic fixture only. A live job needs an independent visual reading.
        observed = ET.parse(draft).find(".//*[@id='yield']").text
        if observed != "Batch yield (n = 6)":
            raise RuntimeError("Unexpected test figure text")
        reading = {"fingerprint": index["fingerprint"], "readings": {"yield": {"observed_text": observed}}}
        (work / "reading.json").write_text(json.dumps(reading), encoding="utf-8")
        call(main, *paths, "--attest", "reading.json")
        call(output / "reproduce.py", *paths)
        result = json.loads((output / "result.json").read_bytes())
        if result["status"] != "completed" or not result["all_present"]:
            raise RuntimeError("Demo did not complete")
        print("Completed the synthetic figure proof and replayed the release offline.")
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    run()
