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
    from PIL import Image, ImageChops, ImageColor, ImageDraw, ImageFont
except ImportError:
    Image = None


IDEOGRAPHS = r"\u3400-\u9fff\uf900-\ufaff\U00020000-\U000323af"
HAN = re.compile(rf"[{IDEOGRAPHS}\u3000-\u303f\uff01-\uffef]")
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


def font_loader(text, options):
    """Use the same collection face for family matching, glyph coverage and final rendering."""
    specified = options.get("font_index")
    demand(specified is None or type(specified) is int and 0 <= specified <= 65535,
           "Use a nonnegative integer font_index within the collection")
    chinese = bool(re.search(rf"[{IDEOGRAPHS}]", text))

    def load(path, size):
        index = 0
        if path.suffix.casefold() in (".ttc", ".otc"):
            if specified is not None:
                index = specified
            elif chinese and path.name.casefold().startswith("notosanscjk") and path.suffix.casefold() == ".ttc":
                index = 2  # Simplified Chinese in the Noto Sans CJK collection.
        return ImageFont.truetype(str(path), size, index=index)

    return load


def font_candidates(requested, cjk, load):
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
                family, _ = load(file, 18).getname()
            except OSError:
                continue
            if font_key(family) not in keys:
                continue
        yield file


def choose_font(text, options, *, load=None):
    """Require a face that supports the actual glyphs, including superscripts."""
    load = load or font_loader(text, options)
    cjk = bool(HAN.search(text))
    script = "cjk" if cjk else "symbol" if not text.isascii() else "latin"
    family = (options.get("font") or options.get("font_path") or options.get(script + "_font")
              or options.get(script + "_family") or options.get(script) or options.get("font_family")
              or options.get("family") or options.get("preferred_fonts") or options.get("preferred_families"))
    if isinstance(family, dict):
        family = family.get(script, family.get("default"))
    allowed = options.get("allowed_fonts", options.get("allowed_families"))
    if isinstance(allowed, str):
        allowed = [allowed]
    if allowed is not None:
        demand(isinstance(allowed, list) and allowed and all(isinstance(n, str) and n for n in allowed),
               "Supply a nonempty list of allowed font families")
        family = family or allowed
        allowed = {font_key(Path(name).stem) for name in allowed}
    weight = str(options.get("weight", options.get("font_weight", ""))).casefold()
    weight = {"400": "regular", "normal": "regular", "700": "bold", "600": "semibold"}.get(weight, weight)
    seen = set()
    for path in font_candidates(family, cjk, load):
        if path in seen:
            continue
        seen.add(path)
        try:
            face = load(path, 32)
            name, style = face.getname()
            if allowed and not allowed.intersection((font_key(name), font_key(path.stem))):
                continue
            if weight and not (weight == "regular" and font_key(style) in ("normal", "book", "roman")):
                if font_key(weight) != font_key(style):
                    continue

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


def label_faces(text, options, load=None):
    """Select separate script runs when a CJK face lacks subscripts or scientific symbols."""
    load = load or font_loader(text, options)
    groups = {}
    for c in text:
        if not c.isspace():
            kind = "cjk" if HAN.fullmatch(c) else "latin" if c.isascii() else "symbol"
            groups.setdefault(kind, set()).add(c)
    paths = {}
    for chars in groups.values():
        path = choose_font("".join(sorted(chars)), options, load=load)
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
        demand(text.count("\n") <= 3 and all(line.strip() for line in text.split("\n")),
               "Use at most two nonempty lines per language")
        demand(not any(a < i < b for i, c in enumerate(text) if c == "\n" for a, b in protected),
               "A line break divides a scientific unit")
        yield text.split("\n")
        return
    yield [text]
    for i in range(1, len(text)):
        if any(a < i < b for a, b in protected):
            continue
        if text[i] == " " or (HAN.fullmatch(text[i - 1]) and HAN.fullmatch(text[i])):
            yield [text[:i].rstrip(), text[i:].lstrip()]


def fit_text(text, options, area):
    load = font_loader(text, options)
    paths = label_faces(text, options, load)
    padding = options.get("padding", 2)
    minima = [options[k] for k in ("min_font_size", "min_font_px", "minimum_px", "min_size") if k in options]
    for name in ("minimum_pt", "min_font_pt", "min_pt"):
        if name in options:
            minima.append(math.ceil(options[name] * options.get("dpi", 96) / 72))
    low = max(minima or [8])
    high = min(options.get("font_size", options.get("size", min(area.height, 64))),
               options.get("max_font_size", options.get("max_font_px", 1024)))
    demand(all(type(k) is int for k in (padding, low, high)) and padding >= 0 and 1 <= low <= high <= 1024,
           "Invalid padding or font size range")
    width, height = area.width - 2 * padding, area.height - 2 * padding
    choices = list(wraps(text))
    best = None
    while low <= high:
        size = (low + high) // 2
        fonts = {path: load(path, size) for path in dict.fromkeys(paths.values())}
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


