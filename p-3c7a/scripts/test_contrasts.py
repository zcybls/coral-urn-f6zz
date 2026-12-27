import sys; sys.dont_write_bytecode = True

import argparse
import analysis_plan as plan_tools
import study_report
from study_files import receipt_facts, verify_canonical
import codecs
from contextlib import closing
import csv
import html
import json
import math
from pathlib import Path
import re
import sqlite3
import statistics
import warnings
from xml.etree import ElementTree as ET

try:
    from cohort_tests import binary, compare, fit
    from cross_check_stats import check_numbers, recompute, verify_fit
    from study_files import attachment, cli, ensure, hashed, parse, publish
except ImportError as exc:
    raise ImportError("Install the full strain inference package") from exc


_number = plan_tools.strict_number
_MISSING = plan_tools.MISSING
_CODE = re.compile(r"(?:^|[\W_])(?:(?:strain|group|genotype|category|isolate|batch|vessel|"
                   r"reactor|treatment|cohort)(?:[\W_]*(?:id|code|index|no|number|label))?"
                   r"|id|identifier|code)$", re.I)


def _label(value):
    return isinstance(value, str) and value.isprintable() and value and value.strip() == value


def _raw_rows(path, table, sql=None):
    yield from plan_tools.source_rows(path, table, sql)


def _inventory(raw):
    examples, numeric = {}, []
    missing, invalid = [], []
    tokens = []
    for index, item in enumerate(raw, 1):
        text = "" if item is None else str(item)
        tokens.append(text)
        if len(examples) < 6:
            examples.setdefault(text, None)
        if item is None or text.strip().casefold() in _MISSING:
            missing.append(index)
        elif isinstance(item, bytes) or not _label(text) or (
                isinstance(item, float) and not math.isfinite(item)):
            invalid.append(index)
        else:
            value = _number(text)
            if value is not None:
                numeric.append(value)
    integer = bool(numeric) and len(numeric) == len(raw) and all(v.is_integer() for v in numeric)
    details = dict(samples=list(examples), count=len(raw), distinct=len(set(tokens)),
                   missing_count=len(missing), invalid_count=len(invalid), numeric_count=len(numeric),
                   missing_rows=missing[:10], invalid_rows=invalid[:10], integer_valued=integer,
                   ambiguous_integer=integer and len(set(numeric)) <= 10, decision="unused")
    return details, tokens, numeric


def _roles(design, issues):
    mode, outcome = design.get("mode"), design.get("outcome")
    if mode not in ("groups", "binary", "regression"):
        issues.append("Declare a groups, binary or regression design before analysis")
        return {}
    if not _label(outcome):
        issues.append("Select a named outcome")
        return {}
    expected = {outcome: "binary" if mode == "binary" else "quantitative"}
    if mode == "regression":
        predictors = design.get("predictors")
        if not isinstance(predictors, list) or not predictors or not all(map(_label, predictors)):
            issues.append("Declare the regression predictor names in order")
        elif len(set(predictors)) != len(predictors) or outcome in predictors:
            issues.append("Outcome and predictor columns must be distinct")
        else:
            expected.update(dict.fromkeys(predictors, "quantitative"))
        if any(key in design for key in ("group", "levels", "event")):
            issues.append("A regression cannot also declare a group comparison")
    else:
        grouping = design.get("group")
        if not _label(grouping) or grouping == outcome:
            issues.append("Choose a group column separate from the outcome")
        else:
            expected[grouping] = "category"
        if "predictors" in design or (mode == "groups" and "event" in design):
            issues.append("The comparison contains incompatible design fields")
    return expected


def _identifier(name, meaning):
    separated = re.sub(r"([a-z])([A-Z])", r"\1 \2", name)
    if _CODE.search(separated) or re.search(r"\u83cc\u682a|\u7ec4\u522b|\u7f16\u53f7|\u5206\u7ec4|\u6279\u53f7|\u7f16\u7801", name):
        return True
    return bool(re.search(r"\b(?:code|id|identifier|categorical|nominal|category)\b", meaning, re.I)
                or re.fullmatch(r"(?:strain|group|batch|reactor|isolate)", meaning, re.I)
                or re.search(r"\b(?:strain|group|batch|reactor|isolate)[\s_-]+"
                             r"(?:code|id|number|label|index|identifier)\b", meaning, re.I))


def _confirm(name, role, decision, spec, predictor):
    reasons = []
    if not isinstance(spec, dict):
        spec = {}
    meaning = spec.get("meaning")
    declared = spec.get("role")
    if spec.get("confirmed") is not True or not _label(meaning):
        reasons.append("explicit confirmation and column meaning are required")
    if declared != role:
        reasons.append("expected role " + role)
    if decision["missing_count"] or decision["invalid_count"]:
        reasons.append("missing, censored or malformed input")
    if role == "quantitative":
        if decision["numeric_count"] != decision["count"]:
            reasons.append("every observation must be a finite measurement")
        if _identifier(name, meaning if _label(meaning) else ""):
            reasons.append("identifier or category codes cannot be quantitative")
        if predictor and decision["ambiguous_integer"] and not _label(spec.get("numeric_basis")):
            reasons.append("supply numeric_basis for this low-cardinality integer predictor")
    decision.update(decision="blocked" if reasons else "confirmed", required_role=role,
                    declared_role=declared if _label(declared) else None,
                    meaning=meaning if _label(meaning) else None,
                    numeric_basis=spec.get("numeric_basis") if _label(spec.get("numeric_basis")) else None,
                    reasons=reasons)
    return [name + " — " + why for why in reasons]


def _validate_groups(design, tokens, issues):
    levels = design.get("levels")
    if (not isinstance(levels, list) or not all(map(_label, levels)) or
            len(levels) < 2 or len(levels) != len(set(levels))):
        issues.append("Declare at least two distinct group labels as ordered strings")
        return
    if set(levels) != set(tokens[design["group"]]):
        issues.append("Observed group values differ from the declared levels")
    if design["mode"] == "binary":
        event = design.get("event")
        outcomes = set(tokens[design["outcome"]])
        if len(levels) != 2 or len(outcomes) != 2 or not _label(event) or event not in outcomes:
            issues.append("Binary inference needs two groups, two observed outcomes and a named event")


