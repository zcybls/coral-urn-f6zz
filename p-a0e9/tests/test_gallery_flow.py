import sys; sys.dont_write_bytecode = True

import argparse
import contextlib
import io
from pathlib import Path
from contextlib import ExitStack
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
try:
    import gallery_case as room
    import plot_assays as plot
except ImportError:
    raise
finally:
    sys.path.pop(0)

try:
    from PIL import Image
    from matplotlib.backends.backend_agg import FigureCanvasAgg
except ImportError:
    FigureCanvasAgg = None


class ChartDelivery(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        directory = stack.enter_context(room.scratch_directory())
        self.root = directory.resolve()
        self.data, self.work, self.out = (self.root / n for n in ("source", "desk", "gallery"))
        self.data.mkdir()
        self.work.mkdir()
        self.options = argparse.Namespace(inbox=self.data, bench=self.work, release=self.out, plan=None)
        room.save(self.data / "task.md", "Compare final titers by batch and strain.")
        (self.data / "attachments").mkdir()
        (self.data / "environment").mkdir()
        room.save(self.data / "environment" / "resources.yaml", "units: g/L")
        self.path = self.data / "attachments" / "titers.csv"
        rows = [f"F{s:02},Batch {b},{s+b+k/2}" for b in range(1, 4)
                for s in range(7, 10) for k in range(3)]
        room.save(self.path, "strain,batch,titer\n" + "\n".join(rows))
        self.chart = dict(x="strain", y="titer", group="batch", goal="compare", error="sem",
                          title="Titer across strains", x_label="Strain", y_label="Titer (g/L)")
        self.job = dict(case_id="001-F", source="attachments/titers.csv", chart=self.chart,
                        output_contract={"required": ["sample_count", "caption", "png", "status"],
                                         "expected_files": ["figure.svg", "figure.png", "caption.txt"]},
                        result_keys={"sample_count": "n"})

    def deliver(self, process=plot.compose):
        room.save(self.data / "case.json", self.job)
        before = room.manifest(self.data)
        with contextlib.redirect_stderr(io.StringIO()):
            code = room.execute(self.options, process, plot.confirm)
        record = room.load_json(self.out / "result.json")
        self.assertEqual(record["case_id"], self.job["case_id"])
        self.assertEqual(code, 0 if record["status"] == "completed" else 2)
        self.assertEqual(before, room.manifest(self.data))
        return record

    def test_live_render_and_measured_palette_repair(self):
        result = self.deliver()
        self.assertEqual(result["sample_count"], 27, result)
        caption = (self.out / "caption.txt").read_text(encoding="utf-8")
        self.assertIn("N = 27 source observations", caption)
        self.assertEqual(caption.count("(n = 3)"), 9)
        self.assertIn("sample SD divided by √n", caption)
        qa = room.load_json(self.out / "inspection.json")
        self.assertEqual((self.out / "caption.md").read_text(encoding="utf-8"), "# Figure caption\n\n" + caption)
        self.assertEqual(qa["raw_data_sha256"], room.digest(self.path))
        if FigureCanvasAgg is None:
            self.assertEqual(result["status"], "partial")
            self.assertFalse(qa["attempts"])
            self.assertIsNone(result["png"])
            return
        self.assertEqual(result["status"], "completed", result)
        self.assertEqual(qa["chosen"], 1)
        self.assertGreater(len(qa["attempts"][0]["vision"]["warnings"]), 0)
        final = qa["attempts"][1]
        self.assertEqual(final["vision"]["warnings"], [])
        self.assertEqual(len(final["vision"]["pairs"]), 3)
        self.assertEqual(final["geometry"]["baseline"], 0)
        self.assertEqual(set(result["files"]), {"figure.png", "figure.svg", "figure.pdf", "inspection.json", "validation.json",
                                                "caption.md", "caption_zh.txt", "sampling.json",
                                                "plotted.json", "caption.txt", "reproduce.py", "plotted.csv", "report.md"})
        with Image.open(self.out / result["png"]) as image:
            for resolution in image.info["dpi"]:
                self.assertAlmostEqual(resolution, 300, delta=0.0127)  # PNG uses integer pixels per metre.
            self.assertEqual(image.width, final["geometry"]["width"])
        (self.out / "figure.svg").write_bytes(b"<svg/>")
        with self.assertRaisesRegex(ValueError, "output changed"):
            plot.confirm(self.job, self.data, self.out)

    def test_missing_backend_keeps_computed_evidence(self):
        with patch.object(plot, "draw", side_effect=ImportError("Agg unavailable")):
            result = self.deliver()
        self.assertEqual(result["status"], "partial")
        self.assertIn("Agg unavailable", str(result["uncertainty"]))
        self.assertEqual(result["sample_count"], 27)
        self.assertNotIn("figure.png", result["files"])
        plotted = room.load_json(self.out / "plotted.json")
        self.assertEqual(plotted["series"][0]["points"][0]["y"], 8.5)

    def test_early_receipt_and_supplement(self):
        self.options.plan = "axes.json"
        room.save(self.work / self.options.plan, {"chart": self.job.pop("chart")})
        seen = []

        def watch(job, source, work, bundle):
            seen.append(room.load_json(self.out / "result.json"))
            return plot.compose(job, source, work, bundle)
        with patch.object(plot, "draw", side_effect=ImportError("Agg unavailable")):
            result = self.deliver(watch)
        self.assertEqual(seen[0]["status"], "partial")
        self.assertEqual(seen[0]["case_id"], "001-F")
        self.assertIsNone(seen[0]["sample_count"])
        self.assertEqual(result["sample_count"], 27)

    def test_changed_input_withholds_output(self):
        room.save(self.data / "case.json", self.job)

        def drift(job, source, work, bundle):
            facts = plot.compose(job, source, work, bundle)
            room.save(source / "task.md", "A concurrent change of titer units")
            return facts
        with patch.object(plot, "draw", side_effect=ImportError("Agg unavailable")):
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(room.execute(self.options, drift, plot.confirm), 2)
        result = room.load_json(self.out / "result.json")
        self.assertIn("input changed", str(result["uncertainty"]))
        self.assertEqual(list(self.out.iterdir()), [self.out / "result.json"])

    def test_invalid_plan_cannot_override_identity(self):
        self.options.plan = "reassign.json"
        room.save(self.work / self.options.plan, {"case_id": "other-strain"})
        self.assertIn("protected", str(self.deliver()["uncertainty"]))

    def test_bad_caption_prevents_release(self):
        def corrupt(job, source, work, bundle):
            facts = plot.compose(job, source, work, bundle)
            room.save(bundle / "caption.txt", "N = 270 titers")
            return facts
        with patch.object(plot, "draw", side_effect=ImportError("Agg unavailable")):
            result = self.deliver(corrupt)
        self.assertIn("Caption differs", str(result["uncertainty"]))
        self.assertEqual(list(self.out.iterdir()), [self.out / "result.json"])

    def test_raw_digest_detects_changes_even_when_values_are_identical(self):
        with patch.object(plot, "draw", side_effect=ImportError("Agg unavailable")):
            self.deliver()
        self.path.write_bytes(self.path.read_bytes().replace(b"strain,batch", b'"strain",batch', 1))
        self.assertEqual(plot.prepare(self.job, self.data), room.load_json(self.out / "plotted.json"))
        with self.assertRaisesRegex(ValueError, "raw data SHA-256 mismatch"):
            plot.confirm(self.job, self.data, self.out)

    def test_contract_and_input_boundaries(self):
        self.job["output_contract"] = dict(properties={"sample_count": {}, "status": {}},
                                           additionalProperties=False)
        with patch.object(plot, "draw", side_effect=ImportError("Agg unavailable")):
            partial = self.deliver()
            self.assertEqual(partial["sample_count"], 27)
            self.assertEqual(partial["status"], "partial")
            self.assertEqual(partial["output_contract_check"]["needs_agent_mapping"], [])
            self.assertTrue({"contract_valid", "fields", "report", "artifacts", "sources", "uncertainty",
                             "change_record"} <= set(partial))
        self.assertEqual(self.deliver()["status"], "completed" if FigureCanvasAgg else "partial")
        (self.out / "foreign.txt").write_bytes(b"This is not a chart artifact.")
        self.chart["title"] = "Final titer by strain"
        self.job["output_contract"]["allowed_files"] = []
        self.assertEqual(self.deliver()["status"], "completed" if FigureCanvasAgg else "partial")
        self.assertIn("Final titer by strain", (self.out / "caption.md").read_text(encoding="utf-8"))
        self.assertEqual((self.out / "foreign.txt").read_bytes(), b"This is not a chart artifact.")
        self.options.release = self.data / "output"
        with self.assertRaisesRegex(ValueError, "disjoint"):
            room.execute(self.options, plot.compose, plot.confirm)

    def test_error_definitions_and_units(self):
        self.chart.update(error="sd")
        model = plot.prepare(self.job, self.data)
        self.assertIn("sample standard deviation", plot.caption(model))
        self.chart.update(goal="distribution", error="none", x="titer", x_label="Titer (g/L)",
                          y_label="Frequency", bins=5)
        histogram = plot.caption(plot.prepare(self.job, self.data))
        self.assertIn("No error bars", histogram)
        self.assertIn("Frequency by Titer (g/L)", histogram)
        self.assertEqual(histogram.count("(n = 9)"), 3)

    def test_no_unordered_pie_or_truncated_baseline(self):
        self.chart["family"] = "pie"
        result = self.deliver()
        self.assertEqual(result["status"], "partial")
        self.assertIn("Pie", str(result["uncertainty"]))
        self.assertEqual(list(self.out.iterdir()), [self.out / "result.json"])

    def test_worse_retry_does_not_replace_first_trial(self):
        bad = {"issues": ["Clipped axis"], "vision": {"score": 0, "warnings": []}}
        first = {"issues": [], "vision": {"score": 0.5, "warnings": ["Close in grayscale"]}}
        self.assertLess(plot.rank(first), plot.rank(bad))
        self.assertLess(plot.rank(first), plot.rank(dict(first, vision=dict(first["vision"], score=0.2))))


    def test_utf16_chinese_names_and_large_read_only_table(self):
        import json
        self.job["chart"] = dict(goal="compare", x="\u83cc\u682a \u7f16\u53f7", y="\u6ef4\u5ea6(g/L)", error="sd",
                                 x_label="Strain", y_label="Titer (g/L)", title="Final titers")
        lines = ["\u83cc\u682a \u7f16\u53f7,\u6ef4\u5ea6(g/L)"] + [f"F{i % 3:02},{i % 19 / 10:.1f}" for i in range(1200)]
        self.path.write_bytes(("\n".join(lines) + "\n").encode("utf-16"))
        (self.data / "case.json").write_bytes(json.dumps(self.job, ensure_ascii=False).encode("utf-16"))
        (self.data / "task.md").write_bytes("\u6838\u5bf9\u6bcf\u682a\u6ef4\u5ea6\u548c\u6837\u672c\u91cf\u3002".encode("utf-16"))
        original = room.manifest(self.data)
        self.path.chmod(0o444)
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                code = room.execute(self.options, plot.compose, plot.confirm)
        finally:
            self.path.chmod(0o644)
        self.assertEqual(code, 0 if FigureCanvasAgg is not None else 2)
        self.assertEqual(original, room.manifest(self.data))
        samples = room.load_json(self.out / "sampling.json")
        self.assertEqual(samples["series_counts"], {"\u6ef4\u5ea6(g/L)": 1200})
        self.assertEqual(samples["source_rows"], 1200)
        caption = (self.out / "caption_zh.txt").read_text(encoding="utf8")
        self.assertIn("\u6837\u672c\u6807\u51c6\u5dee", caption)
        self.assertIn("Titer (g/L)", caption)
        self.assertEqual(caption.count("n = 400"), 3)

    def test_confidence_interval_and_vector_pdf_reopen(self):
        self.chart["error"] = "ci95"
        result = self.deliver()
        try:
            from scipy.stats import t
        except ImportError:
            self.assertEqual(result["status"], "partial")
            self.assertIn("SciPy", str(result["uncertainty"]))
            return
        point = room.load_json(self.out / "plotted.json")["series"][0]["points"][0]
        self.assertAlmostEqual(point["err"], 0.5 * float(t.ppf(0.975, 2)) / 3 ** 0.5)
        self.assertIn("95%", (self.out / "caption_zh.txt").read_text(encoding="utf8"))
        if FigureCanvasAgg is None:
            self.assertEqual(result["status"], "partial")
            return
        self.assertEqual(result["status"], "completed", result)
        pdf = self.out / "figure.pdf"
        self.assertTrue(pdf.read_bytes().startswith(b"%PDF"))
        self.assertNotIn(b"/Subtype /Image", pdf.read_bytes())
        proof = room.load_json(self.out / "inspection.json")
        best = proof["attempts"][proof["chosen"]]
        self.assertEqual(best["vision"]["edge_ink"], 0)
        self.assertIn(best["pdf"]["edge_ink"], (0, None))
        pdf.write_bytes(pdf.read_bytes()[:100])
        with self.assertRaisesRegex(ValueError, "output changed"):
            plot.confirm(self.job, self.data, self.out)

    def test_unit_labels_and_independent_uncertainty_recalculation(self):
        model = plot.prepare(self.job, self.data)
        model["series"][0]["points"][0]["err"] = 10.0
        with self.assertRaisesRegex(ValueError, "uncertainty"):
            plot.verify_samples(self.job, self.data, model)
        self.chart.update(goal="distribution", error="none", x="titer", x_label="Titer (g/L)",
                          y_label="Frequency", bins=4)
        model = plot.prepare(self.job, self.data)
        model["series"][0]["points"][0]["n"] += 1
        with self.assertRaisesRegex(ValueError, "Histogram"):
            plot.verify_samples(self.job, self.data, model)

    def test_constant_measurements_keep_zero_uncertainty(self):
        room.save(self.path, "strain,batch,titer\nF07,Lot1,0\nF07,Lot1,0\n")
        result = self.deliver()
        self.assertEqual(result["sample_count"], 2)
        point = room.load_json(self.out / "plotted.json")["series"][0]["points"][0]
        self.assertEqual(point["err"], 0)
        self.assertEqual(point["y"], 0)


class OutputChecks(unittest.TestCase):
    def test_presence_tracks_real_files_and_does_not_override_review(self):
        case = {"case_id": "F07", "output_contract": {"required": ["all_present", "record"],
                "required_files": [{"path": "/app/output/assay/result.csv"}, "result.json"]}}
        facts = {"table": "assay/result.csv"}
        aliases = {"record": "table"}
        pending = room.delivery_result(case, {}, ["Inspecting"], aliases)
        self.assertFalse(pending["all_present"])
        with room.scratch_directory() as root:
            path = root / "assay" / "result.csv"
            path.parent.mkdir()
            for empty in (False, True):
                if empty:
                    path.touch()
                state = room.delivery_result(case, facts, [], aliases, root)
                self.assertEqual(state["status"], "partial")
                self.assertFalse(state["all_present"])
                self.assertEqual(state["missing_files"], ["assay/result.csv"])
            path.write_bytes(b"strain,titer\nF07,0\n")
            state = room.delivery_result(case, facts, [], aliases, root)
            self.assertTrue(state["all_present"])
            self.assertEqual(state["status"], "completed")
            review = room.delivery_result(case, facts, ["Review OD600"], aliases, root)
            self.assertTrue(review["all_present"])
            self.assertEqual(review["status"], "partial")

    def test_closed_schema_rejects_escape_and_missing_fields(self):
        with room.scratch_directory() as root:
            (root / "counts.csv").write_bytes(b"strain,OD600\nF07,0.6\n")
            spec = {"required": ["all_present", "report"], "additionalProperties": False,
                    "expected_files": ["../counts.csv"]}
            case = {"case_id": "F08", "output_contract": spec}
            facts = {"report": "counts.csv"}
            state = room.delivery_result(case, facts, [], {}, root)
            self.assertFalse(state["all_present"])
            self.assertTrue({"report", "status", "case_id", "all_present"} <= set(state))
            spec["expected_files"] = ["counts.csv"]
            spec["required"].append("unknown")
            self.assertFalse(room.delivery_result(case, facts, [], {}, root)["all_present"])

    def test_named_artifacts_and_optional_schema_fields(self):
        with room.scratch_directory() as root:
            (root / "strain.csv").write_bytes(b"strain,titer\nF07,0\n")
            contract = {"required": ["all_present", "n"], "properties": {"optional": {"type": "string"}},
                        "files": [{"filename": "strain.csv"}, {"path": "fit.svg", "required": False}]}
            case = {"case_id": "F07", "output_contract": contract}
            good = room.delivery_result(case, {"n": 1}, [], {}, root)
            self.assertEqual(good["status"], "completed")
            self.assertTrue(good["all_present"])
            contract["required_artifacts"] = {"plot": "fit.svg"}
            bad = room.delivery_result(case, {"n": 1}, [], {}, root)
            self.assertFalse(bad["all_present"])
            self.assertEqual(bad["missing_files"], ["fit.svg"])

    def test_bad_contract_data_never_confirms_an_empty_delivery(self):
        for malformed in (None, 8, {"required": [None]}, {"properties": None}):
            case = {"case_id": "F08", "output_contract": malformed}
            with room.scratch_directory() as root:
                state = room.delivery_result(case, {"n": 0}, [], {}, root)
                self.assertFalse(state["all_present"])
                self.assertEqual(state["status"], "partial")


if __name__ == "__main__":
    unittest.main()
