import sys; sys.dont_write_bytecode = True

import argparse
from functools import lru_cache
from io import BytesIO
from itertools import groupby
import json
import math
import os
from pathlib import Path
import re
from statistics import median

try:
    from PIL import Image, ImageColor, ImageDraw, ImageFont
except ImportError:
    Image = None


HAN = re.compile(r"[\u3000-\u303f\u3400-\u9fff\uf900-\ufaff\uff01-\uffef\U00020000-\U000323af]")
GROUP = re.compile(r"\([^()]*\)|\uff08[^\uff08\uff09]*\uff09|\S+\s*±\s*\S+")
QUANTITY = re.compile(
    r"(?:[<>≤≥≈±]\s*)?[+−-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+|[⁰¹²³⁴-⁹⁺⁻]+)?\s+"
    r"(?:[μµnmck]?(?:g|mol|U|[Ll]|m|M|Pa|W|Hz|Da|s)|°[CF]|℃|%|rpm|h|min)(?![A-Za-z])")
SAMPLE = re.compile(r"(?:[nN]\s*=\s*\d+|pH\s*\d+(?:\.\d+)?|in (?:vivo|vitro))")


def demand(condition, message):
    if not condition:
        raise ValueError(message)


def load_record(path):
    return json.loads(path.read_bytes())


def intersect(a, b):
    return max(a[0], b[0]) < min(a[2], b[2]) and max(a[1], b[1]) < min(a[3], b[3])


def border_color(image, zone):
    """Use a two-pixel exterior ring so the old text never biases the fill."""
    x, y, r, b = zone
    left, top = max(x - 2, 0), max(y - 2, 0)
    right, bottom = min(r + 2, image.width), min(b + 2, image.height)
    strips = ((left, top, right, y), (left, b, right, bottom),
              (left, y, x, b), (r, y, right, b))
    pixels = [image.getpixel((i, j)) for a, t, c, d in strips for j in range(t, d) for i in range(a, c)]
    demand(len(pixels) >= 8, "Leave room outside the zone to sample the background")
    color = tuple(round(median(channel)) for channel in zip(*pixels))
    demand(all(abs(v - m) <= 12 for pixel in pixels for v, m in zip(pixel, color)),
           "Nonuniform border. Use a model repair to preserve crossing lines or textures")
    return color


def contrast(ink, background):
    def luminance(rgb):
        channels = [v / 255 for v in rgb]
        linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
        return sum(a * b for a, b in zip(linear, (0.2126, 0.7152, 0.0722)))

    alpha = background[3] / 255
    visible = [255 + (v - 255) * alpha for v in background[:3]]
    dark, light = sorted((luminance(ink), luminance(visible)))
    return (light + 0.05) / (dark + 0.05)


def font_key(name):
    return re.sub(r"[\W_]+", "", name.casefold())


@lru_cache(maxsize=1)
def font_catalog():
    """Prefer regular system faces and avoid depending on a font-manager executable."""
    home = Path.home()
    folders = [Path("/usr/share/fonts"), Path("/usr/local/share/fonts"), home / ".local/share/fonts",
               home / ".fonts", Path("/System/Library/Fonts"), Path("/Library/Fonts"), home / "Library/Fonts"]
    if os.name == "nt":
        folders.extend([Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts",
                        home / "AppData/Local/Microsoft/Windows/Fonts"])
    sources = {p for folder in folders if folder.is_dir() for p in folder.rglob("*")
               if p.is_file() and p.suffix.lower() in (".ttf", ".otf", ".ttc", ".otc")}
    return sorted(sources, key=lambda p: (bool(re.search("bold|italic|oblique|thin|light", p.stem, re.I)),
                                          len(p.stem), p.as_posix()))


def font_candidates(requested, cjk):
    if requested:
        names = [requested] if isinstance(requested, str) else requested
        demand(isinstance(names, list) and all(isinstance(n, str) and n for n in names),
               "Specify a font family, a font path or a preference list")
    else:
        names = (["NotoSansCJK-Regular", "NotoSansSC-Regular", "msyh", "simsun", "PingFang"] if cjk else [])
        names += ["DejaVuSans", "arial", "LiberationSans-Regular", "NotoSans-Regular", "seguisym",
                  "NotoSansSymbols2-Regular"]
    for name in names:
        path = Path(name)
        if path.is_file() and path.suffix.lower() in (".ttf", ".otf", ".ttc", ".otc"):
            yield path
            continue
        key = font_key(path.stem)
        for file in font_catalog():
            if font_key(file.stem) == key:
                yield file
    # Family labels such as Microsoft YaHei may have unrelated filenames.
    keys = {font_key(name) for name in names}
    for file in font_catalog():
        if requested:
            try:
                family, _ = ImageFont.truetype(str(file), 18).getname()
            except OSError:
                continue
            if font_key(family) not in keys:
                continue
        yield file


