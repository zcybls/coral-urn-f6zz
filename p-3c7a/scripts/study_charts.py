"""Deterministic SVG diagnostics and optional high-resolution contract figures."""
import sys
sys.dont_write_bytecode = True

import contextlib
from functools import lru_cache
from html import escape
import math
from pathlib import Path
import statistics as st
import textwrap
from xml.etree import ElementTree as ET


INK, MUTED, GRID = "#13334b", "#456578", "#d5e2e7"
TEAL, BLUE, RED = "#007e81", "#18558a", "#bf3b2b"
PALETTE = (TEAL, BLUE, "#d28334", "#7957a2", "#5d8742", "#ad426f", "#679aba")
TYPES = {
    "describe": ("distribution", "Individual values, quartiles and mean intervals show spread and precision."),
    "group_compare": ("group_distribution", "Group distributions show overlap, skew and sample size alongside mean intervals."),
    "paired_compare": ("paired_identity", "Each complete pair has one point. Distance from equality shows the change."),
    "correlation": ("scatter_trend", "A scatterplot shows direction, curvature and outliers. The line describes linear trend."),
    "ols": ("residuals_influence", "Residuals reveal curvature and changing spread. Cook's D flags influential observations."),
    "categorical": ("stacked_proportions", "Equal-length bars compare within-group proportions while counts retain denominators."),
}


def chart_metadata(kind, unavailable=False):
    chart_type, reason = (("unavailable", "The question cannot be estimated. Review its data before interpreting a figure.")
                          if unavailable else TYPES[kind])
    return dict(chart_type=chart_type, chart_rationale=reason)


def fmt(x):
    return f"{x:.4g}" if x is not None else "unavailable"


def short(value, size=48):
    text = " ".join(str(value).split())
    return text if len(text) <= size else text[:size-1] + "…"


def xml(value):
    return escape(str(value), quote=False)


class Canvas:
    """Use only simple primitives so optional exports can reuse the exact same geometry."""
    def __init__(self, w, h):
        self.w = w
        self.lines = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
                      f'viewBox="0 0 {w} {h}" data-chart="study" font-family="DejaVu Sans, sans-serif">']
        self.rect(0, 0, w, h, "#ffffff")
        self.rect(0, 0, w, 5, TEAL)

    def text(self, x, y, value, size=14, align="start", color=INK, bold=False):
        weight = "bold" if bold else "normal"
        self.lines.append(f'<text x="{x:.3f}" y="{y:.3f}" font-size="{size}" text-anchor="{align}" '
                          f'fill="{color}" font-weight="{weight}">{xml(value)}</text>')

    def line(self, x, y, x2, y2, color=GRID, width=1, dashed=False):
        style = ' stroke-dasharray="7 5"' if dashed else ""
        self.lines.append(f'<line x1="{x:.3f}" y1="{y:.3f}" x2="{x2:.3f}" y2="{y2:.3f}" '
                          f'stroke="{color}" stroke-width="{width}"{style}/>')

    def rect(self, x, y, w, h, color):
        self.lines.append(f'<rect x="{x:.3f}" y="{y:.3f}" width="{w:.3f}" height="{h:.3f}" fill="{color}"/>')

    def point(self, p, x, y, tip, color=TEAL, r=4):
        key = escape(str(p["key"]), quote=True)
        self.lines.append(f'<circle data-member="{key}" cx="{x:.4f}" cy="{y:.4f}" r="{r}" fill="{color}" '
                          f'fill-opacity="0.70"><title>{key} · {xml(tip)}</title></circle>')

    def anchors(self, points):
        # Counts have one auditable member anchor per observation without drawing pseudo-quantitative points.
        for p in points:
            key = escape(str(p["key"]), quote=True)
            cell = " / ".join(xml(p[k]) for k in ("group", "category") if k in p)
            self.lines.append(f'<g data-member="{key}"><title>{key} · {cell}</title></g>')

    def header(self, name, title, detail):
        self.text(35, 44, title, 24, bold=True)
        self.text(self.w-35, 43, short(name, 32), 16, "end", TEAL, True)
        self.text(35, 74, detail, 15, color=MUTED)

    def finish(self):
        return "\n".join(self.lines + ["</svg>", ""])


def axis(c, values, left, right, top, bottom, vertical=True, baseline=False):
    low, high = min(values), max(values)
    if low == high:
        pad = abs(low)*.05 or 1
        low, high = low-pad, high+pad
    span = high-low
    low, high = (0 if baseline else low-.05*span), high+.05*span

    def scale(v):
        f = (v-low)/(high-low)
        return bottom-f*(bottom-top) if vertical else left+f*(right-left)

    for i in range(5):
        v = low + (high-low)*i/4
        value = fmt(0 if abs(v) < 1e-12*(high-low) else v)
        if vertical:
            y = scale(v)
            c.line(left, y, right, y)
            c.text(left-10, y+4, value, 12, "end", MUTED)
        else:
            c.text(scale(v), bottom+24, value, 12, "middle", MUTED)
    return scale


