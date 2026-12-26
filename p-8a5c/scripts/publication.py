import sys; sys.dont_write_bytecode = True

"""Reconcile chart evidence with the raw observations and preserve replay material."""
from collections import defaultdict
from contextlib import closing
import csv
import html
import io
import math
from pathlib import Path
import statistics

from titer_plot_advisor import day_value
from gallery_case import attachment, require
from ink_layers import _read_plot, _linear, _deutan, _tone, heat_color, inspect_png, palette

METHODS = {
    "student_t": ("Student's two-sample t test", "\u72ec\u7acb\u6837\u672c Student t \u68c0\u9a8c"),
    "welch_t": ("Welch's t test", "Welch t \u68c0\u9a8c"),
    "mann_whitney": ("Mann–Whitney U test", "Mann–Whitney U \u68c0\u9a8c"),
    "anova": ("one-way ANOVA with Tukey HSD", "\u5355\u56e0\u7d20\u65b9\u5dee\u5206\u6790\u548c Tukey HSD \u591a\u91cd\u6bd4\u8f83"),
    "kruskal": ("Kruskal–Wallis with Holm-adjusted Dunn comparisons", "Kruskal–Wallis \u68c0\u9a8c\u53ca Holm \u6821\u6b63\u7684 Dunn \u591a\u91cd\u6bd4\u8f83"),
    "not run": ("not run", "\u672a\u8fdb\u884c\u68c0\u9a8c")}


def annotations(model, chinese=False):
    info = model.get("significance")
    result = []
    if any("regression" in series for series in model["series"]):
        result.append("\u76f4\u7ebf\u4e3a\u666e\u901a\u6700\u5c0f\u4e8c\u4e58\u56de\u5f52\uff0c\u9634\u5f71\u4e3a\u62df\u5408\u5747\u503c\u7684\u9010\u70b9 95% \u7f6e\u4fe1\u5e26\u3002" if chinese else
                      "Lines show ordinary least squares fits. Shading gives pointwise 95% confidence intervals for the fitted mean.")
    if model["family"] == "heatmap":
        result.append(("\u989c\u8272\u8868\u793a\u5404\u5355\u5143\u683c\u4e2d " + model["value_label"] + " \u7684\u5747\u503c\u3002") if chinese else
                      "Cell color shows the mean of " + model["value_label"] + ".")
    if info:
        method = METHODS[info["test"]][int(chinese)]
        prefix = "\u68c0\u9a8c\u4e3a " if chinese else "Test: "
        result.append(prefix + method + f'. α = {info["alpha"]:g}.')
        if info["test"] == "not run":
            result.append("\u4ec5\u63d0\u4f9b\u63cf\u8ff0\u6027\u7ed3\u679c\u3002\u6837\u672c\u4e0d\u8db3\u6216\u68c0\u9a8c\u6761\u4ef6\u4e0d\u6ee1\u8db3\u3002" if chinese else info["reason"])
        else:
            result.append(("Shapiro–Wilk \u6b63\u6001\u6027\u68c0\u9a8c\u4e0e Levene \u65b9\u5dee\u9f50\u6027\u68c0\u9a8c\u7528\u4e8e\u9009\u62e9\u68c0\u9a8c\u65b9\u6cd5\u3002" if chinese else
                           "Shapiro–Wilk and median-centered Levene checks guided the test choice."))
            result.append(f'p = {info["p"]:.5g}. ' + ("\u62ec\u53f7\u6807\u51fa\u8fbe\u5230\u9608\u503c\u7684\u7ec4\u95f4\u5dee\u5f02\u3002" if chinese else
                          "Brackets mark comparisons meeting the stated threshold. ") +
                          "* p ≤ 0.05, ** p ≤ 0.01, *** p ≤ 0.001.")
    return result


