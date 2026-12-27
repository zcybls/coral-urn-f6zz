import sys; sys.dont_write_bytecode = True

import argparse
import base64
import contextlib
from importlib import import_module
from io import BytesIO
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess
import zlib
import unicodedata
import xml.etree.ElementTree as ET

try:
    import resvg_py
except ImportError:
    resvg_py = None
except OSError:
    resvg_py = None

try:
    from PIL import Image, ImageDraw
except (ImportError, OSError):
    Image = None


SILENT = {"defs", "marker", "symbol", "mask", "clipPath", "pattern", "metadata"}
SVG_URI = "http://www.w3.org/2000/svg"


def local(element):
    return element.tag.rsplit("}", 1)[-1]


def property_map(element):
    values = dict(element.attrib)
    for field in element.get("style", "").split(";"):
        key, colon, value = field.partition(":")
        if colon:
            values[key.strip()] = value.strip()
    return values


def length(value, default=0):
    match = re.match(r"^\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[Ee][+-]?\d+)?)", str(value))
    return float(match[1]) if match else default


def viewport(element):
    coordinates = re.split(r"[\s,]+", element.get("viewBox", "").strip())
    if len(coordinates) == 4:
        return list(map(float, coordinates))
    return [0, 0, length(element.get("width")), length(element.get("height"))]


def frame_pixels(value, implied):
    if value is None:
        return implied
    unit = re.search(r"([a-zA-Z%]+)$", value.strip())
    factors = {"px": 1, "pt": 96 / 72, "in": 96, "pc": 16, "cm": 96 / 2.54,
               "mm": 96 / 25.4, "em": 16, "ex": 8, "%": implied / 100}
    return length(value) * (factors.get(unit[1], 0) if unit else 1)


def targets(element, ancestors=()):
    role = local(element)
    style = property_map(element)
    if (role in SILENT or style.get("display") == "none" or
            style.get("visibility") in ("hidden", "collapse") or length(style.get("opacity"), 1) == 0):
        return
    if role == "text" and "".join(element.itertext()).strip():
        yield "label", element, ancestors
    elif ancestors and not any(n.get("data-part") in ("node", "paper", "wire") for n in ancestors):
        part = element.get("data-part")
        if part == "node" or (not part and role in ("use", "circle", "rect", "ellipse", "polygon")):
            yield "node", element, ancestors
    if role not in ("text", "use"):
        for child in element:
            yield from targets(child, ancestors + (element,))


def estimate(element, parents):
    # Fallback measurements stay in SVG user units. Never certify a transformed estimate.
    if any(e.get("transform") for e in parents + (element,)):
        return None
    fields = property_map(element)
    x, y = length(fields.get("x")), length(fields.get("y"))
    tag = local(element)
    if tag in ("ellipse", "circle"):
        x, y = length(fields.get("cx")), length(fields.get("cy"))
        rx, ry = [length(fields.get(k, fields.get("r"))) for k in ("rx", "ry")]
        return [x - rx, y - ry, x + rx, y + ry]
    if tag == "text":
        size = length(fields.get("font-size"), 16)
        width = size * sum(1 if unicodedata.east_asian_width(c) in "WF" else 0.58
                           for c in "".join(element.itertext()))
        x -= width * {"end": 1, "middle": 0.5}.get(fields.get("text-anchor"), 0)
        return [x, y - size * 0.85, x + width, y + size * 0.2]
    if tag in ("rect", "image", "use"):
        return [x, y, x + length(fields.get("width")), y + length(fields.get("height"))]
    return None


def renderers():
    """Load only the backends needed by this run. All artwork travels in memory."""
    if resvg_py is not None:
        yield "resvg_py", lambda xml: resvg_py.svg_to_bytes(svg_string=xml)
    try:
        cairo = import_module("cairosvg")
    except (ImportError, OSError, AttributeError):
        pass
    else:
        yield "cairosvg", lambda xml: cairo.svg2png(bytestring=xml.encode("utf-8"), unsafe=False)
    command = shutil.which("rsvg-convert")
    if command:
        def rsvg(xml):
            return subprocess.run([command, "--format=png"], input=xml.encode("utf-8"),
                                  capture_output=True, check=True, timeout=20).stdout
        yield "rsvg-convert", rsvg
    for module in ("pymupdf", "fitz"):
        try:
            mupdf = import_module(module)
            if not hasattr(mupdf, "open"):
                continue
        except (ImportError, OSError, AttributeError, RuntimeError):
            continue

        def pdf(xml):
            with mupdf.open(stream=xml.encode("utf-8"), filetype="svg") as doc:
                pixmap = doc[0].get_pixmap(alpha=True)
                return pixmap.tobytes("png")
        yield module, pdf
        break


