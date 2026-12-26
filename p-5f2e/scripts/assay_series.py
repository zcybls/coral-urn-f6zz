import sys; sys.dont_write_bytecode = True

import argparse
from bisect import bisect_right
from contextlib import closing
import csv
import json
import math
from pathlib import Path
import sqlite3
import statistics

import titer_plot_advisor as advisor
from gallery_case import require

try:
    from gallery_case import attachment
except ImportError as exc:
    raise ImportError("Keep gallery_case.py beside assay_series.py") from exc


def text_field(value, role):
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        raise ValueError("Expected nonempty printable text for " + role)
    return value.strip()


def measure(value, coordinate):
    if not isinstance(value, (int, float, str)) or isinstance(value, bool):
        raise ValueError("Missing or nonnumeric " + coordinate)
    try:
        number = float(value)
    except (ValueError, OverflowError) as exc:
        raise ValueError("Invalid number for " + coordinate) from exc
    if not math.isfinite(number):
        raise ValueError("Nonfinite value for " + coordinate)
    return number


def advise(chart):
    """The first listed family and x kind are defaults for the stated question."""
    rules = {
        "compare": (("bar", "dot", "box", "violin", "stacked_bar"), ("category", "nominal", "ordinal"), "Compare means across discrete categories."),
        "trend": (("line",), ("time", "numeric", "continuous", "datetime", "ordered", "ordinal"), "Connect means in increasing coordinate order."),
        "relationship": (("scatter",), ("numeric", "continuous"), "Keep each observed numeric pair separate."),
        "distribution": (("histogram", "box", "violin"), ("numeric", "category", "nominal", "ordinal"), "Compare distributions of the measured variable."),
        "composition": (("stacked_bar",), ("category", "nominal", "ordinal"), "Show additive components of each total."),
        "matrix": (("heatmap",), ("category", "nominal", "ordinal"), "Map the mean of each row and column combination."),
    }
    default = {"bar":"compare", "dot":"compare", "box":"compare", "violin":"compare", "line":"trend",
               "scatter":"relationship", "histogram":"distribution", "heatmap":"matrix", "stacked_bar":"composition"}
    goal = text_field(chart.get("goal", default.get(chart.get("family"))), "goal")
    if chart.get("family") == "heatmap" and goal in ("relationship", "compare"):
        goal = "matrix"
    if goal not in rules:
        raise ValueError("Unknown chart goal " + goal)
    families, kinds, reason = rules[goal]
    family = chart.get("family", families[0])
    if family == "pie":
        raise ValueError("Pie charts cannot establish ordered parts of a validated whole here")
    if family not in families or chart.get("x_kind", kinds[0]) not in kinds:
        raise ValueError("Chart family or coordinate type conflicts with " + goal)
    if "baseline" in chart and measure(chart["baseline"], "baseline") != 0:
        raise ValueError("Only a zero baseline is supported for a fixed origin")
    error = chart.get("error", "none")
    if error not in ("sd", "sem", "ci95", "none"):
        raise ValueError("Choose a defined error measure: sd, sem, ci95 or none")
    if family not in ("bar", "dot", "line") and error != "none":
        raise ValueError("Error bars require means of repeated observations")
    if family != "histogram" and "bins" in chart:
        raise ValueError("Bin counts apply only to distributions")
    return family, reason, error


def records(path, table):
    """Yield the header and rows while the source handle remains open."""
    if path.suffix.lower() in (".csv", ".tsv"):
        if table is not None:
            raise ValueError("A CSV has no SQLite table selector")
        try:
            with path.open("rb") as probe:
                prefix = probe.read(4)
            codec = "utf-16" if prefix.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
            with path.open("r", encoding=codec, newline="") as stream:
                yield from csv.reader(stream, strict=True, delimiter="\t" if path.suffix.lower() == ".tsv" else ",")
        except (csv.Error, UnicodeError) as exc:
            raise ValueError("Invalid UTF-8 CSV content") from exc
        return
    if path.suffix.lower() not in (".db", ".sqlite", ".sqlite3"):
        raise ValueError("Select a CSV or SQLite data source")
    name = text_field(table, "SQLite table")
    for kind in ("-wal", "-journal"):
        sidecar = path.with_name(path.name + kind)
        if sidecar.exists() and sidecar.stat().st_size:
            raise ValueError("Provide a closed, checkpointed SQLite snapshot")
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            row = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
                             (name,)).fetchone()
            if (not row or not row[0] or name.lower().startswith("sqlite_") or
                    not row[0].upper().startswith("CREATE TABLE ")):
                raise ValueError("Choose an existing ordinary SQLite table")
            cursor = db.execute('SELECT * FROM "' + name.replace('"', '""') + '"')
            yield [column[0] for column in cursor.description]
            yield from cursor
    except sqlite3.Error as exc:
        raise ValueError("Cannot read the selected SQLite snapshot") from exc