def _raw_audit(fields, design, roles, labels, issues, key, checked):
    """Inspect unmodified cells and row identity before any model arrays are formed."""
    books = {name: [] for name in ("missing", "duplicates", "outliers", "mismatches")}
    n = len(next(iter(fields.values())))
    known_keys = {}
    if key is not None and (not _label(key) or key not in fields):
        issues.append("The declared record_key is absent or invalid")
        books["mismatches"].append(dict(reason="missing_record_key", column=key))
        key = None
    for name in roles:
        if name not in fields:
            books["mismatches"].append(dict(column=name, reason="missing_column"))
    for index in range(n):
        row = index + 1
        ident = (labels[key][index],) if key else tuple(labels[c][index] for c in fields)
        previous = known_keys.setdefault(ident, row)
        if previous != row:
            books["duplicates"].append(dict(row=row, first_row=previous, key=key,
                                             reason="repeated_key" if key else "same_raw_fields"))
        for name, values in fields.items():
            token = labels[name][index]
            if values[index] is None or token.strip().casefold() in _MISSING:
                books["missing"].append(dict(row=row, column=name, raw=token, selected=name in roles))
                continue
            why = None
            if isinstance(values[index], bytes) or not _label(token):
                why = "invalid_text"
            elif roles.get(name) == "quantitative" and _number(token) is None:
                why = "not_numeric"
            elif roles.get(name) == "category" and isinstance(design.get("levels"), list):
                if token not in design["levels"]:
                    why = "unknown_level"
            if why:
                books["mismatches"].append(dict(row=row, column=name, raw=token, reason=why))
    if key and (books["duplicates"] or any(e.get("column") == key
                                           for e in books["missing"] + books["mismatches"])):
        issues.append("Resolve missing or repeated record keys before inference")
    group = design.get("group")
    if isinstance(group, str) and group in fields and isinstance(design.get("levels"), list):
        for value in design["levels"]:
            if value not in labels[group]:
                books["mismatches"].append(dict(column=group, raw=value, reason="unused_level"))
    for name in roles:
        if name not in fields or roles[name] != "quantitative" or name not in checked:
            continue
        cohorts = {}
        for row, token in enumerate(labels[name], 1):
            value = _number(token)
            if value is None or token.casefold() in _MISSING:
                continue
            level = labels[group][row - 1] if isinstance(group, str) and group in fields else None
            cohorts.setdefault(level, []).append((row, value))
        for level, entries in cohorts.items():
            if len(entries) < 4:
                continue
            q1, _, q3 = statistics.quantiles([v for _, v in entries], n=4, method="inclusive")
            spread = 1.5 * (q3 - q1)
            for row, value in entries:
                if value < q1 - spread or value > q3 + spread:
                    books["outliers"].append(dict(row=row, column=name, group=level,
                                                   raw=labels[name][row - 1], reason="outside_1.5_iqr"))
    return books


def raw_summary(data):
    """Return descriptive facts even if the declared model cannot be fitted."""
    if "table" in data:
        return {"event_counts": data["table"]}
    if "groups" in data:
        vectors = list(data["groups"].items())
    else:
        vectors = [("Outcome", data["outcome"]), *data["predictors"].items()]
    return {"vectors": [{"name": name, "n": len(series), "mean": statistics.mean(series),
                         "median": statistics.median(series),
                         "sd": statistics.stdev(series) if len(series) > 1 else None,
                         "zero_variance": min(series) == max(series)}
                        for name, series in vectors]}


def _descriptive_report(summary, issue):
    lines = ["# Descriptive review", "", "The prespecified analysis could not be completed.", "",
             label(issue), ""]
    if "vectors" in summary:
        lines += ["| Field or group | N | Mean | Median | Sample SD |",
                  "|---|---:|---:|---:|---:|"]
        for row in summary["vectors"]:
            lines.append("| " + " | ".join((label(row["name"]), str(row["n"]), fmt(row["mean"]),
                                             fmt(row["median"]), fmt(row["sd"]))) + " |")
        if any(row["zero_variance"] for row in summary["vectors"]):
            lines.extend(["", "At least one series has zero variance. No unsupported effect estimate is reported."])
    else:
        for i, (events, others) in enumerate(summary["event_counts"], 1):
            lines.append(f"Group {i} contains {events} events among {events + others} observations.")
    lines.append("\nNo causal conclusion follows from these observations.")
    return "\n".join(lines) + "\n"


