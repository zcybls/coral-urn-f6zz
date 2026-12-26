import sys; sys.dont_write_bytecode = True

import contextlib
import math
import shutil
from pathlib import Path
import publication as pub
import xml.etree.ElementTree as ET

try:
    from assay_series import prepare, records
    from gallery_case import attachment, digest, launch, load_json, manifest, require, save, scratch_directory
    from ink_layers import draw, inspect_png, palette
except ImportError as exc:
    raise ImportError("Keep the chart scripts together in the scripts directory") from exc


ERROR_TEXT = {
    "ci95": "Error bars show two-sided 95% Student t confidence intervals for each mean.",
    "none": "No error bars are shown.",
    "sd": "Error bars show ±1 sample standard deviation (SD, denominator n − 1).",
    "sem": "Error bars show ±1 standard error of the mean (SEM, sample SD divided by √n)."
}


def caption(model):
    if "panels" in model:
        return "\n".join(p["letter"] + ". " + caption(p) for p in model["panels"])
    family = model["family"]
    mark = {"box": "Boxes show quartiles and medians with 1.5 IQR whiskers and individual outliers",
            "violin": "Violin widths show kernel densities with marked medians. Constant samples show only their median",
            "heatmap": "Darker cells indicate higher means",
            "stacked_bar": "Each segment sums the recorded component values within a category",
            "bar": "Bars show arithmetic means", "dot": "Dots show arithmetic means",
            "line": "Lines connect arithmetic means in order of the measured x values",
            "scatter": "Each marker represents one observed pair, and coincident pairs may overlap",
            "histogram": "Bars count observations in shared bins, including the maximum in the last bin"}
    lines = [model["title"], "", f'{model["y_label"]} by {model["x_label"]}. {mark[family]}.',
             f'N = {model["n"]} source observations. ' + ERROR_TEXT[model["error"]]]
    for group in model["series"]:
        points = group["points"]
        total = sum(p["n"] for p in points)
        entry = f'{group["label"]} (n = {total})'
        if family in ("bar", "dot", "line", "box", "violin", "heatmap", "stacked_bar"):
            entry += " — " + ", ".join(f'{display_x(model, p)} (n = {p["n"]})' for p in points)
        lines.append(entry + ".")
    return "\n".join(lines + pub.annotations(model)) + "\n"