def verify_samples(job, source, model, errors):
    """Reopen the table, key every cell independently and calculate sample errors from centered sums."""
    from assay_series import records
    if "panels" in model:
        return dict(source_rows=model["n"], panels=[verify_samples(job, source, panel, errors)
                                                    for panel in model["panels"]])
    x, y, group, family = model["x"], model["y"], model["group"], model["family"]
    cells, total = defaultdict(list), 0
    labels = {s["label"] for s in model["series"]}
    ticks = {p["label"]: p["x"] for p in model.get("ticks", [])}
    with closing(records(attachment(source, job["source"]), job.get("table"))) as stream:
        header = next(stream)
        for row in stream:
            record = dict(zip(header, row))
            label = str(record[group]).strip() if group else y
            if model.get("facet") and label not in labels:
                continue
            key = None
            if family != "histogram":
                raw = str(record[x]).strip() if x else y
                if family in ("scatter", "line"):
                    if raw in ticks:
                        key = ticks[raw]
                    elif ticks:
                        key = day_value(raw)
                    else:
                        key = float(raw)
                else:
                    key = raw
            cells[label, key].append(float(record[y]))
            total += 1
    counts = {}
    for series in model["series"]:
        label, points = series["label"], series["points"]
        counts[label] = sum(p["n"] for p in points)
        if family == "histogram":
            edges = model["edges"]
            values = cells.pop((label,None))
            bins = [sum(a <= v < b or (b == edges[-1] and v == b) for v in values)
                    for a,b in zip(edges, edges[1:])]
            require(bins == [p["n"] for p in points] == [p["y"] for p in points], "Histogram count changed")
        elif family == "scatter":
            pairs = sorted((k[1], v) for k in cells if k[0] == label for v in cells[k])
            require(pairs == [(p["x"], p["y"]) for p in points], "Observed pairs changed")
            if "regression" in series:
                try:
                    from scipy import stats
                except ImportError as exc:
                    raise ImportError("Checking the fitted line requires SciPy") from exc
                xs, ys = zip(*pairs)
                fit = stats.linregress(xs, ys)
                line = series["regression"]
                require(math.isclose(line["slope"], fit.slope, abs_tol=1e-10), "Regression slope changed")
                center = statistics.mean(xs)
                variance = statistics.pvariance(xs)
                multiplier = stats.t.isf(.025,len(xs)-2)*fit.stderr
                for b in line["band"]:
                    estimate = fit.intercept + fit.slope*b["x"]
                    radius = multiplier*math.sqrt(variance+(b["x"]-center)**2)
                    require(all(math.isclose(b[name], v, rel_tol=1e-7, abs_tol=1e-7) for name,v in
                                (("mean",estimate), ("lower",estimate-radius), ("upper",estimate+radius))),
                            "Regression uncertainty changed")
            for k in [k for k in cells if k[0] == label]:
                del cells[k]
        else:
            for point in points:
                values = cells.pop((label, point["x"]))
                n = len(values)
                mean = math.fsum(values)/n
                expected = math.fsum(values) if family == "stacked_bar" else mean
                require(n == point["n"] and math.isclose(expected, point["y"], abs_tol=1e-12), "Cell N or mean changed")
                if family in ("box", "violin"):
                    require(sorted(values) == point["values"] and statistics.median(values) == point["median"],
                            "Distribution or median changed")
                if model["error"] != "none":
                    spread = math.sqrt(math.fsum((v-mean)**2 for v in values)/(n-1))
                    if model["error"] in ("sem", "ci95"):
                        spread /= math.sqrt(n)
                    if model["error"] == "ci95":
                        try:
                            from scipy.special import stdtrit
                        except ImportError as exc:
                            raise ImportError("SciPy is needed for confidence intervals") from exc
                        spread *= -float(stdtrit(n-1,.025))
                    require(math.isclose(point["err"], spread, rel_tol=1e-8, abs_tol=1e-12), "Cell uncertainty changed")
                else:
                    require(point["err"] is None, "Unexpected error bars")
    require(not cells and total == model["n"] == sum(counts.values()), "Sample counts do not balance")
    return dict(source_rows=total, series_counts=counts, definition=errors[model["error"]],
                x_axis=model["x_label"], y_axis=model["y_label"], observation_unit="source row")


