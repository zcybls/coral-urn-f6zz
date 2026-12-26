import sys; sys.dont_write_bytecode = True

import secrets
import argparse
import migration
import review
from fit_room import fingerprint, inventory
from delivery import output_name, safe, replace, read_json
import contextlib
import json
import math
from collections import Counter
import hashlib
from pathlib import Path
import re
import shutil
import tempfile
import xml.etree.ElementTree as ET
from zipfile import ZipFile

try:
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION, XL_TICK_LABEL_POSITION
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE, MSO_SHAPE_TYPE, PP_PLACEHOLDER
    from pptx.enum.text import MSO_AUTO_SIZE, MSO_ANCHOR, PP_ALIGN
    from pptx.oxml.xmlchemy import OxmlElement
    from pptx.util import Pt
except ImportError:
    Presentation = None

try:
    from fit_room import insist, launch, local_path, store
    from master_map import (choose_ink, discover_inputs, discover_template, layout_directory, prior_name,
                            presentation_source, preserve, probe, ratio)
    from slide_metrology import inspect_deck
except ImportError:
    raise

try:
    from PIL import Image, ImageOps, ImageChops
except ImportError:
    Image = None

try:
    with contextlib.redirect_stdout(sys.stderr):
        import pymupdf as pdf
except ImportError:
    pdf = None
except OSError:
    pdf = None


DENSITY = 300


def starter_pages(case, found):
    """Prefer full-fidelity migration. For a paper, show one short, sourced excerpt."""
    plan = {"canvas": case.get("canvas") or found["canvas"]}
    if case.get("leaves"):
        plan["leaves"] = case["leaves"]
    if found["prior_deck"] and (prior_name(case) or not case.get("leaves")):
        plan["prior_deck"] = case.get("prior_deck") or found["prior_deck"]
        if "slides" in case or not any(case.get(k) for k in ("pages", "migration", "leaves")):
            plan["slides"] = case.get("slides", [])
    elif not plan.get("leaves"):
        plan["leaves"] = [{"form": "opening", "headline": "Source review"}]
        for item in found["paper_index"]:
            excerpt = next((row for row in item["pages"] if row.get("excerpt")), None)
            if excerpt:
                quote = excerpt["excerpt"]
                plan["leaves"].append({"form": "briefing", "headline": "Paper excerpt",
                                       "points": [quote],
                                       "evidence": [{"source": item["source"], "page": excerpt["page"],
                                                     "quote": quote}]})
                break
        else:
            found["warnings"].append("No readable passage or draft was found. The starter contains a cover only.")
    return plan


def paper_preview(number, raw):
    preview = review.normalized(raw)
    # Keep a complete sentence or a bounded sequence of complete words.
    head = re.split(r"(?<=[.!?])\s+", preview, maxsplit=1)[0]
    excerpt = head if len(head) <= 200 else head[:201].rsplit(" ", 1)[0]
    if len(excerpt) > 200:
        excerpt = ""
    return {"page": number, "preview": preview[:350], "excerpt": excerpt}


def inspect_inputs(options):
    """Write a stable work-only inventory. Never create slide or note parts in the input."""
    root, work, release = (safe(p) for p in (options.inbox, options.bench, options.release))
    roots = (root, work, release)
    insist(len(set(roots)) == 3 and not any(x in y.parents for x in roots for y in roots),
           "Use disjoint input, work and output folders")
    hashes = inventory(root)
    case = read_json(root / "case.json") if (root / "case.json").is_file() else {}
    found = discover_inputs(root, case)
    design = root / found["canvas"]
    layouts = layout_directory(design)
    default = next((r["index"] for r in layouts if r["type"] == "blank"), 0)
    info = probe(design, case.get("layout_index", default))
    found.update(template=found["canvas"], layouts=layouts, profile=info,
                 source_hashes=hashes, prior_slides=[], paper_index=[])
    found["warnings"].extend(info["warnings"])
    if found["prior_deck"] and Presentation is not None:
        prior = Presentation(str(root / found["prior_deck"]))
        for number, slide in enumerate(prior.slides, 1):
            found["prior_slides"].append({
                "page": number, "title": slide.shapes.title.text if slide.shapes.title is not None else "",
                "placeholders": [{"index": item.placeholder_format.idx, "name": item.name,
                                  "text": item.text if item.has_text_frame else ""}
                                 for item in slide.placeholders],
                "notes": review.notes_text(slide)})
    for name in found["papers"]:
        path = root / name
        entry = {"source": name, "pages": []}
        found["paper_index"].append(entry)
        try:
            if path.suffix.lower() == ".pdf":
                if pdf is None:
                    found["warnings"].append("PyMuPDF unavailable for indexing " + name)
                    continue
                with pdf.open(str(path)) as book:
                    for no, page in enumerate(book, 1):
                        entry["pages"].append(paper_preview(no, page.get_text()))
            else:
                from fit_room import read_text
                for no, text in enumerate(read_text(path).split("\f"), 1):
                    entry["pages"].append(paper_preview(no, text))
        except (ValueError, OSError, RuntimeError) as exc:
            found["warnings"].append(f"Cannot index {name} ({type(exc).__name__})")
    insist(inventory(root) == hashes, "Input changed during inspection")
    work.mkdir(parents=True, exist_ok=True)
    starter = starter_pages(case, found)
    found["starter"] = "pages.starter.json"
    replace(work / found["starter"], (json.dumps(starter, indent=2, ensure_ascii=False) + "\n").encode())
    lines = ["# Slide adaptation inventory", "", "Starter worksheet " + found["starter"], "",
             "Template " + found["canvas"],
             "Prior deck " + (found["prior_deck"] or "none selected"), "", "## Layouts", ""]
    lines.extend(f'- {item["index"]} {item["name"]} ({item["type"]})' for item in layouts)
    lines.extend(["", "## Prior slides", ""])
    for slide in found["prior_slides"]:
        lines.append(f'- Page {slide["page"]} {slide["title"]}')
        lines.extend(f'  - Placeholder {item["index"]} {item["name"]} {item["text"]}'
                     for item in slide["placeholders"])
    for item in found["paper_index"]:
        lines.extend(["", "## " + item["source"], ""])
        lines.extend(f'- Page {row["page"]} {row["preview"]}' for row in item["pages"])
    lines.extend(["", "## Review reminders", ""] + ["- " + m for m in found["warnings"]])
    replace(work / "input_inventory.json", (json.dumps(found, indent=2, ensure_ascii=False) + "\n").encode())
    replace(work / "input_inventory.md", ("\n".join(lines) + "\n").encode())
    return found