def chinese_caption(model):
    if "panels" in model:
        return "\n".join(p["letter"] + ". " + chinese_caption(p) for p in model["panels"])
    forms = {"box": "\u7bb1\u4f53\u8868\u793a\u56db\u5206\u4f4d\u8ddd\uff0c\u4e2d\u7ebf\u4e3a\u4e2d\u4f4d\u6570\uff0c\u987b\u7ebf\u4f7f\u7528 1.5 \u500d\u56db\u5206\u4f4d\u8ddd\u89c4\u5219\uff0c\u79bb\u7fa4\u503c\u5355\u72ec\u6807\u51fa",
             "violin": "\u5c0f\u63d0\u7434\u5bbd\u5ea6\u8868\u793a\u6838\u5bc6\u5ea6\uff0c\u6807\u8bb0\u8868\u793a\u4e2d\u4f4d\u6570\u3002\u5e38\u91cf\u6837\u672c\u4ec5\u663e\u793a\u4e2d\u4f4d\u6570",
             "heatmap": "\u989c\u8272\u8d8a\u6df1\u8868\u793a\u5747\u503c\u8d8a\u5927", "stacked_bar": "\u6bcf\u4e2a\u5806\u53e0\u533a\u6bb5\u8868\u793a\u8be5\u6210\u5206\u89c2\u6d4b\u503c\u7684\u603b\u548c",
             "bar": "\u67f1\u9ad8\u8868\u793a\u7b97\u672f\u5e73\u5747\u503c", "dot": "\u70b9\u8868\u793a\u7b97\u672f\u5e73\u5747\u503c",
             "line": "\u6298\u7ebf\u6309\u6a2a\u5750\u6807\u987a\u5e8f\u8fde\u63a5\u5404\u7ec4\u5747\u503c", "scatter": "\u6bcf\u4e2a\u70b9\u8868\u793a\u4e00\u5bf9\u89c2\u6d4b\u503c\uff0c\u91cd\u5408\u70b9\u53ef\u80fd\u76f8\u4e92\u906e\u6321",
             "histogram": "\u5404\u7ec4\u4f7f\u7528\u76f8\u540c\u7ec4\u8ddd\uff0c\u6700\u540e\u4e00\u4e2a\u533a\u95f4\u5305\u62ec\u6700\u5927\u503c"}
    errors = {"none": "\u56fe\u4e2d\u672a\u7ed8\u5236\u8bef\u5dee\u7ebf\u3002", "sd": "\u8bef\u5dee\u7ebf\u8868\u793a\u5747\u503c\u4e0a\u4e0b\u5404\u4e00\u4e2a\u6837\u672c\u6807\u51c6\u5dee\uff08SD\uff09\u3002",
              "sem": "\u8bef\u5dee\u7ebf\u8868\u793a\u5747\u503c\u4e0a\u4e0b\u5404\u4e00\u4e2a\u6807\u51c6\u8bef\uff08SEM\uff0c\u5373\u6837\u672c\u6807\u51c6\u5dee\u9664\u4ee5 √n\uff09\u3002",
              "ci95": "\u8bef\u5dee\u7ebf\u8868\u793a\u57fa\u4e8e t \u5206\u5e03\u7684\u53cc\u4fa7 95% \u5747\u503c\u7f6e\u4fe1\u533a\u95f4\u3002"}
    lines = [model["title"], "", f'\u6a2a\u8f74\u4e3a {model["x_label"]}\uff0c\u7eb5\u8f74\u4e3a {model["y_label"]}\u3002',
             forms[model["family"]] + "\u3002\u539f\u59cb\u89c2\u6d4b\u603b\u6570 N = " + str(model["n"]) + "\u3002",
             errors[model["error"]]]
    for group in model["series"]:
        total = sum(p["n"] for p in group["points"])
        message = f'{group["label"]}\uff08n = {total}\uff09'
        if model["family"] in ("bar", "dot", "line", "box", "violin", "heatmap", "stacked_bar"):
            message += "\uff0c\u5206\u70b9\u8ba1\u6570\u4e3a " + "\u3001".join(f'{display_x(model, p)}\uff08n = {p["n"]}\uff09' for p in group["points"])
        lines.append(message + "\u3002")
    return "\n".join(lines + pub.annotations(model, True)) + "\n"


def display_x(model, point):
    return next((t["label"] for t in model.get("ticks", []) if t["x"] == point["x"]), point["x"])


def verify_samples(job, source, model):
    return pub.verify_samples(job, source, model, ERROR_TEXT)


def check_pdf(path, geometry):
    raw = path.read_bytes()
    require(raw.startswith(b"%PDF-") and raw.rstrip().endswith(b"%%EOF"), "Incomplete PDF")
    require(b"/Subtype /Image" not in raw and b"/Type /Page " in raw, "PDF must retain vector marks")
    try:
        with contextlib.redirect_stdout(sys.stderr):
            import pymupdf
    except ImportError:
        return {"method": "PDF structure plus PNG and vector geometry", "edge_ink": None}
    with pymupdf.open(path) as doc:
        require(len(doc) == 1 and doc[0].get_drawings() and doc[0].get_text().strip(),
                "Expected a single vector PDF with text")
        page = doc[0]
        require(math.isclose(page.rect.width / page.rect.height, geometry["width"] / geometry["height"],
                             rel_tol=0.002), "PDF canvas differs")
        pixels = page.get_pixmap(colorspace=pymupdf.csGRAY, alpha=False, dpi=120)
        w, h, raw = pixels.width, pixels.height, pixels.samples
        require(abs(page.rect.width / 72 - geometry["width_inches"]) < .002, "PDF column width differs")
        edge = raw[:2*w] + raw[-2*w:] + raw[::w] + raw[1::w] + raw[w-2::w] + raw[w-1::w]
        return dict(method="Rasterized PDF", edge_ink=sum(v < 235 for v in edge),
                    vector_objects=len(page.get_drawings()), rendered_size=[w, h])


