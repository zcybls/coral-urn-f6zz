import sys; sys.dont_write_bytecode = True

import argparse
import contextlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
try:
    import unify_svg_series as engine
    import series_plan as plan
    from paint_math import parse_color, swatch
except ImportError:
    raise
finally:
    sys.path.pop(0)

NS = "{http://www.w3.org/2000/svg}"
STYLE = {"palette": {"primary": "hsl(180, 100%, 25%)", "text": "navy", "connector": "black"},
         "font_family": "Arial", "font_sizes": {"title": 24, "label": 15, "caption": 11},
         "background": "white", "stroke_width": 2, "corner_radius": 7}
ART = '<circle cx="15" cy="15" r="12" fill="teal"/>'
BASE = '<text x="20" y="40">OD600, 4 h</text>'
CASE = {"case_id": "fermentation-F07"}


def svg(content):
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="480" height="230">' +
            content + '</svg>').encode()


class SeriesEngine(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.input = self.root / "input"
        self.input.mkdir()
        self.work = self.root / "work"
        self.emit = 0
        self.write("style.json", STYLE)

    def write(self, name, data):
        path = self.input / name
        path.parent.mkdir(exist_ok=True, parents=True)
        if isinstance(data, (dict, list)):
            engine.save(path, data)
        else:
            path.write_bytes(data if isinstance(data, bytes) else data.encode())

    def deliver(self, job=None, partial=False, worksheet=None):
        self.emit += 1
        self.out = self.root / ("release-" + str(self.emit))
        self.write("case.json", {**CASE, **(job or {})})
        before = engine.snapshot(self.input)
        args = argparse.Namespace(inbox=self.input, bench=self.work, release=self.out, worksheet=None)
        if worksheet is not None:
            args.worksheet = "series.json"
            engine.save(self.work / args.worksheet, worksheet)
        with contextlib.redirect_stderr(io.StringIO()) as console:
            code = engine.run(args)
        self.assertEqual(before, engine.snapshot(self.input))
        self.assertEqual(code, 2 if partial else 0, console.getvalue())
        result = engine.read_json(self.out / "result.json")
        self.assertEqual(result["status"], "partial" if partial else "completed")
        return result

    def test_worksheet_precedes_discovered_files_in_cli_and_replay(self):
        self.write("assets_map.json", {"spare": "spare-icon.svg"})
        self.write("spare-icon.svg", svg(ART))
        self.write("plate.svg", svg(BASE))
        self.write("extra.svg", svg(BASE))
        default = self.deliver()
        self.assertEqual(set(default["asset_catalog"]), {"spare"})
        self.assertEqual({x["slug"] for x in default["channel_log"]}, {"plate", "extra"})
        explicit = {"swatches": {"palette": ["#ab3254"]}, "library": {},
                    "panels": [{"slug": "chosen", "source": "plate.svg"}],
                    "output_names": {"style_lock": "chosen-style.json"}}
        engine.save(self.work / "series.json", explicit)
        release = self.root / "chosen"
        replay = self.root / "replayed"
        for script, output, options in (
                (engine.__file__, release, ["--bench", str(self.work), "--worksheet", "series.json"]),
                (str(release / "reproduce.py"), replay, [])):
            process = subprocess.run([sys.executable, "-B", "-S", script, "--inbox", str(self.input),
                                      "--release", str(output), *options], capture_output=True, timeout=30)
            self.assertEqual(process.returncode, 0, process.stderr)
            result = engine.read_json(output / "result.json")
            self.assertEqual(result["asset_catalog"], {})
            self.assertEqual([x["slug"] for x in result["channel_log"]], ["chosen"])
            self.assertEqual(engine.read_json(output / "chosen-style.json")["primary_palette"], ["#ab3254"])
        self.assertEqual((release / "chosen.svg").read_bytes(), (replay / "chosen.svg").read_bytes())

    def inspect_cli(self):
        release = self.root / "existing"
        release.mkdir()
        (release / "existing.txt").write_bytes(b"prior release")
        before = [engine.snapshot(root) for root in (self.input, release)]
        proc = subprocess.run([sys.executable, "-B", "-S", engine.__file__, "--inspect",
                               "--inbox", str(self.input), "--bench", str(self.work),
                               "--release", str(release)], capture_output=True, timeout=20)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(before, [engine.snapshot(root) for root in (self.input, release)])
        self.assertEqual(set(engine.snapshot(self.work)), {"series_digest.md", "series.starter.json"})
        return (json.loads(proc.stdout), (self.work / "series_digest.md").read_text(encoding="utf-8"),
                engine.read_json(self.work / "series.starter.json"))

    def test_inspect_classifies_art_and_writes_a_runnable_starter(self):
        contract = {"required_files": ["figures/response.svg", "result.json"], "required": ["figures"]}
        self.write("case.json", {**CASE, "output_contract": contract})
        self.write("series/response.svg", svg(BASE))
        self.write("environment/resources.yaml", "tools:\n  - name: image_edit\ntext_only: true\n")
        self.write("terms.csv", "from,to\nabsorbance,OD600\n")
        self.write("assets_map.json", {"tank": {"file": "vessel.svg", "label": "Vessel"}})
        self.write("vessel.svg", svg(ART))
        self.write("icons/detector.svg", svg(ART))
        self.write("probe-icon.svg", svg(ART))
        self.write("small.svg", svg(ART).replace(b"480", b"48").replace(b"230", b"23"))
        self.write("bank.svg", svg('<defs><symbol id="meter">' + ART + '</symbol></defs>'))
        summary, digest, starter = self.inspect_cli()
        self.assertEqual(summary["panels"], ["series/response.svg"])
        self.assertCountEqual(summary["assets"], ["icons/detector.svg", "vessel.svg", "probe-icon.svg",
                                                   "small.svg", "bank.svg"])
        for token in ("style.json", "assets_map.json", "terms.csv", "figures/response.svg",
                      "image_edit", "text_only", "Icons and asset SVGs", "Series panel SVGs"):
            self.assertIn(token, digest)
        self.assertEqual(starter["swatches"], STYLE)
        self.assertEqual(starter["library"]["tank"]["file"], "vessel.svg")
        self.assertEqual(starter["panels"], [{"slug": "response", "source": "series/response.svg"}])
        self.assertIn("figures/response.svg", self.deliver({"output_contract": contract},
                                                         worksheet=starter)["figures"])

    def test_inspect_records_missing_contract_panels_without_starting_a_release(self):
        self.write("case.json", {**CASE, "output_contract": {"required_figures":
                   [{"path": "/app/output/figures/missing.svg"}, {"path": "optional.png", "required": False},
                    "figures/missing.png"]}})
        self.write("first.svg", svg(BASE))
        self.write("style.json", "invalid style")
        summary, digest, starter = self.inspect_cli()
        self.assertIn("style.json needs review", digest)
        self.assertIn("figures/missing.svg", digest)
        self.assertIn("figures/missing.png", digest)
        self.assertNotIn("optional.png", digest)
        self.assertTrue(summary["issues"])
        self.assertEqual(starter["panels"], [{"slug": "first", "source": "first.svg"},
                                             {"slug": "missing", "mode": "image_request"}])

    def test_inspect_respects_explicit_worksheet_and_both_resource_locations(self):
        self.write("case.json", CASE)
        self.write("assets_map.json", {"stale": "absent.svg"})
        self.write("icons/approved.svg", svg(BASE))
        self.write("draft.svg", svg(BASE))
        self.write("environment/resources.yaml", "image_generation: true\n")
        platform = self.root / "platform.yaml"
        platform.write_bytes(b"png_renderer: resvg_py\n")
        explicit = {"library": {}, "swatches": {"palette": ["#ab3254"]},
                    "panels": [{"slug": "choice", "source": "icons/approved.svg"}]}
        engine.save(self.work / "series.json", explicit)
        args = argparse.Namespace(inspect=True, inbox=self.input, bench=self.work, release=self.root / "output",
                                  worksheet="series.json")
        with patch.object(engine, "PLATFORM_RESOURCES", platform), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(engine.run(args), 0)
        digest = (self.work / "series_digest.md").read_text(encoding="utf-8")
        self.assertIn("image_generation", digest)
        self.assertIn("resvg_py", digest)
        self.assertEqual(engine.read_json(self.work / "series.starter.json"), explicit)
        self.assertEqual(engine.read_json(self.work / "series.json"), explicit)
        self.assertFalse(args.release.exists())

    def test_soft_preview_and_width_advisories_never_change_completion(self):
        self.write("style.json", {"palette": ["#0072b2"]})
        self.write("plate.svg", svg(BASE + '<line x1="20" y1="60" x2="130" y2="60" stroke="black" '
                   'stroke-width="1"/><line x1="20" y1="90" x2="130" y2="90" stroke="black" stroke-width="2"/>'))
        for failure in (False, True):
            def renderer(*args):
                if failure:
                    raise OSError("Optional preview unavailable")
                return {"renderer": None, "issues": ["Minor label overlap", "Check spacing"]}
            with self.subTest(unavailable=failure), patch.object(engine, "inspect_panel", renderer):
                result = self.deliver()
                self.assertEqual(result["uncertainty"], [])
                self.assertIn("Multiple connector widths", str(result["warnings"]))
                self.assertIn("preview", str(result["warnings"]).lower())
                if not failure:
                    self.assertIn("Minor label overlap", str(result["warnings"]))
                review = engine.read_json(self.out / "series_review.json")
                self.assertEqual(review["concerns"], [])
                self.assertEqual(review["checks"]["plate"]["visual"]["blockers"], [])
                self.assertFalse(list(self.work.glob("preview-*")))

    def test_invalid_panel_cleans_preview_workspace(self):
        self.write("plate.svg", svg(BASE + '<use href="#absent"/>'))
        result = self.deliver(partial=True)
        self.assertIn("Broken SVG", str(result["uncertainty"]))
        self.assertFalse(list(self.work.glob("preview-*")))

    def test_worksheet_inheritance_takes_priority_over_loose_defaults(self):
        self.write("plate.svg", svg(BASE))
        self.write("assets_map.json", {"spare": "absent.svg"})
        self.write("style_lock.json", {"palette": ["#ab3254"]})
        self.write("symbol_registry.json", {"format": "svg-symbols-v1", "symbols": {}})
        result = self.deliver(worksheet={"inherit": True})
        self.assertEqual(result["style_lock"]["primary_palette"], ["#ab3254"])
        self.assertEqual(result["asset_catalog"], {})
        self.assertEqual([x["slug"] for x in result["channel_log"]], ["plate"])
        invalid = self.deliver(partial=True, worksheet={"inherit": {"style_lock": ""}})
        self.assertIn("Missing inherited style_lock", str(invalid["uncertainty"]))

    def test_invalid_worksheet_fields_cannot_fall_back_to_discovery(self):
        self.write("plate.svg", svg(BASE))
        self.write("assets_map.json", {})
        for key in ("swatches", "library", "panels"):
            with self.subTest(key=key):
                result = self.deliver(partial=True, worksheet={key: None})
                self.assertIn("Invalid worksheet setting " + key, str(result["uncertainty"]))
        conflict = self.deliver({"swatches": STYLE}, partial=True, worksheet={"swatches": {}})
        self.assertIn("Worksheet contradicts the input", str(conflict["uncertainty"]))

    def test_discovery_nested_assets_label_binding_and_glossary(self):
        self.write("assets_map.json", {"assets": {"tank": {"file": "vessel.svg", "label": "Vessel",
                   "required_counts": {"panel_1": 1}}}})
        self.write("vessel.svg", svg(ART))
        self.write("unrelated-icon.svg", svg(ART))
        self.write("sprite.svg", svg('<defs><symbol id="probe">' + ART + '</symbol></defs>'))
        self.write("panel_1.svg", svg('<g><rect x="30" y="30" width="42" height="42"/>'
                   '<text x="30" y="100">Vessel</text></g><text x="30" y="145">optical '
                   '<tspan>density</tspan></text>'))
        self.write("terms.csv", "from,to\noptical density,OD600\noptical,short\n")
        result = self.deliver()
        self.assertEqual([row["slug"] for row in result["channel_log"]], ["panel_1"])
        root = ET.parse(self.out / "panel_1.svg")
        self.assertEqual(root.find(".//" + NS + "use").get("href"), "#tank")
        self.assertEqual(len(root.findall(".//" + NS + "symbol")), 1)
        self.assertIn("OD600", "".join(root.getroot().itertext()))
        self.assertEqual(engine.read_json(self.out / "terminology_log.json")["panels"]["panel_1"]["replacements"], 1)

    def test_stylesheet_resolution_hierarchy_and_implicit_stroke(self):
        self.write("plate.svg", svg("""<style>
        :root {--shade: hsl(160, 80%, 50%); --size: 34px}
        text {font-size:10px} .title {font-size:var(--size)} #head {fill:var(--shade)}
        .card {fill:var(--missing, hsl(100, 50%, 50%)); stroke:blue}
        line {stroke:blue;stroke-dasharray:2,3}
        </style><text class="title" id="head" x="12" y="40">Culture<tspan font-size="9"> F07</tspan></text>
        <text x="10" y="100">Titer</text><rect id="card" class="card" x="20" y="140" width="80" height="43"/>
        <line id="wire" x1="160" y1="150" x2="240" y2="150"/>"""))
        result = self.deliver()
        raw = (self.out / "plate.svg").read_bytes()
        self.assertNotIn(b"<style", raw)
        self.assertNotIn(b"var(", raw)
        doc = engine.Drawing(raw)
        self.assertEqual(doc.ids["head"].get("font-size"), "24px")
        self.assertEqual(doc.ids["head"][0].get("font-size"), "24px")
        self.assertEqual(doc.ids["head"][0].get("font-family"), "Arial")
        self.assertEqual([doc.ids["card"].get(k) for k in ("rx", "ry", "stroke-width")], ["7", "7", "2"])
        self.assertEqual(doc.ids["wire"].get("stroke-width"), "2")
        self.assertEqual(engine.effective(doc.ids["wire"], "stroke-dasharray"), "2,3")
        self.assertEqual(result["style_lock"]["primary_palette"], ["#008080"])
        self.assertEqual(doc.root[0].get("data-part"), "paper")

    def test_chained_glossary_cannot_cascade_on_second_pass(self):
        self.write("terms.csv", "from,to\noptical,short\noptical density,OD600\nOD600,absorbance\n")
        terms = engine.vocabulary(self.input / "terms.csv")
        paint = engine.validate_style(plan.style_fields(STYLE))
        raw = svg('<text>optical <tspan>density</tspan> + OD600</text>')
        _, once, count = engine.unify(raw, paint, {}, terms)
        self.assertEqual(count, 2)
        _, twice, count = engine.unify(once, paint, {}, terms)
        self.assertEqual((count, once), (0, twice))
        self.assertEqual(engine.displayed_labels(engine.Drawing(twice)), ["OD600 + absorbance"])

    def test_grid_row_column_and_edge_direction(self):
        self.write("tank.svg", svg(ART))
        for mode in ("row", "column", "grid"):
            with self.subTest(layout=mode):
                spec = {"slug": mode, "mode": "compose", "layout": mode,
                        "nodes": [{"id": "a", "asset": "tank", "label": "Vessel"},
                                  {"id": "b", "label": "Culture"}, {"id": "c", "label": "OD600"}],
                        "edges": [{"from": "a", "to": "b", "type": "inhibition"}, ["b", "c"]],
                        "required_counts": {"tank": 1}}
                result = self.deliver({"library": {"tank": "tank.svg"}, "panels": [spec]})
                self.assertEqual(result["channel_log"][0]["path"], "B")
                doc = engine.Drawing((self.out / (mode + ".svg")).read_bytes())
                edges = list(doc.root.iter(NS + "line"))
                self.assertEqual([e.get("data-target") for e in edges], ["b", "c"])
                self.assertEqual(edges[0].get("marker-end"), "url(#series-bar)")
                self.assertEqual(len(doc.labels), 3)
                self.assertEqual(engine.validate_refs(doc), {"tank": 1})

    def test_request_then_preferred_vector_backfill(self):
        self.write("base.svg", svg(BASE))
        contract = {"required_files": ["figures/base.svg", "figures/probe.svg", "result.json"]}
        job = {"output_contract": contract, "panels": [{"slug": "base", "source": "base.svg"}]}
        result = self.deliver(job, partial=True)
        self.assertEqual(result["missing_files"], ["figures/probe.svg"])
        row = engine.read_json(self.out / "image_model_requests.json")["queue"][0]
        self.assertEqual(row["target"], "figures/probe.svg")
        self.assertEqual(row["swatches"]["font_family"], "Arial")
        self.write("incoming.svg", svg(BASE))
        job["backfill"] = {"probe": {"generated_svg": "incoming.svg", "generated_image": "absent.png"}}
        result = self.deliver(job)
        self.assertEqual(result["channel_log"][1]["mode"], "generated_svg")
        self.assertIn(b'font-family="Arial"', (self.out / "figures/probe.svg").read_bytes())
        self.assertFalse((self.out / "image_model_requests.json").exists())

    def test_raster_backfill_preserves_bytes_and_discloses_limit(self):
        try:
            from test_series_routes import uptake_strip
        except ImportError:
            raise
        self.write("approved.png", uptake_strip())
        spec = {"slug": "reading", "generated_image": "approved.png"}
        result = self.deliver({"panels": [spec]})
        self.assertIn("not editable", str(result["warnings"]))
        self.assertEqual((self.out / "reading.png").read_bytes(), uptake_strip())
        self.assertIn(b"data:image/png;base64,", (self.out / "reading.svg").read_bytes())
        spec["required_labels"] = ["OD600"]
        self.deliver({"panels": [spec]}, partial=True)

    def test_contract_aliases_and_immutable_inheritance(self):
        self.write("art.svg", svg(ART))
        spec = {"slug": "early", "nodes": [{"id": "v", "asset": "tank", "label": "Vessel"}]}
        self.deliver({"library": {"tank": "art.svg"}, "panels": [spec],
                      "output_contract": {"required_files": ["config/theme.json", "config/icons.json"]}})
        lock = (self.out / "config/theme.json").read_bytes()
        registry = (self.out / "config/icons.json").read_bytes()
        self.write("previous/theme.json", lock)
        self.write("previous/icons.json", registry)
        (self.input / "art.svg").unlink()
        job = {"inherit": {"style_lock": "previous/theme.json", "symbol_registry": "previous/icons.json"},
               "panels": [{**spec, "slug": "late"}]}
        self.deliver(job)
        self.assertEqual(lock, (self.out / "style_lock.json").read_bytes())
        self.assertEqual(registry, (self.out / "symbol_registry.json").read_bytes())
        self.deliver({**job, "swatches": {**STYLE, "font_family": "Verdana"}}, partial=True)
        changed = json.loads(registry)
        changed["symbols"]["tank"]["svg"] = changed["symbols"]["tank"]["svg"].replace("teal", "red")
        self.write("previous/icons.json", changed)
        self.assertIn("checksum mismatch", str(self.deliver(job, partial=True)["uncertainty"]))

    def test_restricted_output_and_optional_renderer(self):
        self.write("flask.svg", svg(BASE))
        only = ["figures/flask.svg", "result.json"]
        with patch.object(engine, "inspect_panel", None):
            result = self.deliver({"output_contract": {"allowed_files": only, "required_files": only}})
            self.assertEqual(result["figures"], ["figures/flask.svg"])
            self.assertEqual(set(engine.snapshot(self.out)), set(only))
            self.assertTrue((self.work / "reproduce.py").is_file())
            self.assertTrue(result["warnings"])
            bad = self.deliver({"output_contract": {"required_files": ["flask.png"]}}, partial=True)
            self.assertEqual(bad["missing_files"], ["flask.png"])

    def test_tampered_scientific_content_and_palette(self):
        paint = engine.validate_style(plan.style_fields(STYLE))
        source, raw, _ = engine.unify(svg(BASE), paint, {}, (None, {}))
        with self.assertRaisesRegex(ValueError, "Scientific label"):
            engine.audit_markup(source, raw.replace(b"4 h", b"8 h"), paint, {}, {})
        with self.assertRaisesRegex(ValueError, "Off-palette"):
            engine.audit_markup(source, raw.replace(b"#000080", b"#ff0000"), paint, {}, {})

    def test_broken_instance_wrong_total_and_missing_required_label(self):
        self.write("vessel.svg", svg(ART))
        self.write("plate.svg", svg(BASE + '<use href="#missing"/>'))
        spec = {"slug": "plate", "source": "plate.svg"}
        self.assertIn("Broken SVG", str(self.deliver({"panels": [spec]}, True)["uncertainty"]))
        self.write("plate.svg", svg(BASE))
        self.write("assets_map.json", {"tank": {"file": "vessel.svg", "required_counts": 2}})
        bad = self.deliver({"panels": [spec]}, True)
        self.assertIn("Wrong series", str(bad["uncertainty"]))
        self.write("assets_map.json", {})
        bad = self.deliver({"panels": [{**spec, "required_labels": ["pH 6.5"]}]}, True)
        self.assertIn("Missing scientific label", str(bad["uncertainty"]))

    def test_standalone_reproduction_and_full_bundle(self):
        self.write("plate.svg", svg(BASE))
        self.deliver()
        self.assertTrue({"style_lock.json", "symbol_registry.json", "terminology_log.json", "report.md",
                         "reproduce.py", "series_review.json", "plate.svg", "result.json"} <= set(engine.snapshot(self.out)))
        replay = self.root / "replay"
        proc = subprocess.run([sys.executable, "-B", "-S", str(self.out / "reproduce.py"),
                               "--inbox", str(self.input), "--release", str(replay)],
                              capture_output=True, timeout=20)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual((replay / "plate.svg").read_bytes(), (self.out / "plate.svg").read_bytes())

    def test_mixed_folder_restricted_release_and_incremental_round_trip(self):
        try:
            from test_series_routes import uptake_strip
        except ImportError:
            raise
        self.write("style.json", {"style": STYLE})
        self.write("assets_map.json", {"library": {"probe": {"file": "probe.svg", "label": "Sensor",
                   "required_counts": {"readout": 1}}}})
        self.write("probe.svg", svg(ART))
        self.write("unused.svg", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 30 30">' + ART + '</svg>')
        self.write("readout.svg", svg('<g><use width="40" height="40" x="22" y="20"/>'
                   '<text x="20" y="90">Sensor</text></g><text x="20" y="150">optical '
                   '<tspan>density</tspan>, 8 h</text>'))
        self.write("terms.csv", "from,to\noptical density,OD600\n")
        self.write("approved/vector.svg", svg(BASE))
        self.write("approved/trace.png", uptake_strip())
        names = {"style_lock": "config/S1.json", "symbol_registry": "config/S2.json"}
        allowed = ["figures/readout.svg", "figures/trace.svg", "figures/late.svg", "result.json", *names.values()]
        job = {"output_contract": {"required_artifacts": names, "required_files": allowed, "allowed_files": allowed},
               "backfill": {"trace": {"generated_image": "approved/trace.png"},
                            "late": {"generated_svg": "approved/vector.svg"}}}
        result = self.deliver(job)
        self.assertEqual(set(engine.snapshot(self.out)), set(allowed))
        self.assertCountEqual([x["slug"] for x in result["channel_log"]], ["readout", "trace", "late"])
        self.assertIn("OD600, 8 h", "".join(ET.parse(self.out / "figures/readout.svg").getroot().itertext()))
        self.assertIn("Embedded raster", str(result["warnings"]))
        self.assertTrue((self.work / "report.md").is_file())
        for filename in names.values():
            self.write(filename, (self.out / filename).read_bytes())
        (self.input / "assets_map.json").unlink()
        (self.input / "probe.svg").unlink()
        result = self.deliver({"inherit": names, "panels": [{"slug": "later", "mode": "compose",
                               "nodes": [{"id": "p", "label": "Sensor", "asset": "probe"}]}]})
        self.assertTrue(result["channel_log"][0]["inherited"])
        self.assertIn(b'href="#probe"', (self.out / "later.svg").read_bytes())

    def test_generated_svg_cannot_replace_an_existing_scientific_label(self):
        self.write("original.svg", svg(BASE))
        self.write("edit.svg", svg(BASE.replace("4 h", "8 h")))
        job = {"panels": [{"slug": "a", "source": "original.svg", "generated_svg": "edit.svg"}]}
        result = self.deliver(job, partial=True)
        self.assertIn("scientific label", str(result["uncertainty"]))

    def test_result_excluded_by_allowlist_stays_in_scratch(self):
        self.write("plate.svg", svg(BASE))
        self.write("case.json", {**CASE, "output_contract": {"allowed_files": ["plate.svg"]}})
        out = self.root / "output"
        args = argparse.Namespace(inbox=self.input, bench=self.work, release=out, worksheet=None)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(engine.run(args), 2)
        self.assertEqual(list(out.iterdir()), [])
        self.assertEqual(engine.read_json(self.work / "result.json")["status"], "partial")

    def test_hsl_units_and_variable_fallback(self):
        self.assertEqual(swatch("hsl(.5turn 100% 50%)"), "#00ffff")
        self.assertEqual(float(parse_color("hsla(240, 100%, 50%, .25)")[1]), .25)
        self.assertEqual(engine.resolve_vars("var(--a, var(--b, red))", {"--b": "teal"}), "teal")
        with self.assertRaisesRegex(ValueError, "Cyclic"):
            engine.resolve_vars("var(--a)", {"--a": "var(--a)"})


if __name__ == "__main__":
    unittest.main()