def dimensions(w, h):
    if min(w, h) <= 0 or max(w, h) > 32000 or w * h > 30000000:
        raise ValueError("Select a smaller, nonempty figure region")


def fractions(region):
    if region is None:
        return [0.0, 0.0, 1.0, 1.0]
    if (not isinstance(region, (list, tuple)) or len(region) != 4 or
            any(type(v) not in (int, float) or not math.isfinite(v) for v in region)):
        raise ValueError("Use four finite fractional edges")
    l, t, r, b = region
    if not (0 <= l < r <= 1 and 0 <= t < b <= 1):
        raise ValueError("Figure edges must be increasing within the page")
    return list(region)


def dominant(page):
    """Find a connected illustration on a prose page in displayed coordinates."""
    words = page.get_text("words")
    plain = " ".join(w[4] for w in words)
    if len(words) < 28 and len(plain) < 160:
        return page.rect, "page ink"
    canvas = page.rect
    area = canvas.get_area()
    rotation = page.rotation_matrix
    candidates = []
    objects = [img["bbox"] for img in page.get_image_info()]
    objects.extend(path["rect"] for path in page.get_drawings())
    if len(objects) > 6000:
        raise ValueError("Complex page needs an explicit fractional region")
    for box in objects:
        rect = pdf.Rect(box) * rotation
        rect = (rect + (-1, -1, 1, 1)) & canvas
        if rect.is_empty or rect.get_area() >= area * .94:
            continue
        nearby = rect + (-8, -8, 8, 8)
        remaining = []
        for cluster in candidates:
            if nearby.intersects(cluster):
                rect |= cluster
            else:
                remaining.append(cluster)
        candidates = remaining + [rect]
        if len(candidates) > 500:
            raise ValueError("Many disconnected illustrations require a figure region")
    candidates = [c for c in candidates if c.get_area() > area * .015 and min(c.width, c.height) > 14]
    candidates.sort(key=lambda rect: rect.get_area(), reverse=True)
    if not candidates or (len(candidates) > 1 and
                          candidates[1].get_area() >= .65 * candidates[0].get_area()):
        raise ValueError("Cannot isolate one dominant figure. Supply a page region")
    figure = candidates[0]
    # Expand to nearby short axis and legend lines, excluding prose and caption lines.
    labels = {}
    for word in words:
        labels.setdefault(tuple(word[5:7]), []).append(word)
    halo = figure + (-46, -25, 46, 25)
    for line in labels.values():
        phrase = " ".join(w[4] for w in line)
        if len(phrase) > 65 or len(line) > 9 or re.match(r"(?i)^(?:fig(?:ure)?\.?|table)\s*\d", phrase):
            continue
        line_box = pdf.Rect(line[0][:4]) * rotation
        for word in line[1:]:
            line_box |= pdf.Rect(word[:4]) * rotation
        if halo.intersects(line_box):
            figure |= line_box
    return (figure + (-4, -4, 4, 4)) & canvas, "dominant illustration"


def from_pdf(source, number, edges):
    if pdf is None:
        raise ValueError("PDF extraction requires PyMuPDF")
    with contextlib.redirect_stdout(sys.stderr), pdf.open(str(source)) as book:
        if book.needs_pass or number > book.page_count:
            raise ValueError("PDF page unavailable or encrypted")
        page = book[number - 1]
        canvas = page.rect
        if edges is None:
            area, method = dominant(page)
        else:
            area = pdf.Rect(*(f * length for f, length in
                              zip(fractions(edges), [canvas.width, canvas.height] * 2)))
            method = "selected illustration"
        factor = DENSITY / 72
        dimensions(math.ceil(area.width * factor) + 1, math.ceil(area.height * factor) + 1)
        pix = page.get_pixmap(clip=area, dpi=DENSITY, alpha=False, colorspace=pdf.csRGB, annots=False)
        raw = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        origin = (pix.x, pix.y)
        page_size = (canvas.width * factor, canvas.height * factor)
    # White trim with a narrow breathing margin. Keep coloured and dark backgrounds.
    ink = ImageChops.invert(raw).convert("L").point(lambda n: 255 if n > 5 else 0).getbbox()
    if not ink:
        raise ValueError("No visible figure ink in the PDF selection")
    l, t, r, b = ink
    crop = (max(0, l - 4), max(0, t - 4), min(raw.width, r + 4), min(raw.height, b + 4))
    actual = [max(0.0, min(1.0, (v + origin[i % 2]) / page_size[i % 2]))
              for i, v in enumerate(crop)]
    return raw.crop(crop), actual, method, DENSITY


