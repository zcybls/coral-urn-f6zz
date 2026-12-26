import sys; sys.dont_write_bytecode = True

from collections import Counter
from itertools import combinations
from math import dist, isfinite
import re

import argparse
import json
import math
from pathlib import Path
import warnings

try:
    from PIL import Image
except ImportError:
    Image = None


_INK = ("#0072B2", "#D55E00", "#009E73", "#CC79A7", "#56B4E9", "#E69F00", "#F0E442")
_GLYPHS = ("o", "s", "^", "D", "P", "X", "v")
_FILLS = ("//", "\\\\", "xx", "..", "++", "oo", "**")
_STROKES = ("-", "--", "-.", ":")
_MIN_INK = 12
_GRAY_FLOOR = 16
_DE_FLOOR = 20


def palette(count, alternate=False):
    """Assign stable, redundant encodings without relying on color order alone."""
    if type(count) is not int or not 1 <= count <= len(_INK):
        raise ValueError("Use one through seven assay series per panel")
    order = (0, 5, 2, 1, 3, 6, 4) if alternate else tuple(range(7))
    # For four or five series, skip green between vermilion and purple in gray.
    if alternate and count >= 4:
        order = (0, 1, 3, 4, 6, 2, 5)
    return [{"color": _INK[order[i]], "marker": _GLYPHS[i], "hatch": _FILLS[i],
             "linestyle": _STROKES[i % len(_STROKES)]} for i in range(count)]


def _linear(c):
    s = c / 255
    return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4


def _tone(l):
    return 255 * (12.92 * l if l <= 0.0031308 else 1.055 * l ** (1 / 2.4) - 0.055)


def _deutan(linear):
    # Full-severity Machado et al. deuteranopia transform in linear sRGB.
    rows = ((0.367322, 0.860646, -0.227968),
            (0.280085, 0.672501, 0.047413),
            (-0.011820, 0.042940, 0.968881))
    return tuple(min(1, max(0, sum(a * b for a, b in zip(row, linear)))) for row in rows)


def _lab(linear):
    """Convert a clipped linear sRGB triplet to CIELAB under D65."""
    def bend(value):
        return value ** (1 / 3) if value > 216 / 24389 else (24389 / 27 * value + 16) / 116
    r, g, b = linear
    x = bend((0.4124564 * r + 0.3575761 * g + 0.1804375 * b) / 0.95047)
    y = bend(0.2126729 * r + 0.7151522 * g + 0.0721750 * b)
    z = bend((0.0193339 * r + 0.1191920 * g + 0.9503041 * b) / 1.08883)
    return 116 * y - 16, 500 * (x - y), 200 * (y - z)


def _read_plot(path, box):
    if Image is None:
        raise ImportError("Pillow is required to inspect rendered series colors")
    with Image.open(path) as frame:
        if frame.format != "PNG":
            raise ValueError("Read back a PNG for chart inspection")
        if len(box) != 4 or any(not isinstance(n, (float, int)) or not isfinite(n) for n in box):
            raise ValueError("Plot bounds must be four finite pixel coordinates")
        left, top, right, bottom = (round(n) for n in box)
        if not (0 <= left < right <= frame.width and 0 <= top < bottom <= frame.height):
            raise ValueError("Plot bounds must lie inside the PNG")
        dpi = list(frame.info.get("dpi", (0, 0)))
        edge = sum(v < 240 for box in ((0, 0, frame.width, 2), (0, frame.height - 2, frame.width, frame.height),
                                       (0, 0, 2, frame.height), (frame.width - 2, 0, frame.width, frame.height))
                   for v in frame.crop(box).convert("L").tobytes())
        region = frame.crop((left, top, right, bottom)).convert("RGBA")
        white = Image.new("RGBA", region.size, "white")
        raw = Image.alpha_composite(white, region).convert("RGB").tobytes()
        channel = iter(raw)
        return dpi, Counter(zip(channel, channel, channel)), edge