def read_vector(path, geometry):
    root = ET.parse(path).getroot()
    require(root.tag == "{http://www.w3.org/2000/svg}svg", "Invalid SVG root")
    box = [float(v) for v in root.get("viewBox", "").split()]
    require(len(box) == 4 and min(box[2:]) > 0, "Invalid SVG extent")
    require(math.isclose(box[2] / box[3], geometry["width"] / geometry["height"], rel_tol=0.002),
            "PNG and SVG differ in aspect ratio")
    require(all(root.find(".//{http://www.w3.org/2000/svg}" + tag) is not None
                for tag in ("text", "path")), "SVG is missing text or drawing layers")
    require(abs(box[2]/72 - geometry["width_inches"]) < .002, "SVG column width differs")
    require(not root.findall(".//{*}image"), "SVG must retain vector marks")
    for geo in geometry.get("panels", [geometry]):
        letter = geo.get("letter") or "A"
        group = root.find(".//{*}g[@id='panel_" + letter + "']")
        require(group is not None and group.findall(".//{*}path"), "Missing SVG panel " + letter)
        if geo.get("letter"):
            require(any(t.text == letter and ("bold" in t.get("style", "") or "700" in t.get("style",""))
                        for t in root.findall(".//{*}text")), "Missing bold panel letter " + letter)
    return box


def hard_faults(issues):
    """Keep measured data, the zero origin and print resolution mandatory."""
    return [issue for issue in issues if any(token in issue.casefold() for token in (
        "resolution", "below 300 dpi", "zero origin", "origin outside", "brackets do not match",
        "insufficient visible ink", "insufficient heatmap ink", "outside the assay palette"))]


def rank(candidate):
    return (len(hard_faults(candidate["issues"])), len(candidate["issues"]), len(candidate["vision"]["warnings"]),
            -candidate["vision"]["score"])


def trial(model, scratch, retry):
    destination = scratch / ("expanded" if retry else "initial")
    destination.mkdir()
    styles = ([pub.styles_for(p, retry) for p in model["panels"]] if "panels" in model else
              pub.styles_for(model, retry))
    geometry = draw(model, styles, destination, wide=retry)
    view = read_vector(destination / "figure.svg", geometry)
    vision = pub.inspect_panels(destination / "figure.png", model, geometry, styles)
    pdf = check_pdf(destination / "figure.pdf", geometry)
    issues = geometry["issues"] + vision["issues"]
    if pdf["edge_ink"]:
        issues.append("Ink touches the PDF page edge")
    return destination, dict(expanded=retry, styles=styles, geometry=geometry, view_box=view,
                             vision=vision, pdf=pdf, issues=issues)


def auto_view(job, source, advice):
    """Complete a chart from the ranked advice without inferring statistical independence."""
    from titer_plot_advisor import dictionary, label, table_rows

    if "panels" in job or "panels" in job.get("chart", {}):
        return job
    requested = dict(job.get("chart") or {})
    metadata = dictionary(job, source)
    fields = advice["columns"]
    proposals = advice["recommendations"]
    require(proposals, "No quantitative measurement was found. Declare an outcome in the dictionary.")
    family = requested.get("family")
    goal = requested.get("goal") or job.get("goal")
    y = requested.get("value") if family == "heatmap" else requested.get("y")
    y = y or proposals[0]["y"]
    x = requested.get("x")
    if family == "heatmap":
        return job
    candidates = [p for p in proposals if (not goal or p["goal"] == goal)
                  and (not x or p.get("x") == x) and (not family or p["family"] == family)]
    if family in ("bar", "violin", "box") and not candidates:
        candidates = [p for p in proposals if p["goal"] == "compare" and (not x or p.get("x") == x)]
    pick = (candidates or proposals)[0]
    family = family or pick["family"]
    if family == "histogram":
        x = None
    else:
        x = x or pick.get("x")
    chart = {"family": family, "y": y}
    if x:
        chart["x"] = x
    if family == "line" and x:
        chart["x_kind"] = fields[x]["type"]
        if fields[x]["type"] == "ordinal" and not any(
                k in metadata.get(x, {}) or k in requested for k in ("order", "levels")):
            values = list(dict.fromkeys(str(row[x]) for row in table_rows(attachment(source, job["source"]),
                                                                          job.get("table"))[1]))
            try:
                chart["order"] = sorted(values, key=float)
            except ValueError:
                ranks = ("very low", "low", "medium", "high", "very high")
                if all(v.casefold() in ranks for v in values):
                    chart["order"] = sorted(values, key=lambda v: ranks.index(v.casefold()))
                elif not requested.get("family") and not goal:
                    # Treat unordered stage labels as categories, never invent a time order.
                    chart = {"family": "dot", "x": x, "y": y}
                    family = "dot"
    y_label = label(y, metadata)
    x_label = label(x, metadata) if x else y_label
    chart.update(title=job.get("title") or (y_label + " by " + x_label if x else "Distribution of " + y_label),
                 x_label=x_label, y_label="Count" if family == "histogram" else y_label)
    chart.update(requested)
    view = dict(job, chart=chart)
    if x and "column" not in job and "width_inches" not in job and "column_width" not in job:
        if fields[x]["distinct"] > 7 or len(chart["title"]) > 36:
            view["column"] = "double"
    return view