def from_raster(source, edges):
    with Image.open(source) as file:
        dimensions(*file.size)
        if getattr(file, "n_frames", 1) != 1:
            raise ValueError("Supply a single still image")
        resolution = file.info.get("dpi")
        image = ImageOps.exif_transpose(file).convert("RGBA")
    w, h = image.size
    l, t, r, b = fractions(edges)
    crop = (math.floor(w*l), math.floor(h*t), math.ceil(w*r), math.ceil(h*b))
    actual = [v / d for v, d in zip(crop, [w, h] * 2)]
    if resolution and min(resolution) > 0 and abs(resolution[0]-resolution[1]) < .5:
        density = round(resolution[0], 2)
    else:
        density = None
    return image.crop(crop), actual, "native pixels" if edges is None else "selected pixels", density


def paper_colour(image):
    probe = image.convert("RGBA").resize((64, 64))
    pixels = probe.tobytes()
    bright = total = overall = 0
    for i in range(64 * 64):
        x, y = i % 64, i // 64
        red, green, blue, alpha = pixels[4*i:4*i+4]
        white = alpha >= 245 and min(red, green, blue) >= 238
        overall += white
        if min(x, y, 63-x, 63-y) < 4:
            bright += white
            total += 1
    return bright / total >= .65 or overall / (64 * 64) >= .8


def extract_figure(source: Path, destination: Path, page: int = 1, region=None) -> dict:
    source, destination = Path(source), Path(destination)
    if destination.suffix.lower() != ".png" or destination.resolve() == source.resolve():
        raise ValueError("Specify a separate PNG destination")
    if destination.exists() and destination.samefile(source):
        raise ValueError("Destination aliases the original")
    if type(page) is not int or page < 1:
        raise ValueError("The first page is numbered 1")
    fractions(region)
    if Image is None:
        raise ValueError("Figure extraction requires Pillow")
    if source.suffix.lower() == ".pdf":
        image, bounds, mode, dpi = from_pdf(source, page, region)
    else:
        if page != 1:
            raise ValueError("Page selection is only available for PDFs")
        image, bounds, mode, dpi = from_raster(source, region)
    dimensions(*image.size)
    if not image.getbbox() or all(low == high for low, high in image.getextrema()):
        raise ValueError("Figure selection contains no distinguishable marks")
    destination.parent.mkdir(parents=True, exist_ok=True)
    image.save(destination, format="PNG", **({"dpi": (dpi, dpi)} if dpi else {}))
    return {"width": image.width, "height": image.height, "aspect": image.width / image.height,
            "white": paper_colour(image), "dpi": dpi, "page": page, "method": mode,
            "crop": bounds}


def command(argv=None):
    cli = argparse.ArgumentParser(description="Extract one paper figure as a native or 300 DPI PNG.")
    cli.add_argument("source", type=Path)
    cli.add_argument("destination", type=Path)
    cli.add_argument("--sheet", type=int, default=1, help="One-based PDF page")
    cli.add_argument("--window", nargs=4, type=float, metavar=("LEFT", "TOP", "RIGHT", "BOTTOM"),
                     help="Fractional bounds on the displayed page or raster")
    args = cli.parse_args(argv)
    try:
        result = extract_figure(args.source, args.destination, args.sheet, args.window)
    except (ValueError, OSError, RuntimeError) as exc:
        cli.error(str(exc))
    print(json.dumps(result))


A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
C = "{http://schemas.openxmlformats.org/drawingml/2006/chart}"
NUMBER = re.compile(r"[+−-]?(?:\d+(?:[.,]\d+)*|\.\d+)(?:[Ee][+-]?\d+)?[%‰]?|[₀-₉]+")
FLOOR = {"title": 19, "claim": 16, "body": 13, "cell": 11, "caption": 10, "metric": 16}


def text(value):
    insist(type(value) in (str, int, float) and str(value).strip() and
           (not isinstance(value, float) or -float("inf") < value < float("inf")),
           "Supply visible slide text or a finite measurement")
    return str(value)


def lines(items):
    insist(isinstance(items, list) and items, "Provide one or more text entries")
    return "\n".join(text(t) for t in items)


def screen(title, case_id):
    label = str(case_id)
    insist(not label or not re.search(r"(?<!\w)" + re.escape(label) + r"(?!\w)", title, re.I),
           "Internal identifier on cover")


def numeric_ledger(path, include_charts=False):
    values = Counter()
    with ZipFile(path) as package:
        for key in package.namelist():
            if re.fullmatch(r"ppt/slides/slide\d+\.xml", key):
                for para in ET.fromstring(package.read(key)).iter(A + "p"):
                    line = "".join(n.text or "" for n in para.iter(A + "t"))
                    values.update(NUMBER.findall(line))
            elif include_charts and re.fullmatch(r"ppt/(?:imported/)?charts/chart\d+\.xml", key):
                for point in ET.fromstring(package.read(key)).iter(C + "v"):
                    values.update(NUMBER.findall(point.text or ""))
    return values


def remove_samples(deck):
    ids = deck.slides._sldIdLst
    for slide_id in list(ids):
        deck.part.drop_rel(slide_id.rId)
        ids.remove(slide_id)