def inspect_png(path, styles, plot_box):
    """Audit observed opaque fills in the plot, excluding the key and margins."""
    if not 1 <= len(styles) <= 7:
        raise ValueError("Provide one style for each of one through seven series")
    dpi, counts, edge = _read_plot(path, plot_box)
    issues, warnings, observed, pairs = [], [], [], []
    # pHYs encodes whole pixels per metre. Half a unit is 0.0127 DPI.
    if len(dpi) != 2 or min(dpi) < 300 - 0.0127:
        issues.append("PNG resolution is missing or below 300 DPI")
    if edge:
        issues.append("Ink touches the PNG canvas edge")
    evidence = {}
    for index, style in enumerate(styles, 1):
        color = style.get("color", "")
        if not isinstance(color, str) or not re.fullmatch("#[A-Fa-f0-9]{6}", color):
            raise ValueError("Each series needs a six-digit sRGB color")
        if color.upper() not in _INK:
            issues.append("Series %d has a color outside the assay palette" % index)
        if any(style.get(key) in (None, "", "none", "None", " ")
               for key in ("marker", "hatch", "linestyle")):
            issues.append("Series %d lacks a secondary encoding" % index)
        rgb = tuple(bytes.fromhex(color[1:]))
        hits = counts[rgb]
        reading = {"series": index, "color": color, "ink_pixels": hits}
        observed.append(reading)
        if hits < _MIN_INK:
            issues.append("Series %d has insufficient visible ink inside the axes" % index)
            continue
        linear = tuple(map(_linear, rgb))
        luminance = sum(a * b for a, b in zip(linear, (0.2126, 0.7152, 0.0722)))
        shifted = _deutan(linear)
        gray = _tone(luminance)
        evidence[index] = (luminance, gray, _lab(shifted))
        reading.update(luminance=round(luminance, 6), grayscale=round(gray, 3),
                       deuteranopia_luminance=round(sum(a*b for a,b in zip(shifted, (.2126,.7152,.0722))), 6),
                       deuteranopia_rgb=[round(_tone(c)) for c in shifted])

    margins = []
    for i, j in combinations(range(1, len(styles) + 1), 2):
        a, b = styles[i - 1], styles[j - 1]
        name = "Series %d and %d" % (i, j)
        distinct = [key for key in ("marker", "hatch", "linestyle") if a.get(key) != b.get(key)]
        if a["color"].upper() == b["color"].upper():
            issues.append(name + " reuse the same ink")
        if "marker" not in distinct or "hatch" not in distinct:
            issues.append(name + " need different markers and different hatches")
        pair = {"series": [i, j], "different_encodings": distinct, "measured": False}
        pairs.append(pair)
        if i not in evidence or j not in evidence:
            continue
        y1, g1, lab1 = evidence[i]
        y2, g2, lab2 = evidence[j]
        gap, delta = abs(g1 - g2), dist(lab1, lab2)
        pair.update(measured=True, luminance_gap=round(abs(y1 - y2), 6),
                    grayscale_gap=round(gap, 3), deuteranopia_delta_e76=round(delta, 3))
        margins.append(min(gap / _GRAY_FLOOR, delta / _DE_FLOOR))
        if gap < _GRAY_FLOOR:
            warnings.append(name + " are close in grayscale")
        if delta < _DE_FLOOR:
            warnings.append(name + " are close under simulated deuteranopia")

    return {"issues": issues, "warnings": warnings, "dpi": dpi, "edge_ink": edge, "plot_box": list(plot_box),
            "observed": observed, "pairs": pairs,
            "minimums": {"grayscale_gap": _GRAY_FLOOR, "deuteranopia_delta_e76": _DE_FLOOR,
                         "ink_pixels": _MIN_INK},
            "score": 0 if issues else round(min(margins, default=1.0), 5)}


DPI = 300
INK = "#20354A"
RULE = "#DCE4E9"


def _columns(ax, points, centers, widths, style):
    heights = [p["y"] for p in points]
    bars = ax.bar(centers, heights, width=widths, bottom=0, color=style["color"],
                  hatch=style["hatch"], edgecolor=INK, linewidth=0.6, zorder=2)
    for bar, height in zip(bars, heights):
        if height == 0:
            # A true zero still needs a visible footprint at its category.
            start = bar.get_x()
            ax.plot([start, start + bar.get_width()], [0, 0], color=style["color"],
                    linewidth=2.2, solid_capstyle="butt", zorder=3)
    return bars


