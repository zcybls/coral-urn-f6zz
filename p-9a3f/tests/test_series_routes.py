import sys; sys.dont_write_bytecode = True

import hashlib
import importlib.util
import json
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zlib


ENTRY = Path(__file__).resolve().parents[1] / "scripts" / "unify_svg_series.py"
SVG = "http://www.w3.org/2000/svg"
HREF = "{http://www.w3.org/1999/xlink}href"
TANK = """<symbol id="vessel" viewBox="0 0 50 50">
  <rect x='5' y='3' width='40' height='42' rx='8' fill='#e38652'/>
  <path d="M6 24H44V37Q44 44 37 44H13Q6 44 6 37Z" fill="#197f89" />
</symbol>"""
SENSOR = """<symbol viewBox="0 0 20 20" id="sensor">
    <title>OD600 transfer probe</title>
    <circle fill='#df5d63' cx='10' cy='10' r='9' />
    <circle fill="#e6cd4b" cx="10" cy="10" r="4"/>
  </symbol>"""
PLOT = f"""<svg xmlns="{SVG}" xmlns:xlink="http://www.w3.org/1999/xlink"
    width="800" height="340" viewBox="0 0 800 340">
  <defs>
    {SENSOR}
    <marker id="fluxHead" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="8"
       markerHeight="8" orient="auto"><path d="M0 0L8 4L0 8Z" fill="#444444"/></marker>
    <marker id="restraint" viewBox="0 0 8 8" refX="4" refY="4" markerWidth="8"
       markerHeight="8" orient="auto"><path d="M4 0V8" stroke="#444444" stroke-width="2"/></marker>
  </defs>
  <rect id="sheet" data-part="paper" width="800" height="340" fill="#efefef"/>
  <text id="caption" x="30" y="45" data-type="heading" fill="#ff0000">Growth of strain F07</text>
  <circle id="feed" data-part="node" data-slot="0" cx="80" cy="132" r="32" fill="#111111"/>
  <circle id="pool" data-part="node" data-slot="1" cx="310" cy="132" r="32" fill="#999999"/>
  <circle id="sink" data-part="node" data-slot="0" cx="540" cy="132" r="32" fill="#999999"/>
  <path id="flux" data-part="wire" d="M119 132H264" fill="none"
      stroke="#222222" stroke-width="2" marker-end="url(#fluxHead)"/>
  <line id="feedback" data-part="wire" x1="352" y1="132" x2="493" y2="132"
      stroke="#222222" stroke-width="2" marker-end="url(#restraint)"/>
  <use id="fermenter" data-art="vessel" x="660" y="85" width="100" height="100"/>
  <use id="probe" xlink:href="#sensor" x="685" y="246" width="46" height="46"/>
  <text id="meter" x="30" y="230" style="fill:#c0c0c0;font-family:serif;font-size:8px">optical density at 600 nm</text>
  <text id="reading" x="30" y="291">OD600 and titer 8 g/L</text>
  <text id="kinetics" x="365" y="291">Km 3 μM, Vmax 4 U/mL</text>
</svg>"""
TERMS = ("variant,preferred\noptical density,OD\noptical density at 600 nm,OD600\n"
         "OD600,absorbance at 600 nm\n")


def take_snapshot(directory):
    return {path.relative_to(directory).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in directory.rglob("*") if path.is_file()}


def paint(element, key):
    inline = {}
    for decl in element.get("style", "").split(";"):
        if ":" in decl:
            name, value = decl.split(":", 1)
            inline[name.strip()] = value.strip()
    return inline.get(key, element.get(key, "")).removesuffix("!important").strip()


def uptake_strip():
    """An original RGB raster with a simple rising optical-density trace."""
    def chunk(kind, payload):
        return (struct.pack(">I", len(payload)) + kind + payload
                + struct.pack(">I", zlib.crc32(kind + payload)))
    header = struct.pack(">IIBBBBB", 80, 48, 8, 2, 0, 0, 0)
    pixels = b"".join(b"\x00" + b"".join(
        b"\x00\x72\xb2" if y == 44 - x // 2 else b"\xff\xff\xff" for x in range(80))
        for y in range(48))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b""))