def inherit_pages(path, pictures=None):
    source = Presentation(str(path))
    leaves = []
    for page_no, slide in enumerate(source.slides, 1):
        heading = slide.shapes.title
        words, tables, photos = [], [], []
        for shape in slide.shapes:
            if shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
                insist(not shape.rotation and not any((shape.crop_left, shape.crop_right,
                       shape.crop_top, shape.crop_bottom)), "Map rotated or cropped source pictures explicitly")
                photos.append(shape.image.blob)
            elif shape.has_table:
                tables.append([[cell.text for cell in row.cells] for row in shape.table.rows])
            elif shape.has_text_frame and shape.text.strip():
                if heading is None or shape.shape_id != heading.shape_id:
                    words.append(shape.text)
            elif shape.has_chart or not shape.is_placeholder:
                raise ValueError("Supply a reviewed page map for non-text source media")
        title = heading.text if heading is not None else ""
        if not title.strip() and words:
            title = words.pop(0)
        insist(title.strip() and len(tables) + len(photos) <= 1,
               "Provide a reviewed heading or media allocation")
        leaf = {"headline": title, "origin_page": page_no}
        if photos:
            insist(pictures is not None, "Supply a reviewed source picture allocation")
            pictures[page_no] = photos[0]
            leaf.update(form="exhibit", points=words)
        elif tables:
            leaf.update(form="grid", matrix=tables[0], foot="\n".join(words))
        elif page_no == 1:
            leaf.update(form="opening", byline="\n".join(words))
        else:
            insist(words, "No content on a migrated slide")
            leaf.update(form="briefing", points=words)
        leaves.append(leaf)
    return leaves


def scaled_color(first, second, fraction):
    return "".join("%02X" % round(int(first[i:i+2], 16) * (1 - fraction)
                                 + int(second[i:i+2], 16) * fraction) for i in (0, 2, 4))


def within(a, b, tolerance=0.05):
    return (a[0] >= b[0] - tolerance and a[1] >= b[1] - tolerance and
            a[0] + a[2] <= b[0] + b[2] + tolerance and a[1] + a[3] <= b[1] + b[3] + tolerance)


def divide(box, count, gap=12, horizontal=True):
    x, y, w, h = box
    step = ((w if horizontal else h) - gap * (count - 1)) / count
    insist(step > 0, "No room for the selected layout")
    for j in range(count):
        offset = j * (step + gap)
        yield [x + offset, y, step, h] if horizontal else [x, y + offset, w, step]


def contain(cage, ar):
    x, y, w, h = cage
    insist(min(w, h, ar) > 0, "No room left for the figure")
    dx = min(w, h * ar)
    dy = dx / ar
    return [x + (w - dx) / 2, y + (h - dy) / 2, dx, dy]


def ptbox(box):
    return [Pt(val) for val in box]


