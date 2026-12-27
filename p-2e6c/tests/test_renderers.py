"""Offline renderer adapters, pixel measurements and review-sheet invariants."""
import sys
from io import BytesIO
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
try:
    import panel_sight as sight
finally:
    sys.path.pop(0)

from test_series_routes import uptake_strip


PANEL = b"""<svg xmlns="http://www.w3.org/2000/svg" width="170" height="80">
<rect width="170" height="80" fill="white" data-part="paper"/>
<circle id="feed" cx="80" cy="50" r="10" fill="blue"/>
<text id="strain" x="10" y="20" font-size="12">F07</text></svg>"""


class Renderers(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.preview = Path(workspace.name) / "panel.png"

    def test_backend_order_and_in_memory_invocations(self):
        cairo, mupdf, resvg = MagicMock(), MagicMock(), MagicMock()
        packages = {"cairosvg": cairo, "pymupdf": mupdf}
        with patch.object(sight, "resvg_py", resvg), \
                patch.object(sight, "import_module", side_effect=packages.__getitem__), \
                patch.object(sight.shutil, "which", return_value="rsvg-convert"), \
                patch.object(sight.subprocess, "run") as invoke:
            engines = dict(sight.renderers())
            self.assertEqual(list(engines), ["resvg_py", "cairosvg", "rsvg-convert", "pymupdf"])
            for backend in engines.values():
                backend(PANEL.decode())
            resvg.svg_to_bytes.assert_called_once_with(svg_string=PANEL.decode())
            cairo.svg2png.assert_called_once_with(bytestring=PANEL, unsafe=False)
            invoke.assert_called_once_with(["rsvg-convert", "--format=png"],
                                           input=PANEL, capture_output=True, timeout=20, check=True)
            mupdf.open.assert_called_once_with(stream=PANEL, filetype="svg")
        with patch.object(sight, "resvg_py", None), \
                patch.object(sight.shutil, "which", return_value=None), \
                patch.object(sight, "import_module", side_effect=[OSError(), ImportError(), mupdf]):
            self.assertEqual(list(dict(sight.renderers())), ["fitz"])

    def test_failure_during_measurement_restarts_the_whole_preview(self):
        png = uptake_strip()
        failing = MagicMock(side_effect=[png, OSError("backend unavailable")])
        backup = MagicMock(return_value=png)
        engines = [("first", failing), ("backup", backup)]
        with patch.object(sight, "renderers", return_value=engines), patch.object(sight, "Image", None):
            report = sight.inspect_panel(PANEL.split(b"<text")[0] + b"</svg>", self.preview)
        self.assertEqual(report["renderer"], "backup")
        self.assertEqual(failing.call_count, 2)
        self.assertEqual(backup.call_count, 2)
        self.assertEqual(report["measurements"][0]["method"], "ink")
        self.assertEqual(self.preview.read_bytes(), png)

    def test_standalone_backends_measure_ink_and_render_the_sheet(self):
        for name, backend in sight.renderers():
            with self.subTest(backend=name), patch.object(sight, "Image", None), \
                    patch.object(sight, "renderers", return_value=[(name, backend)]):
                report = sight.inspect_panel(PANEL, self.preview)
                self.assertEqual(report["renderer"], name, report)
                self.assertFalse(report["blockers"])
                self.assertEqual([m["method"] for m in report["measurements"]], ["ink", "ink"])
                self.assertEqual(report["measurements"][0]["box"], [70, 40, 90, 60])
                art = self.preview.read_bytes()
                sheet = sight.contact_sheet({"growth": art, "lag": art})
                width, height = sight.png_size(sheet)
                self.assertGreaterEqual(width, 340)
                self.assertGreater(height, 80)
                rows = list(sight.rgba_rows(sheet, (width, height)))
                for x in (8 + 80, 8 + 186 + 80):
                    self.assertEqual(rows[28 + 50][4*x:4*x+4], b"\x00\x00\xff\xff")

    def test_estimates_are_disclosed_and_unsafe_resources_never_render(self):
        with patch.object(sight, "renderers", return_value=[]) as engines:
            report = sight.inspect_panel(PANEL, self.preview)
            self.assertIsNone(report["renderer"])
            self.assertIn("estimates", str(report["warnings"]))
            self.assertEqual([m["method"] for m in report["measurements"]], ["estimate", "estimate"])
            self.assertFalse(self.preview.exists())
            engines.reset_mock()
            for unsafe in (b'<image href="file:///private.png"/>', b'<rect fill="url(https://example.invalid)"/>',
                           b'<style>@import "external.css"</style>', b'<script/>'):
                report = sight.inspect_panel(PANEL.replace(b"</svg>", unsafe + b"</svg>"), self.preview)
                self.assertTrue(report["blockers"])
            engines.assert_not_called()

    def test_sheet_keeps_original_sizes_and_draws_both_labels(self):
        png = uptake_strip()
        with self.assertRaises(ValueError):
            sight.contact_sheet({"growth": png})
        if sight.Image is not None:
            data = sight.contact_sheet({"growth": png, "lag": png})
            with sight.Image.open(BytesIO(data)) as sheet, sight.Image.open(BytesIO(png)) as original:
                for x in (8, 104):
                    self.assertEqual(sheet.crop((x, 28, x + 80, 76)).tobytes(), original.tobytes())
                    heading = sheet.crop((x, 0, x + 80, 28))
                    self.assertLess(heading.getextrema()[0][0], 255)


if __name__ == "__main__":
    unittest.main()