def styles_for(panel, retry):
    return [] if panel["family"] == "heatmap" else palette(len(panel["series"]), alternate=retry)


def inspect_matrix(path, panel, frame):
    dpi, counts, edge = _read_plot(path, frame)
    values = [p["y"] for series in panel["series"] for p in series["points"]]
    low, high = min(values), max(values)
    observed, issues, notes = [], [], []
    if len(dpi) != 2 or min(dpi) < 300 - 0.0127:
        issues.append("PNG resolution is missing or below 300 DPI")
    if edge:
        issues.append("Ink touches the PNG canvas edge")
    for value in sorted(set(values)):
        rgb = heat_color(value, low, high)
        linear = list(map(_linear,rgb))
        def tone(channels):
            return round(_tone(sum(a*b for a,b in zip(channels,(.2126,.7152,.0722)))), 3)
        sample = dict(value=value, ink_pixels=counts[rgb], grayscale=tone(linear),
                      deuteranopia_grayscale=tone(_deutan(linear)))
        if sample["ink_pixels"] < 12:
            issues.append("Insufficient heatmap ink for " + format(value,".5g"))
        if observed and any(sample[k] >= observed[-1][k] for k in ("grayscale","deuteranopia_grayscale")):
            notes.append("Adjacent matrix values have indistinguishable tones. Check the numeric ledger.")
        observed.append(sample)
    return dict(observed=observed, dpi=dpi, edge_ink=edge, warnings=list(dict.fromkeys(notes)), issues=issues,
                score=0 if issues else 1, plot_box=frame, pairs=[])


def inspect_panels(path, model, geometry, styles):
    multi = "panels" in model
    panels = model.get("panels", [model])
    frames = geometry.get("panels", [geometry])
    inks = styles if multi else [styles]
    require(len(panels) == len(frames) == len(inks), "Panel count differs")
    results, warnings, issues = [], [], []
    for panel, geo, colors in zip(panels, frames, inks):
        box = geo["plot_box"]
        vision = inspect_matrix(path, panel, box) if panel["family"] == "heatmap" else inspect_png(path, colors, box)
        require(geo["series_count"] == len(panel["series"]), "Series count mismatch")
        if panel["family"] in ("bar","histogram","stacked_bar") and geo["baseline"] != 0:
            vision["issues"].append("Bars must include a zero origin")
        expected = sum(bool(p["stars"]) for p in panel.get("significance", {}).get("comparisons", []))
        if geo["brackets"] != expected:
            vision["issues"].append("Significance brackets do not match the comparisons")
        tag = panel.get("letter", "A")
        issues.extend(tag + ". " + issue for issue in vision["issues"])
        warnings.extend(tag + ". " + note for note in vision["warnings"])
        results.append(dict(vision, letter=tag, status="partial" if vision["issues"] or geo["issues"] else "completed"))
    if not multi:
        return results[0]
    return dict(panels=results, warnings=warnings, issues=issues, score=min(r["score"] for r in results),
                edge_ink=max(r["edge_ink"] for r in results), dpi=results[0]["dpi"])


def fmt(value):
    return "—" if value is None else format(value,".6g") if isinstance(value, (int,float)) else str(value)


def safe(value):
    return html.escape(fmt(value)).replace("|", "&#124;").replace("\n"," ")