def basic_facts(model):
    panels = model.get("panels", [model])
    facts = dict(family=model["family"], n=model["n"], reason=model["reason"], panel_count=len(panels),
                 error_definition=ERROR_TEXT[model["error"]] if len(panels)==1 else
                 {p["letter"]:ERROR_TEXT[p["error"]] for p in panels}, plotted="plotted.json",
                 caption="caption.txt", caption_md="caption.md", caption_zh="caption_zh.txt",
                 sampling="sampling.json", qa="inspection.json",
                 report="report.md", data="plotted.csv", reproduce="reproduce.py", width_inches=model["width_inches"])
    facts["panels"] = [dict(letter=p.get("letter","A"), family=p["family"], n=p["n"],
                            significance=p.get("significance")) for p in panels]
    if "significance" in model:
        facts.update(significance=model["significance"], test=model["significance"]["test"])
    return facts


def validation(audit):
    best = audit["attempts"][audit["chosen"]] if audit["attempts"] else None
    return {"raw_data_sha256": audit["raw_data_sha256"], "warnings": audit["warnings"],
            "blocking_issues": hard_faults(audit["issues"]) if best else audit["issues"],
            "border_pixels": 2, "png_edge_ink": best["vision"]["edge_ink"] if best else None,
            "pdf_edge_ink": best["pdf"]["edge_ink"] if best else None,
            "png_dpi": best["vision"]["dpi"] if best else None}


def compose(job, source, scratch, bundle):
    raw_digest = digest(attachment(source, job["source"]))
    model = prepare(job, source, allow_facets=True)
    save(bundle / "plotted.json", model)
    save(bundle / "caption_zh.txt", chinese_caption(model))
    save(bundle / "sampling.json", verify_samples(job, source, model))
    save(bundle / "caption.txt", caption(model))
    save(bundle / "caption.md", "# Figure caption\n\n" + caption(model))
    save(bundle / "reproduce.py", pub.replay(job))
    facts = basic_facts(model)
    notes, warnings = [], list(model["warnings"])
    try:
        folder, best = trial(model, scratch, False)
    except ImportError as exc:
        issue = "Figure requires Matplotlib and Pillow. " + str(exc)
        notes.append(issue)
        audit = {"attempts": [], "issues": [issue]}
    else:
        history = [best]
        if best["issues"] or best["vision"]["warnings"]:
            alternative, second = trial(model, scratch, True)
            history.append(second)
            if rank(second) < rank(best):
                folder, best = alternative, second
        hashes = {}
        for kind in ("svg", "png", "pdf"):
            leaf = "figure." + kind
            shutil.copyfile(folder / leaf, bundle / leaf)
            hashes[leaf] = digest(bundle / leaf)
            facts[kind] = leaf
        audit = dict(attempts=history, chosen=history.index(best), hashes=hashes, issues=best["issues"])
        warnings.extend(best["vision"]["warnings"])
        if best["pdf"]["edge_ink"] is None:
            warnings.append("The optional PDF renderer is missing. Vector structure was checked.")
        if "panels" in model:
            facts["style_map"] = {p["letter"]: {s["label"]: c for s, c in zip(p["series"], colors)}
                                  for p, colors in zip(model["panels"], best["styles"])}
        else:
            facts["style_map"] = {s["label"]: c for s,c in zip(model["series"], best["styles"])}
        notes.extend(hard_faults(best["issues"]))
        warnings.extend(issue for issue in best["issues"] if issue not in notes)
    facts["warnings"] = list(dict.fromkeys(warnings))
    report, data = pub.evidence(model, facts["warnings"])
    save(bundle / "report.md", report)
    save(bundle / "plotted.csv", data)
    audit.update(warnings=facts["warnings"], raw_data_sha256=raw_digest,
                 view={k: v for k, v in job.items() if k not in ("case_id", "output_contract")})
    facts["validation"] = "validation.json"
    save(bundle / "inspection.json", audit)
    save(bundle / "validation.json", validation(audit))
    return facts, notes


