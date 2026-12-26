import sys; sys.dont_write_bytecode = True

import argparse
import contextlib
import hashlib
from io import BytesIO
import json
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tempfile
import unicodedata
from collections import Counter
import xml.etree.ElementTree as ET

try:
    from review_tiles import review_pair, inspect_index, native_view, canvas_views, border_check
    import figure_intake
    import canvas_tools
    import label_checks
    import touchup_pil
    from release_evidence import evidence_bundle, allowed_files, publish, EVIDENCE_NAMES
except ImportError as exc:
    raise ImportError("Keep the companion scripts with the figure proofing entry point") from exc

try:
    from PIL import Image, ImageChops, ImageDraw, ImageFilter
except ImportError:
    Image = None

try:
    with contextlib.redirect_stdout(sys.stderr):
        import pymupdf as mupdf
except ImportError:
    mupdf = None
except OSError:
    mupdf = None


HAN = re.compile(r"[\u3400-\u9fff\uf900-\ufaff\U00020000-\U000323af]")
QUANTITY = r"[+−-]?\d+(?:\.\d+)?(?:[eE][+−-]?\d+)?"
UNIT = (r"(?:°[CF]|℃|[μµnmck]?m|[μµnmck]?(?:g|mol|U)/(?:m?[Ll])|[μµnm]?[Ll]|"
        r"[μµnmck]?(?:Da|g|mol|Pa|W|Hz|M)|rpm|%|K|h|min|s)(?![a-zA-Z])")
PROTECTED = re.compile(
    rf"(?<![A-Za-z0-9_])[nN]\s*=\s*\d+|pH\s*{QUANTITY}|OD[₀-₉0-9]+|"
    rf"{QUANTITY}\s*{UNIT}|[A-Za-z]+[₀-₉]+|[μµ][A-Za-z]+|"
    rf"[Α-Ωα-ωϐϑϕµ′×]|(?<=\d)'|(?<![A-Za-z])x(?![A-Za-z])|[⁰¹²³⁴-⁹⁺⁻₀-₉₊₋]+|(?<![a-zA-Z]){QUANTITY}|−|±|[≤≥<>≈≠]|°[CF]|(?<![A-Za-z0-9_])"
    rf"(?:SEM|SD|CI|SE|IQR|LLOQ|ULOQ|LOD|LOQ|in vitro|in vivo|Km|Vmax|adjusted|unadjusted|predicted|estimated|median|mean|relative|normalized|control|baseline|approximate|significant|non-significant)(?![A-Za-z0-9_])|(?<![a-zA-Z]){UNIT}"
)
GROUP = re.compile(r"\([^()]*\)|\uff08[^\uff08\uff09]*\uff09|\S+\s*±\s*\S+")
SVG = "{http://www.w3.org/2000/svg}"
ET.register_namespace("", SVG[1:-1])
ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")


def demand(condition, reason):
    if not condition:
        raise ValueError(reason)


def unique_object(pairs):
    obj = dict(pairs)
    demand(len(obj) == len(pairs), "Duplicate JSON member")
    return obj


def load_record(path):
    return json.loads(path.read_bytes(), object_pairs_hook=unique_object)