def choose_font(text, options):
    """Require a face that supports the actual glyphs, including superscripts."""
    cjk = bool(HAN.search(text))
    script = "cjk" if cjk else "symbol" if not text.isascii() else "latin"
    family = (options.get("font") or options.get("font_path") or options.get(script + "_font")
              or options.get(script + "_family") or options.get(script) or options.get("font_family")
              or options.get("family") or options.get("preferred_fonts") or options.get("preferred_families"))
    if isinstance(family, dict):
        family = family.get(script, family.get("default"))
    seen = set()
    for path in font_candidates(family, cjk):
        if path in seen:
            continue
        seen.add(path)
        try:
            face = ImageFont.truetype(str(path), 32)

            def signature(c):
                mask = face.getmask(c, mode="L")
                return mask.size, bytes(mask)

            missing = signature("\U0010ffff")
            if all(signature(c) != missing and face.getmask(c).getbbox() is not None
                   for c in set(text) if not c.isspace()):
                return path
        except (OSError, ValueError):
            continue
    raise ValueError("No suitable font covers the requested text. Supply a matching TTF or OTF face")


def label_faces(text, options):
    """Select separate script runs when a CJK face lacks subscripts or scientific symbols."""
    groups = {}
    for c in text:
        if not c.isspace():
            kind = "cjk" if HAN.fullmatch(c) else "latin" if c.isascii() else "symbol"
            groups.setdefault(kind, set()).add(c)
    paths = {}
    for chars in groups.values():
        path = choose_font("".join(sorted(chars)), options)
        paths.update(dict.fromkeys(chars, path))
    return paths


def line_metrics(line, paths, fonts):
    """Measure mixed-script ink against one baseline, including negative bearings."""
    start = 0
    runs = []
    first = paths[next(c for c in line if not c.isspace())]
    for path, chars in groupby(line, key=lambda c: paths.get(c, first)):
        chunk = "".join(chars)
        face = fonts[path]
        x, y, r, b = face.getbbox(chunk, anchor="ls")
        runs.append((start, chunk, face, (start + x, y, start + r, b)))
        start += round(face.getlength(chunk))
    left, top, right, bottom = zip(*(run[3] for run in runs))
    return (min(left), min(top), max(right), max(bottom)), runs


def wraps(text):
    """Offer balanced breaks without splitting measurements, signs or sample sizes."""
    flat = text.replace("\n", " ")
    protected = [m.span() for regex in (QUANTITY, SAMPLE, GROUP) for m in regex.finditer(flat)]
    if "\n" in text:
        demand(text.count("\n") == 1 and all(line.strip() for line in text.split("\n")),
               "Use one or two nonempty label lines")
        demand(not any(a < text.index("\n") < b for a, b in protected), "A line break divides a scientific unit")
        yield text.split("\n")
        return
    yield [text]
    for i in range(1, len(text)):
        if any(a < i < b for a, b in protected):
            continue
        if text[i] == " " or (HAN.fullmatch(text[i - 1]) and HAN.fullmatch(text[i])):
            yield [text[:i].rstrip(), text[i:].lstrip()]


def fit_text(text, options, area):
    paths = label_faces(text, options)
    padding = options.get("padding", 2)
    low = options.get("min_font_size", options.get("min_font_px", options.get("minimum_px", 8)))
    if "minimum_pt" in options or "min_font_pt" in options:
        points = options.get("minimum_pt", options.get("min_font_pt"))
        low = max(low, math.ceil(points * options.get("dpi", 96) / 72))
    high = min(options.get("font_size", options.get("size", min(area.height, 64))),
               options.get("max_font_size", options.get("max_font_px", 1024)))
    demand(all(type(k) is int for k in (padding, low, high)) and padding >= 0 and 1 <= low <= high <= 1024,
           "Invalid padding or font size range")
    width, height = area.width - 2 * padding, area.height - 2 * padding
    choices = list(wraps(text))
    best = None
    while low <= high:
        size = (low + high) // 2
        fonts = {path: ImageFont.truetype(str(path), size) for path in dict.fromkeys(paths.values())}
        spacing = max(1, round(size * 0.15))
        layouts = []
        for lines in choices:
            boxes, runs = zip(*(line_metrics(line, paths, fonts) for line in lines))
            widths = [r - x for x, y, r, b in boxes]
            total = sum(b - y for x, y, r, b in boxes) + spacing * (len(lines) - 1)
            if max(widths) <= width and total <= height:
                layouts.append(((len(lines), max(widths) - min(widths)), lines, boxes, runs, total))
                if len(lines) == 1:
                    break
        if layouts:
            _, lines, boxes, runs, total = min(layouts, key=lambda row: row[0])
            best = list(fonts.values()), lines, boxes, runs, total, spacing
            low = size + 1
        else:
            high = size - 1
    demand(best, "Text cannot fit without clipping or splitting a scientific unit")
    return best