def screen(job, incoming):
    """Profile original fields and release data only after all semantic checks pass."""
    headers, rows = plan_tools.input_table(job, incoming)
    if isinstance(job.get("design"), dict):
        job = plan_tools.dataset_job(job, job["design"])
    path = attachment(incoming.resolve(), job.get("source") or job.get("csv") or job.get("database"))
    if not all(map(_label, headers)):
        raise ValueError("Supply unique nonempty raw column names")
    fields = {key: [row[key] for row in rows] for key in headers}
    n = len(rows)
    issues, columns, tokens, values = [], {}, {}, {}
    for name, raw in fields.items():
        columns[name], tokens[name], values[name] = _inventory(raw)
    design = job.get("design")
    if not isinstance(design, dict):
        design = {}
    mode = design.get("mode")
    profile = dict(mode=mode if _label(mode) else None, n=n, columns=columns, issues=issues,
                   source_type="csv" if path.suffix.lower() in (".csv", ".tsv") else "sqlite", confirmed=False)
    if not n:
        issues.append("No observations to confirm")
    roles = _roles(design, issues)
    declarations = job.get("semantics")
    if not isinstance(declarations, dict):
        declarations = {}
    declarations = dict(declarations)
    for name, code in plan_tools.role_names(job.get("column_roles", {})).items():
        role = {"numeric": "quantitative", "categorical_coded": "category", "identifier": "identifier"}.get(code)
        ensure(role, "Use a supported column role")
        if role == "category" and roles.get(name) == "binary":
            role = "binary"
        if name in declarations:
            ensure(declarations[name].get("role") == role, "Conflicting role declarations for " + name)
        else:
            declarations[name] = dict(role=role, meaning=name, confirmed=True,
                                      numeric_basis="Declared numeric in column_roles" if code == "numeric" else None)
    for name, role in roles.items():
        if name not in columns:
            issues.append("No source column named " + name)
            continue
        predictor = mode == "regression" and name != design["outcome"]
        issues.extend(_confirm(name, role, columns[name], declarations.get(name), predictor))
    profile["unit"] = "unit unspecified"
    conflicted = set()
    for name, role in roles.items():
        if role != "quantitative" or name not in fields:
            continue
        endpoint = name == design.get("outcome")
        units = plan_tools.column_units(rows, headers, job, name, design if endpoint else None)
        if endpoint and units:
            profile["unit"] = ", ".join(sorted(units))
        if len(units) > 1:
            conflicted.add(name)
            issues.append(f"Mixed units in {name} [{', '.join(sorted(units))}]. "
                          "Harmonize units according to the data dictionary before analysis.")
            columns[name]["decision"] = "blocked"
    checked = {key: role for key, role in roles.items()
               if role != "quantitative" or
               (columns.get(key, {}).get("declared_role") == "quantitative"
                and declarations.get(key, {}).get("confirmed") is True
                and columns[key]["meaning"] and not _identifier(key, columns[key]["meaning"]))}
    for name in conflicted:
        checked.pop(name, None)
    profile["audits"] = _raw_audit(fields, design, roles, tokens, issues, job.get("record_key"), checked)
    if not issues and mode in ("groups", "binary"):
        _validate_groups(design, tokens, issues)
    if issues:
        return profile, None
    profile["confirmed"] = True
    outcome = design["outcome"]
    if mode == "regression":
        data = dict(predictors={x: values[x] for x in design["predictors"]}, outcome=values[outcome])
    else:
        labels = tokens[design["group"]]
        levels = design["levels"]
        if mode == "groups":
            groups = {label: [] for label in levels}
            for label, value in zip(labels, values[outcome]):
                groups[label].append(value)
            data = dict(groups=groups)
        else:
            counts = {label: [0, 0] for label in levels}
            for label, result in zip(labels, tokens[outcome]):
                counts[label][int(result != design["event"])] += 1
            data = dict(table=list(counts.values()))
    return profile, data


DARK = "#193446"
BLUE = "#0072B2"
RUST = "#B04A18"
GRID = "#D7E1E6"
NS = "{http://www.w3.org/2000/svg}"


def _plots(axes, design, data, result):
    left, right = axes
    mode = design["mode"]
    if mode == "regression":
        fitted, residuals = result["fitted"], result["residuals"]
        left.axhline(0, color=DARK, linewidth=0.9)
        left.scatter(fitted, residuals, s=28, facecolors=BLUE, edgecolors=DARK, linewidths=0.5)
        left.set(title="Residual pattern", xlabel="Fitted value", ylabel="Residual")
        points = range(1, len(fitted) + 1)
        right.vlines(points, 0, result["cooks_d"], color=RUST, linewidth=1.1)
        right.scatter(points, result["cooks_d"], s=18, color=RUST, marker="D")
        right.axhline(4 / len(fitted), linestyle="--", color=DARK)
        ticks = sorted({1 + round(i * (len(fitted) - 1) / 5) for i in range(6)})
        right.set_xticks(ticks)
        right.set(title="Observation influence", xlabel="Source row (dashed line at 4 / N)",
                  ylabel="Cook’s D", ylim=(0, None))
        return len(fitted) * 2
    if mode == "binary":
        table = data["table"]
        sizes = [sum(row) for row in table]
        y = [1, 0]
        for i, ((events, other), height) in enumerate(zip(table, y)):
            rate = events / sizes[i]
            left.barh(height, rate, height=0.48, color=BLUE, edgecolor=DARK)
            left.barh(height, 1 - rate, height=0.48, left=rate, color="#E3EDF1",
                      edgecolor=DARK, hatch="//")
            left.text(1.04, height, f"{events}/{events + other}", va="center", color=DARK)
        left.set_yticks(y)
        left.set_yticklabels(design["levels"])
        left.set(title="Event fractions", xlim=(0, 1.45), xlabel="Event share (solid fill)")
        left.set_xticks([0, 0.25, 0.5, 0.75, 1])
        lo, hi = result["risk_difference_ci"]
        right.axvline(0, linewidth=1, linestyle="--", color=DARK)
        right.hlines(0, lo, hi, color=RUST, linewidth=3)
        right.plot([lo, hi], [0, 0], linestyle="none", marker="|", markersize=12, color=RUST)
        right.plot(result["risk_difference"], 0, marker="D", color=DARK)
        right.set(title="Risk difference and interval", xlabel="First group minus second group",
                  xlim=(-1.05, 1.05), ylim=(-1, 1), yticks=[])
        return 3
    residuals = []
    for i, values in enumerate(data["groups"].values()):
        mean = statistics.mean(values)
        residuals.extend(v - mean for v in values)
        xs = [i + ((k * 7) % 13 - 6) * 0.022 for k in range(len(values))]
        left.scatter(xs, values, s=23, facecolor=BLUE, edgecolor="white", linewidths=0.4)
        left.hlines(mean, i - 0.25, i + 0.25, color=RUST, linewidth=2.7)
    left.set_xticks(range(len(data["groups"])))
    left.set_xticklabels(list(data["groups"]))
    left.set(title="Observations and group means", xlabel="Group", ylabel=design["outcome"])
    n = len(residuals)
    normal = statistics.NormalDist()
    quantiles = [normal.inv_cdf((k + 0.5) / n) for k in range(n)]
    spread = statistics.stdev(residuals)
    right.plot(quantiles, [x * spread for x in quantiles], color=RUST, linewidth=1.2)
    right.scatter(quantiles, sorted(residuals), color=BLUE, s=19)
    right.set(title="Normal quantile check", xlabel="Theoretical quantile", ylabel="Centered observation")
    return 2 * n