@lru_cache(maxsize=128)
def critical95(df):
    """Invert central Student mass after t = sqrt(df) tan(theta), integrating cos^(df-1) by parts."""
    lo, hi = 0., 16.
    for _ in range(44):
        mid = (lo+hi)/2
        theta = math.atan(mid/math.sqrt(df))
        s, c = math.sin(theta), math.cos(theta)
        integral, total = (theta, math.pi/2) if df % 2 else (s, 1.)
        power = c if df % 2 else c*c
        for k in range(2 if df % 2 else 3, df, 2):
            integral = (s*power+(k-1)*integral)/k
            total *= (k-1)/k
            power *= c*c
        if integral < .95*total:
            lo = mid
        else:
            hi = mid
    return (lo+hi)/2


def distribution(name, points, row, outcome, detail):
    samples = {level: [] for level in row.get("levels", ["All observations"])}
    for p in points:
        samples[p.get("group", "All observations")].append(p["y"])
    c = Canvas(max(940, 150*len(samples)+150), 555)
    c.header(name, "Distribution by group" if "levels" in row else "Observed distribution", detail)
    c.text(35, 111, outcome, 15, bold=True)
    stats, bounds = {}, []
    for key, values in samples.items():
        n = len(values)
        q1, med, q3 = st.quantiles(values, method="inclusive") if n > 1 else values*3
        mean = st.fmean(values)
        half = critical95(n-1)*st.stdev(values)/math.sqrt(n) if n > 1 else None
        stats[key] = q1, med, q3, mean, half
        bounds.extend([min(values), max(values), mean-(half or 0), mean+(half or 0)])
    sy = axis(c, bounds, 112, c.w-40, 135, 417)
    step = (c.w-152)/len(samples)
    centers = {key: 112+(i+.5)*step for i, key in enumerate(samples)}
    for i, p in enumerate(points):
        x = centers[p.get("group", "All observations")]-39
        # A fixed low-discrepancy sequence keeps identical values visible without changing y.
        c.point(p, x+42*(((i+1)*.61803398875) % 1-.5), sy(p["y"]), fmt(p["y"]))
    for key, (q1, med, q3, mean, half) in stats.items():
        x = centers[key]
        c.rect(x-4, sy(q3), 34, max(1, sy(q1)-sy(q3)), "#9bd9d4")
        c.line(x-4, sy(med), x+30, sy(med), INK, 3)
        if half is not None:
            c.line(x+52, sy(mean-half), x+52, sy(mean+half), RED, 1.8)
            for value in (mean-half, mean+half):
                c.line(x+45, sy(value), x+59, sy(value), RED, 2)
        c.rect(x+47, sy(mean)-5, 10, 10, RED)
        c.text(x, 448, short(key, min(36, int(step/11))), 14, "middle", INK, True)
        c.text(x, 471, f"n = {len(samples[key])}", 13, "middle", MUTED)
    c.line(35, 497, c.w-35, 497)
    c.text(35, 528, "Dots show observations    •    Box shows IQR and median    •    Red square marks mean with 95% CI (t, n ≥ 2)",
           14, color=MUTED)
    return c.finish()


def scatter(name, points, row, spec, pair, outcome, detail):
    xs, ys = ([p[k] for p in points] for k in ("x", "y"))
    ci = row.get("ci")
    interval = f'{100*(1-row.get("alpha", .05)):g}% CI ' + (
        f"[{fmt(ci[0])}, {fmt(ci[1])}]" if ci else "unavailable")
    if pair:
        xname, yname = (spec["before"], spec["after"]) if "before" in spec else spec["levels"]
        title = "Complete pairs"
        summary = "Mean change = " + fmt(row["mean_difference"])
        guide = "y = x   ·   No change"
        xlimits = ylimits = xs + ys
        line = [(min(xlimits), min(xlimits)), (max(xlimits), max(xlimits))]
    else:
        xname, yname = spec["x"], outcome
        title, summary = "Association", "r = " + fmt(row["r"])
        guide = "Least squares   ·   Descriptive trend"
        mx, my = st.fmean(xs), st.fmean(ys)
        slope = math.fsum((x-mx)*(y-my) for x, y in zip(xs, ys))/math.fsum((x-mx)**2 for x in xs)
        line = [(x, my+slope*(x-mx)) for x in (min(xs), max(xs))]
        xlimits, ylimits = xs, ys + [y for x, y in line]
    c = Canvas(960, 600)
    c.header(name, title, detail)
    c.text(35, 114, short(yname), 15, bold=True)
    box = (106, 521 if pair else 569, 133, 548)
    sy = axis(c, ylimits, *box)
    sx = axis(c, xlimits, *box, vertical=False)
    (a, b), (d, e) = line
    c.line(sx(a), sy(b), sx(d), sy(e), RED, 2, dashed=pair)
    for p in points:
        c.point(p, sx(p["x"]), sy(p["y"]), f'{fmt(p["x"])}, {fmt(p["y"])}')
    c.text((box[0]+box[1])/2, 590, short(xname, 38), 14, "middle", INK, True)
    c.rect(625, 164, 305, 178, "#eff6f8")
    c.text(645, 205, summary, 17, bold=True)
    c.text(645, 239, interval, 14)
    c.line(645, 266, 910, 266)
    c.text(645, 305, guide, 14, color=RED)
    return c.finish()


