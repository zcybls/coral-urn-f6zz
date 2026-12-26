import sys; sys.dont_write_bytecode = True

from pathlib import Path
from contextlib import ExitStack
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
try:
    from gallery_case import scratch_directory
    from ink_layers import DPI, draw
except ImportError as exc:
    raise RuntimeError("The local plate renderer is absent") from exc

try:
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from PIL import Image
except ImportError:
    FigureCanvasAgg = None


DYES = [
    dict(color="#0072B2", hatch="//", marker="o", linestyle="-"),
    dict(color="#E69F00", hatch="xx", marker="s", linestyle="--"),
]


def assay(family):
    categorical = family in ("bar", "dot")
    bins = family == "histogram"
    x_values = ["Acetate", "Lactate", "Ethanol"] if categorical else [0.5, 1.5, 2.5]
    measurements = [[3, 2, 0], [1, 2, 1]] if bins else [[0.8, 1.9, 2.3], [1.2, 2.1, 3.1]]
    series = []
    for label, values in zip(["Strain F", "Strain G"], measurements):
        observations = [dict(x=x, y=y, n=y if bins else 2, err=0.13 if categorical else None)
                        for x, y in zip(x_values, values)]
        series.append(dict(label=label, points=observations))
    return dict(family=family, title="Fermentation profile", error="sd" if categorical else "none",
                x_label="Metabolite" if categorical else ("Titer (g/L)" if bins else "OD600"),
                y_label="Runs" if bins else "Titer (g/L)", n=9 if bins else 12,
                edges=[0, 1, 2, 3], series=series)


class PlateTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        directory = stack.enter_context(scratch_directory())
        self.folder = directory

    def render(self, model, **options):
        if FigureCanvasAgg is None:
            with self.assertRaises(ImportError):
                draw(model, DYES, self.folder, **options)
            self.assertEqual(list(self.folder.iterdir()), [])
            return None
        return draw(model, DYES, self.folder, **options)

    def test_paired_formats_share_scale_and_preserve_labels(self):
        for family in ("bar", "line", "dot", "histogram", "scatter"):
            with self.subTest(family=family):
                model = assay(family)
                geometry = self.render(model)
                if geometry is None:
                    continue
                self.assertEqual(geometry["issues"], [])
                self.assertEqual(geometry["series_count"], 2)
                self.assertEqual(geometry["baseline"], 0 if family in ("bar", "histogram") else None)
                svg = ET.parse(self.folder / "figure.svg").getroot()
                words = [t.text for t in svg.findall(".//{*}text")]
                for value in ("Strain F", "Strain G", model["title"], model["x_label"], model["y_label"]):
                    self.assertIn(value, words)
                self.assertFalse(svg.findall(".//{*}image"))
                self.assertEqual(bool(svg.findall(".//{*}pattern")), family in ("bar", "histogram"))
                with Image.open(self.folder / "figure.png") as pixels:
                    self.assertEqual(pixels.size, (geometry["width"], geometry["height"]))
                    self.assertAlmostEqual(pixels.info["dpi"][0], DPI, delta=0.02)
                    self.assertAlmostEqual(pixels.width / DPI, float(svg.get("width")[:-2]) / 72)
                    colored = pixels.crop(geometry["plot_box"]).convert("RGB").tobytes()
                    for dye in DYES:
                        self.assertIn(bytes.fromhex(dye["color"][1:]), colored)

    def test_zero_and_negative_bars_are_drawn_from_zero(self):
        model = assay("bar")
        for series, y in zip(model["series"], [-1.3, 0.0]):
            series["points"] = [dict(x="Lactate", y=y, err=None, n=1)]
        model.update(n=2, error="none", y_label="Titer change (g/L)")
        geometry = self.render(model)
        if geometry:
            self.assertEqual(geometry["issues"], [])
            self.assertEqual(geometry["baseline"], 0)
            with Image.open(self.folder / "figure.png") as handle:
                plot = handle.crop(geometry["plot_box"]).convert("RGB")
                blue, gold = [bytes.fromhex(style["color"][1:]) for style in DYES]
                self.assertIn(gold, plot.crop((0, 0, plot.width, 8)).tobytes())
                self.assertIn(blue, plot.crop((0, plot.height // 2, plot.width, plot.height)).tobytes())

    def test_singleton_overlay_keeps_both_strains_visible(self):
        model = assay("scatter")
        model.update(n=2)
        for item in model["series"]:
            item["points"] = [dict(x=0.55, y=2.7, err=None, n=1)]
        geometry = self.render(model)
        if geometry:
            with Image.open(self.folder / "figure.png") as handle:
                plot = handle.crop(geometry["plot_box"]).convert("RGB").tobytes()
                for style in DYES:
                    self.assertGreater(plot.count(bytes.fromhex(style["color"][1:])), 20)

    def test_widening_resolves_categorical_collisions(self):
        model = assay("bar")
        model["n"] = 40
        for item in model["series"]:
            item["points"] = [dict(x="Bioreactor " + str(i), y=i, err=0.12, n=2)
                              for i in range(1, 11)]
        compact = self.render(model)
        opened = self.render(model, wide=True)
        if compact:
            self.assertTrue(any("collision" in issue for issue in compact["issues"]))
            self.assertEqual(opened["issues"], [])
            self.assertGreater(opened["width"], compact["width"])

    def test_excessive_title_is_reported_without_truncation(self):
        model = assay("line")
        model["title"] = "OD600 growth phase " * 18 + "plateau"
        geometry = self.render(model, wide=True)
        if geometry:
            self.assertIn(model["title"], (self.folder / "figure.svg").read_text(encoding="utf-8"))
            self.assertTrue(any("outside canvas" in s for s in geometry["issues"]))

    def test_without_matplotlib_no_image_is_claimed(self):
        with patch.dict(sys.modules, {"matplotlib": None}):
            with self.assertRaisesRegex(ImportError, "Matplotlib"):
                draw(assay("line"), DYES, self.folder)
        self.assertFalse(list(self.folder.iterdir()))


if __name__ == "__main__":
    unittest.main()
