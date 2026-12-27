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

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
try:
    import unify_svg_series as align
    import panel_sight as sight
    import paint_math as colour
except ImportError:
    raise
finally:
    sys.path.pop(0)


INK = {"background": "#fffdf5", "primary_palette": ["#0c5856", "#d18637"],
       "connector_color": "#4a375f", "text_color": "#1f2437",
       "font_family": "Arial", "scale": {"label": 16, "heading": 20}}
FERMENT = '<text id="phase" x="24" y="45">OD600</text>'
VIEW = '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="140">'
MICROBE = '<symbol id="culture" viewBox="0 0 10 10"><circle cx="5" cy="5" r="3"/></symbol>'
INSTANCE = '<use href="#culture" width="40" height="40" x="180" y="50"/>'
HAVE_INK = sight.resvg_py is not None and sight.Image is not None


def svg(body):
    return (VIEW + body + "</svg>").encode()


class PlateIntegrity(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.src, self.bench, self.out = [self.root / p for p in ("s", "w", "r")]
        self.src.mkdir()
        self.bench.mkdir()
        (self.src / "task.md").write_bytes("Align the culture labels.".encode())
        (self.src / "plate.svg").write_bytes(svg(FERMENT))
        self.job = {"case_id": "OD-00035", "swatches": INK,
                    "panels": [{"slug": "lag", "source": "plate.svg"}],
                    "output_contract": ["figures", "input_unchanged", "uncertainty"]}
        self.options = argparse.Namespace(inbox=self.src, bench=self.bench, release=self.out,
                                          worksheet=None)

    def perform(self, complete=False):
        align.save(self.src / "case.json", self.job)
        before = align.snapshot(self.src)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            code = align.run(self.options)
        self.assertEqual(code, 0 if complete else 2, err.getvalue())
        self.assertEqual(align.snapshot(self.src), before)
        result = align.read_json(self.out / "result.json")
        self.assertEqual(result["status"], "completed" if complete else "partial")
        return result

    def styled(self, body, glossary=(None, {})):
        source, new, _ = align.unify(svg(body), INK, {}, glossary)
        align.audit_markup(source, new, INK, {}, {})
        return align.Drawing(new)

    def test_early_checkpoint_before_any_render(self):
        original = align.snapshot
        observed = []

        def peek(folder):
            state = align.read_json(self.out / "result.json")
            observed.append(state["status"])
            self.assertEqual(state["case_id"], "OD-00035")
            self.assertTrue(set(self.job["output_contract"]) <= state.keys())
            return original(folder)

        self.assertFalse(self.out.exists())
        align.save(self.src / "case.json", self.job)
        with patch.object(align, "snapshot", peek), contextlib.redirect_stderr(io.StringIO()):
            align.run(self.options)
        self.assertEqual(observed, ["partial", "partial"])

    def test_contract_worksheet_and_closed_schema(self):
        self.job["output_contract"] = {
            "required": ["case_id", "status", "plate_files", "uncertainty"],
            "properties": {"unchanged": {"type": "boolean"}},
            "additionalProperties": False, "expected_files": ["lag.svg", "series_review.json"]}
        self.options.worksheet = "aliases.json"
        align.save(self.bench / "aliases.json",
                   {"bindings": {"plate_files": "figures", "unchanged": "input_unchanged"}})
        result = self.perform(True)
        self.assertEqual(set(result), {"case_id", "status", "plate_files", "unchanged", "uncertainty"})
        self.assertIn("lag.svg", result["plate_files"])
        self.assertIs(result["unchanged"], True)

    def test_missing_custom_value_blocks_release(self):
        self.job["output_contract"] = {"vmax_table": "unknown", "uncertainty": []}
        result = self.perform()
        self.assertIsNone(result["vmax_table"])
        self.assertTrue(result["uncertainty"])

    def test_source_drift_outranks_success(self):
        real = align.snapshot
        call_count = 0

        def change(folder):
            nonlocal call_count
            call_count += 1
            hashes = real(folder)
            if call_count == 3:
                hashes["plate.svg"] = "altered"
            return hashes

        with patch.object(align, "snapshot", change):
            result = self.perform()
        self.assertIn("hashes changed", str(result["uncertainty"]))
        self.assertEqual([p.name for p in self.out.iterdir()], ["result.json"])

    def test_bom_lexicon_and_cross_run_term(self):
        path = self.src / "terms.csv"
        path.write_bytes(("variant,preferred\noptical density,OD600\noptical,short\n"
                          "OD600,absorbance\nKm & Vmax,Affinity & rate\n").encode("utf-8-sig"))
        text = ('<text id="opt">optical <tspan>density</tspan> + OD600</text>'
                '<text id="enz">Km &amp; Vmax</text><text id="c"><![CDATA[OD600]]></text>')
        doc = self.styled(text, align.vocabulary(path))
        self.assertEqual("".join(doc.ids["opt"].itertext()), "OD600 + absorbance")
        self.assertEqual(doc.ids["enz"].text, "Affinity & rate")
        self.assertIn(b"<![CDATA[absorbance]]>", doc.raw)
        self.assertIn(b"Affinity &amp; rate", doc.raw)

    def test_css_palette_full_named_set_and_short_forms(self):
        self.assertEqual(len(colour.CSS), 148)
        for key, value in colour.CSS.items():
            self.assertEqual(colour.swatch(key.upper()), "#" + value)
        for name, expected in (("rebeccapurple", "#663399"), ("DarkSlateGrey", "#2f4f4f"),
                               ("#3a7", "#33aa77"), ("rgb(40% 60% 80%)", "#6699cc")):
            self.assertEqual(colour.swatch(name), expected)
        settings = dict(INK, text_color="navy", connector_color="teal", background="white",
                        primary_palette=["tomato", "seagreen"])
        lock = align.validate_style(settings)
        self.assertEqual(lock["primary_palette"], ["#ff6347", "#2e8b57"])
        self.assertEqual(lock["connector_color"], "#008080")
        with self.assertRaisesRegex(ValueError, "matches"):
            align.validate_style(dict(settings, text_color="#fff"))
        for bad in ("", "#abcde", "ultraviolet", "rgba(12 20 24 / NaN)", "rgba(0,0,0,.2)"):
            with self.assertRaises(ValueError):
                colour.swatch(bad)

    def test_nested_alpha_retained_across_recolour_and_roundtrip(self):
        body = ('<style>.growth{opacity:50%;fill-opacity:.6}</style>'
                '<g opacity=".5"><g class="growth"><circle id="OD600" cx="70" cy="65" '
                'r="17" fill="rgba(30 100 90 / 50%)"/></g></g>')
        source, updated, _ = align.unify(svg(body), INK, {}, (None, {}))
        check = align.audit_markup(source, updated, INK, {}, {})
        evidence = check["paint_evidence"][0]
        self.assertEqual(evidence["opacity"], "0.075")
        self.assertEqual(evidence["over_paper"], "#edf1e9")
        final = align.Drawing(updated)
        self.assertEqual(final.ids["OD600"].get("fill-opacity"), "0.3")
        _, repeat, _ = align.unify(updated, INK, {}, (None, {}))
        self.assertEqual(updated, repeat)
        with self.assertRaisesRegex(ValueError, "opacity"):
            align.audit_markup(source, updated.replace(b'fill-opacity="0.3"', b'fill-opacity="0.4"'),
                               INK, {}, {})

    def test_transparent_strokes_and_marker_widths_are_separate(self):
        body = ('<defs><marker id="head"><path id="tip" d="M0 0L8 5L0 10Z" fill="#ff000080" '
                'fill-opacity="50%"/></marker>' + MICROBE + '</defs>'
                '<path id="flow" d="M2 40H90" fill="none" stroke="transparent" '
                'marker-end="url(#head)" stroke-width="6" />')
        style = dict(INK, connector_width=2.25, connector_color="darkgreen")
        source, updated, _ = align.unify(svg(body), style, {}, (None, {}))
        check = align.audit_markup(source, updated, style, {}, {})
        doc = align.Drawing(updated)
        self.assertEqual(doc.ids["tip"].get("fill"), "#006400")
        self.assertAlmostEqual(float(doc.ids["tip"].get("fill-opacity")), 64 / 255)
        self.assertEqual(doc.ids["flow"].get("stroke-opacity"), "0")
        self.assertEqual(check["connector_widths"], ["2.25"])
        self.assertEqual(doc.symbols["culture"], MICROBE.encode())

    def test_utf16_read_only_case_terms_and_task(self):
        self.job["swatches"] = dict(INK, background="white")
        for name, content in [("case.json", json.dumps(self.job)), ("terms.csv", "variant,preferred\nOD600,OD₆₀₀\n"),
                              ("task.md", "Unify strain F07 legends and retain μM.")]:
            path = self.src / name
            path.write_bytes(content.encode("utf-16"))
            path.chmod(0o444)
            self.addCleanup(path.chmod, 0o644)
        before = align.snapshot(self.src)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(align.run(self.options), 0)
        self.assertIn("OD₆₀₀", (self.out / "lag.svg").read_text(encoding="utf-8"))
        self.assertEqual(before, align.snapshot(self.src))

    def test_conflicting_dictionary_is_rejected(self):
        path = self.src / "terms.csv"
        path.write_bytes(b"variant,preferred\nOD,OD600\nOD,OD450\n")
        with self.assertRaises(ValueError):
            align.vocabulary(path)

    def test_css_cascade_hollow_nodes_and_slot_inheritance(self):
        content = ('<style>circle.ring{fill:none;stroke:red} .word{fill:blue;font-size:8px}</style>'
                   '<g data-slot="1" fill="none" stroke="#ff0000">'
                   '<circle id="parent" cx="50" cy="45" r="15"/></g>'
                   '<circle id="rule" class="ring" cx="150" cy="45" r="15"/>'
                   '<text id="gene" class="word" x="50" y="92">OD600</text>')
        doc = self.styled(content)
        for key, value in [("parent", "#d18637"), ("rule", "#0c5856")]:
            self.assertEqual(align.effective(doc.ids[key], "fill"), "none")
            self.assertEqual(align.effective(doc.ids[key], "stroke"), value)
        self.assertEqual(align.effective(doc.ids["gene"], "font-size"), "16px")
        self.assertIn(b'data-part="paper"', doc.raw)

    def test_inhibition_and_arrow_colours_without_geometry_change(self):
        body = ('<defs><marker id="stop"><path d="M0 0V9" stroke="red" fill="none"/></marker>'
                '<marker id="go"><polygon points="0 0,6 3,0 6" fill="teal"/></marker></defs>'
                '<line id="feedback" x1="7" x2="100" y1="34" y2="34" '
                'marker-start="url(#go)" style="marker-end:url(#stop);stroke:blue"/>')
        doc = self.styled(body)
        self.assertEqual(doc.ids["stop"][0].get("stroke"), INK["connector_color"])
        self.assertEqual(doc.ids["go"][0].get("fill"), INK["connector_color"])
        self.assertEqual(doc.ids["stop"][0].get("d"), "M0 0V9")
        self.assertEqual(align.effective(doc.ids["feedback"], "marker-end"), "url(#stop)")

    def test_dangling_css_and_unused_definition(self):
        with self.assertRaisesRegex(ValueError, "Broken"):
            self.styled('<style>path {marker-end:url(#missing)}</style><path d="M1 2H45"/>')
        defs = '<defs>' + MICROBE + '<symbol id="inactive">' + INSTANCE + '</symbol></defs>'
        self.assertEqual(align.validate_refs(align.Drawing(svg(defs + FERMENT))), {})
        self.assertEqual(align.validate_refs(align.Drawing(svg(defs + INSTANCE))), {"culture": 1})
        with self.assertRaisesRegex(ValueError, "Wrong number"):
            src, raw, _ = align.unify(svg(defs + FERMENT), INK, {}, (None, {}))
            align.audit_markup(src, raw, INK, {}, {"culture": 1})

    def test_untagged_circles_and_symbol_instances_overlap(self):
        node = '<circle cx="55" cy="66" r="17"/>'
        for body in (node * 2, "<defs>" + MICROBE + "</defs>" + INSTANCE * 2):
            with self.subTest(body=body):
                report = sight.inspect_panel(svg(body), self.bench / "overlap.png")
                self.assertIn("overlap", str(report["issues"]))

    def test_full_rect_is_paper_and_closed_path_is_a_node(self):
        paper = '<rect id="sky" width="400" height="140" fill="#ddd"/>'
        pathway = '<path id="hexose" d="M100 32 H145 L160 57 L145 80 H100 Z" fill="red"/>'
        doc = self.styled(paper + pathway + FERMENT)
        self.assertEqual(doc.ids["sky"].get("data-part"), "paper")
        self.assertEqual(doc.ids["hexose"].get("fill"), INK["primary_palette"][0])
        info = sight.inspect_panel(doc.raw, self.bench / "pathway.png")
        self.assertNotIn("overlap", str(info["issues"]))
        if HAVE_INK:
            self.assertFalse(info["issues"])
            self.assertEqual([m["key"] for m in info["measurements"]], ["hexose", "phase"])

    def test_obscured_text_and_background_order(self):
        paper = '<rect data-part="paper" width="400" height="140" fill="white"/>'
        with self.assertRaisesRegex(ValueError, "obscures"):
            self.styled(FERMENT + paper)
        report = sight.inspect_panel(svg(FERMENT + paper), self.bench / "blank.png")
        self.assertTrue(report["issues"])
        if HAVE_INK:
            self.assertIn("obscured", str(report["issues"]))

    def test_one_nudge_repairs_a_collision(self):
        first = FERMENT + '<text id="yield" x="25" y="45">Titer 9 g/L</text>'
        (self.src / "plate.svg").write_bytes(svg(first))
        self.job["panels"][0]["nudges"] = {"yield": [0, 50]}
        self.perform(True)
        entry = align.read_json(self.out / "series_review.json")["checks"]["lag"]
        self.assertEqual(entry["adjustment"], "accepted" if HAVE_INK else "none")
        doc = align.Drawing((self.out / "lag.svg").read_bytes())
        if HAVE_INK:
            self.assertEqual(doc.ids["yield"].get("transform"), "translate(0 50)")
        else:
            self.assertIn("overlap", str(entry["visual"]["issues"]))

    def test_bad_nudge_rolls_back(self):
        (self.src / "plate.svg").write_bytes(svg(FERMENT + '<text id="Km" x="29" y="45">Km</text>'))
        self.job["panels"][0]["nudges"] = {"Km": [0, -95]}
        self.assertIn("overlap", str(self.perform(True)["warnings"]))
        entry = align.read_json(self.out / "series_review.json")["checks"]["lag"]
        self.assertEqual(entry["adjustment"], "rolled back" if HAVE_INK else "none")
        self.assertNotIn(b"translate", (self.out / "lag.svg").read_bytes())

    def test_shared_symbol_disagrees_across_panels(self):
        for key, shade in (("plate", "red"), ("vessel", "blue")):
            symbol = MICROBE.replace('r="3"', 'r="3" fill="' + shade + '"')
            (self.src / (key + ".svg")).write_bytes(svg("<defs>" + symbol + "</defs>" + INSTANCE))
        self.job["panels"].append({"slug": "strain", "source": "vessel.svg"})
        result = self.perform()
        self.assertIn("inconsistent series symbol", str(result["uncertainty"]))

    def test_new_art_and_resources_do_not_leak_credentials(self):
        self.job["panels"] = [{"slug": "vessel", "brief": "Schematic of an OD600 reader"}]
        (self.src / "environment").mkdir()
        (self.src / "environment" / "resources.yaml").write_bytes(b"operator: private-runtime-value\n")
        self.perform()
        queue = align.read_json(self.out / "image_model_requests.json")["queue"]
        self.assertEqual(queue[0]["reason"], "new artwork")
        self.assertEqual(queue[0]["target"], "vessel.svg")
        for output in self.out.iterdir():
            self.assertNotIn(b"private-runtime-value", output.read_bytes())

    def test_duplicate_panel_names_do_not_overwrite(self):
        self.job["panels"].append({"slug": "LAG", "source": "plate.svg"})
        self.assertIn("duplicate", str(self.perform()["uncertainty"][0]))
        self.assertFalse((self.out / "lag.svg").exists())

    def test_invalid_xml_and_bindings_are_blocked(self):
        for raw in (svg('<text id="e">Km</text><text id="e">Vmax</text>'),
                    svg('<use href="not-local.svg#feed"/>'), svg('<script/>'),
                    svg('<circle data-slot="7"/>'), b'<!DOCTYPE svg>' + svg(FERMENT)):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                align.unify(raw, INK, {}, (None, {}))

    def test_inspection_cli_help(self):
        run = subprocess.run([sys.executable, "-S", "-B", str(SCRIPTS / "panel_sight.py"), "--help"],
                             capture_output=True, timeout=10)
        self.assertEqual(run.returncode, 0)
        self.assertIn(b"preview", run.stdout)
        inspection = subprocess.run([sys.executable, "-S", "-B", str(SCRIPTS / "panel_sight.py"),
                                     str(self.src / "plate.svg"), str(self.bench / "proof.png")],
                                    capture_output=True, timeout=10)
        self.assertEqual(inspection.returncode, 0, inspection.stderr)
        self.assertTrue(json.loads(inspection.stdout)["warnings"])


if __name__ == "__main__":
    unittest.main()