def png_size(data):
    if data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR" or len(data) < 33:
        raise ValueError("Renderer returned invalid PNG data")
    w, h = struct.unpack(">II", data[16:24])
    if not w or not h or w * h > 30000000:
        raise ValueError("Invalid or oversized raster preview")
    return w, h


def rgba_rows(data, size):
    """Decode backend-produced 8-bit RGB(A) scanlines when Pillow is absent."""
    w, h = size
    channels = {2: 3, 6: 4}.get(data[25])
    if not channels or data[24] != 8 or any(data[26:29]):
        raise ValueError("Unsupported renderer PNG encoding")
    blocks, pos = [], 8
    while pos + 12 <= len(data):
        n = int.from_bytes(data[pos:pos + 4], "big")
        if data[pos + 4:pos + 8] == b"IDAT":
            blocks.append(data[pos + 8:pos + 8 + n])
        pos += 12 + n
    stride = w * channels
    length = h * (stride + 1)
    raw = zlib.decompressobj().decompress(b"".join(blocks), length + 1)
    if len(raw) != length:
        raise ValueError("Invalid renderer PNG length")
    previous = bytes(stride)
    for pos in range(0, length, stride + 1):
        mode = raw[pos]
        row = bytearray(raw[pos + 1:pos + 1 + stride])
        if mode > 4:
            raise ValueError("Invalid PNG filter")
        if mode:
            for i in range(stride):
                left = row[i - channels] if i >= channels else 0
                above = previous[i]
                if mode == 4:
                    corner = previous[i - channels] if i >= channels else 0
                    prediction = left + above - corner
                    delta = [abs(prediction - c) for c in (left, above, corner)]
                    bias = (left, above, corner)[delta.index(min(delta))]
                else:
                    bias = (0, left, above, (left + above) // 2)[mode]
                row[i] = (row[i] + bias) & 255
        previous = row
        if channels == 3:
            rgba = bytearray(b"\xff" * (4 * w))
            for c in range(3):
                rgba[c::4] = row[c::3]
            row = rgba
        yield row


def pixels(encoded):
    """Return RGBA pixels for comparisons and the bounding box of nonzero alpha."""
    w, h = png_size(encoded)
    if Image is not None:
        with Image.open(BytesIO(encoded)) as image:
            rgba = image.convert("RGBA")
        return rgba, rgba.getchannel("A").getbbox()
    rows = list(rgba_rows(encoded, (w, h)))
    left, top, right, bottom = w, h, 0, 0
    for y, row in enumerate(rows):
        alpha = row[3::4]
        if alpha.strip(b"\0"):
            left = min(left, w - len(alpha.lstrip(b"\0")))
            right = max(right, len(alpha.rstrip(b"\0")))
            top, bottom = min(top, y), y + 1
    return rows, (left, top, right, bottom) if right else None


def contact_sheet(previews):
    """Return a labelled, full-size row of reviewed PNGs, in series order."""
    entries = [(slug, data, *png_size(data)) for slug, data in previews.items()]
    if len(entries) < 2:
        raise ValueError("A contact sheet requires at least two previews")
    columns = [max(w, 9 * len(slug)) + 16 for slug, _, w, _ in entries]
    width, height = sum(columns), max(h for _, _, _, h in entries) + 36
    if width * height > 96000000:
        raise ValueError("Contact sheet would exceed 96 million pixels")
    x = 8
    if Image is not None:
        canvas = Image.new("RGB", (width, height), "white")
        draw = ImageDraw.Draw(canvas)
        for (slug, data, _, _), step in zip(entries, columns):
            draw.text((x, 7), slug, fill="#172638")
            with Image.open(BytesIO(data)) as image:
                layer = image.convert("RGBA")
                canvas.paste(layer, (x, 28), layer)
            x += step
        output = BytesIO()
        canvas.save(output, format="PNG")
        return output.getvalue()

    # A standalone renderer can also place the already-rendered PNGs at 1:1.
    root = ET.Element("svg", xmlns=SVG_URI, width=str(width), height=str(height))
    ET.SubElement(root, "rect", width="100%", height="100%", fill="white")
    for (slug, data, w, h), step in zip(entries, columns):
        ET.SubElement(root, "text", x=str(x), y="19", fill="#172638",
                      **{"font-size": "13", "font-family": "monospace"}).text = slug
        image = ET.SubElement(root, "image", x=str(x), y="28", width=str(w), height=str(h))
        image.set("{http://www.w3.org/1999/xlink}href",
                  "data:image/png;base64," + base64.b64encode(data).decode("ascii"))
        x += step
    for name, render in renderers():
        try:
            if name in ("pymupdf", "fitz"):
                # MuPDF's SVG renderer skips embedded PNG data URIs.
                with contextlib.redirect_stdout(sys.stderr):
                    mupdf = import_module(name)
                with mupdf.open() as doc:
                    page = doc.new_page(width=width, height=height)
                    x = 8
                    for (slug, data, w, h), step in zip(entries, columns):
                        page.insert_text((x, 19), slug, fontsize=13)
                        page.insert_image(mupdf.Rect(x, 28, x + w, 28 + h), stream=data)
                        x += step
                    output = page.get_pixmap(alpha=False).tobytes("png")
            else:
                output = render(ET.tostring(root, encoding="unicode"))
            if output.startswith(b"\x89PNG"):
                return output
        except Exception:
            continue
    raise ValueError("No renderer available to assemble contact sheet")


def measured_ink(element, parents, definitions, size, render):
    # Preserve the actual viewport and collect off-frame ink in a transparent margin.
    w, h = size
    margin = 48
    tree = ET.Element("{%s}svg" % SVG_URI, width=str(w + margin * 2), height=str(h + margin * 2))
    offset = ET.SubElement(tree, "{%s}g" % SVG_URI, transform=f"translate({margin} {margin})")
    layer = ET.SubElement(offset, parents[0].tag, parents[0].attrib)
    layer.attrib.update(x="0", y="0", width=str(w), height=str(h), overflow="visible")
    layer.extend(definitions)
    for group in parents[1:]:
        layer = ET.SubElement(layer, group.tag, group.attrib)
    layer.append(element)
    _, box = pixels(render(ET.tostring(tree, encoding="unicode")))
    if box is not None:
        return [v - margin for v in box]
    return None


def label_visible(root, parent, element, region, full, render):
    # Removing the label also works with SVG backends that ignore display:none.
    index = list(parent).index(element)
    parent.remove(element)
    try:
        cleared, _ = pixels(render(ET.tostring(root, encoding="unicode")))
    finally:
        parent.insert(index, element)
    if Image is not None:
        return full.crop(region).tobytes() != cleared.crop(region).tobytes()
    l, t, r, b = region
    section = slice(max(0, l) * 4, max(0, r) * 4)
    return any(full[y][section] != cleared[y][section] for y in range(max(0, t), min(len(full), b)))


def check_bounds(report, origin):
    x, y = origin
    w, h = report["extent"]
    seen = []
    for mark in report["measurements"]:
        l, t, r, b = mark["box"]
        key, kind = mark["key"], mark["kind"]
        if l < x - 0.25 or t < y - 0.25 or r > x + w + 0.25 or b > y + h + 0.25:
            report["issues"].append(f"{kind} {key} extends outside the frame")
        for previous in seen:
            if previous["kind"] != kind:
                continue
            a, c, d, e = previous["box"]
            if min(r, d) - max(l, a) > 0 and min(b, e) - max(t, c) > 0:
                report["issues"].append(f"{kind} overlap between {previous['key']} and {key}")
        seen.append(mark)


def measure_panel(root, items, backend=None, render=None):
    x, y, w, h = viewport(root)
    report = {"renderer": backend, "issues": [], "extent": [w, h], "measurements": []}
    encoded = None
    if render is not None:
        encoded = render(ET.tostring(root, encoding="unicode"))
        size = png_size(encoded)
        complete, ink = pixels(encoded)
        flat = (all(lo == hi for lo, hi in complete.getextrema()) if Image is not None else
                all(row == complete[0][:4] * size[0] for row in complete))
        if flat:
            report["issues"].append("Rendered panel is a single flat colour")
        if ink is None:
            report["issues"].append("Empty rendered panel")
        report["extent"] = list(size)
        x, y = 0, 0
    definitions = [e for e in root if local(e) in ("defs", "style", "symbol", "marker")]
    for i, (kind, element, parents) in enumerate(items, 1):
        key = element.get("id", f"{kind}-{i}")
        box = (measured_ink(element, parents, definitions, size, render)
               if render else estimate(element, parents))
        if box is None or box[2] <= box[0] or box[3] <= box[1]:
            report["issues"].append(f"Cannot measure {kind} {key} within the frame or margin")
            continue
        if render and kind == "label" and not label_visible(root, parents[-1], element, box, complete, render):
            report["issues"].append(f"Label {key} is obscured in the rendered panel")
        report["measurements"].append({"key": key, "kind": kind,
                                       "box": [round(v, 3) for v in box],
                                       "method": "ink" if render else "estimate"})
    check_bounds(report, (x, y))
    return report, encoded


def inspect_panel(data: bytes, preview: Path) -> dict:
    report = {"renderer": None, "issues": [], "extent": [0, 0], "measurements": []}
    try:
        if b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper():
            raise ValueError("Unsupported SVG declaration")
        root = ET.fromstring(data)
        if local(root) != "svg":
            raise ValueError("Expected SVG artwork")
        for element in root.iter():
            if not element.tag.startswith("{"):
                element.tag = "{%s}%s" % (SVG_URI, element.tag)
            if local(element) in ("script", "foreignObject"):
                raise ValueError("Preview requires static artwork")
            for key, value in element.attrib.items():
                if key.rsplit("}", 1)[-1] == "href" and not value.startswith("#"):
                    raise ValueError("Preview requires local SVG fragment references")
                if key == "{http://www.w3.org/XML/1998/namespace}base":
                    raise ValueError("Preview requires local SVG fragment references")
            values = list(element.attrib.values())
            if local(element) == "style":
                values.extend(element.itertext())
            for value in values:
                value = re.sub(r"""url\(\s*['"]?#[^'")\s]+['"]?\s*\)""", "", value, flags=re.I)
                if re.search(r"url\s*\(|@import", value, re.I):
                    raise ValueError("Preview requires local SVG paint references")
        _, _, w, h = viewport(root)
        requested = [frame_pixels(root.get("width"), w), frame_pixels(root.get("height"), h)]
        if not all(0 < n <= 18000 for n in requested) or requested[0] * requested[1] > 24000000:
            raise ValueError("Invalid or oversized preview")
        items = list(targets(root))
        if len(items) > 500:
            raise ValueError("Split panels with over 500 labels and nodes for inspection")
        failed = []
        for backend, render in renderers():
            try:
                # Never mix pixel coordinates or label comparisons from different engines.
                report, encoded = measure_panel(root, items, backend, render)
            except Exception as error:
                failed.append(f"{backend} ({type(error).__name__})")
                continue
            preview.parent.mkdir(parents=True, exist_ok=True)
            preview.write_bytes(encoded)
            break
        else:
            report, _ = measure_panel(root, items)
            details = ", ".join(failed) or "no SVG renderer installed"
            report["issues"].append("Preview unavailable, geometry estimates only: " + details)
    except (ValueError, RuntimeError, OSError, ET.ParseError, AttributeError,
            RecursionError, OverflowError, IndexError) as error:
        report["issues"].append("Panel inspection failed: " + str(error))
    report["blockers"] = [issue for issue in report["issues"] if
                          "obscured in the rendered panel" in issue or issue.startswith(
                              ("Empty rendered panel", "Rendered panel is a single flat colour",
                               "Panel inspection failed:"))]
    report["warnings"] = [issue for issue in report["issues"] if issue not in report["blockers"]]
    return report


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="Inspect an SVG and save its rendered PNG for review.")
    cli.add_argument("panel", type=Path)
    cli.add_argument("preview", type=Path)
    args = cli.parse_args()
    if args.panel.resolve() == args.preview.resolve() or args.preview.suffix.lower() != ".png":
        cli.error("Choose a separate PNG destination")
    findings = inspect_panel(args.panel.read_bytes(), args.preview)
    print(json.dumps(findings))
    sys.exit(2 if findings["blockers"] else 0)