def _measure(fig, axes, canvas):
    canvas.draw()
    renderer = canvas.get_renderer()
    width, height = canvas.get_width_height()
    labels = []
    issues = []
    for axis in axes:
        texts = [axis.title, axis.xaxis.label, axis.yaxis.label, *axis.texts]
        for direction in (axis.xaxis, axis.yaxis):
            texts.append(direction.get_offset_text())
            start, stop = sorted(direction.get_view_interval())
            texts.extend(t.label1 for t in direction.get_major_ticks() if start <= t.get_loc() <= stop)
        for text in texts:
            if not text.get_visible() or not text.get_text():
                continue
            bounds = text.get_window_extent(renderer)
            name = text.get_text()
            if min(bounds.x0, bounds.y0, width - bounds.x1, height - bounds.y1) < 1:
                issues.append("Outside figure: " + name)
            if any(bounds.overlaps(box) for _, box in labels):
                issues.append("Overlapping label: " + name)
            labels.append((name, bounds))
    return len(labels), issues


def _pixel_review(canvas):
    """Read the RGBA frame and inspect its outer margin for clipped ink."""
    width, height = canvas.get_width_height()
    rgba = bytes(canvas.buffer_rgba())
    blank = b"\xff" * (width * 4)
    ink_rows = sum(rgba[y * width * 4:(y + 1) * width * 4] != blank for y in range(height))
    border = 0
    for y in range(height):
        line = rgba[y * width * 4:(y + 1) * width * 4]
        if y in (0, height - 1):
            border += int(line != blank)
        else:
            border += int(line[:4] != blank[:4]) + int(line[-4:] != blank[:4])
    return dict(width=width, height=height, ink_rows=ink_rows, border_marks=border)


def _attempt(design, data, result, wide):
    try:
        from matplotlib import rc_context, rcParams, font_manager
        from matplotlib.figure import Figure
        from matplotlib.backends.backend_agg import FigureCanvasAgg
    except ImportError as exc:
        raise ImportError("Matplotlib is required to inspect statistical diagnostics") from exc
    import io
    installed = {font.name for font in font_manager.fontManager.ttflist}
    chinese = next((name for name in ("Microsoft YaHei", "SimHei", "Noto Sans CJK SC",
                                       "Source Han Sans SC", "WenQuanYi Zen Hei") if name in installed), None)
    family = ["DejaVu Sans", chinese] if chinese else ["DejaVu Sans"]
    theme = {"font.family": family, "font.size": 9.5, "text.color": DARK,
             "axes.labelcolor": DARK, "axes.edgecolor": DARK, "xtick.color": DARK, "ytick.color": DARK,
             "axes.spines.right": False, "axes.spines.top": False, "axes.titlelocation": "left",
             "axes.titleweight": "bold", "axes.titlepad": 15, "svg.fonttype": "none",
             "svg.hashsalt": "residual-review", "text.usetex": False, "path.simplify": False}
    if "text.parse_math" in rcParams:
        theme["text.parse_math"] = False
    with rc_context(theme), warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", UserWarning)
        fig = Figure(figsize=(14.0, 5.6) if wide else (10.8, 4.65), dpi=120)
        canvas = FigureCanvasAgg(fig)
        axes = fig.subplots(1, 2)
        fig.subplots_adjust(left=0.16 if wide else 0.10, right=0.965, top=0.83,
                            bottom=0.32 if wide else 0.19, wspace=0.38)
        for axis in axes:
            axis.set_axisbelow(True)
            axis.grid(axis="y", color=GRID, linewidth=0.7)
            axis.tick_params(pad=5)
        marks = _plots(axes, design, data, result)
        if wide and design["mode"] == "groups":
            for t in axes[0].get_xticklabels():
                t.set_rotation(35)
                t.set_ha("right")
        labels, issues = _measure(fig, axes, canvas)
        raster = _pixel_review(canvas)
        if not raster["ink_rows"] or raster["border_marks"]:
            issues.append("Rendered ink is missing or reaches the outer frame")
        buffer = io.BytesIO()
        fig.savefig(buffer, format="svg", metadata={"Date": None})
        fig.clear()
        issues.extend(str(w.message) for w in caught if "Glyph " in str(w.message))
        raw = buffer.getvalue()
    evidence = probe(raw)
    evidence['raster'] = raster
    evidence.update(issues=list(dict.fromkeys(issues)), expanded=wide, marks=marks, measured_labels=labels)
    return raw, evidence


def probe(raw):
    root = ET.fromstring(raw)
    box = [float(v) for v in root.get("viewBox", "").split()]
    paths = len(list(root.iter(NS + "path")))
    labels = [node.text for node in root.iter(NS + "text")]
    if (root.tag != NS + "svg" or len(box) != 4 or not all(math.isfinite(x) for x in box)
            or min(box[2:]) <= 0 or not labels or not paths):
        raise ValueError("Diagnostic vector lacks a valid frame, marks or labels")
    return dict(view_box=box, path_count=paths, text_count=len(labels))


def illustrate(design, data, result, path):
    raw, first = _attempt(design, data, result, False)
    trials = [first]
    selected = 0
    if first["issues"]:
        alternate, retry = _attempt(design, data, result, True)
        trials.append(retry)
        if len(retry["issues"]) < len(first["issues"]):
            raw, selected = alternate, 1
    path.write_bytes(raw)
    saved = probe(path.read_bytes())
    if not all(saved[k] == trials[selected][k] for k in saved):
        raise ValueError("SVG structure changed on export")
    return dict(chosen=selected, attempts=trials, issues=trials[selected]["issues"])


METHODS = {
    "groups": ["Shapiro-Wilk", "Brown-Forsythe", "Welch t and Mann-Whitney U for two groups",
               "ANOVA and Kruskal-Wallis for three or more groups", "eta squared",
               "All pairwise Welch contrasts, Hedges g, Holm inversion and Bonferroni intervals"],
    "binary": ["Fisher exact", "Sample odds ratio and exact conditional limits",
               "Risk difference with Newcombe score limits"],
    "regression": ["OLS with intercept and HC3 covariance", "Residual normality",
                   "Koenker studentized Breusch-Pagan", "Cook's D", "RESET-2"]
}