class Composer:
    def __init__(self, deck, info, page, shrink):
        self.deck, self.info, self.page = deck, info, page
        self.frames, self.contrasts, self.pictures = [], [], []
        self.limit, self.shrink = info["safe_box"], shrink
        self.slide = deck.slides.add_slide(deck.slide_layouts[info["layout_index"]])
        self.bg = info["background"]
        self.fg = info["text_ink"]
        self.accent = choose_ink(info["accent"], self.bg)
        self.wash = scaled_color(self.bg, self.accent, 0.09)

    def text_shape(self, key, area, kind):
        slots = {"summary": (PP_PLACEHOLDER.BODY, PP_PLACEHOLDER.OBJECT),
                 "byline": (PP_PLACEHOLDER.SUBTITLE,), "source": (PP_PLACEHOLDER.FOOTER,)}
        types = ((PP_PLACEHOLDER.TITLE, PP_PLACEHOLDER.CENTER_TITLE)
                 if kind == "title" else slots.get(key, ()))
        for dest in self.slide.placeholders:
            if dest.placeholder_format.type in types and migration.empty_slot(dest):
                migration.position(dest, ptbox(area))
                # Preserve plan reading order even when a layout puts its body before the title.
                dest._element.getparent().insert_element_before(dest._element, "p:extLst")
                return dest
        shape = self.slide.shapes.add_textbox(*ptbox(area))
        shape.name = key
        return shape

    def block(self, name, box, color, rounded=False):
        insist(within(box, self.limit) and min(box[2:]) > 0, "Decoration outside usable area")
        shape = self.slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE if rounded
                                            else MSO_SHAPE.RECTANGLE, *ptbox(box))
        shape.name = name
        shape.fill.solid()
        shape.fill.fore_color.rgb = RGBColor.from_string(color)
        shape.line.fill.background()
        if rounded:
            shape.adjustments[0] = 0.055
        shape.text_frame.auto_size = MSO_AUTO_SIZE.NONE
        return shape

    def words(self, key, area, content, size, kind="body", color=None, backing=None,
              bold=False, center=False, cell=None):
        content = text(content)
        insist(within(area, self.limit) and min(area[2:]) > 0, "Text box outside usable area")
        title_slot = False
        if cell is None:
            holder = self.text_shape(key, area, kind)
            title_slot = holder.is_placeholder and kind == "title"
            frame = holder.text_frame
        else:
            frame = cell.text_frame
            cell.margin_top = cell.margin_bottom = Pt(2)
            cell.margin_left = cell.margin_right = Pt(5)
        context = backing or self.bg
        ink = choose_ink(color or self.fg, context)
        points = max(FLOOR[kind], round(size - self.shrink, 1))
        frame.clear()
        frame.word_wrap = True
        frame.auto_size = MSO_AUTO_SIZE.NONE
        frame.margin_left = frame.margin_right = Pt(0)
        frame.margin_top = frame.margin_bottom = Pt(0)
        if not title_slot:
            frame.vertical_anchor = MSO_ANCHOR.MIDDLE
        for index, line in enumerate(content.split("\n")):
            para = frame.add_paragraph() if index else frame.paragraphs[0]
            para.space_before = para.space_after = Pt(0)
            para.alignment = PP_ALIGN.CENTER if center else PP_ALIGN.LEFT
            para.line_spacing = 1.05
            if cell is None and holder.is_placeholder:
                # Master bullets would inject extra glyphs between planned lines of text.
                props = para._p.get_or_add_pPr()
                props.set("marL", "0")
                props.set("indent", "0")
                props.insert_element_before(OxmlElement("a:buNone"), "a:tabLst", "a:defRPr", "a:extLst")
            run = para.add_run()
            run.text = line
            run.font.name = self.info["font_family"]
            if not title_slot:
                run.font.size = Pt(points)
            run.font.bold = bold
            run.font.color.rgb = RGBColor.from_string(ink)
        if title_slot:
            points = migration.fit_title(holder, self.info["title_points"], self.shrink)
        self.frames.append(dict(page=self.page, key=key, box=area, text=content,
                                points=points, kind=kind))
        if cell is not None:
            self.contrasts.append({"key": key, "ink": ink, "base": context,
                                   "ratio": round(ratio(ink, context), 4)})

    def cards(self, area, entries, metrics, count=2):
        insist(isinstance(entries, list) and len(entries) in ((2, 3, 4) if metrics else (count,)),
               "The comparison group count must match the selected form")
        for i, (loc, entry) in enumerate(zip(divide(area, len(entries)), entries)):
            x, y, w, h = loc
            key = "measure" + str(i) if metrics else "column" + str(i)
            self.block(key + "-back", loc, self.wash, True)
            self.block(key + "-edge", [x + 12, y + 13, min(40, w * .3), 3], self.accent)
            if metrics:
                self.words(key + "-value", [x+12, y+h*.15, w-24, h*.30], entry["reading"],
                           26, "metric", self.accent, self.wash, True)
                self.words(key + "-name", [x+12, y+h*.46, w-24, h*.2], entry["measure"],
                           17, "claim", backing=self.wash, bold=True)
                if entry.get("detail"):
                    self.words(key + "-detail", [x+12, y+h*.68, w-24, h*.25], entry["detail"],
                               14, backing=self.wash)
            else:
                self.words(key + "-group", [x+13, y+22, w-26, h*.22], entry.get("group", entry.get("title")),
                           20, "claim", self.accent, self.wash, True)
                self.words(key + "-body", [x+13, y+24+h*.23, w-26, h*.77-40],
                           lines(entry["points"]), 17, backing=self.wash)

    def stages(self, area, entries):
        insist(isinstance(entries, list) and 3 <= len(entries) <= 5, "A horizontal flow needs three to five stages")
        gap = 19
        for i, (loc, entry) in enumerate(zip(divide(area, len(entries), gap), entries)):
            x, y, w, h = loc
            key = "stage-" + str(i + 1)
            item = {"title": entry} if isinstance(entry, str) else entry
            heading = item.get("title", item.get("label", item.get("group")))
            points = item.get("points", [item.get("detail", item.get("text", ""))])
            detail = lines(points) if any(points) else ""
            self.block(key + "-rule", [x, y+h*.18, w, 3], self.accent)
            self.words(key + "-title", [x, y+h*.21, w, h*.23], heading, 18, "claim",
                       self.accent, bold=True, center=True)
            if detail:
                self.words(key + "-body", [x, y+h*.46, w, h*.46], detail, 15, center=True)
            if i + 1 < len(entries):
                arrow = self.slide.shapes.add_shape(MSO_SHAPE.RIGHT_ARROW,
                         *ptbox([x+w+2, y+h*.18-4, gap-4, 11]))
                arrow.name = key + "-link"
                arrow.fill.solid()
                arrow.fill.fore_color.rgb = RGBColor.from_string(self.accent)
                arrow.line.fill.background()
                arrow.text_frame.auto_size = MSO_AUTO_SIZE.NONE

    def chart(self, area, leaf):
        data = review.chart_data(leaf)
        series = CategoryChartData()
        series.categories = data["categories"]
        for row in data["series"]:
            series.add_series(row["name"], row["values"])
        self.block("Measurement panel", area, "FFFFFF")
        x, y, w, h = area
        box = [x + 8, y + 6, w - 16, h - 12]
        holder = self.slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, *ptbox(box), series)
        holder.name = "Archived measurements"
        chart = holder.chart
        chart.has_title = False
        chart.has_legend = True
        chart.legend.position = XL_LEGEND_POSITION.BOTTOM
        chart.legend.include_in_layout = False
        chart.category_axis.tick_label_position = XL_TICK_LABEL_POSITION.LOW
        chart.value_axis.has_major_gridlines = True
        for font in (chart.category_axis.tick_labels.font, chart.value_axis.tick_labels.font, chart.legend.font):
            font.name = self.info["font_family"]
            font.size = Pt(max(11, 14 - self.shrink))
            font.color.rgb = RGBColor.from_string("193343")
        palette = ("125B78", "B04A1A", "217151", "6E4586", "865301", "556273")
        for i, item in enumerate(chart.series):
            item.invert_if_negative = False
            item.format.fill.solid()
            item.format.fill.fore_color.rgb = RGBColor.from_string(palette[i % len(palette)])
        self.frames.append(dict(page=self.page, key="measurement-chart", box=box,
                                text="", points=0, kind="chart"))


    def grid(self, area, matrix, wanted, reference_rows=(), emphasized_rows=()):
        insist(isinstance(matrix, list) and 2 <= len(matrix) <= 18 and
               all(isinstance(row, list) and len(row) == len(matrix[0]) for row in matrix)
               and 2 <= len(matrix[0]) <= 10, "A table needs a header and rectangular data")
        x, y, w, h = area
        rows, cols = len(matrix), len(matrix[0])
        for group in (reference_rows, emphasized_rows):
            insist(isinstance(group, (list, tuple)) and all(type(n) is int and 1 <= n < rows for n in group),
                   "Reference and emphasized indices must identify data rows")
        insist(not set(reference_rows).intersection(emphasized_rows), "A reference row cannot also be emphasized")
        h = min(h, rows * 49)
        y += (area[3] - h) * .35
        holder = self.slide.shapes.add_table(rows, cols, *ptbox([x, y, w, h]))
        holder.name = "Evidence table"
        table = holder.table
        table.first_row = table.horz_banding = table.vert_banding = False
        for i, row in enumerate(matrix):
            for j, value in enumerate(row):
                cell = table.cell(i, j)
                cell.fill.background()
                base = self.wash if i in emphasized_rows else self.bg
                if i in emphasized_rows:
                    cell.fill.solid()
                    cell.fill.fore_color.rgb = RGBColor.from_string(base)
                target = self.accent if i == 0 or i in emphasized_rows else wanted
                if value == "":
                    continue
                self.words("cell-%d-%d" % (i, j), [x + j*w/cols, y + i*h/rows, w/cols, h/rows],
                           value, 15 if i else 16, "cell", target, base,
                           i == 0 or i in emphasized_rows, j > 0, cell)
                if i in reference_rows:
                    for para in cell.text_frame.paragraphs:
                        for run in para.runs:
                            run.font.italic = True
        for k, weight in [(0, 2), (1, .8), (rows, 1.5)]:
            self.block("rule-" + str(k), [x, y + k*h/rows - (weight if k == rows else 0), w, weight],
                       self.accent)

    def exhibit(self, area, leaf, asset):
        raster, detail = asset
        x, y, w, h = area
        wide = detail["aspect"] >= 2.35
        if not leaf.get("points") and "art" not in leaf:
            fig, note = [x, y, w, h], None
        elif wide:
            fig = [x, y, w, h*.65]
            note = [x, y + h*.65 + 12, w, h*.35 - 12]
        else:
            fig = [x, y, w*.59, h]
            note = [x + w*.59 + 15, y, w*.41 - 15, h]
        tray = self.info["dark"] and detail["white"]
        box = contain([fig[0]+7, fig[1]+7, fig[2]-14, fig[3]-14], detail["aspect"])
        if tray:
            self.block("Paper tray", [box[0]-6, box[1]-6, box[2]+12, box[3]+12], "FFFFFF", True)
        image = self.slide.shapes.add_picture(str(raster), *ptbox(box))
        image.name = "Paper evidence"
        self.pictures.append(dict(box=box, crop=detail, white_tray=tray,
                                  placement="standalone" if note is None else "wide-top" if wide else "beside"))
        self.frames.append(dict(page=self.page, key="figure", box=box, text="", points=0,
                                kind="picture"))
        if note is not None:
            self.words("interpretation", note, lines(leaf["points"]), 17)

    def compose(self, leaf, asset):
        self._compose(leaf, asset)
        for part in list(self.slide.placeholders):
            if migration.empty_slot(part):
                part._element.getparent().remove(part._element)

    def _compose(self, leaf, asset):
        x, y, w, h = self.limit
        insist(w >= 275 and h >= 200, "Template chrome leaves too little space")
        form = leaf["form"]
        if form == "opening":
            self.block("Opening line", [x, y + h*.19, w*.16, 4], self.accent)
            self.words("cover", [x, y + h*.24, w, h*.37], leaf["headline"], 34, "title", bold=True)
            if leaf.get("byline"):
                self.words("byline", [x, y + h*.65, w, h*.24], leaf["byline"], 18)
            return
        head = min(82, h*.21)
        self.words("heading", [x, y, w, head - 7], leaf["headline"], 26, "title", bold=True)
        self.block("Section rule", [x, y+head, w, 1.8], self.accent)
        footer = min(60, h*.15) if leaf.get("foot") else 0
        if footer:
            self.words("source", [x, y+h-footer+4, w, footer-4], leaf["foot"], 12, "caption")
        area = [x, y + head + 16, w, h - head - 16 - footer]
        if form in ("scores", "versus", "triple"):
            self.cards(area, leaf["items"], form == "scores", 3 if form == "triple" else 2)
        elif form == "stages":
            self.stages(area, leaf.get("steps", leaf.get("items")))
        elif form == "chart":
            self.chart(area, leaf)
        elif form == "grid":
            self.grid(area, leaf["matrix"], leaf.get("cell_ink", self.fg),
                      leaf.get("reference_rows", []), leaf.get("emphasized_rows", []))
        elif form == "exhibit":
            self.exhibit(area, leaf, asset)
        elif form == "briefing":
            self.words("summary", area, lines(leaf["points"]), 19)
        else:
            raise ValueError("Unknown academic layout")