def shared_edges(groups, bins):
    if type(bins) is not int or not 1 <= bins <= 100:
        raise ValueError("Choose an integer bin count from 1 to 100")
    sample = [y for values in groups.values() for _, y in values]
    low, high = min(sample), max(sample)
    if low == high:
        pad = max(0.5, abs(low) / 100)
        low, high = low - pad, high + pad
    edges = [low + (high - low) * (i / bins) for i in range(bins)] + [high]
    if not all(math.isfinite(a) and a < b and math.isfinite(b)
               for a, b in zip(edges, edges[1:])):
        raise ValueError("Bin edges exceed numeric resolution. Rescale the measurements")
    return edges


def coordinates(values, family, error, edges):
    if family == "histogram":
        counts = [0] * (len(edges) - 1)
        for _, y in values:
            counts[min(bisect_right(edges, y) - 1, len(counts) - 1)] += 1
        return [dict(x=a + (b - a) / 2, y=float(n), n=n, err=None)
                for a, b, n in zip(edges, edges[1:], counts)]
    if family == "scatter":
        return [dict(x=x, y=y, n=1, err=None) for x, y in sorted(values)]
    cells = {}
    for x, y in values:
        cells.setdefault(x, []).append(y)
    if family == "line" and len(cells) < 2:
        raise ValueError("Each trend needs at least two distinct x coordinates")
    points = []
    for x in sorted(cells) if family == "line" else cells:
        n = len(cells[x])
        spread = None
        if error != "none":
            if n < 2:
                raise ValueError("SD and SEM require at least two observations per mean, as do confidence intervals")
            spread = statistics.stdev(cells[x])
            if error in ("sem", "ci95"):
                spread /= math.sqrt(n)
            if error == "ci95":
                try:
                    from scipy.stats import t
                except ImportError as exc:
                    raise ImportError("SciPy is required for a 95% t interval") from exc
                spread *= float(t.isf(0.025, n - 1))
            spread = measure(spread, "error bar")
        average = measure(statistics.mean(cells[x]), "mean")
        points.append(dict(x=x, y=average, n=n, err=spread))
    return points


def dimension(chart, job, multi=False):
    column = chart.get("column", job.get("column", job.get("column_width", "double" if multi else "single")))
    width = chart.get("width_inches", job.get("width_inches"))
    if isinstance(column, (int, float)):
        width, column = column, "double" if column == 7 else "single"
    if width is not None and "column" not in chart and "column" not in job:
        column = "double" if width == 7 else "single"
    require(column in ("single", "double"), "Use single or double column width")
    width = float(width if width is not None else (3.4 if column == "single" else 7.0))
    require((column == "single" and 3.3 <= width <= 3.5) or (column == "double" and width == 7.0),
            "Use 3.3 to 3.5 inches for one column or 7.0 inches for two")
    return width