def predeclare(job):
    design = job.get("design")
    ensure(isinstance(design, dict) and design.get("mode") in METHODS, "Choose a study design")
    mode = design["mode"]
    options = {"groups": {"levels", "group"}, "binary": {"levels", "group", "event"},
               "regression": {"predictors"}}
    extra = set(design) - options[mode] - {"mode", "outcome", "independent", "alpha", "dataset",
                                           "dataset_id", "column_roles", "cleaning", "unit", "units", "unit_column"}
    ensure(not extra, "Unsupported analysis options: " + ", ".join(sorted(extra)))
    ensure(design.get("independent") is True, "Confirm independent observations before inference")
    alpha = design.get("alpha")
    ensure(type(alpha) in (int, float) and 0 < alpha < 1, "Prespecify an alpha between zero and one")
    ensure(not any(key in job for key in ("methods", "method", "alpha", "alternative", "select_by_p")),
           "Use only the predeclared two-sided design and its fixed methods")
    return {"design": design, "methods": METHODS[mode], "alternatives": "two-sided contrasts",
            "selection": "All declared tests are reported irrespective of their p-values"}


def execute_design(plan, data, audit=None):
    design = plan["design"]
    mode, alpha = design["mode"], design["alpha"]
    if mode == "groups":
        return compare(data["groups"], alpha)
    if mode == "binary":
        return binary(data["table"], alpha)
    if len(data["outcome"]) > 50 and audit is not None:
        return fit(data["predictors"], data["outcome"], alpha, coefficient_audit=audit)
    return fit(data["predictors"], data["outcome"], alpha)


def label(value):
    return "".join(f"&#{ord(c)};" if c in "*_[]|\\\x60" else c for c in html.escape(str(value)))


def fmt(number):
    if number is None:
        return "unavailable"
    return format(number, ".6g")


def interval(bounds):
    return "[" + ", ".join(fmt(x) for x in bounds) + "]"


def finding(test, alpha):
    if test["p"] is None:
        return test["method"] + " could not be evaluated. " + test["reason"] + "."
    state = "Review this assumption." if test["p"] <= alpha else "The check did not flag a departure."
    return f'{test["method"]} p = {fmt(test["p"])}. {state}'


def interpret(design, result, n, plotted):
    mode, alpha = design["mode"], design["alpha"]
    lines = ["# Statistical review of " + label(design["outcome"]), "",
             f"N = {n}. Prespecified α = {fmt(alpha)}. Interval confidence level = {fmt(100*(1-alpha))}%.",
             "The analysis assumes independent observations. These estimates describe associations. "
             "They do not establish causation.", ""]
    if mode == "groups":
        lines += ["## Group estimates", "", "| Group | N | Mean | Mean CI | Median | Sample SD |",
                  "|---|---:|---:|---:|---:|---:|"]
        for name, row in result["summaries"].items():
            limits = interval(row["mean_ci"]) if row["mean_ci"] else "Undefined for zero variance"
            lines.append(f'| {label(name)} | {row["n"]} | {fmt(row["mean"])} | {limits} | '
                         f'{fmt(row["median"])} | {fmt(math.sqrt(row["variance"]))} |')
        lines += ["", "## Distribution checks", ""]
        for name, summary in result["summaries"].items():
            lines.append(f'- {label(name)} has n = {summary["n"]}, mean = {fmt(summary["mean"])} '
                         f'and median = {fmt(summary["median"])}. '
                         + finding(result["assumptions"]["shapiro"][name], alpha))
        lines += ["", finding(result["assumptions"]["brown_forsythe"], alpha),
                  "A diagnostic flag warrants caution. Both prespecified analyses are retained.", ""]
        if result["diagnostic_route"] == "rank_first":
            lines.append("A check flagged a departure or lacked information. Review the rank analysis first.")
            order = ("rank_test", "parametric")
        else:
            lines.append("The screens did not flag departures. The mean comparison is shown first.")
            order = ("parametric", "rank_test")
        lines.append("")
        for key in order:
            test = result[key]
            lines.append(f'- {test["method"]} statistic = {fmt(test["statistic"])}, p = {fmt(test["p"])}.')
        lines += ["", f'Group membership accounts for η² = {fmt(result["eta_squared"])} of observed variation.',
                  "The fixed-group noncentral F interval for η² is " + interval(result["eta_squared_ci"]) + ".",
                  "Rank tests compare distributions. They need additional shape assumptions for a location interpretation.",
                  "", "## Pairwise differences", "",
                  "Differences use the first group minus the second. Holm intervals invert the step-down tests "
                  "with the remaining nulls fixed at zero. Bonferroni intervals provide simultaneous coverage.", ""]
        for pair in result["pairs"]:
            decision = "meets" if pair["holm_reject"] else "does not meet"
            lines.append(f'- {label(pair["a"])} versus {label(pair["b"])} has difference '
                         f'{fmt(pair["difference"])}, Hedges’ g = {fmt(pair["hedges_g"])}, '
                         f'approximate g interval {interval(pair["hedges_g_ci"])}, '
                         f'Holm p = {fmt(pair["holm_p"])}. The contrast {decision} the prespecified threshold. '
                         f'Holm interval {interval(pair["holm_ci"])}. Simultaneous interval {interval(pair["ci"])}.')
    elif mode == "binary":
        a, b = map(label, design["levels"])
        odds = fmt(result["odds_ratio"]) if result["odds_ratio"] is not None else result["odds_ratio_status"]
        bounds = result["conditional_or_ci"]
        high = "unbounded" if result["upper_or_unbounded"] else fmt(bounds[1])
        lines += ["## Event comparison", "",
                  f'The event is {label(design["event"])}. The first group is {a} and the second is {b}.']
        for name, (yes, no) in zip((a, b), result["table"]):
            lines.append(f"- {name} has {yes} events in {yes + no} observations.")
        lines += ["", f'Two-sided Fisher exact p = {fmt(result["fisher_p"])}. Sample odds ratio = {odds}.',
                  f'Conditional odds ratio = {fmt(result["conditional_odds_ratio"])}. '
                  f'Exact conditional limits [{fmt(bounds[0])}, {high}].',
                  f'Risk difference (first minus second) = {fmt(result["risk_difference"])} '
                  + interval(result["risk_difference_ci"]) + " using Newcombe score limits.",
                  "The exact test conditions on the margins. Sparse cells can leave the odds ratio unbounded."]
    else:
        checks = result["assumptions"]
        rows = ", ".join(str(i) for i in checks["influential_rows"]) or "none"
        lines += ["## Conditional associations", "",
                  f'OLS R² = {fmt(result["r_squared"])}. Slopes are per unit with other predictors held fixed.', ""]
        for row in result["coefficients"]:
            lines.append(f'- {label(row["term"])} estimate = {fmt(row["estimate"])}, HC3 SE = '
                         f'{fmt(row["hc3_se"])}, interval {interval(row["ci"])}, p = {fmt(row["p"])}.')
        lines += ["", "## Model checks", "", finding(checks["normality"], alpha),
                  finding(checks["heteroskedasticity"], alpha),
                  f'RESET-2 F = {fmt(result["reset2"]["f"])}, p = {fmt(result["reset2"]["p"])}.',
                  f'Rows above the Cook’s D screen of {fmt(checks["cooks_threshold"])} '
                  f'are {rows}. No observations were deleted.' ,
                  "HC3 addresses uncertainty under unequal variance. Check the residual plot for curvature."]
    lines += ["", "A large p-value does not demonstrate equivalence.", ""]
    if plotted:
        lines.append("![Diagnostic plots](diagnostics.svg)")
    return "\n".join(lines).rstrip() + "\n"