def validate_saved(path, profiles, identity, expected_count, figures):
    actual = Presentation(str(path))
    insist(len(actual.slides) == expected_count, "Slide count changed on reopen")
    observed = []
    with ZipFile(path) as archive:
        for ix, page in enumerate(actual.slides, 1):
            current = ET.fromstring(archive.read(str(page.part.partname).lstrip("/")))
            insist(not any(node.tag in (A + "normAutofit", A + "spAutoFit") for node in current.iter()),
                   "Automatic font or shape resizing detected")
            migration.validate_placeholders(page)
            if ix == 1:
                screen(" ".join(node.text or "" for node in current.iter(A+"t")), identity)
            info = profiles[ix-1]
            for shape in page.shapes:
                box = [shape.left.pt, shape.top.pt, shape.width.pt, shape.height.pt]
                insist(within(box, info["safe_box"]), "Saved shape crosses a protected area")
                if shape.has_table:
                    for row in shape.table.rows:
                        for cell in row.cells:
                            for p in cell.text_frame.paragraphs:
                                for run in p.runs:
                                    if run.text.strip():
                                        ink = str(run.font.color.rgb)
                                        back = (str(cell.fill.fore_color.rgb) if cell.fill.type is not None
                                                and int(cell.fill.type) == 1 else info["background"])
                                        insist(ratio(ink, back) >= 4.5,
                                               "Saved table run fails contrast")
                if shape.name == "Paper evidence":
                    source = figures[ix][1]
                    ar = shape.width / shape.height
                    drift = abs(ar / source["aspect"] - 1)
                    insist(drift <= .02, "Picture aspect changed by more than two percent")
                    observed.append({"page": ix, "distortion": drift})
    insist(len(observed) == len(figures), "Missing paper figure")
    return observed