def text_bytes(raw):
    for signature, codec in ((b"\xff\xfe\0\0", "utf-32"), (b"\0\0\xfe\xff", "utf-32"),
                             (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")):
        if raw.startswith(signature):
            return raw.decode(codec)
    return raw.decode("utf-8-sig")


@contextlib.contextmanager
def scratch_folder(parent=None):
    folder = Path(parent or tempfile.gettempdir()) / ("figure-" + secrets.token_hex(6))
    folder.mkdir()
    try:
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def commit_bytes(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(data)
    try:
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def record(path, value):
    commit_bytes(path, (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode())


def digest(data):
    return hashlib.sha256(data).hexdigest()


def contained(root, name):
    path = (root / name).resolve()
    demand(root in path.parents, "File outside the designated directory")
    return path


def inventory(root):
    root = root.resolve()
    return {p.relative_to(root).as_posix(): digest(contained(root, p).read_bytes())
            for p in sorted(root.rglob("*")) if p.is_file()}


def columns(text):
    return sum(0 if unicodedata.combining(c) else
               2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)


def line_pair(text, limit, fixed, *, balance=False):
    if columns(text) <= limit and not balance:
        return [text]
    spans = [m.span() for rule in (PROTECTED, GROUP) for m in rule.finditer(text)]
    spans.extend(m.span() for word in fixed for m in re.finditer(re.escape(word), text))
    options = []
    for space in re.finditer(r"(?<=\S) (?=\S)", text):
        cut = space.start()
        if any(a <= cut < b for a, b in spans):
            continue
        a, b = text[:cut], text[cut + 1:]
        if max(columns(a), columns(b)) <= limit:
            score = abs(columns(a) - columns(b))
            if balance:
                # Prefer the start of a condition over a break inside a noun phrase.
                boundary = r"(?:at|by|in|on|for|under|after|before|with|during|across|from|over)"
                if re.match(boundary + r"\b", b, re.I):
                    score -= 4
                if re.search(r"\b" + boundary + r"$", a, re.I):
                    score += 6
            options.append((score, cut, [a, b]))
    for cut in range(1, len(text)):
        if (HAN.fullmatch(text[cut - 1]) and HAN.fullmatch(text[cut])
                and not any(a < cut < b for a, b in spans)):
            a, b = text[:cut], text[cut:]
            if max(columns(a), columns(b)) <= limit:
                options.append((abs(columns(a) - columns(b)), cut, [a, b]))
    if not options and columns(text) <= limit:
        return [text]  # A protected phrase must remain intact even on an expanded title.
    demand(options, "No safe two-line break within the stated width")
    return min(options)[2]


def fold_symbols(text):
    """Ignore ordinary spacing and line wraps while preserving every printed code point."""
    # A break between adjacent Han characters does not introduce a word boundary.
    text = re.sub(rf"(?<={HAN.pattern})[ \t]*(?:\r?\n|\r)[ \t\r\n]*(?={HAN.pattern})", "", text)
    return re.sub(r"[ \t\r\n\u00a0\u202f]+", " ", text).strip(" ")


QUALIFIERS = {
    "\u672a\u6821\u6b63": "unadjusted", "\u6821\u6b63\u540e": "adjusted", "\u672a\u8c03\u6574": "unadjusted", "\u8c03\u6574\u540e": "adjusted",
    "\u9884\u6d4b": "predicted", "\u4f30\u8ba1": "estimated", "\u4e2d\u4f4d\u6570": "median", "\u5e73\u5747\u503c": "mean", "\u5747\u503c": "mean",
    "\u76f8\u5bf9": "relative", "\u5f52\u4e00\u5316": "normalized", "\u5bf9\u7167": "control", "\u57fa\u7ebf": "baseline",
    "\u8fd1\u4f3c": "approximate", "\u4e0d\u663e\u8457": "non-significant", "\u663e\u8457": "significant",
    "\u6807\u51c6\u8bef\u5dee": "SE", "\u6807\u51c6\u5dee": "SD", "\u7f6e\u4fe1\u533a\u95f4": "CI", "\u4f53\u5916": "in vitro", "\u4f53\u5185": "in vivo"
}


def science_tokens(text):
    text = fold_symbols(text)
    for phrase, token in QUALIFIERS.items():
        text = text.replace(phrase, " " + token + " ")
    for token in set(QUALIFIERS.values()):
        if token.islower():
            text = re.sub(rf"(?<![A-Za-z]){token}(?![A-Za-z])", token, text, flags=re.I)
    return Counter(re.sub(r"\s+", "", t) for t in PROTECTED.findall(text))


# A translation can express qualifiers in many ways. Compare its scientific
# notation separately from prose, preserving formula spelling and charge.
FORMULA = re.compile(
    r"(?<![A-Za-z])(?:(?:[A-Z][a-z]?[0-9₀-₉]*){2,}|[A-Za-z][0-9₀-₉]+|"
    r"[A-Za-z]+[⁰¹²³⁴-⁹⁺⁻₀-₉₊₋]+)(?![A-Za-z])"
)
LEXICAL = {re.sub(r"\s+", "", v) for v in QUALIFIERS.values() if v.islower()}


def translation_tokens(text):
    tokens = science_tokens(text)
    for key in LEXICAL:
        tokens.pop(key, None)
    literal = fold_symbols(text)
    tokens.update("formula:" + value for value in FORMULA.findall(literal)
                  if value not in QUALIFIERS.values())
    tokens.update("number:" + item for item in re.findall(QUANTITY, literal))
    # An equation's variable names and operations are part of its meaning.
    equation = r"(?<![A-Za-z])(?:[A-Za-z][0-9₀-₉]*|[0-9.]+)(?:\s*[=<>≤≥×÷*/+^−-]\s*(?:[A-Za-z][0-9₀-₉]*|[0-9.]+))+(?![A-Za-z])"
    tokens.update("equation:" + re.sub(r"\s+", "", item) for item in re.findall(equation, literal))
    tokens.update("sign:" + item for item in re.findall(r"[=×÷∓∞′−]|(?<![a-zA-Z])[+-](?![a-zA-Z])", literal))
    return tokens


def approved_notation(old, text):
    """Recognize explicit typesetting repairs only in the source-to-plan comparison."""
    for token in set(re.findall(r"(?<![A-Za-z])(?:[A-Z][a-z]?[₀-₉]*)+[₀-₉]+(?![A-Za-z₀-₉])", text)):
        plain = token.translate(str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789"))
        old = re.sub(r"(?<![A-Za-z0-9])" + re.escape(plain) + r"(?![A-Za-z0-9])", token, old)
    for token in set(re.findall(r"\d+[⁻⁺]?[⁰¹²³⁴-⁹]+", text)):
        base = re.match(r"\d+", token)[0]
        power = token[len(base):].translate(str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺", "0123456789-+"))
        old = re.sub(r"(?<![\d.])" + re.escape(base + "^" + power) + r"(?![\d.])", token, old)
    return old


def conserved(old, text):
    original = approved_notation(old, text)
    # Preserve baseline chemical digits too. Only the explicit typesetting repair above
    # can promote the matching source digit to a subscript in the approved plan.
    formulas = r"(?<![A-Za-z0-9])(?:[A-Z][a-z]?\d*){2,}\d+(?![A-Za-z0-9])"
    if Counter(re.findall(formulas, original)) - Counter(re.findall(formulas, text)):
        return False
    source = science_tokens(original)
    target = science_tokens(text)
    missing = source - target
    # An approved unit correction can turn an isolated number into a quantity.
    for added in (target - source).elements():
        match = re.fullmatch(rf"({QUANTITY})\s*{UNIT}", added)
        if match and missing[match[1]]:
            missing[match[1]] -= 1
    return not any(missing.values())


def wording(patch, edition):
    old = patch["was"]
    demand(isinstance(old, str) and old.strip(), "Missing original wording")
    if patch.get("drop") is True:
        demand("copy" not in patch, "An erasure cannot also supply text")
        return []
    langs = edition.split("-")
    approved = patch["copy"]
    demand(set(approved) == set(langs), "Supply exactly the requested languages")
    fixed = patch.get("hold", [])
    demand(isinstance(fixed, list) and all(isinstance(t, str) and t for t in fixed),
           "Invalid protected phrases")
    limit = patch.get("limit", 48)
    demand(type(limit) is int and limit > 0, "Invalid line width")
    lines = []
    for lang in langs:
        text = approved[lang]
        demand(isinstance(text, str) and text and text == text.strip()
               and all(c.isprintable() or c in "\u00a0\u202f" for c in text),
               "Approved wording must be one nonempty line")
        demand(bool(HAN.search(text)) == (lang == "zh"), "Language lock violation")
        translated = bool(HAN.search(old)) != (lang == "zh")
        preserved = (translation_tokens(approved_notation(old, text)) == translation_tokens(text) if translated
                     else conserved(old, text))
        demand(preserved and all(fold_symbols(text).count(fold_symbols(s)) >=
               max(1, fold_symbols(old).count(fold_symbols(s))) for s in fixed),
               "Scientific qualifier missing or changed")
        title = (patch.get("kind") in ("title", "long_title", "long_title_and_delete")
                 or "title" in re.split(r"[^a-z]+", str(patch.get("tag", "")).lower()))
        expanded = title and columns(text) >= 24 and columns(text) > columns(old) + 8
        lines.extend(line_pair(text, limit, fixed, balance=expanded))
    return lines


def intersect(a, b):
    return max(a[0], b[0]) < min(a[2], b[2]) and max(a[1], b[1]) < min(a[3], b[3])


def plan_sheet(job, size, vector):
    edition = job["edition"]
    if edition == "bilingual":
        edition = job.get("sequence")
        demand(edition in ("zh-en", "en-zh"), "Specify the bilingual sequence")
    demand(edition in ("keep", "en", "zh", "en-zh", "zh-en"), "Unsupported edition")
    w, h = size
    entries = job["patches"]
    if entries == [] and (job.get("excluded_terms") or job.get("protected_labels")):
        return ("vector" if vector else "canvas"), {}, []
    demand(isinstance(entries, list) and entries, "No labels requested")
    reserved = job.get("avoid", [])
    for box in reserved + [p["zone"] for p in entries if p.get("zone") is not None]:
        demand(len(box) == 4 and all(type(v) is int for v in box)
               and 0 <= box[0] < box[2] <= w and 0 <= box[1] < box[3] <= h,
               "Label or protected rectangle is invalid")
    rows, pads = {}, []
    isolated = len(entries) <= 5 and "-" not in edition
    for i, p in enumerate(entries):
        key, box = p["tag"], p.get("zone")
        demand(isinstance(key, str) and key.strip() and key not in rows, "Ambiguous label key")
        others = reserved + [q["zone"] for j, q in enumerate(entries) if j != i and q.get("zone") is not None]
        language = ("zh" if HAN.search(p["was"]) else "en") if edition == "keep" else edition
        lines = wording(p, language)
        rows[key] = {"zone": box, "was": p["was"], "lines": lines}
        if p.get("hold"):
            rows[key]["hold"] = p["hold"]
        for field in ("panel", "anchor"):
            if field in p:
                demand(isinstance(p[field], str) and p[field].strip(), "Use a nonempty panel or anchor name")
                rows[key][field] = p[field]
        if box is None:
            isolated = False
            continue
        demand(not any(intersect(box, b) for b in others), "Overlapping edit or protected area")
        x, y, r, b = box
        gap = max(12, b - y)
        pad = [x - gap, y - gap, r + gap, b + gap]
        pads.append(pad)
        isolated &= (p.get("kind") == "typo" and len(lines) == 1 and columns(p["was"]) <= 32
                     and columns(lines[0]) <= min(32, 1.5 * columns(p["was"]))
                     and (r - x) * (b - y) <= 0.04 * w * h and min(r - x, b - y) >= 8
                     and x >= gap and y >= gap and r + gap <= w and b + gap <= h
                     and not any(intersect(pad, other) for other in others + pads[:-1]))
    route = "vector" if vector else "context" if isolated else "canvas"
    return route, rows, pads


def svg_tree(data):
    text = text_bytes(data)
    demand("<!DOCTYPE" not in text.upper() and "<!ENTITY" not in text.upper(),
           "SVG declarations are unsupported")
    root = ET.fromstring(data)
    demand(root.tag == SVG + "svg", "Use a namespaced SVG")
    for node in root.iter():
        demand(node.tag not in (SVG + "script", SVG + "foreignObject"),
               "Use a static scientific figure")
        for k, v in node.attrib.items():
            demand(not k.lower().startswith("on") and
                   (not k.endswith("href") or v.startswith("#")), "External or active SVG content")
    return root


def revise_vector(data, rows):
    root = svg_tree(data)
    if not rows:
        return data
    for key, item in rows.items():
        hits = [el for el in root.iter() if el.get("id") == key]
        demand(len(hits) == 1 and hits[0].tag == SVG + "text", "Need a unique SVG text id")
        node = hits[0]
        demand("".join(node.itertext()) == item["was"], "Source text disagrees with worksheet")
        demand(all(c.tag == SVG + "tspan" and not len(c) and
                   set(c.attrib) <= {"x", "y", "dx", "dy"} for c in node),
               "Styled SVG runs need individual review")
        lines = item["lines"]
        node[:] = []
        node.text = None
        if len(lines) == 1:
            node.text = lines[0]
        elif lines:
            for i, text in enumerate(lines):
                span = ET.SubElement(node, SVG + "tspan", x=node.get("x", "0"),
                                     dy="1.2em" if i else "0")
                span.text = text
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def read_pixels(data, vector=False):
    demand(Image is not None, "Pillow unavailable for pixel inspection")
    if vector:
        demand(mupdf is not None, "PyMuPDF unavailable for SVG rendering")
        svg_tree(data)
        with contextlib.redirect_stdout(sys.stderr), mupdf.open(stream=data, filetype="svg") as doc:
            page = doc[0]
            demand(page.rect.width * page.rect.height <= 40000000, "SVG canvas too large")
            pix = page.get_pixmap(alpha=True)
            data = pix.tobytes("png")
    with Image.open(BytesIO(data)) as im:
        demand(im.format in ("PNG", "JPEG"), "Use a PNG or JPEG raster")
        demand(getattr(im, "n_frames", 1) == 1, "Select one still image")
        demand(im.width * im.height <= 40000000, "Image too large for verification")
        return im.convert("RGBA")


def magnify(im):
    return im.resize((3 * im.width, 3 * im.height), Image.Resampling.NEAREST)


def difference(a, b):
    demand(a.size == b.size, "Exact editing requires the source canvas size")
    channels = ImageChops.difference(a, b).split()
    plane = channels[0]
    for ch in channels[1:]:
        plane = ImageChops.lighter(plane, ch)
    return plane


def editor_call(tool, folder, image, requests):
    demand(tool is not None and tool.is_file(), "No trusted image-edit backend supplied")
    folder.mkdir()
    image.save(folder / "base.png")
    record(folder / "intent.json", {
        "directives": requests,
        "constraint": "Set only the listed lines, clearing empty lists. Lock all other pixels."
    })
    command = [str(tool)]
    if tool.suffix.lower() == ".py":
        command = [sys.executable, "-B", str(tool)]
    run = subprocess.run(command + ["intent.json", "base.png", "revision.png"], cwd=folder,
                         timeout=120, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    demand(run.returncode == 0, "Image-edit backend declined or failed")
    revised = (folder / "revision.png").read_bytes()
    demand(revised.startswith(b"\x89PNG\r\n\x1a\n"), "Editor must return PNG")
    decoded = read_pixels(revised)
    demand(decoded.size == image.size, "Wrong editor dimensions")
    return decoded


def feather_crop(base, revised, inner):
    delta = difference(base, revised)
    x, y, r, b = inner
    bounds = delta.getbbox()
    demand(bounds and bounds[0] >= x + 3 and bounds[1] >= y + 3
           and bounds[2] <= r - 3 and bounds[3] <= b - 3,
           "Context change is absent or touches the seam")
    width, height = (r - x) // 3, (b - y) // 3
    mask = Image.new("L", (width, height))
    for d in range(min(4, width // 2, height // 2)):
        t = d / 3
        shade = round(255 * t * t * (3 - 2 * t))
        ImageDraw.Draw(mask).rectangle((d, d, width - 1 - d, height - 1 - d), fill=shade)
    old = base.crop(inner).resize(mask.size, Image.Resampling.NEAREST)
    new = revised.crop(inner).resize(mask.size, Image.Resampling.BOX)
    return Image.composite(new, old, mask)


def revise_pixels(tool, scratch, image, route, rows, pads):
    if route == "canvas":
        return editor_call(tool, scratch / "whole", image, rows)
    demand(route == "context", "Unexpected raster channel")
    result = image.copy()
    for i, ((key, item), pad) in enumerate(zip(rows.items(), pads)):
        enlarged = magnify(image.crop(pad))
        inner = [(v - pad[j % 2]) * 3 for j, v in enumerate(item["zone"])]
        intent = {key: dict(item, zone=inner)}
        response = editor_call(tool, scratch / ("window%d" % i), enlarged, intent)
        result.paste(feather_crop(enlarged, response, inner), item["zone"])
    return result


RGB_TOLERANCE = 12


NATIVE_MINIMA = {
    "glossary_translate": (0.78, 0.85),
    "long_title_and_delete": (0.84, 0.90),
}
DEFAULT_MINIMA = (0.88, 0.92)
BORDER_WARNING = "New ink touches a previously clean two-pixel border"


def native_guard(before, after, rows, delta, stats, scenario=None):
    """Compare outside structure and color with equal sampling on a fixed grid."""
    size = (64, 64)
    mask = Image.new("L", before.size, 255)
    full_canvas = any(item["zone"] is None for item in rows.values())
    for item in (() if full_canvas else rows.values()):
        x, y, r, b = item["zone"]
        mask.paste(0, (max(0, x - 20), max(0, y - 20),
                       min(mask.width, r + 20), min(mask.height, b + 20)))
    # Premultiply with a common mask, then renormalize. Blurred samples near
    # labels cannot leak target ink into the structural comparison.
    def reduce_grid(image):
        return image.resize(size, Image.Resampling.BILINEAR).filter(ImageFilter.GaussianBlur(1.1))

    weights = reduce_grid(mask).tobytes()
    if max(weights) < 32:
        # Very small canvases can have no padded background. Sample only pixels
        # outside the exact target rectangles in that case.
        mask = Image.new("L", before.size, 255)
        for row in rows.values():
            mask.paste(0, row["zone"])
        weights = reduce_grid(mask).tobytes()
        stats["warnings"].append("Padded grid has little context. Inspect surrounding marks.")
    keep = [i for i, w in enumerate(weights) if w >= min(128, max(weights)) and w]

    def grid(image):
        channels = [reduce_grid(ImageChops.multiply(ch, mask)).tobytes() for ch in image.split()]
        pixels, luma = [], []
        for i in keep:
            r, g, b = [min(255, ch[i] * 255 / weights[i]) for ch in channels]
            pixels.extend((r, g, b))
            luma.append(0.299 * r + 0.587 * g + 0.114 * b)
        if not pixels:
            # A hairline border can have zero weight after 8-bit sampling.
            rgb = [sum(j * count for j, count in enumerate(ch.histogram(mask))) /
                   stats["outside_count"] for ch in image.split()]
            return rgb, [0.0]
        mean = math.fsum(luma) / len(luma)
        return pixels, [v - mean for v in luma]

    def cosine(x, y):
        norm = math.sqrt(sum(v * v for v in x) * sum(v * v for v in y))
        return min(1.0, sum(a * b for a, b in zip(x, y)) / norm) if norm else None

    first, luma = grid(before)
    second, revised = grid(after)
    # Use the same informative cells for both RGB vectors. A large white margin
    # would otherwise swamp a genuine hue substitution in a small plot.
    color_cells = [i for i in range(0, len(first), 3)
                   if min(*first[i:i + 3], *second[i:i + 3]) < 235]
    def colors(samples):
        return [v for i in color_cells for v in samples[i:i + 3]] or samples

    corr, color = cosine(luma, revised), cosine(colors(first), colors(second))
    # With nearly uniform surrounds the Pearson denominator vanishes, or
    # quantization dominates it. Use the absolute difference of grid samples.
    flat = (sum(v * v for v in luma) / len(luma) < 1.0 or
            sum(v * v for v in revised) / len(revised) < 1.0)
    close = max(abs(a - b) for a, b in zip(first, second)) <= 15
    grid_corr = (1.0 if close else 0.0) if flat or corr is None else corr
    color_cos = color if color is not None else float(close)
    # A fine colored curve can disappear while black axes still dominate luma.
    # Compare the total color signal above the neutral noise floor on the grid.
    def chroma_mass(image):
        r, g, b = image.split()
        high = ImageChops.lighter(r, ImageChops.lighter(g, b))
        low = ImageChops.darker(r, ImageChops.darker(g, b))
        chroma = ImageChops.difference(high, low).point(lambda c: max(0, c - 40))
        thumbnail = ImageChops.multiply(chroma, mask).resize(size, Image.Resampling.BILINEAR)
        return sum(thumbnail.tobytes())

    old_color, new_color = chroma_mass(before), chroma_mass(after)
    lost_color = old_color >= 512 and new_color < 0.03 * old_color
    hist = delta.histogram()
    count = stats["outside_count"]
    min_grid, min_color = NATIVE_MINIMA.get(scenario, DEFAULT_MINIMA)
    stats.update(scenario=scenario, min_grid_corr=min_grid, min_color_cos=min_color,
                 color_signal_lost=lost_color, grid_corr=grid_corr, color_cos=color_cos, grid_size=list(size),
                 scope="full_canvas" if full_canvas else "outside_labels", padding_px=0 if full_canvas else 20,
                 grid_pearson=None if flat else corr, channel_cosine=color, grid_samples=len(keep),
                 outside_mean_delta=sum(i * n for i, n in enumerate(hist)) / count,
                 high_delta_fraction=sum(hist[RGB_TOLERANCE + 1:]) / count)
    stats["border_clipping"] = not border_check(before, after)
    if stats["border_clipping"]:
        stats["warnings"].append(BORDER_WARNING)
    return grid_corr >= min_grid and color_cos >= min_color and not lost_color


def inspect_pixels(before, after, rows, scratch, *, native=False, scenario=None):
    warnings = []
    original_size, candidate_size = list(before.size), list(after.size)
    if native:
        before, after = native_view(before, after)
        if original_size != candidate_size:
            warnings.append("Resolution changed from %dx%d to %dx%d. Bilinear alignment was used "
                            "only for comparison." % (*original_size, *candidate_size))
    delta = difference(before, after)
    outside = before.width * before.height
    full_canvas = any(item["zone"] is None for item in rows.values())
    if full_canvas:
        demand(native, "Unboxed labels require a native canvas edit")
        for label, image in (("prior", before), ("revised", after)):
            for key, view in canvas_views(image):
                view.save(scratch / ("canvas-" + key + "-" + label + ".png"))
    changes, signal = {}, {}
    for i, (key, item) in enumerate(rows.items()):
        box = item["zone"]
        if box is None:
            continue
        region = delta.crop(box)
        area = region.width * region.height
        hist = region.histogram()
        changes[key] = area - hist[0]
        signal[key] = sum(hist[RGB_TOLERANCE + 1:])
        if not full_canvas:
            outside -= area
            delta.paste(0, box)
        for name, image in (("prior", before), ("revised", after)):
            magnify(image.crop(box)).save(scratch / ("%02d-%s.png" % (i, name)))
    stats = {"warnings": warnings, "original_size": original_size, "candidate_size": candidate_size,
             "outside_count": outside, "outside_changed": before.width * before.height
             - delta.histogram()[0], "peak_delta": delta.getextrema()[1], "inside_changed": changes}
    stats["policy"] = "native_canvas" if native else "exact"
    passed = outside > 0 and stats["outside_changed"] == 0
    if native and outside > 0:
        passed = native_guard(before, after, rows, delta, stats, scenario=scenario)
    visible = signal if native and stats["outside_changed"] and stats["peak_delta"] <= RGB_TOLERANCE else changes
    warnings.extend("Small visible correction for " + tag for tag, n in visible.items() if 0 < n <= 8)
    if full_canvas:
        demand(stats["peak_delta"] > RGB_TOLERANCE, "Canvas edit is visually unchanged")
    elif native and passed and stats["outside_changed"]:
        stats["warnings"].append("Minor RGB drift outside native edit zones passed structural checks")
    record(scratch / "delta.json", stats)
    demand(passed, "Non-target pixel check failed")
    demand(all(visible.values()), "At least one label is visually unchanged")
    return stats


def reading_text(text):
    """Use the same whitespace policy for independent readings, OCR and replay."""
    return fold_symbols(text)


def verify_readback(readback, seal, rows):
    """Compare each label and retain the original reading for the audit and replay."""
    demand(isinstance(readback, dict) and readback.get("fingerprint") == seal,
           "Read-back is stale or unbound")
    demand(("readings" in readback) != ("labels" in readback), "Supply one set of readings")
    metadata = {}
    if "labels" in readback:
        readings = {}
        demand(isinstance(readback["labels"], list), "Supply a list of label observations")
        for item in readback["labels"]:
            demand(isinstance(item, dict) and isinstance(item.get("id"), str), "Missing reading id")
            tag = item["id"]
            demand(tag not in readings, "Duplicate reading for " + tag)
            detail = {k: item[k] for k in ("verification_method", "notes") if k in item}
            demand(all(isinstance(v, str) for v in detail.values()), "Invalid verification metadata")
            metadata[tag] = detail
            readings[tag] = {k: v for k, v in item.items() if k not in ("id", "verification_method", "notes")}
    else:
        readings = readback["readings"]
    demand(isinstance(readings, dict) and set(readings) == set(rows), "Missing or extra readings")
    normalized = {}
    for tag, item in rows.items():
        actual = readings[tag]
        if item["lines"]:
            demand(isinstance(actual, dict) and set(actual) == {"observed_text"}
                   and isinstance(actual["observed_text"], str)
                   and reading_text(actual["observed_text"]) == reading_text("\n".join(item["lines"])),
                   "Incorrect visual reading for " + tag)
            normalized[tag] = actual
        else:
            demand(isinstance(actual, dict) and (
                actual == {"observed_text": ""} or
                (actual.get("erased") is True and actual.get("observed_text", "") == ""
                 and set(actual) <= {"erased", "observed_text"})), "Erasure unconfirmed for " + tag)
            normalized[tag] = {"erased": True}
    return normalized, metadata


def examine(readback, seal, rows):
    return verify_readback(readback, seal, rows)[0]


def label_evidence(rows, readings, metadata):
    """State exactly which checks passed and which text came from an independent observation."""
    labels = []
    for tag, row in rows.items():
        observation = readings.get(tag)
        detail = metadata.get(tag, {})
        method = detail.get("verification_method") or "independent_readback"
        observed = observation.get("observed_text", "") if observation is not None else None
        actual = detail.get("actual_text", observed)
        passed = detail.get("passed", observation is not None)
        source = ("validated_plan" if method == "text_only" else "rendered_lines" if method == "pillow_typeset"
                  else "svg_element" if method == "svg_text" else "ocr" if method == "tesseract" else "external")
        entry = dict(id=tag, original_text=row["was"], expected_text="\n".join(row["lines"]),
                     action="replace" if row["lines"] else "delete", zone=row["zone"],
                     actual_text=actual, actual_text_source=source, observed_text=observed,
                     erased=(observed == "") if observed is not None else None, verified=passed,
                     status="passed" if passed else "needs_review", verification_method=method,
                     notes=detail.get("notes", ""))
        for key in ("panel", "anchor"):
            if key in row:
                entry[key] = row[key]
        for key in ("pixel_scope", "changed_pixels"):
            if key in detail:
                entry[key] = detail[key]
        labels.append(entry)
    return labels


def occurrences(patches):
    """Expand panel-specific instructions before validation. Do not invent missing glossary entries."""
    expanded = []
    for patch in patches:
        if patch.get("not_in_figure") is True:
            demand(isinstance(patch.get("was"), str) and patch["was"].strip(), "Name the absent source term")
            continue
        item = dict(patch)
        if item.get("kind") == "delete" or item.get("action") == "delete":
            item["drop"] = True
        group = item.pop("occurrences", None)
        if group is None:
            expanded.append(item)
            continue
        demand(isinstance(group, list) and group, "List each occurrence with its own anchor")
        for index, anchor in enumerate(group, 1):
            demand(isinstance(anchor, dict) and (anchor.get("zone") or anchor.get("panel") or anchor.get("anchor")),
                   "Specify a panel, anchor or rectangle for each occurrence")
            if anchor.get("not_in_figure") is True:
                continue
            local = dict(item, **anchor)
            local["tag"] = anchor.get("tag") or f"{item['tag']}-{index}"
            expanded.append(local)
    counts = Counter(item["tag"] for item in expanded)
    for item in expanded:
        if counts[item["tag"]] > 1 and item.get("panel"):
            item["tag"] = f"{item['tag']}-{item['panel']}"
    return expanded


def term_count(term, source):
    """Match Latin tokens at word boundaries without requiring spaces next to Han text."""
    left = r"(?<![a-zA-Z0-9])" if term[0].isascii() and term[0].isalnum() else ""
    right = r"(?![a-zA-Z0-9])" if term[-1].isascii() and term[-1].isalnum() else ""
    return len(re.findall(left + re.escape(term) + right, source))


def resolve_copy(job):
    """Resolve language from figure text or an explicit lock, never task prose."""
    patches = job["patches"]
    glossary = job.get("glossary", {})
    demand(isinstance(glossary, dict), "Use an exact source-to-copy glossary")
    language = job.get("target_language")
    edition = job.get("edition", language)
    if edition in (None, "keep"):
        scripts = {"zh" if HAN.search(p["was"]) else "en" for p in patches if not p.get("drop")}
        edition = next(iter(scripts)) if len(scripts) == 1 else "keep"
    order = job.get("sequence") if edition == "bilingual" else edition
    demand(order in ("keep", "en", "zh", "zh-en", "en-zh"), "Specify the target language and order")
    demand(not language or language in ("keep", order, edition), "Conflicting target language locks")
    resolved, protected = [], []
    hold = job.get("hold", [])
    demand(isinstance(hold, list) and all(isinstance(t, str) and t for t in hold), "Invalid global hold list")
    for patch in patches:
        item = dict(patch)
        source = item["was"]
        if source in hold:
            demand(not item.get("drop") and all(value == source for value in item.get("copy", {}).values()),
                   "Protected label must stay verbatim: " + source)
            protected.append(item)
            continue
        relevant = [term for term in hold if term_count(term, source)]
        if relevant:
            fixed = item.get("hold", [])
            demand(isinstance(fixed, list) and all(isinstance(v, str) and v for v in fixed),
                   "Invalid protected phrases")
            item["hold"] = list(dict.fromkeys(fixed + relevant))
        original_lang = "zh" if HAN.search(source) else "en"
        languages = [original_lang] if order == "keep" else order.split("-")
        if not item.get("drop") and source in glossary:
            entry = glossary[source]
            if isinstance(entry, str):
                entry = {"zh" if HAN.search(entry) else "en": entry}
            demand(isinstance(entry, dict), "Use a translation or language map in glossary")
            choices = {original_lang: source, **entry}
            copy = {lang: choices[lang] for lang in languages}
            demand("copy" not in item or item["copy"] == copy, "Label conflicts with glossary")
            item["copy"] = copy
        # An approved complete phrase can translate differently from a word in isolation.
        elif not item.get("drop"):
            for term, entry in glossary.items():
                if not term:
                    continue
                count = term_count(term, source)
                if not count:
                    continue
                targets = entry if isinstance(entry, dict) else {"zh" if HAN.search(entry) else "en": entry}
                for lang in languages:
                    token = targets.get(lang, term)
                    demand(isinstance(token, str) and token and
                           fold_symbols(item["copy"][lang]).count(fold_symbols(token)) >= count,
                           "Label conflicts with glossary term " + term)
        resolved.append(item)
    result = dict(job, edition=order, patches=resolved)
    result.pop("protected_labels", None)
    if protected:
        result["protected_labels"] = [p["was"] for p in protected]
        result["avoid"] = list(job.get("avoid", []))
        for patch in protected:
            if patch.get("zone") is not None and patch["zone"] not in result["avoid"]:
                result["avoid"].append(patch["zone"])
    return result


def locked_prompt(job, rows, size, info=None):
    """Compile a scenario-specific prompt from approved data in the figure's language."""
    info = dict(info or {})
    info.setdefault("glossary", job.get("glossary", {}))
    info.setdefault("font_rules", job.get("font_rules", {}))
    info.setdefault("target_language", job.get("edition", "keep"))
    info.setdefault("task", "")
    scenario = info.get("scenario") or figure_intake.classify(job, info, size, rows)
    return figure_intake.compile_prompt(job, info, size, rows, scenario)


def svg_size(data):
    root = svg_tree(data)
    view = root.get("viewBox", "").replace(",", " ").split()
    size = []
    for i, name in enumerate(("width", "height")):
        value = root.get(name, "").strip().removesuffix("px")
        if not value or value.endswith("%"):
            demand(len(view) == 4, "SVG review requires dimensions or a viewBox")
            value = view[i + 2]
        demand(re.fullmatch(r"\d+(?:\.\d+)?", value), "SVG review needs pixel dimensions")
        size.append(math.ceil(float(value)))
    demand(min(size) > 0 and math.prod(size) <= 40000000, "Invalid SVG canvas size")
    return tuple(size)


def vector_tiles(original, raw, rows, scratch, *, verify=False):
    """Build inspectable SVG viewports when a PNG renderer is unavailable."""
    checks = {}
    for index, (tag, item) in enumerate(rows.items()):
        x, y, right, bottom = item["zone"]
        w, h = right - x, bottom - y
        checks[tag] = {}
        for label, data in (("prior", original), ("revised", raw)):
            root = svg_tree(data)
            root.set("width", str(svg_size(data)[0]))
            root.set("height", str(svg_size(data)[1]))
            wrapper = ET.Element(SVG + "svg", width=str(3 * w), height=str(3 * h),
                                 viewBox=f"{x} {y} {w} {h}", overflow="hidden")
            wrapper.append(root)
            content = ET.tostring(wrapper, encoding="utf-8", xml_declaration=True)
            leaf = "%02d-%s.svg" % (index, label)
            file = contained(scratch, leaf)
            if verify:
                demand(file.read_bytes() == content, "The paired SVG review tile changed")
            else:
                commit_bytes(file, content)
            checks[tag][label] = dict(file=leaf, format="svg", width=w * 3, height=h * 3,
                                      svg_sha256=digest(content))
    return checks


def path_fields(contract):
    """Read named artifact requirements independently of open result metadata."""
    if not isinstance(contract, dict):
        return {}
    required = contract.get("required", [])
    if not isinstance(required, list):
        required = [required]
    properties = contract.get("properties", {})
    result = {}
    for group in (contract, properties):
        if not isinstance(group, dict):
            continue
        for key, spec in group.items():
            if not isinstance(spec, dict) or key in ("properties", "required_fields", "required_files",
                                                       "expected_files", "artifacts", "files", "deliverables",
                                                       "required_artifacts", "required", "allowed_files"):
                continue
            if (spec.get("type") != "path" and not any(k in spec for k in ("path", "filename"))
                    and not (key in ("figure", "labels_check", "edited_figure", "proof_sheet") and "value" in spec)):
                continue
            if spec.get("required") is False or (group is properties and "required" in contract and
                                                  key not in required and spec.get("required") is not True):
                continue
            values = [spec[k] for k in ("value", "path", "filename") if k in spec]
            if not values:
                continue
            names = {v.replace("\\", "/").removeprefix("/app/output/")
                     for v in values if isinstance(v, str) and v.strip()}
            if (len(names) != 1 or any(not isinstance(v, str) or not v.strip() for v in values)
                    or (key in result and result[key] not in names)):
                result[key] = "<invalid artifact>"
            else:
                result[key] = names.pop()
    return result


def contract_parts(contract):
    """Separate result keys from artifact paths without treating type hints as files."""
    fields, paths = set(), set()
    file_keys = {"expected_files", "required_files", "required_artifacts", "artifacts", "deliverables",
                 "files", "output_filename"}
    reserved = {"allowed_files", "required", "properties", "required_fields", "additionalProperties",
                "type", "$schema", "description", "title", "figure_language", "target_language",
                "edition", "sequence", "language", "label_language", "figure_requirements", "language_lock"}
    invalid = "<invalid artifact>"

    def collect(items, files=False):
        if isinstance(items, dict):
            if any(k in items for k in ("path", "filename", "file", "name", "value")):
                items = [items]
            elif files:
                items = [v if isinstance(v, dict) or (isinstance(v, str) and Path(v).suffix)
                         else k for k, v in items.items()]
            else:
                items = list(items)
        if not isinstance(items, (list, tuple)):
            items = [items]
        for item in items:
            if isinstance(item, dict):
                if item.get("required") is False:
                    continue
                item = next((item[k] for k in ("path", "filename", "file", "name", "value") if k in item), None)
            if not isinstance(item, str) or not item.strip():
                paths.add(invalid)
            elif files or "/" in item or "\\" in item or Path(item).suffix:
                paths.add(item.replace("\\", "/").removeprefix("/app/output/"))
            else:
                fields.add(item)

    if isinstance(contract, list):
        collect(contract)
    elif isinstance(contract, dict):
        schema = any(k in contract for k in ("required", "properties", "required_fields"))
        collect(contract.get("required", []))
        collect(contract.get("required_fields", []))
        properties = contract.get("properties", {})
        if isinstance(properties, dict):
            fields.update(properties)
        else:
            paths.add(invalid)
        named = path_fields(contract)
        fields.update(named)
        paths.update(named.values())
        for key, value in contract.items():
            if isinstance(value, dict) and value.get("required") is False:
                continue
            if key in file_keys and (isinstance(value, (dict, list)) or
                                     isinstance(value, str) and Path(value).suffix):
                collect(value, True)
            elif key in ("figure", "labels") and isinstance(value, dict) and any(
                    k in value for k in ("language", "languages", "target_language", "edition")):
                continue
            elif key not in reserved and not schema:
                collect(key)
    else:
        paths.add(invalid)
    return fields, sorted(paths)


def delivery_result(case, facts, problems, aliases, folder=None):
    """Measure required artifacts separately from scientific quality and review status."""
    contract = case.get("output_contract", {})
    fields, expected = contract_parts(contract)
    closed = isinstance(contract, dict) and contract.get("additionalProperties") is False
    result = {} if closed else dict(facts)
    missing = []
    if not isinstance(aliases, dict):
        aliases = {}
        problems.append("Result bindings must be a mapping")
    optional = set()
    if isinstance(contract, dict) and "required" in contract and isinstance(contract.get("properties"), dict):
        required = contract["required"]
        keys = required if isinstance(required, list) else [required]
        optional = set(contract["properties"]) - {key for key in keys if isinstance(key, str)}
    named = path_fields(contract)
    optional.difference_update(named)
    for key in sorted(fields - {"case_id", "status", "uncertainty", "all_present", "missing_files"}):
        source = aliases.get(key, key)
        legacy_pair = {key, source} if isinstance(source, str) else set()
        compatible = legacy_pair in ({"figure", "edited_figure"}, {"labels_check", "proof_sheet"})
        if not isinstance(source, str) or (key in facts and source != key and not compatible):
            problems.append("Invalid result binding for " + key)
            source = key
        if key in optional and source not in facts:
            continue
        result[key] = facts.get(source)
        if folder is not None and key in named and result[key] != named[key]:
            problems.append("Result path differs from the declared artifact for " + key)
        if result[key] is None and key not in optional:
            missing.append(key)
    if folder is not None and missing:
        problems.append("Unresolved result fields: " + ", ".join(missing))
    checked, absent = [], []
    if folder is not None:
        root = folder.resolve()
        actual = {p.relative_to(root).as_posix(): p for p in root.rglob("*")
                  if p.is_file() and not p.is_symlink() and root in p.resolve().parents}
        for name in expected or sorted(actual):
            if name == "result.json":
                continue
            file = actual.get(name)
            if file is None or not file.stat().st_size:
                absent.append(name)
            else:
                checked.append(name)
        if absent:
            problems.append("Missing or empty artifacts: " + ", ".join(absent))
    else:
        absent = [p for p in expected if p != "result.json"]
    present = bool(folder is not None and facts and not missing and not absent
                   and (checked or expected == ["result.json"]))
    if not present and not problems:
        problems.append("No verified deliverables")
    result.update(case_id=case["case_id"], status="partial" if problems else "completed")
    for key, value in (("all_present", present), ("missing_files", absent), ("uncertainty", list(problems))):
        if not closed or key in fields:
            result[key] = value
    return result


def result_for(case, route, reason, facts=None, folder=None):
    details = dict(facts or {}, channel=route)
    return delivery_result(case, details, [reason] if reason else [],
                           case.get("bindings", {}), folder)


def proof_filename(contract):
    named = path_fields(contract)
    names = {named[k] for k in ("labels_check", "proof_sheet") if k in named}
    if not names:
        candidates = contract_parts(contract)[1]
        for paths in (candidates, allowed_files(contract) or []):
            names = {n for n in paths if re.fullmatch(r"labels?_checks?\.json", n, re.I)}
            if names:
                break
    demand(len(names) <= 1, "Conflicting label proof filenames")
    leaf = next(iter(names), "labels_check.json")
    demand(re.fullmatch(r"[^/\\:\x00-\x1f]+\.json", leaf, re.I) and leaf.lower() != "result.json",
           "Choose a safe JSON filename for the label proof")
    return leaf


def release_scope(contract):
    """A named path contract requests a clean release. Legacy file lists remain minimums."""
    allowed = allowed_files(contract)
    if allowed is not None or not path_fields(contract) or "*" in (contract.get("allowed_files") or []):
        return allowed
    fields, expected = contract_parts(contract)
    names = set(expected) | {"result.json"}
    for key, filename in (("report", "report.md"), ("audit_table", "labels.csv"),
                          ("replay_script", "reproduce.py")):
        if key in fields:
            names.add(filename)
    return names


def destination(job, vector, *, inspecting=False):
    contract = job.get("output_contract", {})
    expected = contract_parts(contract)[1]
    ext = ".svg" if vector else ".png"
    allowed = allowed_files(contract)
    choices = [n for n in expected if n.lower().endswith(ext)]
    if not choices and allowed is not None:
        choices = sorted(n for n in allowed if n.lower().endswith(ext))
    leaf = job.get("deliver_as", choices[0] if choices else "figure" + ext)
    demand(re.fullmatch(r"[^/\\:\x00-\x1f]+", leaf) and leaf.lower().endswith(ext),
           "Choose a single safe filename with the matching extension")
    if inspecting:
        return leaf
    proof_name = proof_filename(contract)
    demand(set(expected) <= {leaf, "result.json", proof_name} | EVIDENCE_NAMES,
           "Contract requests an unsupported or additional artifact")
    if allowed is not None:
        demand(set(expected) <= allowed, "A required artifact is excluded by allowed_files")
        demand(leaf in allowed or proof_name in allowed or "result.json" in allowed,
               "Contract permits no figure proof deliverable")
    return leaf


def intake_outputs(bench, case, job, info, size, rows, route, run_key, leaf):
    """Stage a usable worksheet and a prompt without treating requested text as observed."""
    fields, expected = contract_parts(case.get("output_contract", {}))
    contract = case.get("output_contract", {})
    if isinstance(contract, dict) and "required" in contract:
        optional = set(contract.get("properties", {})) - set(
            k for k in contract["required"] if isinstance(k, str))
        fields -= optional
    summary = figure_intake.digest(info, job["artwork"], size, fields, expected)
    commit_bytes(contained(bench, "inspect_digest.md"), summary.encode())
    starter = {k: job[k] for k in ("artwork", "patches", "edition", "target_language", "sequence",
                                    "glossary", "hold", "avoid", "bindings", "deliver_as") if k in job}
    # Keep existing case fields byte-for-byte equivalent when the starter is reused.
    starter.update({k: case[k] for k in starter if k in case})
    if "edition" not in case and "target_language" in case:
        starter.pop("edition", None)
    starter.setdefault("deliver_as", leaf)
    record(contained(bench, "worksheet.starter.json"), starter)
    prompt = locked_prompt(job, rows, size, info)
    commit_bytes(contained(bench, "locked_prompt.txt"), prompt.encode())
    record(contained(bench, "prompt.json"), dict(session=run_key, artwork=job["artwork"],
           size=size, edition=job["edition"], target_language=info["target_language"],
           scenario=info["scenario"], wide_banner_alert=info["wide_banner_alert"],
           capabilities=info["capabilities"], glossary=info["glossary"], font_rules=info["font_rules"],
           hold=info["hold"], preserve_terms=info["preserve_terms"],
           deliver_as=leaf, channel=route, directives=rows, not_in_figure=info.get("not_in_figure", []), prompt=prompt))


def normalize_candidate(data):
    """Keep a returned PNG byte exact and use the same JPEG conversion for audit and release."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return data
    decoded = read_pixels(data)
    buffer = BytesIO()
    decoded.convert("RGB").save(buffer, format="PNG")
    return buffer.getvalue()


def native_submission(prepared, data):
    """Bind the audit, tile readings and release to the same final PNG bytes."""
    raw = normalize_candidate(data)
    if prepared["vector"]:
        return raw, None
    submitted = read_pixels(raw)
    final, restoration = canvas_tools.restore_local_edits(
        prepared["before"], submitted, prepared["info"]["scenario"],
        prepared["rows"], prepared["job"].get("avoid", []))
    if final is submitted or (final.size == submitted.size and
                              difference(final, submitted).getbbox() is None):
        return raw, restoration
    buffer = BytesIO()
    final.save(buffer, format="PNG")
    return buffer.getvalue(), restoration


def prepare_job(args, inbox, bench, *, inspecting=True, case=None):
    """Read source data and the chosen worksheet without creating a release or receipt."""
    if case is None:
        case = load_record(contained(inbox, "case.json"))
    hashes = inventory(inbox)
    job = dict(case)
    if getattr(args, "worksheet", None):
        sheet = load_record(contained(bench, args.worksheet))
        for k, v in sheet.items():
            demand(k in {"artwork", "edition", "sequence", "patches", "avoid", "deliver_as",
                         "bindings", "glossary", "hold", "target_language"}
                   and (k not in job or job[k] == v), "Worksheet conflicts with the case")
            job[k] = v
    info = figure_intake.discover(inbox, job)
    job["patches"] = occurrences(job.get("patches", []))
    job.pop("excluded_terms", None)
    if info.get("not_in_figure"):
        job["excluded_terms"] = info["not_in_figure"]
    if info["hold"]:
        job["hold"] = info["hold"]
    if info["glossary"] or "glossary" in job:
        job["glossary"] = info["glossary"]
    if "edition" in job or info["target_language"] != "keep":
        job["edition"] = info["target_language"]
    if "target_language" in job:
        job["target_language"] = info["target_language"]
    job = resolve_copy(job)
    if "artwork" not in job:
        images = [name for name in hashes if Path(name).suffix.lower() in (".svg", ".png", ".jpg", ".jpeg")]
        if len(images) > 1:
            referenced = [name for name in images if name in info["task"]]
            named = [name for name in images if Path(name).stem.lower() in ("original", "source", "artwork")]
            images = referenced if len(referenced) == 1 else named if len(named) == 1 else images
        demand(len(images) == 1, "Select one source file with artwork")
        job["artwork"] = images[0]
    asset = contained(inbox, job["artwork"])
    vector = asset.suffix.lower() == ".svg"
    leaf = destination(job, vector, inspecting=inspecting)
    job["deliver_as"] = leaf
    original = asset.read_bytes()
    if vector and original.startswith((b"\xff\xfe", b"\xfe\xff", b"\0\0\xfe\xff")):
        original = re.sub(r"^\s*<\?xml[^?]*\?>", "", text_bytes(original)).encode("utf-8")
    svg_only = vector and (mupdf is None or Image is None)
    before = None if svg_only else read_pixels(original, vector)
    size = svg_size(original) if svg_only else before.size
    if inspecting and not job["patches"]:
        route, rows, pads = ("vector" if vector else "canvas"), {}, []
    else:
        route, rows, pads = plan_sheet(job, size, vector)
    run_key = digest(json.dumps([hashes, job], sort_keys=True).encode())
    info["scenario"] = figure_intake.classify(job, info, size, rows)
    if not vector and info["scenario"] == "glossary_translate":
        route = "canvas"
    info["wide_banner_alert"] = figure_intake.wide_banner(size)
    return dict(job=job, info=info, hashes=hashes, vector=vector, svg_only=svg_only, leaf=leaf,
                original=original, before=before, size=size, route=route, rows=rows, pads=pads, run_key=run_key)


def process(args):
    inbox, bench, release = [p.resolve() for p in (args.inbox, args.bench, args.release)]
    roots = (inbox, bench, release)
    demand(len(set(roots)) == 3 and not any(a in b.parents for a in roots for b in roots),
           "Use disjoint input, scratch and release directories")
    case = load_record(contained(inbox, "case.json"))
    bench.mkdir(parents=True, exist_ok=True)
    inspecting = getattr(args, "inspect", False)
    native = getattr(args, "native_edit", None)
    clean = getattr(args, "clean", None)
    resume = args.attest is not None and not (native or clean)
    release.mkdir(parents=True, exist_ok=True)
    allowed = release_scope(case.get("output_contract", {}))
    manifest = contained(release if allowed is None or "result.json" in allowed else bench, "result.json")
    demand(inspecting or all(p == manifest and not p.is_symlink() for p in release.iterdir()),
           "Use an empty release directory or resume a partial run")
    route = None
    if not inspecting:
        record(manifest, result_for(case, route, "Input review started"))
    try:
        prepared = prepare_job(args, inbox, bench, inspecting=inspecting, case=case)
        job, info, hashes = prepared["job"], prepared["info"], prepared["hashes"]
        vector, svg_only, leaf = prepared["vector"], prepared["svg_only"], prepared["leaf"]
        original, before, size = prepared["original"], prepared["before"], prepared["size"]
        route, rows, pads = prepared["route"], prepared["rows"], prepared["pads"]
        run_key = prepared["run_key"]
        if inspecting:
            if getattr(args, "text_only", False):
                info["capabilities"]["text_only"] = True
            if vector and rows:
                revise_vector(original, rows)
            intake_outputs(bench, case, job, info, size, rows, route, run_key, leaf)
            return 0
        if any(row["zone"] is None for row in rows.values()):
            demand(not vector and (native or resume), "Supply zones for SVG and adapter edits")
        scratch = contained(bench, run_key)
        scratch.mkdir(exist_ok=True)
        candidate = contained(scratch, "draft.svg" if vector else "draft.png")
        index = contained(bench, "inspection.json")
        if native or clean:
            demand(not vector, "Use editable SVG text for a vector correction")
            route = "canvas"
        overview = {"session": run_key, "channel": route, "targets": list(rows), "svg_only": svg_only}
        if resume:
            previous = load_record(index)
            demand(previous["session"] == run_key, "Input changed since editing")
            demand(previous.get("svg_only", False) == svg_only, "Review renderer changed. Repeat the edit.")
            route = previous["channel"]
            overview["channel"] = route
            if "typeset" in previous:
                overview["typeset"] = previous["typeset"]
            if "native_png" in previous:
                overview["native_png"] = previous["native_png"]
                if "local_restore" in previous:
                    overview["local_restore"] = previous["local_restore"]
        else:
            record(index, overview)
            if vector:
                commit_bytes(candidate, revise_vector(original, rows))
            elif not rows:
                # Explicitly absent terms authorize no pixel changes.
                commit_bytes(candidate, normalize_candidate(original))
            elif clean:
                plate = contained(bench, clean)
                demand(plate.is_file() and plate.suffix.lower() in (".png", ".jpg", ".jpeg"),
                       "Choose a clean plate image in work")
                final, overview["typeset"] = touchup_pil.typeset_clean(
                    before, read_pixels(plate.read_bytes()), rows, info["font_rules"], job["patches"])
                buffer = BytesIO()
                final.save(buffer, format="PNG")
                commit_bytes(candidate, buffer.getvalue())
            elif native:
                source = contained(bench, native)
                demand(source.parent == bench and source.suffix.lower() in (".png", ".jpg", ".jpeg"),
                       "Select an edited PNG or JPEG in the scratch root")
                submission, restoration = native_submission(prepared, source.read_bytes())
                if restoration is not None:
                    overview["local_restore"] = restoration
                overview["native_png"] = digest(submission)
                commit_bytes(candidate, submission)
            else:
                tool = args.edit_tool.resolve() if args.edit_tool else None
                with scratch_folder(scratch) as tmp:
                    edited = revise_pixels(tool, tmp, before, route, rows, pads)
                    buffer = BytesIO()
                    edited.save(buffer, format="PNG")
                    commit_bytes(candidate, buffer.getvalue())
        raw = candidate.read_bytes()
        seal = digest(run_key.encode() + raw)
        if resume:
            demand(load_record(index).get("fingerprint") == seal, "Candidate changed since review")
            inspect_index(bench)
        if vector:
            demand(raw == revise_vector(original, rows), "Vector edit could not be reproduced")
        native_canvas = "native_png" in overview
        if native_canvas:
            demand(not vector and route == "canvas" and overview["native_png"] == digest(raw),
                   "Native edit does not match the reviewed canvas")
        if svg_only:
            tiles = vector_tiles(original, raw, rows, scratch, verify=resume)
            stats = {"policy": "svg_source", "warnings": [
                "Optional raster renderer unavailable. Inspect paired SVG views and full layout."]}
        else:
            after = read_pixels(raw, vector)
            if resume:
                demand(review_pair(before, after, rows, scratch, native=native_canvas)
                       == previous["tile_proof"], "The paired review tiles have changed")
            stats = inspect_pixels(before, after, rows, scratch, native=native_canvas, scenario=info["scenario"])
            tiles = review_pair(before, after, rows, scratch, native=native_canvas)
        if resume:
            demand(tiles == previous["tile_proof"], "The paired review tiles have changed")
        record(index, dict(overview, fingerprint=seal, pixel_guard=stats, preview=candidate.name,
                           tile_proof=tiles))
        if getattr(args, "prepare_only", False) and not args.attest:
            record(manifest, result_for(case, route, "Prepared 3x views for independent review"))
            return 0
        warnings = list(stats["warnings"])
        visual_verified = args.attest is not None
        if visual_verified:
            readings, metadata = verify_readback(load_record(contained(bench, args.attest)), seal, rows)
        else:
            readings, metadata, notices = label_checks.automatic(
                rows, tiles, scratch, stats, typed=overview.get("typeset"), svg=raw if vector else None)
            warnings.extend(notices)
        labels = label_evidence(rows, readings, metadata)
        verified_count = sum(entry["verified"] for entry in labels)
        methods = {entry["verification_method"] for entry in labels}
        verification = ("not_applicable" if not rows else "independent_readback" if visual_verified else
                        next(iter(methods)) if len(methods) == 1 else "mixed")
        demand(inventory(inbox) == hashes, "Input inventory changed")
        proof = {"fingerprint": seal, "readings": readings, "pixel_guard": stats,
                 "tile_proof": tiles, "warnings": warnings, "source_hashes": hashes,
                 "visual_verified": visual_verified}
        method = ("unchanged" if not rows else "pillow_typeset" if "typeset" in overview else "native_edit" if native_canvas else
                  "svg_text" if vector else "local_adapter")
        if "local_restore" in overview:
            proof["outside_changed_pixels"] = overview["local_restore"]["outside_changed_pixels"]
        elif not native_canvas:
            proof["outside_changed_pixels"] = stats.get("outside_changed", 0)
        if "typeset" in overview:
            proof["typeset"] = overview["typeset"]
        proof.update(case_id=job["case_id"], scenario=info["scenario"], target_language=job["edition"],
                     edit_method=method, verification_method=verification, total_labels=len(rows),
                     verified_count=verified_count, all_verified=verified_count == len(rows), labels=labels,
                     not_in_figure=info.get("not_in_figure", []))
        labels_filename = proof_filename(job.get("output_contract", {}))
        proof["labels_filename"] = labels_filename
        facts = dict(proof, figure=leaf, labels_check=labels_filename,
                     edited_figure=leaf, proof_sheet=labels_filename)
        facts.update(report="report.md", audit_table="labels.csv", replay_script="reproduce.py")
        if allowed is not None:
            for key in ("figure", "labels_check", "edited_figure", "proof_sheet", "report",
                        "audit_table", "replay_script"):
                if facts[key] not in allowed:
                    facts[key] = (bench / facts[key]).as_posix()
        proof.update(edition=job["edition"], edits=rows, channel=route)
        artifacts = evidence_bundle(job, proof, leaf, raw)
        artifacts[leaf] = raw
        artifacts[labels_filename] = (json.dumps(proof, ensure_ascii=False, indent=2) + "\n").encode()
        with scratch_folder(scratch) as folder:
            for name, content in artifacts.items():
                commit_bytes(folder / name, content)
            result = result_for(job, route, None, facts, folder)
            demand(result["status"] == "completed", "Resolve all contract fields through bindings")
            publish(artifacts, release, bench, allowed, commit_bytes)
        record(manifest, result)
        return 0
    except (ValueError, KeyError, TypeError, OSError, RuntimeError, ET.ParseError,
            subprocess.SubprocessError, AttributeError, IndexError) as exc:
        reason = str(exc) if type(exc) is ValueError else "Proof interrupted: " + type(exc).__name__
        if not inspecting:
            record(manifest, result_for(case, route, reason))
        print(reason, file=sys.stderr)
        return 2


def command_line():
    parser = argparse.ArgumentParser(description="Edit one figure and verify its visual readings.")
    for name, alias, default in (("inbox", "input", "/input"), ("bench", "work", "/app/work"),
                                 ("release", "output", "/app/output")):
        parser.add_argument("--" + name, "--" + alias, type=Path, default=Path(default), help="Directory for " + name)
    parser.add_argument("--worksheet", help="Supplemental JSON filename inside scratch")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--inspect", action="store_true", help="Validate the worksheet and write the locked prompt")
    group.add_argument("--edit-tool", type=Path, help="Trusted local raster adapter")
    group.add_argument("--native-edit", help="Whole edited PNG or JPEG from the native image tool in scratch")
    group.add_argument("--clean", metavar="PLATE", help="Typeset boxed labels on a clean background in work")
    parser.add_argument("--prepare-only", action="store_true", help="Stage review tiles without publishing the image")
    parser.add_argument("--attest", help="Visual reading JSON in scratch, optionally with --native-edit")
    parser.add_argument("--text-only", action="store_true", help="Allow automatic OCR and semantic checks without external readings")
    canvas_tools.add_arguments(parser, group)
    args = parser.parse_args()
    if args.attest is not None and (args.inspect or args.prepare_only or args.edit_tool or canvas_tools.requested(args)):
        parser.error("Combine --attest only with a native edit or an existing inspection")
    try:
        if canvas_tools.requested(args):
            return canvas_tools.run(args)
        return process(args)
    except (ValueError, KeyError, OSError, TypeError, ET.ParseError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.exit(command_line())