def _traces(ax, family, points, centers, style, overlap):
    values = [p["y"] for p in points]
    stroke = style["linestyle"] if family == "line" else "none"
    common = dict(color=style["color"], marker=style["marker"],
                  markeredgecolor=INK, markeredgewidth=0.65)
    # Draw increasingly small concentric marks for identical coordinates.
    # Coincident measurements stay on the measured coordinate, without jitter.
    handle, = ax.plot(centers, values, linestyle=stroke, linewidth=1.85, markersize=7,
                      markevery=[], zorder=2, **common)
    buckets = {}
    for x, y in dict.fromkeys(zip(centers, values)):
        overlap[(x, y)] -= 1
        depth = overlap[(x, y)]
        buckets.setdefault(depth, []).append((x, y))
    for depth, coordinates in buckets.items():
        ax.plot(*zip(*coordinates), linestyle="none", markersize=7 + 3.5 * depth,
                zorder=4, **common)
    return handle


def _abscissas(model):
    family = model["family"]
    series = model["series"]
    kinds = {name: i for i, name in enumerate(model.get("categories", []))}
    for trace in series:
        for p in trace["points"]:
            kinds.setdefault(p["x"], len(kinds))
    for index, trace in enumerate(series):
        centers, widths = [], []
        for i, p in enumerate(trace["points"]):
            x = p["x"]
            width = 0.76
            if family in ("dot", "bar"):
                x = kinds[x]
            if family == "histogram":
                edges = model["edges"]
                width = 0.96 * (edges[i + 1] - edges[i])
            if family in ("bar", "histogram", "dot"):
                width /= len(series)
                x += width * (index - (len(series) - 1) / 2)
            centers.append(x)
            widths.append(width)
        yield centers, widths, list(kinds)


def _layers(ax, model, styles, wide):
    family = model["family"]
    series = model["series"]
    coords = list(_abscissas(model))
    overlap = {}
    for item, (xs, _, _) in zip(series, coords):
        if family not in ("bar", "histogram"):
            for pair in {(x, p["y"]) for x, p in zip(xs, item["points"])}:
                overlap[pair] = overlap.get(pair, 0) + 1

    handles = []
    low, high = 0.0, 0.0
    for trace, style, (xs, widths, _) in zip(series, styles, coords):
        points = trace["points"]
        if family in ("bar", "histogram"):
            handle = _columns(ax, points, xs, widths, style)
        else:
            handle = _traces(ax, family, points, xs, style, overlap)
        handles.append(handle)
        errors = [(x, p["y"], p["err"]) for x, p in zip(xs, points) if p["err"] is not None]
        if errors:
            xx, yy, delta = zip(*errors)
            ax.errorbar(xx, yy, yerr=delta, fmt="none", capsize=3.1,
                        ecolor=INK, elinewidth=1.05, capthick=1.05, zorder=3)
        for p in points:
            low = min(low, p["y"] - (p["err"] or 0))
            high = max(high, p["y"] + (p["err"] or 0))

    if family in ("bar", "dot"):
        names = coords[0][2]
        ax.set_xticks(range(len(names)))
        tilt = model.get("rotate") or wide and (len(names) > 6 or max(map(len, names)) > 12)
        ax.set_xticklabels(names, rotation=(65 if wide else 55) if tilt else 0, ha="right" if tilt else "center")
        ax.set_xlim(-0.54, len(names) - 0.46)
    else:
        ax.margins(x=0.07)
    if family in ("bar", "histogram"):
        pad = 0.1 * (high - low)
        ax.set_ylim(low - pad if low < 0 else 0, high + pad if high > 0 else (0 if low else 1))
        if low < 0 < high:
            ax.axhline(0, color=INK, linewidth=0.85, zorder=1.8)
    else:
        ax.margins(y=0.11)
    return handles


def _ordered_ticks(ax, model, wide):
    ticks = model.get("ticks", [])
    if ticks:
        # Keep endpoint labels and the true elapsed spacing. Thin ticks, never source points.
        span = ticks[-1]["x"] - ticks[0]["x"]
        gap = span * (.085 if wide else .17)
        retained = ticks[:1]
        for tick in ticks[1:-1]:
            if tick["x"] - retained[-1]["x"] >= gap and ticks[-1]["x"] - tick["x"] >= gap:
                retained.append(tick)
        if len(ticks) > 1:
            retained.append(ticks[-1])
        ax.set_xticks([t["x"] for t in retained])
        ax.set_xticklabels([t["label"] for t in retained], rotation=90 if wide else 55, ha="center" if wide else "right")