def candidates(job, template, leaves, profiles, figures, folder, prior=None):
    reductions, history, best = {}, [], None
    font = job.get("ea_font", "Microsoft YaHei")
    insist(isinstance(font, str) and font.strip(), "Specify a valid East Asian typeface")
    for step in range(5):
        trial = folder / ("pass-%d" % step)
        trial.mkdir()
        deck = Presentation(presentation_source(template))
        remove_samples(deck)
        frames, breakdown, transfers = [], [], []
        if prior:
            transfers, frames, breakdown, distortion = migration.migrate(
                deck, Presentation(str(prior)), leaves, profiles, reductions, font)
        else:
            for number, (leaf, info) in enumerate(zip(leaves, profiles), 1):
                layout = Composer(deck, info, number, reductions.get(number, 0))
                layout.compose(leaf, figures.get(number))
                notes = review.spoken(leaf)
                if notes:
                    note_page = layout.slide.notes_slide
                    note_page.notes_text_frame.text = notes
                    migration.clean_text(note_page._element, font)
                migration.clean_text(layout.slide._element, font)
                frames.extend(layout.frames)
                breakdown.append({"page": number, "form": leaf["form"],
                                  "layout_index": info["layout_index"], "contrasts": layout.contrasts,
                                  "pictures": layout.pictures, "reduction_pt": layout.shrink})
        file = trial / "adapted.pptx"
        deck.save(str(file))
        migration.transplant(file, template, prior, transfers)
        preserve(template, file)
        if prior:
            migration.compare_prior(prior, file, leaves)
        else:
            distortion = validate_saved(file, profiles, job["case_id"], len(leaves), figures)
        w, h = profiles[0]["width"], profiles[0]["height"]
        geometry = {"width": w, "height": h, "frames": frames}
        try:
            feedback = inspect_deck(file, trial, frames, w, h)
        except (OSError, RuntimeError, ValueError) as failure:
            if best is None:
                raise
            history.append({"attempt": step, "kept": False, "issues": [type(failure).__name__],
                            "reduction_pt": dict(reductions)})
            break
        affected = {issue["page"] for issue in feedback["issues"]}
        keep = (best is None or (feedback["renderer"] == best["render"]["renderer"]
                                 and affected <= {i["page"] for i in best["render"]["issues"]}
                                 and feedback["score"] < best["render"]["score"]))
        history.append({"attempt": step, "score": feedback["score"], "kept": keep,
                        "sha256": hashlib.sha256(file.read_bytes()).hexdigest(),
                        "issues": feedback["issues"], "reduction_pt": dict(reductions)})
        if not keep:
            break
        best = {"file": file, "render": feedback, "breakdown": breakdown,
                "geometry": geometry, "aspect": distortion}
        if not feedback["issues"] or not feedback["renderer"]:
            break
        if step == 4:
            break
        eligible = {i["page"] for i in feedback["issues"] if i.get("key") not in ("page-count", "aspect", "blank")
                    and (not prior or leaves[i["page"] - 1]["mode"] == "edit")}
        if not eligible:
            break
        for page in eligible:
            reductions[page] = reductions.get(page, 0) + 1
    return best, history