def regression(name, points, row, detail):
    c = Canvas(1140, 552)
    c.header(name, "Linear model diagnostics", detail)
    n = len(points)
    fitted, residuals, cooks = row["fitted"], row["residuals"], row["cooks_d"]
    threshold = 4/n
    left, right = (108, 529, 145, 435), (661, 1099, 145, 435)
    c.text(left[0], 119, "Residuals vs fitted", 17, bold=True)
    c.text(right[0], 119, "Cook's D", 17, bold=True)
    sy = axis(c, residuals+[0], *left)
    sx = axis(c, fitted, *left, vertical=False)
    sd = axis(c, cooks+[0, threshold], *right, baseline=True)
    c.line(left[0], sy(0), left[1], sy(0), BLUE, 1.7, True)
    step = (right[1]-right[0])/n
    for i, (p, fit, err, distance) in enumerate(zip(points, fitted, residuals, cooks)):
        color = RED if distance > threshold else TEAL
        c.point(p, sx(fit), sy(err), f"Residual = {fmt(err)}, Cook's D = {fmt(distance)}", color, 3.5)
        x = right[0]+(i+.5)*step
        c.line(x, sd(0), x, sd(distance), color, min(8, max(.65, step*.65)))
    c.line(right[0], sd(threshold), right[1], sd(threshold), RED, 2, True)
    for i in sorted({round(j*(n-1)/4) for j in range(5)}):
        c.text(right[0]+(i+.5)*step, 459, i+1, 12, "middle", MUTED)
    c.text(318, 486, "Fitted value", 14, "middle", INK, True)
    c.text(880, 486, "Included observation index", 14, "middle", INK, True)
    c.text(35, 525, "Blue dashes mark zero residual", color=BLUE)
    flagged = sum(v > threshold for v in cooks)
    c.text(661, 525, f"Red marks Cook's D > 4/n = {fmt(threshold)}   ·   {flagged} flagged", color=RED)
    return c.finish()