def _visible_changes(first, second):
    """Count visible pixel changes after compositing both RGBA crops against white."""
    paper = Image.new("RGBA", first.size, "white")
    a = Image.alpha_composite(paper, first).convert("RGB")
    b = Image.alpha_composite(paper, second).convert("RGB")
    r, g, b = ImageChops.difference(a, b).split()
    delta = ImageChops.lighter(ImageChops.lighter(r, g), b)
    return first.width * first.height - delta.histogram()[0]


def _settings(patch, rules):
    """Allow per-label choices while keeping the supplied font contract authoritative."""
    settings = dict(patch.get("style", {})) if isinstance(patch.get("style"), dict) else {}
    settings.update(patch)
    families = ("font", "font_path", "font_family", "family", "preferred_fonts", "preferred_families",
                "latin", "latin_font", "latin_family", "cjk", "cjk_font", "cjk_family",
                "symbol", "symbol_font", "symbol_family")
    if any(name in rules for name in families):
        for name in families:
            settings.pop(name, None)
    for synonyms in (("size", "font_size"), ("weight", "font_weight"), ("color", "text_color"),
                     ("min_contrast", "minimum_contrast"), ("allowed_fonts", "allowed_families"),
                     ("max_font_size", "max_font_px")):
        if any(k in rules for k in synonyms):
            for name in synonyms:
                settings.pop(name, None)
    settings.update(rules)
    return settings


def typeset_clean(before, clean, rows, rules=None, patches=None):
    """Typeset approved lines onto cleaned regions without replacing unrelated source pixels."""
    demand(Image is not None, "Install Pillow to typeset a cleaned figure")
    demand(before.size == clean.size, "The clean plate must have the source pixel dimensions")
    demand(isinstance(rows, dict) and rows, "Supply boxed worksheet labels")
    demand(rules is None or isinstance(rules, dict), "Font rules must be a JSON object")
    options = {p["tag"]: p for p in (patches or []) if "tag" in p}
    result = before.convert("RGBA")
    reports = []
    for tag, row in rows.items():
        if row.get("not_in_figure"):
            continue
        box = row.get("zone")
        demand(isinstance(box, (list, tuple)) and len(box) == 4 and all(type(n) is int for n in box)
               and 0 <= box[0] < box[2] <= result.width and 0 <= box[1] < box[3] <= result.height,
               "Use a source-pixel zone for each clean plate label")
        demand(not any(intersect(box, p["zone"]) for p in reports), "Overlapping patch zones")
        lines = row.get("lines")
        demand(isinstance(lines, list) and all(isinstance(t, str) and t.strip() for t in lines),
               "Supply approved label lines or an empty list for deletion")
        old = result.crop(box)
        plate = clean.crop(box).convert("RGBA")
        area = plate.copy()
        report = dict(tag=tag, zone=box, method="pillow_typeset", visual_verified=False,
                      action="replace" if lines else "delete", lines=[], ink_pixels=0)
        if lines:
            sample = plate.resize((min(plate.width, 31), min(plate.height, 31)), Image.Resampling.NEAREST)
            pixels = [sample.getpixel((x, y)) for y in range(sample.height) for x in range(sample.width)]
            background = tuple(round(median(channel)) for channel in zip(*pixels))
            settings = _settings(options.get(tag, {}), rules or {})
            report.update(replacement(area, "\n".join(lines), settings, background))
            report["ink_pixels"] = _visible_changes(plate, area)
            demand(report["ink_pixels"] > 0, "No visible type was drawn for " + tag)
        report["changed_pixels"] = _visible_changes(old, area)
        demand(report["changed_pixels"] > 0, "The clean plate left a label unchanged: " + tag)
        report.update(actual_text="\n".join(report["lines"]), status="passed")
        result.paste(area, box)
        reports.append(report)
    demand(reports, "Supply at least one visible clean plate label")
    return result, reports


def _read_image(path):
    demand(Image is not None, "Install Pillow to make a local label correction")
    with Image.open(path) as source:
        demand(source.format in ("PNG", "JPEG") and getattr(source, "n_frames", 1) == 1 and
               source.width * source.height <= 40000000, "Select one still PNG or JPEG within 40 megapixels")
        return source.convert("RGBA")


def _save_image(result, records, out):
    demand(not out.exists() and not out.is_symlink() and out.suffix.lower() == ".png",
           "Choose a new work PNG. Existing files are never overwritten")
    payload = BytesIO()
    result.save(payload, format="PNG")
    with out.open("xb") as stream:
        stream.write(payload.getvalue())
    return {"output": str(out), "patches": records, "visual_verified": False, "status": "completed"}