def study(job, incoming, work, stage):
    facts, issues = _study(job, incoming, work, stage)
    if (stage / "report.md").is_file():
        study_report.render(job, incoming, stage, facts)
    return facts, issues


def _study(job, incoming, work, stage):
    if plan_tools.exploratory(job):
        return plan_tools.screen_all(job, incoming, stage), []
    if plan_tools.extended(job):
        facts = plan_tools.estimates(job, incoming, stage, "test_contrasts.py")
        facts.update(verification="recalculation.json", mode="prespecified")
        publish(stage / "inference.json", facts["analyses"])
        publish(stage / "recalculation.json", {"verified": list(facts["analyses"])})
        return facts, []
    profile, data = screen(job, incoming)
    publish(stage / "column_review.json", profile)
    facts = dict(gate="column_review.json", n=profile["n"], confirmed=profile["confirmed"], unit=profile["unit"])
    for name, entries in profile["audits"].items():
        facts[name] = name + ".json"
        publish(stage / facts[name], entries)
    if data is None:
        return facts, profile["issues"].copy()
    summary = raw_summary(data)
    publish(stage / "descriptive.json", summary)
    facts["descriptive"] = "descriptive.json"
    try:
        plan = predeclare(job)
        publish(stage / "analysis_plan.json", plan)
        facts.update(plan="analysis_plan.json", mode=profile["mode"])
        design = plan["design"]
        audit = {}
        results = execute_design(plan, data, audit)
        publish(stage / "inference.json", results)
        saved = parse(stage / "inference.json")
        verified = recompute(job, incoming, stage)
    except (ImportError, ArithmeticError, ValueError) as exc:
        (stage / "inference.json").unlink(missing_ok=True)
        facts.update(report="report.md", interpretation="interpretation.md", limitation=str(exc))
        text = _descriptive_report(summary, facts["limitation"])
        publish(stage / "interpretation.md", text)
        publish(stage / "report.md", text)
        return facts, [str(exc)]
    audit.update(verified=verified, sha256=hashed(stage / "inference.json"))
    publish(stage / "recalculation.json", audit)
    facts.update(analysis="inference.json", findings=saved, verification="recalculation.json",
                 report="interpretation.md", visual="geometry.json")
    try:
        geometry = illustrate(design, data, results, stage / "diagnostics.svg")
        facts["diagnostics"] = "diagnostics.svg"
        geometry["sha256"] = hashed(stage / "diagnostics.svg")
    except (ImportError, ValueError) as exc:
        (stage / "diagnostics.svg").unlink(missing_ok=True)
        geometry = {"issues": [str(exc)], "attempts": []}
    publish(stage / "geometry.json", geometry)
    rendered = interpret(design, saved, profile["n"], "diagnostics" in facts)
    publish(stage / "interpretation.md", plan_tools.report_links(job, rendered))
    sensitivity = plan_tools.duplicate_refit(job, incoming, profile)
    if sensitivity:
        publish(stage / "duplicate_sensitivity.json", sensitivity)
        facts["duplicate_sensitivity"] = sensitivity
    publish(stage / "report.md", plan_tools.study_report(design, saved, profile["n"],
            (stage / "interpretation.md").read_text(encoding="utf-8"), sensitivity))
    plan_tools.replay(stage, "test_contrasts.py", job)
    facts.update(plan_tools.legacy_fields(saved, design["mode"]))
    facts.update(report="report.md", interpretation="interpretation.md", sample_size=profile["n"],
                 warnings=geometry["issues"].copy(), reproduce="reproduce.py")
    if sensitivity and "reason" in sensitivity:
        facts["warnings"].append(sensitivity["reason"])
    fields, paths = plan_tools.contract_parts(job.get("output_contract", {}))
    required = "diagnostics.svg" in paths or "diagnostics" in fields
    return facts, geometry["issues"].copy() if required else []


def verify(job, incoming, stage):
    verified = _verify(job, incoming, stage)
    if (stage / "report.md").is_file() or (stage / "analysis_evidence.json").exists():
        verify_canonical(job, incoming, stage)
    return verified


