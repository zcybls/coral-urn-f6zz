import sys; sys.dont_write_bytecode = True

import argparse
from contextlib import redirect_stderr
import io
from pathlib import Path
import subprocess
from contextlib import ExitStack
import unittest
from unittest.mock import patch
import warnings
from xml.etree import ElementTree as ET

LIB = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(LIB))
try:
    import titer_plot_advisor as advisor
    import assay_series as series
    import gallery_case as case
    import ink_layers as ink
    import plot_assays as plot
    import publication as pub
finally:
    sys.path.pop(0)


class Publication(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        directory = stack.enter_context(case.scratch_directory())
        root = directory.resolve()
        self.source, self.work, self.out = (root / k for k in ("input","work","out"))
        self.source.mkdir()
        self.work.mkdir()
        self.args = argparse.Namespace(inbox=self.source, bench=self.work, release=self.out, plan=None)
        self.csv = self.source / "assay.csv"
        case.save(self.source / "task.md", "Compare the recorded titers across strains.")
        rows = ["id,strain,batch,stage,day,reading,od"]
        for i in range(18):
            rows.append(f"R{i:02},F{i//6+1},B{i%2},{i%3},2025-03-{i%3*2+1:02},"
                        f"{i//6*4+2+i%6*.1:.1f},{.5+i*.08:.2f}")
        case.save(self.csv, "\n".join(rows))
        self.chart = dict(goal="compare", family="dot", x="strain", y="reading", title="Titer by strain",
                          x_label="Strain", y_label="Titer (g/L)", error="sd", significance=True)
        self.job = dict(case_id="synthetic-03", source=self.csv.name, chart=self.chart)

    def build(self, want=0):
        case.save(self.source / "case.json", self.job)
        with redirect_stderr(io.StringIO()), warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", RuntimeWarning)
            status = case.execute(self.args, plot.compose, plot.confirm)
        self.assertFalse([w for w in caught if issubclass(w.category, RuntimeWarning)])
        result = case.load_json(self.out / "result.json")
        self.assertEqual(status, want, result.get("uncertainty"))
        self.assertEqual(result["status"], "completed" if want==0 else "partial")
        return result

    def test_advisor_dictionary_overrides_and_rejections(self):
        result = advisor.recommend(self.job, self.source)
        types = {k:v["type"] for k,v in result["columns"].items()}
        self.assertEqual(set(types.values()), advisor.ROLES)
        self.assertEqual(types["day"], "datetime")
        self.assertEqual(types["id"], "identifier")
        self.assertTrue({"pie","bar","line"} <= {r["family"] for r in result["rejected"]})
        self.assertTrue(all(item["reason"] for item in result["rejected"]))
        case.save(self.source/"dictionary.csv", "column,type\nstage,continuous\nod,identifier")
        result = advisor.recommend(self.job, self.source)
        self.assertEqual(result["columns"]["stage"]["type"], "continuous")
        self.assertEqual(result["columns"]["od"]["type"], "identifier")
        self.assertTrue(all(p.get("x") != "od" for p in result["recommendations"]))

    def test_advisor_cli_without_renderer_or_case(self):
        run = subprocess.run([sys.executable, "-B", "-S", str(LIB/"plot_assays.py"), "--advise", str(self.csv),
                              "--bench", str(self.work)], capture_output=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(case.load_json(self.work/"advisor.json")["n"],18)

    def test_assumptions_route_all_five_methods(self):
        normal = [-2., -1.1, -.8, -.5, -.25, 0., .25, .5, .8, 1.1, 2.]
        shifted = [x+7 for x in normal]
        wide = [x*10+8 for x in normal]
        skew = [1.]*9+[2.,20.]
        for samples, test, post in [([normal,shifted],"student_t",None), ([normal,wide],"welch_t",None),
                                   ([normal,skew],"mann_whitney",None),
                                   ([normal,shifted,[x+20 for x in normal]],"anova","tukey"),
                                   ([normal,shifted,skew],"kruskal","dunn_holm")]:
            with self.subTest(test=test):
                result = advisor.comparisons({str(i):g for i,g in enumerate(samples)})
                self.assertEqual(result["test"], test, result)
                self.assertEqual(result.get("post_hoc"), post)
                self.assertEqual(len(result["comparisons"]),1 if len(samples)==2 else 3)
                self.assertTrue(all(0<=p["p"]<=1 for p in result["comparisons"]))
                self.assertEqual(len(result["assumptions"]["shapiro_p"]),len(samples))
        self.assertEqual([advisor.stars(v, .05) for v in (.06,.05,.01,.001)],["","*","**","***"])

    def test_insufficient_groups_remain_descriptive(self):
        case.save(self.csv, "strain,reading\nA,0\nB,3\nB,4\nB,5")
        result = self.build()
        self.assertEqual(result["test"],"not run")
        self.assertTrue(result["warnings"])
        self.assertIn("Test: not run", (self.out/"caption.txt").read_text(encoding="utf-8"))
        self.assertEqual(case.load_json(self.out/"plotted.json")["error"],"none")

    def test_significance_brackets_and_caption(self):
        result = self.build()
        self.assertEqual(result["test"],"anova")
        proof = case.load_json(self.out/"inspection.json")
        geometry = proof["attempts"][proof["chosen"]]["geometry"]
        self.assertEqual(geometry["brackets"],3)
        self.assertEqual(geometry["width_inches"],3.4)
        self.assertEqual(geometry["runtime_warnings"],[])
        self.assertEqual(geometry["pdf_fonttype"],42)
        self.assertEqual(geometry["svg_fonttype"],"none")
        for name in ("caption.txt","caption_zh.txt"):
            txt = (self.out/name).read_text(encoding="utf-8")
            for term in ("Tukey","n = 6","SD","0.05","***"):
                self.assertIn(term,txt)
        self.assertIn(b"/FontFile2", (self.out/"figure.pdf").read_bytes())
        self.assertIn(b"***", (self.out/"figure.svg").read_bytes())

    def test_multifamily_distribution_stack_and_matrix(self):
        self.job.pop("chart")
        self.job["panels"] = [
            dict(family="box", x="strain", y="reading", title="Spread"),
            dict(family="violin", x="strain", y="reading", title="Density"),
            dict(family="stacked_bar", x="strain", y="reading", group="batch", title="Components"),
            dict(family="heatmap", x="strain", y="batch", value="reading", title="Mean reading")]
        result = self.build()
        self.assertEqual(result["width_inches"],7)
        self.assertEqual(result["n"],18)
        panels = case.load_json(self.out/"plotted.json")["panels"]
        self.assertEqual([p["letter"] for p in panels],list("ABCD"))
        self.assertAlmostEqual(panels[2]["series"][0]["points"][0]["y"],6.6)
        self.assertAlmostEqual(panels[3]["series"][0]["points"][0]["y"],2.2)
        proof = case.load_json(self.out/"inspection.json")
        checks = proof["attempts"][proof["chosen"]]["vision"]["panels"]
        self.assertTrue(all(c["status"]=="completed" and c["edge_ink"]==0 for c in checks))
        self.assertEqual(len(checks),4)
        self.assertIn("deuteranopia_grayscale",checks[-1]["observed"][0])

    def test_iso_order_elapsed_spacing_and_ordered_codes(self):
        case.save(self.csv,"day,stage,y\n2025-01-08,Late,2\n2025-01-01,Early,1\n2025-01-02,Middle,1.7")
        self.job.update(panels=[dict(family="line", x="day", y="y", title="Calendar"),
                                dict(family="line", x="stage", y="y", title="Order")],
                        dictionary={"stage":{"type":"ordinal","order":["Early","Middle","Late"]}})
        self.job.pop("chart")
        self.build()
        a,b = case.load_json(self.out/"plotted.json")["panels"]
        self.assertEqual(a["ticks"][-1]["x"]-a["ticks"][0]["x"],7)
        self.assertEqual([pt["label"] for pt in b["ticks"]],["Early","Middle","Late"])
        self.assertIn("2025-01-08",(self.out/"caption.txt").read_text(encoding="utf-8"))

    def test_scatter_band_reopens_and_detects_interval_drift(self):
        self.job["chart"] = dict(family="scatter",x="od",y="reading",regression="ols",column="double")
        result = self.build()
        self.assertEqual(result["width_inches"], 7.)
        model = case.load_json(self.out/"plotted.json")
        band = model["series"][0]["regression"]["band"]
        self.assertLess(band[40]["upper"]-band[40]["mean"],band[0]["upper"]-band[0]["mean"])
        band[0]["lower"] -= .2
        with self.assertRaisesRegex(ValueError,"uncertainty"):
            plot.verify_samples(self.job,self.source,model)
        self.assertIn("95%", (self.out/"caption_zh.txt").read_text(encoding="utf-8"))

    def test_category_rotation_and_automatic_facets(self):
        self.job["chart"] = dict(family="dot", x="id", y="reading",column="double")
        self.build()
        self.assertTrue(case.load_json(self.out/"plotted.json")["rotate"])
        spec = dict(family="scatter",x="od",y="reading",group="id")
        model = series.prepare(dict(self.job,chart=spec),self.source,allow_facets=True)
        self.assertEqual([p["n"] for p in model["panels"]],[7,7,4])

    def test_oversized_panel_title_is_reported_without_losing_verified_artifacts(self):
        self.job["panels"] = [dict(self.chart),dict(self.chart,title="Overlong title " * 30)]
        self.job.pop("chart")
        result = self.build()
        self.assertIn("B. Text outside canvas", str(result["warnings"]))
        validation = case.load_json(self.out / "validation.json")
        self.assertEqual(validation["warnings"], result["warnings"])
        self.assertEqual(validation["blocking_issues"], [])
        self.assertEqual(result["status"], "completed")

    def test_reopen_detects_edits_even_with_updated_hash(self):
        self.build()
        svg = self.out/"figure.svg"
        svg.write_bytes(svg.read_bytes().replace(b"Titer by strain",b"Other field"))
        proof = case.load_json(self.out/"inspection.json")
        proof["hashes"]["figure.svg"] = case.digest(svg)
        case.save(self.out/"inspection.json", proof)
        with self.assertRaisesRegex(ValueError,"Re-rendered marks"):
            case.review(self.args,plot.confirm)

    def test_second_pixel_clipping_and_partial_status(self):
        self.build()
        output = self.out/"figure.png"
        proof = case.load_json(self.out/"inspection.json")
        chosen = proof["attempts"][proof["chosen"]]
        with ink.Image.open(output) as image:
            image.putpixel((1,200),(0,0,0,255))
            image.save(output, dpi=(320,320))
        reading = pub.inspect_panels(output,case.load_json(self.out/"plotted.json"),chosen["geometry"],chosen["styles"])
        self.assertGreater(reading["edge_ink"],0)
        self.assertTrue(reading["issues"])

    def test_restricted_release_and_optional_pdf_backend(self):
        self.job["output_contract"] = {"allowed_files":["result.json","figure.svg"],"required":["svg","n"]}
        with patch.dict(sys.modules,{"pymupdf":None}):
            result = self.build()
        self.assertEqual(set(case.manifest(self.out)),{"result.json","figure.svg"})
        self.assertEqual(result["files"],["figure.svg"])
        self.assertTrue(result["warnings"])
        self.assertTrue(Path(result["report"]).is_file())
        self.assertEqual(case.review(self.args,plot.confirm),0)

    def test_width_bounds_and_incomplete_stacks(self):
        for width in (3.29, 3.51, 6.99, 7.01):
            with self.assertRaisesRegex(ValueError,"inches"):
                series.prepare(dict(self.job,width_inches=width),self.source)
        case.save(self.csv,"x,part,y\nA,a,1\nA,b,2\nB,a,3")
        with self.assertRaisesRegex(ValueError,"explicit"):
            series.prepare(dict(self.job,chart=dict(family="stacked_bar",x="x",group="part",y="y")),self.source)