class PanelBatch(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.home = Path(scratch.name)
        self.inbox = self.home / "incoming"
        self.bench = self.home / "proofs"
        self.release = self.home / "finished"
        self.inbox.mkdir()
        self.write("task.md", "Unify the F07 fermentation panels. Retain all pathway edges.")
        self.write("curve.svg", PLOT)
        self.write("art.svg", f'<svg xmlns="{SVG}"><defs>{TANK}</defs></svg>')
        self.write("terms.csv", TERMS)
        self.job = {
            "case_id": "Batch-017/strain-F07-μ",
            "output_contract": ["channel_log", "style_lock", "figures", "uncertainty"],
            "swatches": {"background": "#ffffff", "primary_palette": ["#0072b2", "#009e73"],
                         "text_color": "#172638", "connector_color": "#444444",
                         "font_family": "Arial", "scale": {"label": 16, "heading": 22}},
            "panels": [{"slug": "growth", "source": "curve.svg"}],
            "library": {"vessel": "art.svg"},
        }

    def write(self, name, text):
        (self.inbox / name).write_bytes(text.encode("utf-8"))

    def report(self, name):
        return json.loads((self.release / name).read_text(encoding="utf-8"))

    def launch(self, *, partial=False, minimal=False):
        self.write("case.json", json.dumps(self.job, ensure_ascii=False))
        before = take_snapshot(self.inbox)
        clean = minimal or bool(sys.flags.no_site)
        command = [sys.executable, "-B"] + (["-S"] if clean else [])
        command += [str(ENTRY), "--inbox", str(self.inbox), "--bench", str(self.bench),
                    "--release", str(self.release)]
        run = subprocess.run(command, cwd=self.home, capture_output=True, timeout=30)
        self.assertEqual(before, take_snapshot(self.inbox))
        expected = 2 if partial else 0
        messages = (run.stdout + run.stderr).decode("utf-8", "replace")
        self.assertEqual(run.returncode, expected, messages)
        self.assertNotIn("Traceback (most recent call last)", messages)
        report = self.report("result.json")
        self.assertEqual(report["case_id"], self.job["case_id"])
        self.assertTrue(set(self.job["output_contract"]).issubset(report))
        self.assertEqual(report["status"], "partial" if expected else "completed", messages)
        if expected:
            self.assertTrue(report["uncertainty"])
        return report

    def test_help_without_any_renderer(self):
        run = subprocess.run([sys.executable, "-B", "-S", str(ENTRY), "--help"],
                             cwd=self.home, capture_output=True, timeout=15)
        self.assertEqual(run.returncode, 0, run.stderr)
        for flag in (b"--bench", b"--inbox", b"--release"):
            self.assertIn(flag, run.stdout)
        self.assertFalse(self.release.exists())

    def test_restyle_preserves_links_symbols_and_measurements(self):
        summary = self.launch()
        raw = (self.release / "growth.svg").read_bytes()
        for symbol in (SENSOR, TANK):
            self.assertEqual(raw.count(symbol.encode("utf-8")), 1)
        root = ET.fromstring(raw)
        lookup = {node.get("id"): node for node in root.iter() if node.get("id")}
        self.assertEqual(len(root.findall(".//*[@data-part='node']")), 3)
        self.assertEqual(len(root.findall(".//*[@data-part='wire']")), 2)
        self.assertEqual(len(root.findall(f".//{{{SVG}}}defs/{{{SVG}}}symbol")), 2)
        for node, target in (("fermenter", "#vessel"), ("probe", "#sensor")):
            item = lookup[node]
            self.assertEqual(item.get("href", item.get(HREF)), target)
        for tag, marker in (("flux", "fluxHead"), ("feedback", "restraint")):
            self.assertEqual(paint(lookup[tag], "marker-end"), f"url(#{marker})")
            self.assertEqual(paint(lookup[tag], "stroke").lower(), "#444444")
        for tag, shape in (("fluxHead", "M0 0L8 4L0 8Z"), ("restraint", "M4 0V8")):
            self.assertEqual(lookup[tag].get("orient"), "auto")
            self.assertEqual(lookup[tag].find(f"{{{SVG}}}path").get("d"), shape)
        self.assertEqual(lookup["flux"].get("d"), "M119 132H264")
        self.assertEqual([lookup["feedback"].get(k) for k in ("x1", "x2")], ["352", "493"])
        self.assertEqual(paint(lookup["sheet"], "fill").lower(), "#ffffff")
        for node, ink in (("feed", "#0072b2"), ("pool", "#009e73"), ("sink", "#0072b2")):
            self.assertEqual(paint(lookup[node], "fill").lower(), ink)
        for node, size in (("caption", 22), ("meter", 16), ("kinetics", 16)):
            self.assertEqual(paint(lookup[node], "fill").lower(), "#172638")
            self.assertEqual(paint(lookup[node], "font-family").strip("'\""), "Arial")
            self.assertEqual(float(paint(lookup[node], "font-size").removesuffix("px")), size)
        self.assertEqual(lookup["meter"].text, "OD600")
        self.assertEqual(lookup["reading"].text, "absorbance at 600 nm and titer 8 g/L")
        self.assertEqual(lookup["kinetics"].text, "Km 3 μM, Vmax 4 U/mL")
        self.assertTrue(self.report("series_review.json"))
        self.assertFalse((self.release / "image_model_requests.json").exists())
        if "growth.png" in summary["figures"]:
            png = (self.release / "growth.png").read_bytes()
            self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
            self.assertGreater(len(png), 256)

    def test_multiple_panels_reuse_one_canonical_asset(self):
        self.write("kinetics.svg", PLOT.replace("Growth of strain F07", "Enzyme activity in F07"))
        self.job["panels"].append({"slug": "rates", "source": "kinetics.svg"})
        summary = self.launch()
        self.assertEqual(len(summary["channel_log"]), 2)
        for slug in ("growth", "rates"):
            raw = (self.release / (slug + ".svg")).read_bytes()
            self.assertEqual(raw.count(TANK.encode()), 1)
            doc = ET.fromstring(raw)
            self.assertEqual(paint(doc.find(".//*[@id='pool']"), "fill").lower(), "#009e73")

    def test_mixed_batch_routes_only_raster_and_missing_work_to_queue(self):
        (self.inbox / "trace.png").write_bytes(uptake_strip())
        additions = [{"slug": "trace", "source": "trace.png",
                      "brief": "Retain the OD600 trace of culture F07."},
                     {"slug": "scheme", "source": "not-supplied.png",
                      "brief": "Draw a schematic of the F07 fermentation vessel."}]
        self.job["panels"].extend(additions)
        summary = self.launch(partial=True)
        self.assertIsInstance(summary["channel_log"], list)
        self.assertEqual(len(summary["channel_log"]), 3)
        self.assertTrue((self.release / "growth.svg").is_file())
        queue = self.report("image_model_requests.json")["queue"]
        self.assertCountEqual([r["slug"] for r in queue], ["trace", "scheme"])
        expected = {row["slug"]: row["brief"] for row in additions}
        for row in queue:
            self.assertEqual(row["swatches"], self.job["swatches"])
            self.assertEqual(row["brief"], expected[row["slug"]])
            for suffix in (".svg", ".png"):
                self.assertFalse((self.release / (row["slug"] + suffix)).exists())

    def test_no_renderer_keeps_vector_and_discloses_gap(self):
        summary = self.launch(minimal=True)
        self.assertEqual(summary["uncertainty"], [])
        self.assertIn("preview", str(summary["warnings"]).lower())
        self.assertTrue((self.release / "growth.svg").is_file())
        self.assertFalse((self.release / "growth.png").exists())
        warnings = json.dumps([summary["uncertainty"], self.report("series_review.json")]).lower()
        self.assertRegex(warnings, r"render|resvg|pillow|preview|rasteriz")

    def test_unresolved_canonical_asset_cannot_pass(self):
        self.job["library"]["vessel"] = "missing-tank.svg"
        self.launch(partial=True)
        self.assertFalse((self.release / "growth.png").exists())

    def test_unsafe_slug_cannot_escape_the_release_directory(self):
        self.job["panels"][0]["slug"] = "../escaped"
        self.launch(partial=True)
        self.assertFalse((self.home / "escaped.svg").exists())
        self.assertFalse((self.home / "escaped.png").exists())

    def test_gross_label_collision_is_disclosed(self):
        self.write("curve.svg", PLOT.replace('id="kinetics" x="365"', 'id="kinetics" x="30"'))
        summary = self.launch()
        audit = json.dumps(summary["warnings"]).lower()
        self.assertRegex(audit, r"overlap|colli[sd]|intersect")


if __name__ == "__main__":
    unittest.main()
