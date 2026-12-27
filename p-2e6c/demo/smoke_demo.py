import sys; sys.dont_write_bytecode = True

"""Offline two-panel demonstration with no persistent files."""

import json
from pathlib import Path
import subprocess
import tempfile
import xml.etree.ElementTree as ET


def main():
    entry = Path(__file__).resolve().parents[1] / "scripts" / "unify_svg_series.py"
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        inbox, bench, output = (root / name for name in ("input", "work", "output"))
        inbox.mkdir()
        job = {"case_id": "fermentation-F07", "panels": [
            {"slug": "growth", "source": "growth.svg"},
            {"slug": "overview", "mode": "compose", "layout": "row",
             "nodes": [{"id": "source", "asset": "vessel", "label": "Culture F07"},
                       {"id": "meter", "label": "OD600"}],
             "edges": [{"from": "source", "to": "meter"}], "required_counts": {"vessel": 1}}],
            "output_contract": {"required_files": ["figures/growth.svg", "figures/overview.svg"]}}
        style = {"palette": ["#0072b2", "#009e73"], "font_family": "Arial", "stroke_width": 2,
                 "background": "white", "font_sizes": {"label": 16, "title": 22}}
        for name, data in (("case", job), ("style", style), ("assets_map", {"vessel": "vessel.svg"})):
            (inbox / (name + ".json")).write_bytes(json.dumps(data).encode())
        (inbox / "task.md").write_bytes(b"Unify the synthetic F07 panels and retain all measurements.")
        (inbox / "terms.csv").write_bytes(b"from,to\noptical density,OD600\n")
        (inbox / "growth.svg").write_bytes(b'<svg xmlns="http://www.w3.org/2000/svg" width="400" height="120">'
            b'<style>text {fill:teal}</style><text x="20" y="60">optical <tspan>density</tspan>, 4 h</text></svg>')
        (inbox / "vessel.svg").write_bytes(b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
            b'<rect x="4" y="3" width="24" height="26" fill="#0072b2" rx="6"/></svg>')
        subprocess.run([sys.executable, "-B", str(entry), "--inbox", str(inbox), "--bench", str(bench),
                        "--release", str(output)], check=True)
        result = json.loads((output / "result.json").read_bytes())
        assert result["status"] == "completed" and result["input_unchanged"]
        assert "OD600, 4 h" in "".join(ET.parse(output / "figures/growth.svg").getroot().itertext())
        assert ET.parse(output / "figures/overview.svg").find(".//{*}use").get("href") == "#vessel"
        print("Completed two synthetic F07 panels. Verified terminology, asset reuse and input integrity.")


if __name__ == "__main__":
    main()