def _verify(job, incoming, stage):
    if plan_tools.exploratory(job):
        return plan_tools.check_profile(job, incoming, stage)
    if plan_tools.extended(job):
        record = plan_tools.check_outputs(job, incoming, stage)
        ensure(parse(stage / "inference.json") == parse(stage / "analyses.json"), "Inference copy changed")
        ensure(parse(stage / "recalculation.json") == {"verified": record["verified"]}, "Coverage changed")
        return record["verified"]
    final = parse(stage / "result.json")
    profile, data = screen(job, incoming)
    ensure(profile == parse(stage / "column_review.json"), "Column confirmation changed")
    for name, entries in profile["audits"].items():
        ensure(parse(stage / (name + ".json")) == entries, "Raw audit changed: " + name)
    if data is not None:
        ensure(parse(stage / "descriptive.json") == raw_summary(data), "Descriptive summary changed")
    if not (stage / "inference.json").exists():
        ensure(final["status"] == "partial" and not (stage / "diagnostics.svg").exists(),
               "No estimates may pass an incomplete analysis")
        if data is not None:
            saved = parse(stage / "analysis_evidence.json")
            limitation = saved["facts"]["limitation"]
            ensure(saved["issues"] == [limitation], "Descriptive limitation changed")
            base = _descriptive_report(raw_summary(data), limitation)
            ensure((stage / "interpretation.md").read_bytes() == base.encode(), "Descriptive report changed")
            facts = dict(n=profile["n"], limitation=limitation, unit=profile["unit"], report="report.md")
            study_report.render(job, incoming, stage, facts, base)
            plan_tools.verify_fields(job, facts, final, stage)
        return
    ensure(data is not None, "No inference is allowed before semantic confirmation")
    plan = predeclare(job)
    ensure(parse(stage / "analysis_plan.json") == plan, "The prespecified analysis changed")
    saved = parse(stage / "inference.json")
    audit = parse(stage / "recalculation.json")
    ensure(audit["verified"] and audit["sha256"] == hashed(stage / "inference.json"), "Estimates changed")
    if profile["mode"] == "regression" and profile["n"] > 50:
        ensure(isinstance(audit.get("coefficients"), list), "Missing coefficient audit")
        verify_fit(data["predictors"], data["outcome"], plan["design"]["alpha"], saved,
                   coefficient_audit=audit["coefficients"])
    expected_findings = receipt_facts(job, {"mode": profile["mode"], "findings": saved}, stage)["findings"]
    for field in [k for k in final if job.get("result_keys", {}).get(k, k) == "findings"]:
        ensure(final[field] == expected_findings, "Published estimates differ from the verified results")
    geometry = parse(stage / "geometry.json")
    plotted = (stage / "diagnostics.svg").exists()
    if plotted:
        path = stage / "diagnostics.svg"
        ensure(hashed(path) == geometry["sha256"], "Diagnostic SVG changed")
        probe(path.read_bytes())
    else:
        ensure(geometry["issues"], "Missing diagnostic evidence")
    expected = plan_tools.report_links(job, interpret(plan["design"], saved, profile["n"], plotted))
    ensure((stage / "interpretation.md").read_bytes() == expected.encode("utf-8"), "Interpretation changed")
    refit = plan_tools.duplicate_refit(job, incoming, profile)
    if refit:
        ensure(parse(stage / "duplicate_sensitivity.json") == refit, "Duplicate refit changed")
    rebuilt = plan_tools.study_report(plan["design"], saved, profile["n"], expected, refit)

    facts = plan_tools.legacy_fields(saved, plan["design"]["mode"])
    facts.update(n=profile["n"], sample_size=profile["n"], findings=saved, unit=profile["unit"], report="report.md",
                 analysis="inference.json", verification="recalculation.json", reproduce="reproduce.py")
    if refit:
        facts["duplicate_sensitivity"] = refit
    facts.update(visual="geometry.json", warnings=geometry["issues"].copy())
    if plotted:
        facts["diagnostics"] = "diagnostics.svg"
    if refit and "reason" in refit:
        facts["warnings"].append(refit["reason"])
    study_report.render(job, incoming, stage, facts, rebuilt)
    plan_tools.verify_fields(job, facts, final, stage)


def study_starter(case, tables, issues):
    """Preserve the supplied study and suggest only a descriptive first pass for new plans."""
    keys = ("source", "table", "sql", "csv", "database", "sql_queries", "base", "joins", "reconcile",
            "columns", "record_key", "member_key", "derive", "design", "semantics", "analyses", "result_keys",
            "analysis_plan", "plan", "column_roles", "cleaning", "datasets", "alpha", "units",
            "primary_analysis", "primary_question", "file_bindings", "title", "study_context",
            "conclusions", "practical_threshold")
    draft = {key: case[key] for key in keys if key in case}
    choices = [t for t in tables.values() if t.get("source") and t["n"]]
    if case.get("source") or case.get("csv") or case.get("database"):
        source = case.get("source") or case.get("csv") or case.get("database")
        choices = [t for t in choices if t["source"] == source and
                   ("table" not in case or t.get("table") == case["table"])]
        if not choices:
            issues.append("Check the selected source or table against the inventory.")
    if not choices:
        draft.setdefault("source", "")
        return draft
    if len(choices) > 1 and not case.get("sql"):
        issues.append("Confirm the source and table selected in the draft.")
    selected = choices[0]
    if case.get("datasets") and (case.get("design") or plan_tools.extended(case)):
        return draft
    if not any(key in draft for key in ("csv", "database", "sql_queries")):
        draft.setdefault("source", selected["source"])
    if "table" in selected and not case.get("sql"):
        draft.setdefault("table", selected["table"])
    if plan_tools.exploratory(case):
        issues.append("Review the variable roles and choose the study question before inference.")
        fields = tables.get("selected_query", tables.get("derived", selected))["columns"]
        candidates = [name for name, c in fields.items()
                      if c["type"] in ("numeric", "integer") and not c["categorical_candidate"]
                      and not _identifier(name, name) and name != case.get("record_key")]
        if candidates:
            draft["analyses"] = [dict(analysis_id="overview", method="describe", outcome=candidates[0])]
        elif "semantics" not in draft:
            draft["semantics"] = {name: dict(role="category" if c["categorical_candidate"] else "",
                                             meaning=name, confirmed=False) for name, c in fields.items()}
    return draft