def replacement(area, text, options, background):
    demand(isinstance(text, str) and 0 < len(text) <= 500 and text == text.strip() and
           all(c.isprintable() or c in "\n\u00a0\u202f" for c in text), "Supply printable replacement text")
    color = options.get("color", options.get("text_color"))
    if color is None:
        ink = max(((0, 0, 0), (255, 255, 255)), key=lambda rgb: contrast(rgb, background))
    else:
        ink = ImageColor.getrgb(color) if isinstance(color, str) else tuple(color)
        demand(len(ink) == 3 and all(type(v) is int and 0 <= v <= 255 for v in ink), "Use an opaque RGB color")
    ratio = contrast(ink, background)
    threshold = options.get("min_contrast", options.get("minimum_contrast", 3.0))
    demand(type(threshold) in (float, int) and math.isfinite(threshold) and ratio >= max(3.0, threshold),
           "Text contrast is below the required ratio")
    faces, lines, boxes, runs, total, spacing = fit_text(text, options, area)
    align = options.get("align", "center")
    demand(align in ("left", "center", "right"), "Choose left, center or right alignment")
    pen = ImageDraw.Draw(area)
    top = (area.height - total) // 2
    for line_runs, (x, y, r, b) in zip(runs, boxes):
        gap = area.width - (r - x)
        left = {"center": gap // 2, "left": options.get("padding", 2), "right": gap - options.get("padding", 2)}[align]
        for dx, chunk, face, _ in line_runs:
            pen.text((left - x + dx, top - y), chunk, fill=ink + (255,), font=face, anchor="ls")
        top += b - y + spacing
    names = [face.getname()[0] for face in faces]
    return dict(font=names[0], fonts=names, font_size=faces[0].size, color=ink, contrast=ratio, lines=lines)


def touchup(base, plan, out, rules=None):
    demand(Image is not None, "Install Pillow to make a local label correction")
    demand(not out.exists() and not out.is_symlink() and out.suffix.lower() == ".png",
           "Choose a new work PNG. Existing files are never overwritten")
    rows = plan.get("patches") if isinstance(plan, dict) else plan
    demand(isinstance(rows, list) and rows, "Supply a nonempty list of patches")
    demand(rules is None or isinstance(rules, dict), "Font rules must be a JSON object")
    with Image.open(base) as source:
        demand(source.format in ("PNG", "JPEG") and getattr(source, "n_frames", 1) == 1 and
               source.width * source.height <= 40000000, "Select one still PNG or JPEG within 40 megapixels")
        original = source.convert("RGBA")
    result = original.copy()
    records = []
    for i, item in enumerate(rows, 1):
        demand(isinstance(item, dict) and item.get("action") in ("delete", "replace"), "Choose delete or replace")
        box = item.get("zone", item.get("box"))
        demand(isinstance(box, list) and len(box) == 4 and all(type(v) is int for v in box) and
               0 <= box[0] < box[2] <= result.width and 0 <= box[1] < box[3] <= result.height,
               "Invalid patch zone")
        demand(not any(intersect(box, prior["zone"]) for prior in records), "Overlapping patch zones")
        background = border_color(original, box)
        area = Image.new("RGBA", (box[2] - box[0], box[3] - box[1]), background)
        report = dict(tag=item.get("tag", str(i)), action=item["action"], zone=box, background=background)
        if item["action"] == "replace":
            options = {**(rules or {}), **item}
            report.update(replacement(area, item.get("text", item.get("new")), options, background))
        result.paste(area, box)
        records.append(report)
    payload = BytesIO()
    result.save(payload, format="PNG")
    with out.open("xb") as stream:
        stream.write(payload.getvalue())
    return {"output": str(out), "patches": records, "visual_verified": False}


def main():
    parser = argparse.ArgumentParser(description="Repair a label on a uniform background in a new work PNG.")
    parser.add_argument("--base", required=True, type=Path, help="Existing candidate image")
    parser.add_argument("--patches", required=True, type=Path, help="JSON patches with action and pixel zone")
    parser.add_argument("--out", required=True, type=Path, help="New PNG inside the work directory")
    parser.add_argument("--font-rules", type=Path, help="Optional font family, size and color settings")
    parser.add_argument("--bench", type=Path, help="Work directory, normally the candidate's parent")
    args = parser.parse_args()
    try:
        bench = (args.bench or args.base.parent).resolve()
        base = ((bench / args.base) if args.bench and not args.base.is_absolute() else args.base).resolve()
        out = args.out if args.out.is_absolute() else bench / args.out
        demand(out.resolve().parent == bench and base.parent == bench and not out.is_symlink(),
               "Keep the candidate and the new PNG in the same work directory")
        for protected in (Path("/input").resolve(), Path("/app/output").resolve()):
            demand(bench != protected and protected not in bench.parents, "Choose a separate work directory")
        plan = args.patches if args.patches.is_absolute() else bench / args.patches
        rules = load_record(args.font_rules) if args.font_rules else None
        print(json.dumps(touchup(base, load_record(plan), out, rules), ensure_ascii=True))
    except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
