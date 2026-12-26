"""End-to-end checks for a table-first chart workflow."""
import sys
sys.dont_write_bytecode = True

import json
from pathlib import Path
import sqlite3
import subprocess
import unittest

if __package__:
    from .fixture_workspace import workspace
else:
    from fixture_workspace import workspace

LIB = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(LIB))
try:
    import gallery_case as case
    import plot_assays as plot
    import titer_plot_advisor as advisor
    from assay_series import prepare
finally:
    sys.path.pop(0)


class AutomaticView(unittest.TestCase):
    def setUp(self):
        base = workspace(self)
        self.raw, self.work, self.out = (base / leaf for leaf in ("input", "work", "output"))
        self.raw.mkdir()
        self.work.mkdir()
        self.meta = {"case_id": "offline-titer", "output_contract": {
            "required_files": ["figure.svg", "figure.pdf", "figure.png", "caption.md"]}}
        case.save(self.raw / "case.json", self.meta)
        case.save(self.raw / "task.md", "Compare final titer across strains.")
        case.save(self.raw / "assays.csv", "strain,titer,flag\n1,2.1,101\n1,2.2,102\n2,0,103\n2,2.5,104")
        case.save(self.raw / "dictionary.csv",
                  "column,type,label,unit\nstrain,nominal,Strain,\ntiter,continuous,Final titer,g/L\nflag,identifier,,")

    def cli(self, *args, expected=0):
        run = subprocess.run([sys.executable, "-B", str(LIB / "plot_assays.py"), "--inbox", str(self.raw),
                              "--bench", str(self.work), "--release", str(self.out), *args],
                             capture_output=True, timeout=75)
        self.assertEqual(run.returncode, expected, run.stderr.decode(errors="replace"))
        return run

    def test_auto_discovers_table_and_verifies_without_a_plan(self):
        before = case.manifest(self.raw)
        self.cli("--auto")
        self.assertEqual(before, case.manifest(self.raw))
        view = case.load_json(self.work / "view.json")
        self.assertEqual(view["source"], "assays.csv")
        self.assertEqual(view["chart"]["x"], "strain")
        self.assertEqual(view["chart"]["y_label"], "Final titer (g/L)")
        self.assertEqual(view["chart"]["family"], "dot")
        self.assertNotIn("case_id", view)
        for name in ("figure.png", "figure.svg", "figure.pdf", "caption.md", "caption.txt", "caption_zh.txt"):
            self.assertGreater((self.out / name).stat().st_size, 10)
        validation = case.load_json(self.out / "validation.json")
        self.assertEqual(validation["border_pixels"], 2)
        self.assertEqual(validation["png_edge_ink"], 0)
        self.assertGreaterEqual(min(validation["png_dpi"]), 300 - 0.0127)
        self.assertEqual(validation["raw_data_sha256"], case.digest(self.raw / "assays.csv"))
        self.assertTrue(case.load_json(self.out / "result.json")["contract_valid"])
        self.assertTrue(json.loads(self.cli("--review").stdout)["verified"])
        case.save(self.work / "manual.json", {"source": "assays.csv",
                  "chart": {"x": "strain", "y": "titer", "family": "bar", "title": "Endpoint titer"}})
        self.cli("--plan", "manual.json")
        self.assertEqual(case.load_json(self.out / "plotted.json")["family"], "bar")
        self.assertTrue(json.loads(self.cli("--review").stdout)["verified"])

    def test_explicit_override_replaces_automatic_selection(self):
        case.save(self.work / "custom.json", {"chart": {"family": "histogram", "y": "titer", "bins": 3}})
        self.cli("--auto", "--plan", "custom.json")
        view = case.load_json(self.work / "view.json")
        self.assertEqual(view["chart"]["family"], "histogram")
        self.assertNotIn("x", view["chart"])
        self.assertEqual(view["chart"]["x_label"], "Final titer (g/L)")
        self.assertEqual(case.load_json(self.out / "plotted.json")["n"], 4)
        self.cli("--review", "--plan", "view.json")

    def test_incomplete_measurement_never_becomes_a_zero(self):
        case.save(self.raw / "assays.csv", "strain,titer,flag\n1,2,101\n2,,102")
        self.cli("--auto", expected=2)
        self.assertEqual(case.load_json(self.out / "result.json")["status"], "partial")
        self.assertFalse((self.out / "figure.png").exists())

    def test_ordered_time_and_sqlite_discovery(self):
        (self.raw / "assays.csv").unlink()
        (self.raw / "dictionary.csv").unlink()
        case.save(self.raw / "task.md", "Plot the titer time course.")
        db = sqlite3.connect(self.raw / "logged.db")
        try:
            db.execute("CREATE TABLE readings(hours REAL, titer REAL)")
            db.executemany("INSERT INTO readings VALUES (?,?)", [(8, 2.3), (2, 1.3), (4, 1.8)])
            db.commit()
        finally:
            db.close()
        self.cli("--inspect")
        inspection = case.load_json(self.work / "advisor.json")
        self.assertFalse((self.out / "result.json").exists())
        self.assertFalse((self.work / "view.json").exists())
        self.cli("--advise")
        self.assertEqual(inspection, case.load_json(self.work / "advisor.json"))
        advice = case.load_json(self.work / "advisor.json")
        job = advisor.locate(self.meta, self.raw)
        self.assertEqual(job["table"], "readings")
        model = prepare(plot.auto_view(job, self.raw, advice), self.raw)
        self.assertEqual(model["family"], "line")
        self.assertEqual([p["x"] for p in model["series"][0]["points"]], [2, 4, 8])

    def test_ambiguous_sources_need_an_explicit_choice(self):
        case.save(self.raw / "second.csv", "x,y\nA,2")
        self.cli("--auto", expected=2)
        self.assertIn("single input table", str(case.load_json(self.out / "result.json")["uncertainty"]))
        self.assertFalse((self.work / "view.json").exists())


if __name__ == "__main__":
    unittest.main()
