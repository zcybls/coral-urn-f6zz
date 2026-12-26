import sys; sys.dont_write_bytecode = True

import argparse
from decimal import Decimal, localcontext
import json
from pathlib import Path
import re
import secrets
import shutil
import tempfile
from xml.etree import ElementTree as ET

import delivery


DPI = 320
NAVY, MUTED, GRID = "#142F45", "#456073", "#D5E1E7"
PRIMARY, CHECK = "#006DAA", "#AF481F"
COLUMNS = ("n", "mean", "median", "sd")
DASH = "—"
NS = "{http://www.w3.org/2000/svg}"


def _libraries():
    try:
        from PIL import Image, ImageDraw, ImageFont, PngImagePlugin
        from matplotlib import get_data_path
        from matplotlib.ft2font import FT2Font
    except ImportError as exc:
        raise ImportError("Comparison plates require Pillow and Matplotlib with DejaVu Sans") from exc
    fonts = Path(get_data_path()) / "fonts" / "ttf"
    paths = [fonts / ("DejaVuSans" + suffix + ".ttf") for suffix in ("", "-Bold")]
    if not all(file.is_file() for file in paths):
        raise ImportError("Missing DejaVu Sans font files")
    return Image, ImageDraw, ImageFont, PngImagePlugin, paths, FT2Font


def _validate(rows, measure, unit):
    if not rows or len(rows) % 2:
        raise ValueError("Each group needs two estimates")
    names = set()
    for index, row in enumerate(rows):
        if row["analysis"] != ("primary", "sensitivity")[index % 2]:
            raise ValueError("Use primary then sensitivity in each pair")
        if (index % 2 == 0 and row["group"] in names or
                index % 2 and row["group"] != rows[index - 1]["group"]):
            raise ValueError("Repeated or mismatched group in comparison")
        names.add(row["group"])
        if type(row["n"]) is not int or row["n"] < 1:
            raise ValueError("Every estimate requires observations")
        if (row["n"] == 1) != (row["sd"] is None):
            raise ValueError("Sample SD is undefined only for singletons")
        for key in ("mean", "median", "sd"):
            value = row[key]
            if key == "sd" and value is None:
                continue
            if not isinstance(value, str) or not re.fullmatch(r"-?[0-9]{1,24}(?:\.[0-9]{1,6})?", value):
                raise ValueError("Expected decimal strings in the comparison")
            if key == "sd" and Decimal(value) < 0:
                raise ValueError("Sample SD cannot be negative")
    for label in [measure, unit, *names]:
        if not isinstance(label, str) or not label.strip() or not label.isprintable():
            raise ValueError("Comparison labels must be nonempty single-line text")


def _scale(rows):
    estimates = [Decimal(row["mean"]) for row in rows]
    lo, hi = min(estimates), max(estimates)
    if lo == hi:
        spread = max(abs(lo) / 10, Decimal(1).scaleb(lo.as_tuple().exponent))
        lo, hi = lo - spread, hi + spread
    ticks = [lo, (lo + hi) / 2, hi]
    return [format(v.normalize(), "f") if v else "0" for v in ticks], [
        (v - lo) / (hi - lo) for v in estimates]


def _field(row, key):
    return DASH if row[key] is None else str(row[key])