def categorical(name, points, row, detail):
    labels = row["categories"]
    row_height = 66+28*math.ceil(len(labels)/3)
    c = Canvas(1080, 165+row_height*len(row["levels"]))
    c.header(name, "Within-group proportions", detail)
    for pct in range(0, 101, 25):
        c.text(208+8.26*pct, 118, f"{pct}%", 13, "middle", MUTED)
    for i, (level, counts) in enumerate(zip(row["levels"], row["table"])):
        y = 137+i*row_height
        n = sum(counts)
        c.text(35, y+14, short(level, 17), 15, bold=True)
        c.text(35, y+35, f"n = {n}", 13, color=MUTED)
        start = 208
        for j, (label, count) in enumerate(zip(labels, counts)):
            fill = PALETTE[j % len(PALETTE)]
            width = 826*count/n
            c.rect(start, y, width, 36, fill)
            start += width
            x, y_label = 208+(j % 3)*279, y+62+28*(j//3)
            c.rect(x, y_label-11, 12, 12, fill)
            c.text(x+20, y_label, f"{short(label, 14)}   {count} ({count/n:.1%})", 13)
    c.anchors(points)
    return c.finish()


def chart(name, plot, spec, item):
    points, row, kind = plot["points"], item["primary"], item["type"]
    unit = item.get("unit", "unit unspecified")
    detail = f'{row.get("method", kind)}    ·    n = {row["n"]}    ·    {short(unit, 40)}'
    if item.get("status") == "unavailable":
        lines = textwrap.wrap(str(item.get("reason") or row.get("reason")), 55)
        c = Canvas(960, 186+len(lines)*25)
        c.header(name, "Unavailable", detail)
        c.rect(35, 105, 890, 46+len(lines)*25, "#fff2ea")
        for i, line in enumerate(lines):
            c.text(55, 141+25*i, line, 15, color=RED)
        c.anchors(points)
        return c.finish()
    if row.get("p") is not None:
        detail += "    ·    p = " + fmt(row["p"])
    outcome = short(spec.get("outcome") or spec.get("y") or spec.get("value") or "Measurement")
    if kind == "ols":
        return regression(name, points, row, detail)
    if kind == "categorical":
        return categorical(name, points, row, detail)
    if kind in ("group_compare", "describe"):
        return distribution(name, points, row, outcome, detail)
    return scatter(name, points, row, spec, kind == "paired_compare", outcome, detail)


def _matplotlib(root, target, kind):
    try:
        import matplotlib as mpl
        from matplotlib import font_manager
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        from matplotlib.figure import Figure
        from matplotlib.patches import Circle, Rectangle
    except ImportError as exc:
        raise ImportError("Matplotlib is unavailable") from exc
    installed = {entry.name for entry in font_manager.fontManager.ttflist}
    cjk = next((font for font in ("Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "Source Han Sans SC",
                                  "WenQuanYi Zen Hei") if font in installed), None)
    settings = {"font.family": ["DejaVu Sans"] + ([cjk] if cjk else []),
                "text.usetex": False, "pdf.fonttype": 42, "savefig.bbox": None}
    if "text.parse_math" in mpl.rcParams:
        settings["text.parse_math"] = False
    with mpl.rc_context(settings):
        w, h = float(root.get("width")), float(root.get("height"))
        scale = min(1/96, 60/max(w, h))
        fig = Figure(figsize=(w*scale, h*scale), dpi=180)
        FigureCanvasAgg(fig)
        ax = fig.add_axes((0, 0, 1, 1), xlim=(0, w), ylim=(h, 0))
        ax.set_axis_off()
        for el in root:
            tag = el.tag.split("}")[-1]
            def values(*keys):
                return [float(el.get(k)) for k in keys]
            fill = el.get("fill")
            if tag == "text":
                align = {"start": "left", "middle": "center", "end": "right"}[el.get("text-anchor")]
                label = el.text or ""
                if "text.parse_math" not in mpl.rcParams:
                    label = label.replace("$", r"\$")
                ax.text(*values("x", "y"), label, fontweight=el.get("font-weight"), color=fill,
                        ha=align, fontsize=float(el.get("font-size"))*72*scale, zorder=1)
            elif tag == "rect":
                ax.add_patch(Rectangle(values("x", "y"), *values("width", "height"), fc=fill, ec="none"))
            elif tag == "circle":
                ax.add_patch(Circle(values("cx", "cy"), float(el.get("r")), fc=fill, ec="none",
                                    alpha=float(el.get("fill-opacity"))))
            elif tag == "line":
                ax.plot(values("x1", "x2"), values("y1", "y2"), color=el.get("stroke"),
                        linewidth=float(el.get("stroke-width"))*72*scale, zorder=1,
                        solid_capstyle="butt", linestyle="--" if el.get("stroke-dasharray") else "-")
        metadata = ({"Software": "strain-inference"} if kind == "png" else
                    {"Creator": "strain-inference", "Producer": "strain-inference",
                     "CreationDate": None, "ModDate": None})
        fig.savefig(target, format=kind, dpi=180, metadata=metadata)


def _mupdf(svg, target, kind):
    with contextlib.redirect_stdout(sys.stderr):
        try:
            import pymupdf as fitz
        except ImportError:
            try:
                import fitz
            except ImportError as exc:
                raise ImportError("PyMuPDF is unavailable") from exc
    with fitz.open(stream=svg, filetype="svg") as source:
        if kind == "png":
            target.write_bytes(source[0].get_pixmap(dpi=180).tobytes("png"))
        else:
            with fitz.open() as pdf:
                pdf.new_page(width=source[0].rect.width, height=source[0].rect.height)
                with fitz.open(stream=source.convert_to_pdf(), filetype="pdf") as converted:
                    pdf[0].show_pdf_page(pdf[0].rect, converted, 0)
                target.write_bytes(pdf.tobytes(garbage=4, deflate=True, no_new_id=True))


def render_figure(svg_path, target_path):
    """Render an internally generated figure. The caller validates both paths before publication."""
    target = Path(target_path)
    kind = target.suffix.lower()[1:]
    if kind not in ("png", "pdf"):
        raise ValueError("Choose PNG or PDF for a rendered figure")
    svg = Path(svg_path).read_bytes()
    root = ET.fromstring(svg)
    if root.get("data-chart") == "study":
        try:
            _matplotlib(root, target, kind)
            return
        except (ImportError, ValueError, RuntimeError, OSError):
            target.unlink(missing_ok=True)
    try:
        _mupdf(svg, target, kind)
    except (ImportError, ValueError, RuntimeError, OSError) as exc:
        target.unlink(missing_ok=True)
        raise ValueError(f"Cannot render {kind.upper()} with Matplotlib or PyMuPDF") from exc