def _distributions(ax, model, styles, wide):
    try:
        from matplotlib.patches import Patch
    except ImportError as exc:
        raise ImportError("Matplotlib is required for distributions") from exc
    series = model["series"]
    cats = model["categories"]
    handles, centers = [], []
    for i, (trace, style) in enumerate(zip(series, styles)):
        color = style["color"]
        width = .78/len(series)
        for point in trace["points"]:
            x = cats.index(point["x"]) + width*(i-(len(series)-1)/2)
            centers.append(x)
            values = point["values"]
            if model["family"] == "box":
                ax.boxplot([values], positions=[x], widths=[width*.83], manage_ticks=False,
                           patch_artist=True, boxprops=dict(facecolor=color, edgecolor=INK, hatch=style["hatch"]),
                           medianprops=dict(color=INK, linewidth=1.2), flierprops=dict(markersize=3, markeredgecolor=INK))
            elif len(set(values)) > 1:
                parts = ax.violinplot([values], positions=[x], widths=[width*.9], showextrema=False)
                for body in parts["bodies"]:
                    body.set_facecolor(color)
                    body.set_edgecolor(INK)
                    body.set_alpha(1)
                    body.set_hatch(style["hatch"])
            ax.plot([x], [point["median"]], linestyle="none", marker=style["marker"], markersize=4.2,
                    color=color, markeredgecolor=INK, markeredgewidth=.6, zorder=4)
            if model["family"] == "violin":
                ax.plot([x-width*.24, x+width*.24], [point["median"]]*2, color=INK, linewidth=.95, zorder=5)
        handles.append(Patch(facecolor=color, edgecolor=INK, hatch=style["hatch"]))
    ax.set_xlim(-.55, len(cats)-.45)
    ax.set_xticks(range(len(cats)))
    tilt = model.get("rotate") or wide and max(map(len, cats)) > 8
    ax.set_xticklabels(cats, rotation=65 if tilt else 0, ha="right" if tilt else "center")
    ax.margins(y=.12)
    return handles, centers


def _stack(ax, model, styles, wide):
    cats = model["categories"]
    base = [0.]*len(cats)
    handles = []
    for trace, style in zip(model["series"], styles):
        lookup = {p["x"]: p["y"] for p in trace["points"]}
        values = [lookup[k] for k in cats]
        handles.append(ax.bar(range(len(cats)), values, bottom=base, width=.72,
                              color=style["color"], hatch=style["hatch"], edgecolor=INK, linewidth=.55))
        for i, value in enumerate(values):
            if not value:
                ax.plot([i-.33,i+.33],[base[i]]*2, color=style["color"], linewidth=1.5, zorder=4)
        base = [a+b for a,b in zip(base, values)]
    ax.set_ylim(0, 1.1 * max(base) if max(base) else 1)
    ax.set_xticks(range(len(cats)))
    tilt = model.get("rotate") or wide and max(map(len, cats)) > 8
    ax.set_xticklabels(cats, rotation=65 if tilt else 0, ha="right" if tilt else "center")
    return handles


def heat_color(value, lo, hi):
    t = (value-lo)/(hi-lo) if hi != lo else .5
    return tuple(round(a + (b-a)*t) for a,b in zip((230,245,244),(11,64,97)))


def _matrix(ax, model):
    cats = model["categories"]
    values = [p["y"] for s in model["series"] for p in s["points"]]
    low, high = min(values), max(values)
    labels = []
    for i, group in enumerate(model["series"]):
        labels.append(group["label"])
        for point in group["points"]:
            j, value = cats.index(point["x"]), point["y"]
            rgb = heat_color(value, low, high)
            brightness = sum(_linear(c)*w for c,w in zip(rgb, (.2126,.7152,.0722)))
            ax.fill_between([j-.5, j+.5], [i-.5]*2, [i+.5]*2, edgecolor="white",
                            linewidth=.55, facecolor=tuple(c/255 for c in rgb))
            if len(cats) <= 10 and len(labels) <= 24:
                ax.text(j, i, f"{value:.3g}", color="white" if brightness < .18 else "#081c2c",
                        ha="center", va="center", fontsize=6.6)
    ax.set_xlim(-.5, len(cats)-.5)
    ax.set_ylim(len(labels)-.5, -.5)
    ax.set_xticks(range(len(cats)))
    tilt = len(cats) > 5 or max(map(len, cats)) > 7
    ax.set_xticklabels(cats, rotation=60 if tilt else 0, ha="right" if tilt else "center")
    ax.set_yticks(range(len(labels)))
    ax.set_yticklabels(labels)
    ax.grid(False)
    for spine in ax.spines.values():
        spine.set_visible(False)
    return f'{model["value_label"]}   {low:.3g} (light)  –  {high:.3g} (dark)'