def touchup(base, plan, out, rules=None, clean=None):
    demand(Image is not None, "Install Pillow to make a local label correction")
    demand(not out.exists() and not out.is_symlink() and out.suffix.lower() == ".png",
           "Choose a new work PNG. Existing files are never overwritten")
    rows = plan.get("patches") if isinstance(plan, dict) else plan
    demand(isinstance(rows, list) and rows, "Supply a nonempty list of patches")
    demand(rules is None or isinstance(rules, dict), "Font rules must be a JSON object")
    original = _read_image(base)
    if clean:
        patches, labels = [], {}
        for i, item in enumerate(rows, 1):
            demand(isinstance(item, dict), "Supply a patch object")
            if item.get("not_in_figure"):
                continue
            action = item.get("action")
            demand(action in ("delete", "replace"), "Choose delete or replace")
            tag = item.get("tag", str(i))
            demand(isinstance(tag, str) and tag and tag not in labels, "Use a distinct tag per patch")
            text = item.get("text", item.get("new"))
            demand(action == "delete" or isinstance(text, str) and text.strip(), "Supply replacement text")
            labels[tag] = dict(zone=item.get("zone", item.get("box")),
                               lines=[] if action == "delete" else text.split("\n"))
            patches.append(dict(item, tag=tag))
        result, records = typeset_clean(original, _read_image(clean), labels, rules, patches)
        return _save_image(result, records, out)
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
            options = _settings(item, rules or {})
            report.update(replacement(area, item.get("text", item.get("new")), options, background))
        result.paste(area, box)
        records.append(report)
    return _save_image(result, records, out)


def main():
    parser = argparse.ArgumentParser(description="Repair a uniform region or typeset a clean backing plate.")
    parser.add_argument("--base", type=Path, help="Existing candidate image in work")
    parser.add_argument("--clean", type=Path, help="Clean plate in work with the old labels removed")
    plan_group = parser.add_mutually_exclusive_group()
    plan_group.add_argument("--patches", type=Path, help="JSON patches with action and pixel zone")
    plan_group.add_argument("--worksheet", help="Worksheet in work for a clean plate and the input case")
    parser.add_argument("--out", type=Path, help="New PNG inside the work directory, default typeset.png")
    parser.add_argument("--font-rules", type=Path, help="Optional font family, size and color settings")
    parser.add_argument("--inbox", "--input", type=Path, default=Path("/input"), help="Original inputs")
    parser.add_argument("--bench", "--work", type=Path, help="Work directory, normally the candidate's parent")
    parser.add_argument("--release", "--output", type=Path, default=Path("/app/output"), help="Protected output directory")
    args = parser.parse_args()
    try:
        demand(args.clean or (args.base and args.patches), "Provide --clean or both --base and --patches")
        inbox, release = args.inbox.resolve(), args.release.resolve()
        default = args.base.parent if args.base else args.clean.parent if args.clean.is_absolute() else Path("/app/work")
        bench = (args.bench or default).resolve()
        for protected in (inbox, release, Path("/input").resolve(), Path("/app/output").resolve()):
            demand(bench != protected and protected not in bench.parents and bench not in protected.parents,
                   "Choose a separate work directory")

        def local(path):
            resolved = ((bench / path) if args.bench or path.parent == Path(".") else path).resolve()
            demand(resolved.parent == bench, "Keep the candidate and the new PNG in the same work directory")
            return resolved

        out = bench / (args.out or "typeset.png")
        demand(not out.is_symlink() and out.resolve().parent == bench,
               "Keep the candidate and the new PNG in the same work directory")
        clean = local(args.clean) if args.clean else None
        rules = args.font_rules
        if rules and not rules.is_absolute() and (inbox / rules).is_file():
            rules = inbox / rules
        if not rules and (inbox / "font_rules.json").is_file():
            rules = inbox / "font_rules.json"
        if args.patches:
            if args.base:
                base = local(args.base)
            elif (inbox / "case.json").is_file():
                import proof_labels
                job = proof_labels.prepare_job(args, inbox, bench, inspecting=True)
                base = proof_labels.contained(inbox, job["job"]["artwork"])
            else:
                base = clean
            plan = load_record(bench / args.patches)
            result = touchup(base, plan, out, load_record(rules) if rules else None, clean)
        else:
            import proof_labels
            job = proof_labels.prepare_job(args, inbox, bench, inspecting=False)
            demand(not job["vector"], "Use SVG text edits for a vector original")
            options = load_record(rules) if rules else job["info"]["font_rules"]
            base = _read_image(local(args.base)) if args.base else job["before"]
            canvas, records = typeset_clean(base, _read_image(clean), job["rows"], options, job["job"]["patches"])
            result = _save_image(canvas, records, out)
        print(json.dumps(result, ensure_ascii=True))
    except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
