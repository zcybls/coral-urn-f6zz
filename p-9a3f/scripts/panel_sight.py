import sys; sys.dont_write_bytecode = True

import argparse
from io import BytesIO
import json
from pathlib import Path
import re
import unicodedata
import xml.etree.ElementTree as ET

try:
    import resvg_py
except ImportError:
    resvg_py = None
except OSError:
    resvg_py = None

try:
    from PIL import Image
except ImportError:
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


def rendered_bounds(markup):
    encoded = resvg_py.svg_to_bytes(svg_string=markup)
    with Image.open(BytesIO(encoded)) as image:
        return encoded, image.size, image.getchannel("A").getbbox()


def measured_ink(element, parents, definitions, size):
    # Preserve the actual viewport and collect off-frame ink in a transparent margin.
    w, h = size
    margin = 48
    tree = ET.Element("{%s}svg" % SVG_URI, width=str(w + margin * 2), height=str(h + margin * 2))
    layer = ET.SubElement(tree, parents[0].tag, parents[0].attrib)
    layer.attrib.update(x=str(margin), y=str(margin), width=str(w), height=str(h), overflow="visible")
    layer.extend(definitions)
    for group in parents[1:]:
        layer = ET.SubElement(layer, group.tag, group.attrib)
    layer.append(element)
    _, _, box = rendered_bounds(ET.tostring(tree, encoding="unicode"))
    if box is not None:
        return [v - margin for v in box]
    return None


def label_visible(root, element, region, full):
    # Opaque backgrounds and masks can conceal a perfectly valid isolated label.
    old = element.get("style")
    try:
        element.set("style", (old.rstrip(";") + ";" if old else "") + "display:none")
        without = resvg_py.svg_to_bytes(svg_string=ET.tostring(root, encoding="unicode"))
    finally:
        if old is None:
            element.attrib.pop("style", None)
        else:
            element.set("style", old)
    with Image.open(BytesIO(without)) as cleared:
        return full.crop(region).tobytes() != cleared.crop(region).tobytes()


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
            for key, value in element.attrib.items():
                if key.rsplit("}", 1)[-1] == "href" and not value.startswith("#"):
                    raise ValueError("Preview requires local SVG fragment references")
        x, y, w, h = viewport(root)
        report["extent"] = [w, h]
        items = list(targets(root))
        if len(items) > 500:
            raise ValueError("Split panels with over 500 labels and nodes for inspection")
        engine_ready = resvg_py is not None and Image is not None
        if not engine_ready:
            report["issues"].append("resvg_py or Pillow unavailable, geometry estimates only")
        else:
            requested = [frame_pixels(root.get("width"), w), frame_pixels(root.get("height"), h)]
            if min(requested) <= 0 or max(requested) > 18000 or requested[0] * requested[1] > 24000000:
                raise ValueError("Invalid or oversized preview")
            encoded, size, ink = rendered_bounds(ET.tostring(root, encoding="unicode"))
            with Image.open(BytesIO(encoded)) as raster:
                complete = raster.copy()
            if all(lo == hi for lo, hi in complete.getextrema()):
                report["issues"].append("Rendered panel is a single flat colour")
            if ink is None:
                report["issues"].append("Empty rendered panel")
            preview.parent.mkdir(parents=True, exist_ok=True)
            preview.write_bytes(encoded)
            report["extent"] = list(size)
            report["renderer"] = "resvg_py"
            x, y = 0, 0
        definitions = [e for e in root if local(e) in ("defs", "style", "symbol", "marker")]
        for i, (kind, element, parents) in enumerate(items, 1):
            key = element.get("id", f"{kind}-{i}")
            box = (measured_ink(element, parents, definitions, size)
                   if engine_ready else estimate(element, parents))
            if box is None or box[2] <= box[0] or box[3] <= box[1]:
                report["issues"].append(f"Cannot measure {kind} {key} within the frame or margin")
                continue
            if engine_ready and kind == "label" and not label_visible(root, element, box, complete):
                report["issues"].append(f"Label {key} is obscured in the rendered panel")
            report["measurements"].append({"key": key, "kind": kind,
                                           "box": [round(v, 3) for v in box],
                                           "method": "ink" if engine_ready else "estimate"})
        check_bounds(report, (x, y))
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