def confirm(job, source, bundle, *, rerender=False):
    audit = load_json(bundle / "inspection.json")
    require(audit.get("raw_data_sha256") == digest(attachment(source, job["source"])),
            "An input changed since rendering (raw data SHA-256 mismatch)")
    model = prepare(job, source, allow_facets=True)
    require(load_json(bundle / "plotted.json") == model, "Plotted values changed")
    require((bundle / "caption.txt").read_bytes() == caption(model).encode("utf-8"),
            "Caption differs from the source counts or error definition")
    require((bundle / "caption.md").read_bytes() == ("# Figure caption\n\n" + caption(model)).encode("utf-8"),
            "Caption differs from the Markdown release")
    require((bundle / "caption_zh.txt").read_bytes() == chinese_caption(model).encode("utf-8"),
            "Chinese caption differs from the observation ledger")
    require(load_json(bundle / "sampling.json") == verify_samples(job, source, model),
            "Sampling ledger differs from the source")
    final = load_json(bundle / "result.json")
    require(final.get("case_id") == job["case_id"], "Case identity changed")
    if "source_hashes" in final:
        require(final["source_hashes"] == manifest(source), "An input changed during processing")
    facts = basic_facts(model)
    for key, value in final.items():
        origin = job.get("result_keys", {}).get(key,key)
        if origin in facts and origin not in ("plotted","caption","caption_md","caption_zh","sampling","qa","report","reproduce","data"):
            require(value == facts[origin], "Incorrect result field " + key)
    report, data = pub.evidence(model, audit["warnings"])
    for leaf, text in (("report.md",report), ("plotted.csv",data), ("reproduce.py",pub.replay(job))):
        require((bundle / leaf).read_bytes() == text.encode("utf-8"), "Changed evidence in " + leaf)
    require(load_json(bundle / "validation.json") == validation(audit), "Chart validation changed")
    if not audit["attempts"]:
        require(audit["issues"] and final["status"] == "partial", "An unrendered figure cannot pass")
        return
    chosen = audit["attempts"][audit["chosen"]]
    require(rank(chosen) == min(map(rank, audit["attempts"])), "A better trial was discarded")
    for leaf in ("figure.png", "figure.svg", "figure.pdf"):
        require(digest(bundle / leaf) == audit["hashes"][leaf], "Rendered output changed")
    geometry = chosen["geometry"]
    require(read_vector(bundle / "figure.svg", geometry) == chosen["view_box"], "SVG extent changed")
    panels = pub.inspect_panels(bundle / "figure.png", model, geometry, chosen["styles"])
    require(panels == chosen["vision"], "Reopened PNG differs from the panel audit")
    pdf = check_pdf(bundle / "figure.pdf", geometry)
    if pdf["edge_ink"] is not None and chosen["pdf"]["edge_ink"] is not None:
        require(pdf == chosen["pdf"], "Reopened PDF geometry changed")
    failures = list(geometry["issues"]) + list(panels["issues"])
    if pdf["edge_ink"]:
        failures.append("Ink touches the PDF page edge")
    require(audit["issues"] == chosen["issues"] == failures, "Panel review is inconsistent")
    require(not hard_faults(failures) or final["status"] == "partial", "Failed panel marked complete")
    require(all(issue in audit["warnings"] or issue in hard_faults(failures) for issue in failures),
            "A panel advisory was omitted")
    if rerender:
        with scratch_directory() as folder:
            destination, rebuilt = trial(model, folder, chosen["expanded"])
            require(rebuilt["geometry"] == geometry, "Reconstructed panel geometry changed")
            for leaf in ("figure.png", "figure.svg", "figure.pdf"):
                require((destination / leaf).read_bytes() == (bundle / leaf).read_bytes(),
                        "Re-rendered marks differ in " + leaf)


if __name__ == "__main__":
    sys.exit(launch("Choose, render and inspect an assay figure from CSV or SQLite.", compose, confirm, auto_view))