class Plate:
    def __init__(self, rows, measure, unit, expanded):
        image, draw, fonts, png, paths, face = _libraries()
        self.image, self.png, self.fonts, self.paths = image, png, fonts, paths
        self.alphabets = [set(face(str(path)).get_charmap()) for path in paths]
        self.cache = {}
        self.boxes, self.marks, self.problems = [], [], []
        self.evidence = dict(rows=rows, measure=measure, unit=unit, expanded=expanded)
        with localcontext() as arithmetic:
            arithmetic.prec = 60
            ticks, positions = _scale(rows)
        title = measure + " (" + unit + ")"
        side, margin, step = 100, 64, 93
        group_width = 465
        plot_width = 970
        numbers = [160, 340, 340, 340]
        if expanded:
            group_width = max(group_width, 72 + max(self._width(r["group"], 40, True) for r in rows))
            plot_width = max(plot_width, 3 * (self._width(max(ticks, key=len), 35) + 60))
            numbers = [max(base, 66 + max(self._width(_field(r, k), 40) for r in rows))
                       for k, base in zip(COLUMNS, numbers)]
        analysis = side + group_width
        tick_room = max(self._width(t, 35) for t in ticks) // 2 if expanded else 0
        start = analysis + max(372, 245 + tick_room)
        end = start + plot_width
        gap = max(side, tick_room + 35)
        width = end + sum(numbers) + gap + side
        if expanded:
            width = max(width, self._width(title, 66, True) + 2 * side)
        floor = 312 + len(rows) * step
        height = floor + margin
        if width * height > 48000000 or width > 9000:
            raise ValueError("The comparison exceeds the single-figure size budget")
        self.canvas = image.new("RGB", (width, height), "white")
        self.pen = draw.Draw(self.canvas)
        self.root = ET.Element("svg", {"xmlns": NS[1:-1], "viewBox": f"0 0 {width} {height}",
                                      "width": f"{width / DPI}in", "height": f"{height / DPI}in"})
        self._block(0, 0, width, height, "#FFFFFF")
        self._label("measure", side, 110, title, 66, bold=True)
        self._label("guide", side, 180,
                    "Points show means. SD is the sample standard deviation. A dash marks an undefined SD.",
                    38, MUTED)
        self._label("groups", side, 273, "Group", 38, bold=True)
        self._label("methods", analysis, 273, "Analysis", 38, bold=True)
        edges = [end + gap + sum(numbers[:i + 1]) for i in range(4)]
        for key, heading, x in zip(COLUMNS, ("N", "Mean", "Median", "SD"), edges):
            self._label("head-" + key, x, 273, heading, 38, bold=True, align="end")
        for i in range(0, len(rows), 2):
            top = 312 + i * step
            if i % 4 == 0:
                self._block(side - 28, top, width - side + 28, top + 2 * step, "#F3F7FA")
            self._line(side - 28, top, width - side + 28, top, GRID, 3)
            self._label(f"group-{i // 2}", side, top + step + 14, rows[i]["group"], 40, bold=True)
            if self.boxes[-1][1][2] > analysis - 24:
                self.problems.append("Group label crosses its column at row " + str(i + 1))
        self._line(side - 28, floor, width - side + 28, floor, GRID, 3)
        for i, tick in enumerate(ticks):
            x = start + i * plot_width // 2
            self._label("tick-" + str(i), x, 273, tick, 35, MUTED, align="middle")
            self._line(x, 290, x, floor, GRID, 3)
        for i, (row, position) in enumerate(zip(rows, positions)):
            x = start + round(position * plot_width)
            y = 312 + i * step + step // 2
            shade = CHECK if i % 2 else PRIMARY
            if i % 2 == 0:
                pair = start + round(positions[i + 1] * plot_width)
                self._line(x, y, pair, y + step, "#90A8B5", 5)
            self._point(i, x, y, shade)
            self._label(f"analysis-{i}", analysis, y + 14, row["analysis"].capitalize(), 39, shade)
            for key, edge in zip(COLUMNS, edges):
                self._label(f"{key}-{i}", edge, y + 14, _field(row, key), 40, align="end")

    def _font(self, size, bold):
        key = (size, bold)
        if key not in self.cache:
            self.cache[key] = self.fonts.truetype(str(self.paths[int(bold)]), size)
        return self.cache[key]

    def _width(self, text, size, bold=False):
        return round(self._font(size, bold).getlength(text))

    def _label(self, tag, x, y, text, size, color=NAVY, bold=False, align="start"):
        anchor = {"start": "ls", "middle": "ms", "end": "rs"}[align]
        args = dict(font=self._font(size, bold), anchor=anchor)
        bounds = self.pen.textbbox((x, y), text, **args)
        if any(ord(c) not in self.alphabets[int(bold)] for c in text):
            self.problems.append("Missing font glyph in " + tag)
        self.pen.text((x, y), text, fill=color, **args)
        self.boxes.append((tag, bounds))
        node = ET.SubElement(self.root, "text", {"id": tag, "x": str(x), "y": str(y),
                             "font-family": "DejaVu Sans, sans-serif", "font-size": str(size),
                             "font-weight": "700" if bold else "400", "fill": color,
                             "text-anchor": align, "xml:space": "preserve"})
        node.text = text

    def _block(self, x, y, right, bottom, color):
        self.pen.rectangle((x, y, right - 1, bottom - 1), fill=color)
        ET.SubElement(self.root, "rect", x=str(x), y=str(y), width=str(right - x),
                      height=str(bottom - y), fill=color)

    def _line(self, x, y, x2, y2, color, width):
        self.pen.line((x, y, x2, y2), fill=color, width=width)
        ET.SubElement(self.root, "line", {"x1": str(x), "y1": str(y), "x2": str(x2),
                      "y2": str(y2), "stroke": color, "stroke-width": str(width)})

    def _point(self, i, x, y, color):
        tag = "estimate-" + str(i)
        if i % 2:
            vertices = [(x, y - 21), (x + 21, y), (x, y + 21), (x - 21, y)]
            self.pen.polygon(vertices, fill=color)
            ET.SubElement(self.root, "polygon", id=tag, fill=color,
                          points=" ".join(f"{a},{b}" for a, b in vertices))
        else:
            self.pen.ellipse((x - 18, y - 18, x + 18, y + 18), fill=color)
            ET.SubElement(self.root, "circle", id=tag, cx=str(x), cy=str(y), r="18", fill=color)
        self.marks.append((x, y, color))
        self.boxes.append((tag, (x - 21, y - 21, x + 21, y + 21)))

    def write(self, folder):
        info = self.png.PngInfo()
        info.add_itxt("estimates", json.dumps(self.evidence, ensure_ascii=False, sort_keys=True))
        self.canvas.save(folder / "comparison.png", pnginfo=info, dpi=(DPI, DPI))
        raw = ET.tostring(self.root, encoding="utf-8", xml_declaration=True)
        (folder / "comparison.svg").write_bytes(raw)

    def assess(self, folder):
        issues = self.problems.copy()
        live = []
        width, height = self.canvas.size
        for name, (l, t, r, b) in sorted(self.boxes, key=lambda entry: entry[1][1]):
            if min(l, t, width - r, height - b) < 8:
                issues.append("Clipped margin at " + name)
            live = [(prev, box) for prev, box in live if box[3] + 4 > t]
            for prev, (pl, _, pr, _) in live:
                if l < pr + 8 and r + 8 > pl:
                    issues.append(f"Overlap between {prev} and {name}")
            live.append((name, (l, t, r, b)))
        with self.image.open(folder / "comparison.png") as saved:
            dpi = list(saved.info.get("dpi", (0, 0)))
            if min(dpi) < 300:
                issues.append("Insufficient print resolution")
            ink = []
            for x, y, color in self.marks:
                sample = saved.crop((x - 14, y - 14, x + 15, y + 15)).tobytes()
                count = sample.count(bytes.fromhex(color[1:]))
                if count < 400:
                    issues.append("Insufficient mark pixels at row " + str(len(ink) + 1))
                ink.append(count)
        return dict(issues=issues, width=width, height=height, dpi=dpi, ink_pixels=ink,
                    measured_boxes=len(self.boxes), expanded=self.evidence["expanded"])