def _brackets(ax, model, centers):
    info = model.get("significance", {})
    pairs = [pair for pair in info.get("comparisons", []) if pair["stars"]]
    if not pairs:
        return 0
    lo, hi = ax.get_ylim()
    step = (hi-lo)*.105
    lanes = []
    for pair in pairs:
        def coordinate(label):
            if info.get("cells"):
                return centers[int(label)]
            return model["categories"].index(label)
        left, right = sorted(coordinate(pair[k]) for k in ("first", "second"))
        row = next((i for i, spans in enumerate(lanes)
                    if all(a > right or b < left for a,b in spans)), len(lanes))
        if row == len(lanes):
            lanes.append([])
        lanes[row].append((left,right))
        base = hi+step*(row+.12)
        ax.plot([left,left,right,right], [base,base+.24*step,base+.24*step,base],
                color=INK, linewidth=.68, clip_on=True, zorder=6)
        ax.text((left+right)/2, base+.24*step, pair["stars"], fontsize=7, color=INK,
                ha="center", va="bottom", weight="bold", zorder=7)
    ax.set_ylim(lo, hi+step*(len(lanes)+.4))
    return len(pairs)


def _panel(fig, canvas, rect, model, styles, wide):
    try:
        from matplotlib.ticker import MaxNLocator
    except ImportError as exc:
        raise ImportError("Matplotlib is required for panel layout") from exc
    x0, y0, width, height = rect
    ax = fig.add_axes([x0+.17*width, y0+.19*height, width*.77, height*.55], facecolor="white")
    for name in ("right", "top"):
        ax.spines[name].set_visible(False)
    family = model["family"]
    ax.set_axisbelow(True)
    ax.yaxis.grid(True, color=RULE, linewidth=.55)
    ax.tick_params(colors=INK, pad=3, length=2.2, width=.6)
    ax.yaxis.set_major_locator(MaxNLocator(nbins=5, integer=family=="histogram"))
    ax.set_xlabel(model["x_label"], fontsize=8, labelpad=4)
    ax.set_ylabel(model["y_label"], fontsize=8, labelpad=4)
    centers, handles, subtitle = [], [], ""
    if family in ("box", "violin"):
        handles, centers = _distributions(ax, model, styles, wide)
    elif family == "stacked_bar":
        handles = _stack(ax, model, styles, wide)
    elif family == "heatmap":
        subtitle = _matrix(ax, model)
    else:
        handles = _layers(ax, model, styles, wide)
        if "significance" in model:
            centers = [v for xs, _, _ in _abscissas(model) for v in xs]
        if family == "line":
            _ordered_ticks(ax, model, wide)
        if family == "scatter":
            for series, style in zip(model["series"], styles):
                if "regression" in series:
                    band = series["regression"]["band"]
                    xv = [b["x"] for b in band]
                    ax.fill_between(xv, [b["lower"] for b in band], [b["upper"] for b in band],
                                    color=style["color"], alpha=.18, linewidth=0, zorder=1)
                    ax.plot(xv, [b["mean"] for b in band], color=style["color"], linewidth=1.1,
                            linestyle=style["linestyle"], zorder=2)
    brackets = _brackets(ax, model, centers)
    renderer = canvas.get_renderer()
    pixels_x, pixels_y = canvas.get_width_height()
    letter = model.get("letter")
    top = y0 + height - 10/72/fig.get_figheight()
    left = x0 + .045*width
    labels = []
    if letter:
        labels.append(fig.text(left, top, letter, fontsize=12, weight="bold", va="top", color="#0C2534"))
    title = fig.text(left+(.077*width if letter else 0), top, model["title"], va="top", fontsize=9.1,
                     weight="bold", color=INK)
    labels.append(title)
    ceiling = min(t.get_window_extent(renderer).y0 for t in labels)/pixels_y - .026*height
    if subtitle:
        note = fig.text(left, ceiling, subtitle, va="top", fontsize=6.8, color=INK)
        labels.append(note)
        ceiling = note.get_window_extent(renderer).y0/pixels_y - .022*height
    if handles and (len(handles)>1 or model.get("group") or ("group" not in model and model["series"][0]["label"] != model["y_label"])):
        names = [s["label"] for s in model["series"]]
        for ncol in range(len(handles),0,-1):
            legend = fig.legend(handles, names, loc="upper left", bbox_to_anchor=(left,ceiling),
                                frameon=False, borderaxespad=0, borderpad=.1, handlelength=1.7,
                                markerscale=.78, handletextpad=.4, columnspacing=1.1,
                                fontsize=7.1, labelspacing=.35, ncol=ncol)
            extent = legend.get_window_extent(renderer)
            if extent.x1 < (x0+.97*width)*pixels_x or ncol==1:
                ceiling = extent.y0/pixels_y-.03*height
                labels.extend(legend.get_texts())
                break
            legend.remove()
    for _ in range(2):
        ax.get_tightbbox(renderer)
        area = ax.get_window_extent(renderer)
        tight = ax.get_tightbbox(renderer)
        gap = 7/72
        left_edge = x0 + max(gap/fig.get_figwidth(), (area.x0-tight.x0+10)/pixels_x)
        right_edge = x0+width - max(gap/fig.get_figwidth(), (tight.x1-area.x1+12)/pixels_x)
        floor = y0 + max(.12*height, (area.y0-tight.y0+16)/pixels_y)
        ceiling_adj = ceiling - max(0.,tight.y1-area.y1)/pixels_y - .016*height
        ax.set_position([left_edge, floor, max(.12*width, right_edge-left_edge), max(.16*height, ceiling_adj-floor)])
    return ax, labels, brackets