def evidence(model, warnings):
    panels = model.get("panels", [model])
    report = ["# Figure review", "",
              f'The figure summarizes {model["n"]} source rows in {len(panels)} panel'
              + ("s." if len(panels)>1 else ".") + " Repeated panels do not add observations.", "",
              "| Panel | Chart | Rows | Horizontal axis | Vertical axis | Error |",
              "|---|---|---:|---|---|---|"]
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["panel","family","series","x","estimate","n","error_half_width","median"])
    for panel in panels:
        label = panel.get("letter","A")
        report.append(f'| {label} | {panel["family"]} | {panel["n"]} | {safe(panel["x_label"])} | '
                      f'{safe(panel["y_label"])} | {panel["error"]} |')
    for panel in panels:
        label = panel.get("letter","A")
        report += ["", "## " + label + ". " + safe(panel["title"]), "", panel["reason"], "",
                   "| Series | Observations | Plotted positions |", "|---|---:|---:|"]
        for series in panel["series"]:
            count = sum(p["n"] for p in series["points"])
            report.append(f'| {safe(series["label"])} | {count} | {len(series["points"])} |')
            ticks = {p["x"]:p["label"] for p in panel.get("ticks",[])}
            for p in series["points"]:
                writer.writerow([label, panel["family"], series["label"], ticks.get(p["x"],p["x"]), p["y"],
                                 p["n"], p["err"], p.get("median")])
        if any("regression" in s for s in panel["series"]):
            report += ["", "| Series | OLS slope | Intercept |", "|---|---:|---:|"]
            for s in panel["series"]:
                fit = s["regression"]
                report.append(f'| {safe(s["label"])} | {fmt(fit["slope"])} | {fmt(fit["intercept"])} |')
        report += [""] + annotations(panel)
        info = panel.get("significance", {})
        if info.get("comparisons"):
            report += ["", "| Comparison | Pairwise p | Mark |", "|---|---:|---|"]
            def name(k):
                if "cells" in info:
                    cell = info["cells"][int(k)]
                    return safe(cell["series"]) + " / " + safe(cell["level"])
                return safe(k)
            for comparison in info["comparisons"]:
                report.append(f'| {name(comparison["first"])} vs {name(comparison["second"])} | '
                              f'{fmt(comparison["p"])} | {comparison["stars"] or "—"} |')
    report += ["", "## Interpretation limits", "", "Counts describe source rows. Independent replication must be established from the study design.",
               "Uncertainty describes the stated summary and cannot establish causality."]
    if warnings:
        report += ["", "## Warnings", ""] + ["- "+safe(w) for w in warnings]
    return "\n".join(report).rstrip()+"\n", output.getvalue()


def replay(job):
    sources = {p.name:p.read_text(encoding="utf-8") for p in sorted(Path(__file__).parent.glob("*.py"))}
    import json
    plan = {k:v for k,v in job.items() if k not in ("case_id", "output_contract")}
    plan = json.loads(json.dumps(plan, sort_keys=True, allow_nan=False))
    return ("import sys; sys.dont_write_bytecode = True\n"
            + "SOURCES = " + repr(sources) + "\nPLAN = " + repr(plan) + "\n" + '''
import argparse
import json
from pathlib import Path
import subprocess
import secrets
import shutil
import tempfile

parser = argparse.ArgumentParser(description="Replay the figure against an original case.")
parser.add_argument("--inbox", type=Path, default=Path("/input"))
parser.add_argument("--release", type=Path, required=True)
parser.add_argument("--bench", type=Path)
args = parser.parse_args()
root = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
root.mkdir(parents=True, exist_ok=True)
try:
    for name, code in SOURCES.items():
        (root/name).write_bytes(code.encode("utf-8"))
    bench = args.bench or root/"scratch"
    bench.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=bench, suffix=".json", delete=False) as handle:
        handle.write(json.dumps(PLAN, ensure_ascii=False).encode("utf-8"))
        plan = Path(handle.name)
    try:
        sys.exit(subprocess.call([sys.executable,"-B",str(root/"plot_assays.py"),
            "--plan",plan.name,"--bench",str(bench),"--inbox",str(args.inbox),"--release",str(args.release)]))
    finally:
        plan.unlink(missing_ok=True)
finally:
    shutil.rmtree(root, ignore_errors=True)
''')
