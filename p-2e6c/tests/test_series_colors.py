import sys
sys.dont_write_bytecode = True

import argparse
from pathlib import Path
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
try:
    import series_plan as plan
    import unify_svg_series as engine
finally:
    sys.path.pop(0)


PALETTE = ["#0072b2", "#009e73", "#e69f00"]


def svg(body):
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="520" height="130">' +
            body + '</svg>').encode()


class SeriesColors(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        base = Path(work.name).resolve()
        self.inbox, self.out = base / "input", base / "output"
        self.inbox.mkdir()
        self.options = argparse.Namespace(inbox=self.inbox, bench=base / "work",
                                          release=self.out, worksheet=None)

    def deliver(self, bodies, **settings):
        for name, body in bodies.items():
            (self.inbox / (name + ".svg")).write_bytes(svg(body))
        engine.save(self.inbox / "case.json", {"case_id": "colors",
                    "swatches": dict(primary_palette=PALETTE, **settings),
                    "panels": [{"slug": name, "source": name + ".svg"} for name in bodies]})
        self.assertEqual(engine.run(self.options), 0, engine.read_json(self.out / "result.json"))
        return [engine.Drawing((self.out / (name + ".svg")).read_bytes()) for name in bodies]

    def style(self, body, **settings):
        style = engine.validate_style(plan.style_fields(dict(primary_palette=PALETTE, **settings)))
        source, data, _ = engine.unify(svg(body), style, {}, (None, {}))
        engine.audit_markup(source, data, style, {}, {})
        return engine.Drawing(data)

    def test_outline_and_exact_fraction_in_two_panels(self):
        template = ('<rect id="n" data-slot="0" x="30" y="20" width="70" height="55" '
                    'fill="rgba({},0.5)" fill-opacity="0.4" stroke="#364456" stroke-width="5"/>')
        panels = self.deliver({"series_a": template.format("255,70,0"),
                               "series_b": template.format("0,190,230")}, stroke_width=2)
        checks = engine.read_json(self.out / "series_review.json")["checks"]
        for panel, slug in zip(panels, ("series_a", "series_b")):
            node = panel.ids["n"]
            self.assertEqual([node.get(k) for k in ("fill", "fill-opacity", "stroke", "stroke-width")],
                             ["#0072b2", "0.2", "#364456", "2"])
            self.assertEqual([(r["channel"], r["ink"], r["opacity"])
                              for r in checks[slug]["paint_evidence"]],
                             [("fill", "#0072b2", "0.2"), ("stroke", "#364456", "1")])

    def test_identity_and_remap_precedence_over_slot_and_independent_outline(self):
        body = ('<g fill="rgb(255,0,0)" stroke="#345">'
                '<rect id="feed" data-slot="1"/><circle id="a" data-node="pool"/>'
                '<circle id="b" class="node culture"/><circle id="c" data-role="product"/>'
                '<circle id="d" data-slot="2"/><circle id="e" data-slot="1"/>'
                '<circle id="ring" fill="none" stroke="red"/></g>')
        doc = self.style(body, node_stroke_color="#234",
                         identity_colors={"feed": "#123", "pool": "#789", "2": "tan"},
                         class_colors={"culture": "blue"}, role_colors={"product": "teal"},
                         color_remapping={"#F00": "#ffc", "#ffc": "#333"})
        self.assertEqual([doc.ids[key].get("fill") for key in ("feed", "a", "b", "c", "d", "e", "ring")],
                         ["#112233", "#778899", "#0000ff", "#008080", "#d2b48c", "#ffffcc", "none"])
        self.assertEqual(doc.ids["feed"].get("stroke"), "#223344")
        self.assertEqual(doc.ids["ring"].get("stroke"), "#ffffcc")

    def test_recurring_id_data_node_and_class_ignore_panel_order_and_source_paint(self):
        def body(panel, reverse):
            attrs = ['id="feed"', 'id="d%s" data-node="pool"' % panel,
                     'id="c%s" class="culture"' % panel, 'id="local%s"' % panel, '']
            return ''.join('<circle %s cx="%d" cy="40" r="15" fill="%s"/>' %
                           (attr, 40 + i * 85, "red" if reverse else "teal")
                           for i, attr in enumerate(reversed(attrs) if reverse else attrs))
        a, b = self.deliver({"a": body("a", False), "b": body("b", True)})
        colors = lambda doc, key: [doc.ids[k].get("fill") for k in ("feed", "d"+key, "c"+key)]
        self.assertEqual(colors(a, "a"), colors(b, "b"))
        self.assertCountEqual(colors(a, "a"), PALETTE)
        self.assertEqual(a.ids["locala"].get("fill"), PALETTE[0])
        self.assertEqual(next(n for n in b.visible if engine.local(n) == "circle" and not n.get("id"))
                         .get("fill"), PALETTE[0])

    def test_marker_and_wire_effects_with_shared_marker_guard(self):
        body = ('<defs><marker id="go"><path d="M0 0L8 4L0 8Z"/></marker>'
                '<marker id="stop"><path d="M2 0V8" stroke="black" fill="none"/></marker></defs>'
                '<line id="flux" data-effect="activation" marker-end="url(#go)"/>'
                '<line id="brake" data-effect="inhibition" style="marker-end:url(#stop)"/>')
        colors = {"activation": "green", "inhibition": "red"}
        doc = self.style(body, effect_colors=colors)
        self.assertEqual(doc.ids["flux"].get("stroke"), "#008000")
        self.assertEqual(doc.ids["go"][0].get("fill"), "#008000")
        self.assertEqual(doc.ids["brake"].get("stroke"), "#ff0000")
        self.assertEqual(doc.ids["stop"][0].get("stroke"), "#ff0000")
        shared = body.replace("#stop", "#go")
        with self.assertRaisesRegex(ValueError, "Shared marker"):
            self.style(shared, effect_colors=colors)
        default = self.style(shared)
        self.assertEqual(default.ids["go"][0].get("fill"), "#364456")

    def test_colour_validation_and_audit_use_original_ink(self):
        for invalid in ({"color_map": {"red": "blue", "#F00": "green"}},
                        {"identity_colors": []}, {"node_stroke_color": "#abc8"},
                        {"effect_colors": {"other": "#666"}}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.style('<circle/>', **invalid)
        paint = engine.validate_style(plan.style_fields({"palette": PALETTE, "color_map": {"red": "teal"}}))
        source, data, _ = engine.unify(svg('<circle fill="#f00"/>'), paint, {}, (None, {}))
        self.assertIn(b'fill="#008080"', data)
        with self.assertRaisesRegex(ValueError, "Style mismatch"):
            engine.audit_markup(source, data.replace(b"#008080", b"#0072b2"), paint, {}, {})


if __name__ == "__main__":
    unittest.main()