def _inspect_panel(canvas, ax, labels, rect, model, brackets):
    width, height = canvas.get_width_height()
    renderer = canvas.get_renderer()
    x, y, w, h = rect
    labels = labels + list(ax.texts)
    for axis in (ax.xaxis, ax.yaxis):
        labels.extend([axis.label, axis.get_offset_text()])
        lower, upper = sorted(axis.get_view_interval())
        for tick in axis.get_major_ticks():
            if lower <= tick.get_loc() <= upper:
                labels.extend((tick.label1, tick.label2))
    issues, boxes = [], []
    for label in labels:
        if not label.get_visible() or not label.get_text().strip():
            continue
        name, box = label.get_text(), label.get_window_extent(renderer)
        if min(box.x0-x*width, box.y0-y*height, (x+w)*width-box.x1, (y+h)*height-box.y1) < 2:
            issues.append("Text outside canvas: " + name)
        for previous, other in boxes:
            if box.overlaps(other):
                issues.append("Text collision: " + previous + " / " + name)
        boxes.append((name,box))
    plot = ax.get_window_extent(renderer)
    if plot.height < height*h*.25 or plot.width < width*w*.35:
        issues.append("Insufficient area for data after placing labels")
    frame = [math.floor(plot.x0), math.floor(height - plot.y1), math.ceil(plot.x1), math.ceil(height - plot.y0)]
    baseline = None
    if model["family"] in ("bar","histogram","stacked_bar"):
        baseline = 0
        if not ax.get_ylim()[0] <= 0 <= ax.get_ylim()[1]:
            issues.append("Column origin outside the plot")
    return dict(width=width, height=height, plot_box=frame, issues=issues, series_count=len(model["series"]),
                labels=[s for s,_ in boxes], baseline=baseline, brackets=brackets, letter=model.get("letter"))