def input_digest(review):
    clean = plan_tools.clean
    lines = ["# Study intake", "", "## Output contract", ""]
    for title, key in (("Required result fields", "required_fields"), ("Required files", "required_files")):
        names = ", ".join(clean(s) for s in review[key]) or "none declared"
        lines.append(f"- {title} — {names}")
    lines += ["", "## Source tables", "", "Counts refer to source rows. A code candidate is an integer "
              "column with at most ten distinct observed values. Confirm its meaning before numerical use.",
              "Invalid counts flag malformed entries or failed conversions in declared or predominantly numeric columns."]
    for key, table in review["tables"].items():
        lines += ["", "### " + clean(key), "", f'Rows — {table["n"]}', "",
                  "| Column | Type | Distinct | Missing | Invalid | Integer code candidate |",
                  "|---|---|---:|---:|---:|---|"]
        for name, c in table["columns"].items():
            code = "yes" if c["categorical_candidate"] else "no"
            lines.append(f'| {clean(name)} | {c["type"]} | {c["distinct"]} | {c["missing"]} | {c["invalid"]} | {code} |')
    lines += ["", "## Review items", ""]
    lines += ["- " + clean(item) for item in review["issues"]] or ["No outstanding intake issues."]
    return "\n".join(lines)


def inspect_input(directory, bench):
    """Scan all available tables independently of the selected design, without fitting a model."""
    issues = []
    case = {}
    try:
        raw = parse(attachment(directory, "case.json"))
        ensure(isinstance(raw, dict), "Expected a JSON object")
        json.dumps(raw, allow_nan=False)
        case = raw
    except (OSError, ValueError) as exc:
        issues.append("case.json — " + str(exc))
    contract = case.get("output_contract", {})
    fields = sorted(plan_tools.required_keys(contract))
    files = plan_tools.contract_parts(contract)[1]
    review = plan_tools.profile_facts(case, directory, issues)
    draft = study_starter(case, review["tables"], issues)
    try:
        plan_tools.allowed(case)
        if plan_tools.extended(case):
            specs = plan_tools.normalize(case)["analyses"]
            ensure(isinstance(specs, list) and specs, "Specify at least one analysis")
            for spec in specs:
                ensure(isinstance(spec, dict), "Check the declared analysis method")
                settings = plan_tools.dataset_job(plan_tools.normalize(case), spec)
                plan_tools.analysis_spec(spec, settings.get("column_roles", {}))
        elif case.get("design"):
            profile, data = screen(case, directory)
            issues.extend(profile["issues"])
            review = dict(profile, tables=review["tables"], table_count=review["table_count"], row_count=review["row_count"])
            if data is not None:
                predeclare(case)
    except (OSError, ValueError, ArithmeticError, KeyError, AttributeError, TypeError) as exc:
        issues.append(str(exc))
    review.update(ready=not issues, issues=issues, required_fields=fields, required_files=files)
    try:
        ensure(directory != bench and directory not in bench.parents and bench not in directory.parents,
               "Use a work directory separate from the input.")
        bench.mkdir(parents=True, exist_ok=True)
        digest = input_digest(review)
        if sys.flags.no_site:
            # Preserve the two-file interface for isolated, standard-library-only intake.
            digest += "\n\n## Full inventory\n\n```json\n" + json.dumps(review, ensure_ascii=False) + "\n```"
        else:
            publish(bench / "profile_full.json", review)
        publish(bench / "input_digest.md", digest)
        publish(bench / "study.starter.json", draft)
    except (OSError, ValueError) as exc:
        review["ready"] = False
        issues.append("Cannot write inspection files — " + str(exc))
    return review


def profile_summary(review, bench):
    """Bound stdout independently of observation count and example value lengths."""
    brief = {key: review[key] for key in ("ready", "confirmed", "table_count", "row_count", "required_fields",
                                          "required_files", "issues") if key in review}
    brief.update(digest_file=str(bench / "input_digest.md"), starter_file=str(bench / "study.starter.json"))
    if not sys.flags.no_site:
        brief["profile_file"] = str(bench / "profile_full.json")
    tables = brief["tables"] = {}
    for name, table in review["tables"].items():
        columns = table["columns"]
        review_names = [k for k, c in columns.items() if c["categorical_candidate"] or c["invalid"]
                        or c["type"] in ("mixed", "text", "empty")]
        tables[name] = dict(n=table["n"], column_count=len(columns), roles_to_confirm=review_names)
        if sys.flags.no_site:
            tables[name]["columns"] = {k: {a: c[a] for a in ("missing", "invalid", "categorical_candidate")}
                                       for k, c in columns.items()}
    if not sys.flags.no_site:
        def size():
            return len(json.dumps(brief, ensure_ascii=False, separators=(",", ":")).encode())
        if size() > 2100:
            for table in tables.values():
                names = table["roles_to_confirm"]
                table["role_review_count"] = len(names)
                table["roles_to_confirm"] = names[:6]
            for key in ("issues", "required_fields", "required_files"):
                if size() > 2100:
                    brief[key + "_count"] = len(brief[key])
                    brief[key] = [v[:120] for v in brief[key][:4]]
            while size() > 2300 and tables:
                tables.popitem()
            brief["see_full_profile"] = True
    return brief


if __name__ == "__main__":
    if "--profile" in sys.argv or any(arg.startswith("--profile=") for arg in sys.argv[1:]):
        parser = argparse.ArgumentParser(description="Review raw columns without fitting a model.")
        parser.add_argument("--profile", type=Path, required=True)
        parser.add_argument("--bench", type=Path, default=Path("/app/work"))
        args = parser.parse_args()
        try:
            review = inspect_input(args.profile.resolve(), args.bench.resolve())
            brief = profile_summary(review, args.bench.resolve())
            raw = json.dumps(brief, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            sys.stdout.buffer.write((raw + "\n").encode("utf-8"))
        except (OSError, ValueError, ArithmeticError, AttributeError, KeyError, TypeError, IndexError) as exc:
            print(json.dumps(dict(ready=False, issues=[str(exc)])))
        sys.exit(0)
    sys.exit(cli("Confirm raw variables and run a prespecified statistical design.", study, verify))