def panel_data(job, incoming, chart, allow_facets=False):
    family, reason, error = advise(chart)
    matrix = family == "heatmap"
    box = family in ("box", "violin")
    y = text_field(chart.get("value", chart.get("y")) if matrix else chart.get("y"), "y column")
    x = chart.get("x")
    group = chart.get("group")
    if matrix and "value" in chart:
        group = chart.get("y", group)
    if family == "histogram":
        require(x in (None, y), "For a histogram select one measurement in y")
        x = None
    elif box and x is None:
        x, group = group, None
    else:
        x = text_field(x, "x column")
    if family in ("stacked_bar", "heatmap"):
        require(group, "Select a component or row column")
    if group is not None:
        group = text_field(group, "group column")
    path = attachment(incoming.resolve(), job.get("source"))
    header, rows = advisor.table_rows(path, job.get("table"))
    wanted = [k for k in (x, y, group) if k is not None]
    require(len(set(wanted)) == len(wanted) and set(wanted) <= set(header), "Missing or repeated chart columns")
    definitions = advisor.dictionary(job, incoming)
    xmeta = definitions.get(x, {})
    kind = xmeta.get("type") or chart.get("x_kind")
    order = xmeta.get("order", xmeta.get("levels", chart.get("order", [])))
    if isinstance(order, str):
        order = order.split("|")
    order = list(map(str, order))
    require(len(order) == len(set(order)), "Repeated level in display order")
    if family == "line":
        if kind is None or kind == "time":
            try:
                advisor.day_value(rows[0][x])
                kind = "datetime"
            except ValueError:
                kind = "numeric"
        require(kind not in ("identifier", "nominal", "category"), "A line needs an ordered x axis")
        if kind in ("ordinal", "ordered") and not order:
            observed = list(dict.fromkeys(str(r[x]) for r in rows))
            try:
                order = sorted(observed, key=float)
            except ValueError as exc:
                raise ValueError("Give an explicit order for ordinal labels") from exc
    if family == "scatter":
        require(kind not in ("nominal", "identifier", "ordinal", "datetime"), "Use measured numeric pairs for a scatterplot")
    if definitions.get(y, {}).get("type") in ("nominal", "identifier", "ordinal", "datetime"):
        raise ValueError("The dictionary does not identify a quantitative outcome")

    def category(value, field):
        require(value is not None, "Missing " + str(field))
        return text_field(str(value), field)

    labels, ticks, cells = {}, {}, {}
    for i, row in enumerate(rows, 1):
        label = category(row[group], group) if group else y
        value = measure(row[y], y + " at observation " + str(i))
        if family == "stacked_bar":
            require(value >= 0, "Stacked components must be nonnegative and additive")
        if family == "histogram":
            coordinate = None
        elif family == "line" and kind == "datetime":
            coordinate = advisor.day_value(row[x])
            ticks[coordinate] = str(row[x])
        elif family == "line" and order:
            token = category(row[x], x)
            require(token in order, "A level is missing from the declared order")
            coordinate = order.index(token)
            ticks[coordinate] = token
        elif family in ("scatter", "line"):
            coordinate = measure(row[x], x)
        else:
            coordinate = category(row[x], x) if x else y
        labels.setdefault(label, []).append((coordinate, value))
        cells.setdefault(label, {}).setdefault(coordinate, []).append(value)
    if len(labels) > 7 and not (matrix or allow_facets):
        raise ValueError("Split more than seven series into separate charts")
    categories = list(dict.fromkeys(k for label in cells.values() for k in label))
    if order and family != "line":
        require(set(order) == set(categories), "Display order must cover each observed category")
        categories = order
        for label, values in cells.items():
            cells[label] = {k: values[k] for k in order if k in values}
            labels[label] = [(k, v) for k, vs in cells[label].items() for v in vs]
    if family in ("stacked_bar", "heatmap"):
        require(all(set(c) == set(categories) for c in cells.values()), "Every matrix or stack cell must be explicit")
    if family in ("box", "violin"):
        reason = "Show the observed distribution within each category."
    elif family == "stacked_bar":
        reason = "Compare additive component sums with a common zero origin."
    result = dict(family=family, reason=reason, n=len(rows), error=error,
                  title=text_field(chart.get("title", y), "title"),
                  x_label=text_field(chart.get("x_label", x or y), "x axis label"),
                  y_label=text_field(chart.get("y_label", group if matrix else "Count" if family=="histogram" else y),
                                     "y axis label"), series=[], warnings=[], group=group, x=x, y=y)
    if matrix:
        result["value_label"] = text_field(chart.get("value_label", y), "heatmap measurement")
    if family not in ("histogram", "scatter", "line"):
        result["categories"] = categories
    if ticks:
        result["ticks"] = [{"x": k, "label": ticks[k]} for k in sorted(ticks)]
    if family == "histogram":
        bins = chart.get("bins", min(50, math.ceil(math.sqrt(len(rows)))))
        result["edges"] = shared_edges(labels, bins)
    requested = chart.get("significance", job.get("significance", False))
    config = requested if isinstance(requested, dict) else {"enabled": bool(requested)}
    if config.get("enabled", True):
        require(family in ("bar", "dot", "box", "violin"), "Significance brackets require a group comparison")
        alpha = config.get("alpha", chart.get("alpha", job.get("alpha", .05)))
        require(type(alpha) in (float,int) and 0 < alpha < 1, "Use alpha strictly between zero and one")
        if any(len(v)<3 for row in cells.values() for v in row.values()):
            result["significance"] = dict(test="not run", alpha=alpha, comparisons=[],
                                          reason="A group has n < 3. The panel is descriptive only.")
        elif len(cells) == 1:
            result["significance"] = advisor.comparisons(next(iter(cells.values())), alpha)
        else:
            groups = {str(i): vals for i, vals in enumerate(v for row in cells.values() for v in row.values())}
            result["significance"] = advisor.comparisons(groups, alpha)
            result["significance"]["cells"] = [{"series": k, "level": x} for k,row in cells.items() for x in row]
        if result["significance"]["test"] == "not run":
            result["warnings"].append(result["significance"]["reason"])
        if error != "none" and any(len(v)<2 for row in cells.values() for v in row.values()):
            result["error"] = error = "none"
            result["warnings"].append("Error bars omitted because a singleton has no sample variance.")
    if chart.get("regression"):
        require(family == "scatter" and chart["regression"] in (True, "ols"), "Use OLS with a scatterplot")
    for label, values in labels.items():
        points = coordinates(values, family, error, result.get("edges"))
        series = dict(label=label, points=points)
        if family in ("box", "violin", "stacked_bar"):
            for point in points:
                sample = cells[label][point["x"]]
                if box:
                    point.update(values=sorted(sample), median=statistics.median(sample))
                else:
                    point["y"] = math.fsum(sample)
        if chart.get("regression"):
            series["regression"] = advisor.regression(points)
        result["series"].append(series)
    if len(categories) > 8 and "categories" in result:
        result["rotate"] = True
    return result