def adapt(job, inputs, stage, work):
    if not job.get("canvas"):
        job = dict(job, canvas=discover_template(inputs, job))
    if prior_name(job) and not job.get("prior_deck"):
        job = dict(job, prior_deck=prior_name(job))
    template = local_path(inputs, job["canvas"])
    if Presentation is None:
        insist(template.is_file(), "Install python-pptx and provide the missing template for inspection")
        report = probe(template, job.get("layout_index", 0))
        store(stage / "template_probe.json", {report["layout_index"]: report})
        return {"layout_probe": "template_probe.json", "renderer": None}, [
            "Install python-pptx to adapt an editable presentation. Template inspection is available."]
    base = Presentation(presentation_source(template))
    prior = local_path(inputs, job["prior_deck"]) if job.get("prior_deck") else None
    leaves = job.get("leaves")
    pictures = {}
    modes = migration.page_specs(job, Presentation(str(prior)), base) if prior else None
    if modes:
        leaves = modes
    insist(isinstance(leaves, list) and leaves, "Provide an ordered page plan or a migration source")
    preferred = next((idx for idx, layout in enumerate(base.slide_layouts)
                      if layout._element.get("type") == "blank"), 0)
    indices = [leaf.get("layout_index", job.get("layout_index", preferred)) for leaf in leaves]
    table = {index: probe(template, index) for index in sorted(set(indices))}
    profiles = [table[i] for i in indices]
    warnings = sorted({note for record in table.values() for note in record["warnings"]})
    problems = []
    store(stage / "template_probe.json", table)
    figures = {}
    folder = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
    folder.mkdir(parents=True, exist_ok=True)
    try:
        scratch = Path(folder)
        for no, leaf in enumerate(leaves, 1):
            if leaf["form"] == "exhibit":
                if no in pictures:
                    src = scratch / ("embedded-%d.img" % no)
                    src.write_bytes(pictures[no])
                else:
                    src = local_path(inputs, leaf["art"])
                dest = scratch / ("source-%d.png" % no)
                detail = extract_figure(src, dest, leaf.get("sheet", 1), leaf.get("window"))
                if no in pictures:
                    detail["source_page"] = no
                    detail["source_sha256"] = hashlib.sha256(pictures[no]).hexdigest()
                figures[no] = (dest, detail)
        selected, history = candidates(job, template, leaves, profiles, figures, scratch, prior if modes else None)
        file, render = selected["file"], selected["render"]
        counts = numeric_ledger(prior, True) if prior else Counter()
        saved = numeric_ledger(file, bool(modes))
        # Explicit placeholder updates are checked against the exact prior objects on reopen.
        expected = counts.copy()
        if modes:
            for entry in selected["breakdown"]:
                for edit in entry["changes"]:
                    expected.subtract(NUMBER.findall(edit["old"]))
                    expected.update(NUMBER.findall(edit["new"]))
        missing = expected - saved
        insist(not missing, "Migration omitted source numbers: " + ", ".join(missing.elements()))
        if not render["renderer"]:
            warnings.append(render["reason"] or "No presentation renderer available")
        for trial in history:
            if not trial["kept"] and trial["issues"] and isinstance(trial["issues"][0], str):
                warnings.append("The last render failed. Kept the earlier proof (" + trial["issues"][0] + ").")
        if render["issues"]:
            warnings.append("Review the slide geometry on pages " + ", ".join(
                str(page) for page in sorted({i["page"] for i in render["issues"]})))
        for name in render["previews"]:
            shutil.copyfile(file.parent / name, stage / name)
        if render["pdf"]:
            pdf_name = output_name(job, render["pdf"])
            destination = local_path(stage, pdf_name)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file.parent / render["pdf"], destination)
            render["pdf"] = pdf_name
        deck_name = output_name(job, "adapted.pptx")
        deck_path = local_path(stage, deck_name)
        deck_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(file, deck_path)
        winner = next(row for row in reversed(history) if row["kept"])
        insist(hashlib.sha256((deck_path).read_bytes()).hexdigest() == winner["sha256"],
               "Retained layout differs from the chosen attempt")
        after = probe(deck_path, indices[0])["hashes"]
        insist(after == profiles[0]["hashes"], "Protected XML changed at delivery")
        store(stage / "slide_frames.json", selected["geometry"])
        diff, index = review.verify_content(job, inputs, deck_path, leaves, modes, profiles)
        warnings.extend(note for page in diff for note in page.get("warnings", []))
        warnings = list(dict.fromkeys(warnings))
        audit = {"render": render, "attempts": history, "pages": selected["breakdown"],
                 "warnings": warnings, "diff": diff, "objects": index, "source_hashes": inventory(inputs),
                 "plan": job, "frame_sha256": fingerprint(stage / "slide_frames.json"),
                 "proof_sha256": fingerprint(stage / render["pdf"]) if render["pdf"] else None,
                 "protected_sha256": after, "master_unchanged": True,
                 "picture_checks": selected["aspect"], "migration_inventory": counts,
                 "delivered_numbers": saved, "omitted_numbers": missing, "issues": problems,
                 "selected_sha256": winner["sha256"],
                 "target_size_pt": [profiles[0]["width"], profiles[0]["height"]]}
        if prior:
            source = Presentation(str(prior))
            audit["source_size_pt"] = [source.slide_width.pt, source.slide_height.pt]
        review.export(stage, job, audit, deck_path)
        audit["artifact_sha256"] = inventory(stage)
        store(stage / "fit_audit.json", audit)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    return {"deck": deck_name, "audit": "fit_audit.json", "layout_probe": "template_probe.json",
            "frame_file": "slide_frames.json", "page_count": len(leaves), "protected_exact": True,
            "pdf": render["pdf"], "previews": render["previews"], "renderer": render["renderer"],
            "speaker_notes": "speaker_notes.md", "evidence_map": "evidence_map.json",
            "notes": "speaker_notes.md", "validation": "validation.json",
            "warnings": warnings, "anchor_status": review.anchor_status(diff),
            "page_diff": "page_diff.json", "report": "report.md",
            "reproduce": "reproduce.py", "object_audit": "object_audit.csv",
            "numeric_coverage": not missing, "layouts": [p["form"] for p in leaves]}, problems


if __name__ == "__main__":
    if sys.argv[1:2] in (["review"], ["verify"]):
        sys.exit(review.main(sys.argv[2:]))
    if sys.argv[1:2] == ["--crop"]:
        sys.exit(command(sys.argv[2:]))
    sys.exit(launch(adapt, "Fit academic slides to an existing master.", inspect_inputs, review.review))