def draw(model, styles, folder, *, wide=False):
    """Journal widths are physical units. A retry can change height and spacing, never a locked width."""
    try:
        from matplotlib import rc_context, rcParams, font_manager
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        from matplotlib.figure import Figure
    except ImportError as exc:
        raise ImportError("Matplotlib with Agg is required for assay charts") from exc
    panels = model.get("panels", [model])
    inks = styles if "panels" in model else [styles]
    if len(inks) != len(panels) or any(len(s) != len(p["series"]) for s,p in zip(inks, panels) if p["family"]!="heatmap"):
        raise ValueError("Assign one style per series and panel")
    width = model.get("width_inches", 7.0 if wide else 3.4)
    columns = 2 if width == 7 and len(panels)>1 else 1
    rows = math.ceil(len(panels)/columns)
    lines = max(sum(bool(p["stars"]) for p in panel.get("significance", {}).get("comparisons", []))
                for panel in panels)
    sheet = max((len(m["series"]) if m["family"] == "heatmap" else 0 for m in panels))
    panel_height = max(3.35 if wide else 3.0, 1.25+sheet*.2) + min(lines, 30)*.15
    height = rows * panel_height
    if width*height*DPI**2 > 65000000:
        raise ValueError("Split an oversized figure into smaller releases")
    design = {"font.family": "DejaVu Sans", "font.size": 7.3, "text.color": INK,
              "axes.labelcolor": INK, "axes.edgecolor": INK, "axes.linewidth": .7,
              "axes.formatter.useoffset": False, "text.usetex": False, "hatch.linewidth": .45,
              "svg.fonttype": "none", "pdf.fonttype": 42, "svg.hashsalt": "assay-plate",
              "savefig.bbox": None, "path.simplify": False, "savefig.transparent": False}
    if "text.parse_math" in rcParams:
        design["text.parse_math"] = False
    if any("\u3400" <= c <= "\u9fff" for c in str(model)):
        installed = {font.name for font in font_manager.fontManager.ttflist}
        cjk = next((name for name in ("Noto Sans CJK SC", "Microsoft YaHei", "SimHei",
                                       "Source Han Sans SC", "DengXian") if name in installed), None)
        if cjk:
            design["font.family"] = [cjk, "DejaVu Sans"]
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    with rc_context(design), warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        fig = Figure(figsize=(width, height), dpi=DPI, facecolor="white")
        canvas = FigureCanvasAgg(fig)
        layout = []
        for i, (panel, colors) in enumerate(zip(panels, inks)):
            row, col = divmod(i, columns)
            rect = (col/columns, 1-(row+1)/rows, 1/columns, 1/rows)
            axes, labels, brackets = _panel(fig, canvas, rect, panel, colors, wide)
            axes.set_gid("panel_" + panel.get("letter", "A"))
            layout.append((axes, labels, rect, panel, brackets))
        canvas.draw()
        measured = [_inspect_panel(canvas, *v) for v in layout]
        fig.savefig(folder / "figure.png", dpi=DPI, facecolor="white")
        fig.savefig(folder / "figure.svg", dpi=DPI, facecolor="white", metadata={"Date": None})
        fig.savefig(folder / "figure.pdf", metadata={"CreationDate": None, "ModDate": None})
        geometry = dict(measured[0]) if len(measured)==1 else dict(width=canvas.get_width_height()[0],
                    height=canvas.get_width_height()[1], series_count=sum(g["series_count"] for g in measured),
                    issues=[g["letter"] + ". " + s for g in measured for s in g["issues"]], panels=measured,
                    baseline=None)
        geometry.update(width_inches=width, height_inches=height, pdf_fonttype=42, svg_fonttype="none",
                        runtime_warnings=list(dict.fromkeys(str(w.message) for w in caught)))
        geometry["issues"] = list(dict.fromkeys(geometry["issues"] + geometry["runtime_warnings"]))
        fig.clear()
        return geometry


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Draw an assay series model with supplied styles.")
    parser.add_argument("series", type=Path, help="Prepared chart model in JSON")
    parser.add_argument("styles", type=Path, help="JSON array of color, marker, hatch and linestyle")
    parser.add_argument("destination", type=Path)
    parser.add_argument("--wide", action="store_true")
    args = parser.parse_args()
    try:
        info = draw(json.loads(args.series.read_text(encoding="utf-8")),
                    json.loads(args.styles.read_text(encoding="utf-8")),
                    args.destination, wide=args.wide)
    except (OSError, ValueError, KeyError, ImportError) as problem:
        parser.error(str(problem))
    print(json.dumps(info))
    sys.exit(2 if info["issues"] else 0)