def render(rows, measure, unit, folder):
    _validate(rows, measure, unit)
    folder = delivery.safe(folder)
    folder.mkdir(parents=True, exist_ok=True)
    attempts = []
    chosen = 0
    stage = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
    stage.mkdir(parents=True, exist_ok=True)
    try:
        for expanded in (False, True):
            plate = Plate(rows, measure, unit, expanded)
            plate.write(stage)
            attempts.append(plate.assess(stage))
            if not expanded or len(attempts[1]["issues"]) < len(attempts[0]["issues"]):
                chosen = int(expanded)
                for suffix in ("png", "svg"):
                    leaf = "comparison." + suffix
                    delivery.replace(folder / leaf, stage / leaf)
            del plate
            if not attempts[chosen]["issues"]:
                break
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    return dict(issues=attempts[chosen]["issues"], attempts=attempts, chosen=chosen)


def verify_plate(rows, measure, unit, folder):
    """Compare vector text and geometry, then recompute and compare every raster pixel."""
    _validate(rows, measure, unit)
    folder = delivery.safe(folder)
    for leaf in ("comparison.png", "comparison.svg"):
        delivery.safe(folder / leaf)
    image = _libraries()[0]
    try:
        with image.open(folder / "comparison.png") as saved:
            proof = json.loads(saved.info["estimates"])
            if type(proof["expanded"]) is not bool:
                raise ValueError("Invalid plate layout")
            plate = Plate(rows, measure, unit, proof["expanded"])
            if proof != plate.evidence:
                raise ValueError("PNG measurement evidence differs")
            if (saved.format != "PNG" or saved.mode != "RGB" or saved.size != plate.canvas.size or
                    any(abs(v - DPI) > 0.013 for v in saved.info.get("dpi", (0, 0)))):
                raise ValueError("PNG format, resolution or dimensions changed")
            for y in range(0, saved.height, 256):
                block = (0, y, saved.width, min(y + 256, saved.height))
                if saved.crop(block).tobytes() != plate.canvas.crop(block).tobytes():
                    raise ValueError("PNG pixels differ from the recorded estimates")
        raw = (folder / "comparison.svg").read_bytes()
        root = ET.fromstring(raw)
        labels = {node.get("id"): node.text for node in root.iter(NS + "text")}
        for index, row in enumerate(rows):
            for key in COLUMNS:
                if labels.get(f"{key}-{index}") != _field(row, key):
                    raise ValueError("SVG value differs in " + key)
        if raw != ET.tostring(plate.root, encoding="utf-8", xml_declaration=True):
            raise ValueError("SVG labels or mark geometry changed")
    except (ET.ParseError, OSError, KeyError, TypeError, UnicodeError) as exc:
        raise ValueError("The saved comparison is unreadable or incomplete") from exc
    return True


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="Draw or verify a paired analysis figure from a JSON row list.")
    cli.add_argument("rows", type=Path)
    cli.add_argument("directory", type=Path)
    cli.add_argument("--measure", required=True)
    cli.add_argument("--unit", required=True)
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    try:
        observations = json.loads(args.rows.read_text(encoding="utf-8"))
        options = (observations, args.measure, args.unit, args.directory)
        audit = {} if args.verify else render(*options)
        audit["verified"] = verify_plate(*options)
    except (KeyError, ValueError, ImportError, OSError) as error:
        cli.error(str(error))
    print(json.dumps(audit))
    sys.exit(2 if audit.get("issues") else 0)