def prepare(job, incoming, *, allow_facets=False):
    chart = job.get("chart", {})
    require(isinstance(chart, dict), "Supply a chart specification")
    specs = job.get("panels", chart.get("panels"))
    if specs is None:
        specs = [chart]
    else:
        require(isinstance(specs, list) and specs and all(isinstance(s, dict) for s in specs), "List the chart panels")
    panels = []
    for spec in specs:
        panel = panel_data(job, incoming, spec, allow_facets)
        if len(panel["series"]) <= 7 or panel["family"] == "heatmap":
            panels.append(panel)
            continue
        require(panel["family"] != "stacked_bar" and "significance" not in panel,
                "Split the comparison explicitly so totals and test families remain intact")
        for start in range(0, len(panel["series"]), 7):
            series = panel["series"][start:start+7]
            n = sum(p["n"] for s in series for p in s["points"])
            panels.append(dict(panel, series=series, n=n, facet=True,
                               title=panel["title"] + f" ({start+1}–{start+len(series)})"))
    require(len(panels) <= 26, "Use no more than 26 lettered panels per figure")
    width = dimension(chart, job, len(panels) > 1)
    if len(panels) == 1:
        return dict(panels[0], width_inches=width)
    for index, panel in enumerate(panels):
        panel["letter"] = chr(65+index)
    return dict(family="multi_panel", panels=panels, n=len(advisor.table_rows(attachment(incoming, job["source"]), job.get("table"))[1]),
                reason="Separate panels share the source table. Counts are reported per panel.", width_inches=width,
                warnings=[warning for p in panels for warning in p["warnings"]])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Inspect the chart decision and its plotted observations.")
    parser.add_argument("inbox", type=Path, help="Folder containing case.json and its data")
    args = parser.parse_args()
    try:
        case = json.loads(attachment(args.inbox.resolve(), "case.json").read_bytes())
        print(json.dumps(prepare(case, args.inbox), indent=2, allow_nan=False))
    except (ImportError, ValueError, OSError) as problem:
        parser.error(str(problem))
