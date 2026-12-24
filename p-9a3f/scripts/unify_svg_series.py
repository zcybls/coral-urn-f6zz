import sys; sys.dont_write_bytecode = True

import argparse
from collections import Counter
import csv
import hashlib
from io import StringIO
import json
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import tempfile
import xml.etree.ElementTree as ET
from xml.parsers import expat
from xml.sax.saxutils import escape, quoteattr

try:
    from panel_sight import inspect_panel
except ImportError:
    inspect_panel = None

try:
    import series_plan as plan
    from paint_math import composite, css_number, opacity, parse_color, swatch
except ImportError as exc:
    raise ImportError("Install paint_math.py alongside the SVG series entry point") from exc


NS = "{http://www.w3.org/2000/svg}"
LINK = "{http://www.w3.org/1999/xlink}href"
SHAPES = {"rect", "circle", "ellipse", "polygon", "polyline", "line", "path"}
HIDDEN = {"defs", "symbol", "marker", "clipPath", "mask", "pattern", "metadata"}
TAG = re.compile(rb"""(?:[^>'"]|"[^"]*"|'[^']*')*>""")
ATTR = re.compile(rb"""(\s+)([^\s/=<>]+)(\s*=\s*)(["'])(.*?)\4""", re.S)
REF = re.compile(r"""url\(\s*['"]?#([^'")\s]+)['"]?\s*\)""", re.I)
SAFE_ID = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]*")
FAULTS = (ValueError, OSError, KeyError, TypeError, AttributeError, IndexError,
          ET.ParseError, expat.ExpatError, csv.Error, RuntimeError, OverflowError)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def checksum(data):
    return hashlib.sha256(data).hexdigest()


def inside(base, key):
    require(isinstance(key, str) and key and not Path(key).is_absolute()
            and not re.match(r"^[A-Za-z]:|^[/\\]", key)
            and ".." not in re.split(r"[/\\]", key), "Invalid relative path")
    dest = (base / key).resolve()
    require(base in dest.parents, "Path leaves designated directory")
    return dest


def snapshot(folder):
    files = {}
    for path in sorted(folder.rglob("*")):
        require(not path.is_symlink(), "Use regular input files")
        if path.is_file():
            name = path.relative_to(folder).as_posix()
            files[name] = checksum(inside(folder, name).read_bytes())
    return files


def save(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not isinstance(payload, bytes):
        payload = (json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(payload)
    try:
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "Duplicate JSON key")
    return obj


def read_json(path):
    return json.loads(path.read_bytes(), object_pairs_hook=unique)


def table_text(path):
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe\0\0", b"\0\0\xfe\xff")):
        return data.decode("utf-32")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    return data.decode("utf-8-sig")


def validate_style(paint):
    palette = paint["primary_palette"]
    require(isinstance(palette, list) and palette, "Provide at least one primary colour")
    paint = dict(paint, primary_palette=[swatch(hue) for hue in palette])
    for key in ("background", "text_color", "connector_color"):
        paint[key] = swatch(paint[key])
    require(re.fullmatch(r"[\w .-]+", paint["font_family"]) and paint["font_family"].strip(),
            "Use one explicit font family")
    sizes = paint["scale"]
    require(isinstance(sizes, dict) and "label" in sizes, "Provide a label size")
    require(all(SAFE_ID.fullmatch(k) and type(v) in (int, float)
                and 0 < v <= 1000 for k, v in sizes.items()), "Invalid type scale")
    require(paint["background"].lower() != paint["text_color"].lower(),
            "Text matches the canvas colour")
    locked = {k: paint[k] for k in ("background", "primary_palette", "text_color",
                                     "connector_color", "font_family", "scale")}
    if "connector_width" in paint:
        width = paint["connector_width"]
        require(type(width) in (int, float) and 0 < width <= 100, "Choose a positive connector width")
        locked["connector_width"] = width
    for key in ("stroke_width", "corner_radius"):
        if key in paint:
            value = paint[key]
            require(type(value) in (float, int) and 0 <= value <= 1000 and
                    (key != "stroke_width" or value > 0), "Invalid " + key)
            locked[key] = value
    return locked


def vocabulary(path):
    mapping = {}
    if path.is_file():
        with StringIO(table_text(path), newline="") as src:
            table = csv.reader(src, strict=True)
            require(next(table, None) in (["variant", "preferred"], ["from", "to"]), "Check terms.csv headers")
            for pair in table:
                if not pair:
                    continue
                require(len(pair) == 2 and all(s.strip() and "\n" not in s for s in pair),
                        "Invalid terminology pair")
                old, new = pair
                require(mapping.setdefault(old, new) == new, "Conflicting terminology entries")
    pattern = "|".join(re.escape(k) for k in sorted(mapping, key=lambda s: (-len(s), s)))
    return (re.compile(pattern) if pattern else None), mapping


def local(node):
    return node.tag.rsplit("}", 1)[-1]


def safe_markup(raw):
    txt = raw.decode("utf-8-sig")
    require(not re.search(r"<!\s*(DOCTYPE|ENTITY)|<\?xml-stylesheet|\x00|@import", txt, re.I),
            "Use a static UTF-8 SVG without external declarations")
    root = ET.fromstring(raw)
    require(root.tag == NS + "svg", "The panel needs an SVG namespace")
    for node in root.iter():
        kind = local(node)
        require(kind not in ("script", "foreignObject", "animate", "animateMotion",
                             "animateTransform", "set", "discard"), "Dynamic SVG is unsupported")
        for k, value in node.attrib.items():
            require(not k.lower().startswith("on"), "Event attributes are unsupported")
            if k in ("href", LINK):
                require(value.startswith("#") or (kind == "use" and node.get("data-art")),
                        "Use local asset references")
        for value in list(node.attrib.values()) + ([node.text or ""] if kind == "style" else []):
            require(not re.search(r"url\s*\(", REF.sub("", value), re.I), "External paint reference")
        if kind == "style":
            require(not re.search(r"!\s*important", node.text or "", re.I),
                    "Resolve stylesheet priority before applying the series style")
    return root


class Drawing:
    """Pair an XML tree with original byte ranges, including the exact symbol payloads."""

    def __init__(self, raw):
        self.raw = raw
        self.root = safe_markup(raw)
        self.ids, self.symbols, self.start, self.end = {}, {}, {}, {}
        self.labels, self.visible, self.parents, self.tag_names = {}, [], {}, {}
        self.namespaces = {}
        nodes = iter(self.root.iter())
        parser = expat.ParserCreate()
        stack = []
        last_chunk = None
        in_cdata = False

        def opened(name, attrs):
            nonlocal last_chunk
            last_chunk = None
            node = next(nodes)
            kind = local(node)
            pos = parser.CurrentByteIndex
            end = TAG.match(raw, pos).end()
            self.start[node] = (pos, end)
            self.tag_names[node] = name
            if stack:
                self.parents[node] = stack[-1]
            else:
                self.namespaces = {k: v for k, v in attrs.items() if k.startswith("xmlns:")}
            if "id" in node.attrib:
                key = node.get("id")
                require(key and key not in self.ids, "Duplicate or empty SVG id")
                self.ids[key] = node
            if node.tag.startswith(NS) and kind not in HIDDEN and not any(
                    local(ancestor) in HIDDEN for ancestor in stack):
                self.visible.append(node)
                if kind == "text":
                    self.labels[node] = []
            stack.append(node)

        def closed(name):
            nonlocal last_chunk
            last_chunk = None
            node = stack.pop()
            pos, end = self.start[node]
            stop = end if raw[end-2:end] == b"/>" else raw.index(b">", parser.CurrentByteIndex) + 1
            self.end[node] = stop
            if node.tag == NS + "symbol":
                require(node.get("id"), "Every symbol needs a stable id")
                self.symbols[node.get("id")] = raw[pos:stop]

        def characters(value):
            nonlocal last_chunk
            if not stack or local(stack[-1]) not in {"text", "tspan", "textPath", "a"}:
                return
            owner = next((n for n in reversed(stack) if n in self.labels), None)
            if owner is None:
                return
            pos = parser.CurrentByteIndex
            if last_chunk is not None and pos < last_chunk[1]:
                last_chunk[2] += value
            else:
                stop = raw.index(b"]]>" if in_cdata else b"<", pos)
                last_chunk = [pos, stop, value, in_cdata]
                self.labels[owner].append(last_chunk)

        def toggle(value):
            nonlocal in_cdata, last_chunk
            in_cdata, last_chunk = value, None

        parser.StartElementHandler = opened
        parser.EndElementHandler = closed
        parser.CharacterDataHandler = characters
        parser.StartCdataSectionHandler = lambda: toggle(True)
        parser.EndCdataSectionHandler = lambda: toggle(False)
        parser.Parse(raw, True)
        self.css = css_rules(self.root)
        self.prefix = self.tag_names[self.root][:-3]

    def tag_edit(self, node, updates):
        start, end = self.start[node]
        tag = self.raw[start:end]
        pending = dict(updates)

        def replace_attr(match):
            key = match[2].decode()
            if key not in pending:
                return match[0]
            value = str(pending.pop(key))
            if node.get(key) == value:
                return match[0]
            return match[1] + match[2] + match[3] + quoteattr(value).encode()

        new = ATTR.sub(replace_attr, tag)
        tail = 2 if new.endswith(b"/>") else 1
        extra = "".join(" " + k + "=" + quoteattr(str(v)) for k, v in pending.items())
        return start, end, new[:-tail] + extra.encode() + new[-tail:]

    def text_changes(self, lexicon):
        regex, lookup = lexicon
        if not regex:
            return [], 0
        changes, count = [], 0
        for node, runs in self.labels.items():
            whole = "".join(r[2] for r in runs)
            if node.get("data-terms") == term_digest(lookup, whole):
                continue
            matches = [hit for hit in regex.finditer(whole) if lookup[hit[0]] != hit[0]]
            count += len(matches)
            offset = 0
            for start, end, text, cdata in runs:
                finish, cursor = offset + len(text), offset
                parts = []
                for hit in matches:
                    a, b = hit.span()
                    if b <= offset or a >= finish:
                        continue
                    parts.append(whole[cursor:max(cursor, a)])
                    if a >= offset:
                        parts.append(lookup[hit[0]])
                    cursor = min(b, finish)
                parts.append(whole[cursor:finish])
                replacement = "".join(parts)
                if replacement != text:
                    require(not cdata or "]]>" not in replacement, "Unsafe CDATA replacement")
                    changes.append((start, end, (replacement if cdata else escape(replacement)).encode()))
                offset = finish
        return changes, count

    def splice(self, edits):
        pieces, cursor = [], 0
        for a, b, chunk in sorted(edits, key=lambda row: (row[0], row[1])):
            require(a >= cursor, "Conflicting SVG modifications")
            pieces.extend((self.raw[cursor:a], chunk))
            cursor = b
        pieces.append(self.raw[cursor:])
        return b"".join(pieces)


def declarations(node):
    props = {}
    for piece in node.get("style", "").split(";"):
        if piece.strip():
            key, sep, value = piece.partition(":")
            require(sep and key.strip(), "Malformed inline style")
            key = key.strip()
            props[key if key.startswith("--") else key.lower()] = value.strip()
    return props


def css_rules(root):
    rules = []
    for sheet in root.iter(NS + "style"):
        css = re.sub(r"/\*.*?\*/", "", sheet.text or "", flags=re.S)
        pattern = re.compile(r"([^{}]+)\{([^{}]*)\}")
        require(not pattern.sub("", css).strip(), "Unsupported stylesheet syntax")
        for selectors, body in pattern.findall(css):
            props = declarations(ET.Element("style", style=body))
            require("font" not in props, "Expand CSS font shorthand to explicit properties")
            for selector in selectors.split(","):
                if selector.strip() == ":root":
                    rules.append((10, ":root", None, props))
                    continue
                match = re.fullmatch(r"([A-Za-z_][\w-]*|\*)?([.#][\w-]+)?", selector.strip())
                require(match and selector.strip(), "Use simple tag, class or id selectors")
                tag, token = match.groups()
                weight = int(tag not in (None, "*")) + (0 if not token else
                                                        100 if token[0] == "#" else 10)
                rules.append((weight, tag, token, props))
    return sorted(rules, key=lambda rule: rule[0])


def cascaded(doc, item, key):
    value = item.get(key)
    for _, tag, token, props in doc.css:
        if tag not in (None, "*", local(item)):
            continue
        if token and not (token[1:] == item.get("id") if token[0] == "#" else
                          token[1:] in item.get("class", "").split()):
            continue
        value = props.get(key, value)
    return declarations(item).get(key, value)


def inherited(doc, node, key, default=""):
    for item in hierarchy(doc, node):
        value = cascaded(doc, item, key)
        if value and value != "inherit":
            return value
    return default


def effective(node, key, fallback=""):
    return declarations(node).get(key, node.get(key, fallback))


def hierarchy(doc, node):
    while node is not None:
        yield node
        node = doc.parents.get(node)


def alpha_parts(doc, node, channel):
    original = inherited(doc, node, channel, "black").strip().lower()
    if original == "currentcolor":
        original = inherited(doc, node, "color", "black").lower()
    if original in ("none", "context-fill", "context-stroke") or REF.fullmatch(original):
        amount = opacity(1)
    else:
        _, amount = parse_color(original)
    local_alpha = amount * opacity(inherited(doc, node, channel + "-opacity", "1"))
    combined = local_alpha
    for ancestor in hierarchy(doc, node):
        factor = cascaded(doc, ancestor, "opacity")
        if factor == "inherit":
            factor = inherited(doc, doc.parents.get(ancestor), "opacity", "1")
        combined *= opacity(factor if factor is not None else "1")
    return local_alpha, combined


def transfer_alpha(doc, node, locked):
    result = dict(locked)
    for channel in ("fill", "stroke"):
        if channel in locked and locked[channel] != "none":
            amount, _ = alpha_parts(doc, node, channel)
            # Make the paint alpha explicit on nested spans too, so a new
            # inherited fill-opacity cannot alter a child's own colour.
            if amount != 1 or local(node) in ("tspan", "textPath"):
                result[channel + "-opacity"] = css_number(amount)
    return result


def resolve_vars(value, variables, seen=()):
    """Resolve balanced CSS var() calls, including nested fallback functions."""
    while "var(" in value:
        start = value.index("var(")
        depth = 1
        for i in range(start + 4, len(value)):
            depth += int(value[i] == "(") - int(value[i] == ")")
            if not depth:
                break
        require(not depth, "Unclosed CSS variable")
        name, sep, fallback = value[start+4:i].partition(",")
        name = name.strip()
        require(name not in seen and len(seen) < 40, "Cyclic CSS variable")
        require(name in variables or sep, "Undefined CSS variable " + name)
        replacement = resolve_vars(variables.get(name, fallback).strip(), variables, seen + (name,))
        value = value[:start] + replacement + value[i+1:]
        require(len(value) < 100000, "Oversized CSS declaration")
    return value


def flatten_css(raw):
    """Inline the supported cascade before patching colors, fonts and measurements."""
    doc = Drawing(raw)
    edits, vars_by_node = [], {}
    for item in doc.root.iter():
        if any(local(parent) == "symbol" for parent in hierarchy(doc, item)):
            require(local(item) != "style", "Supply a self-contained symbol with explicit paint")
            continue
        if local(item) == "style":
            edits.append((doc.start[item][0], doc.end[item], b""))
            continue
        props = {}
        for _, tag, token, rule in doc.css:
            if tag == ":root" and item is not doc.root:
                continue
            if tag not in (None, "*", ":root", local(item)):
                continue
            if token and not (token[1:] == item.get("id") if token[0] == "#" else
                              token[1:] in item.get("class", "").split()):
                continue
            props.update(rule)
        props.update(declarations(item))
        variables = dict(vars_by_node.get(doc.parents.get(item), {}))
        variables.update((k, v) for k, v in props.items() if k.startswith("--"))
        vars_by_node[item] = variables
        props = {k: resolve_vars(v, variables) for k, v in props.items() if not k.startswith("--")}
        changes = {k: resolve_vars(v, variables) for k, v in item.attrib.items()
                   if k != "style" and "var(" in v}
        if props or "style" in item.attrib:
            changes["style"] = ";".join(k + ":" + v for k, v in props.items())
        if changes:
            edits.append(doc.tag_edit(item, changes))
    return doc.splice(edits)


def infer_type(doc, node, paint):
    owner = next((n for n in hierarchy(doc, node) if local(n) == "text"), node)
    explicit = next((n.get("data-type") for n in hierarchy(doc, node) if n.get("data-type")), None)
    sizes = paint["scale"]
    if explicit:
        return explicit
    tokens = re.split(r"[\s_-]+", (owner.get("class", "") + " " + owner.get("id", "")).lower())
    for role in sizes:
        if role in tokens:
            return role
    if any(k in tokens for k in ("title", "heading", "header")):
        return max(sizes, key=sizes.get)
    if not inherited(doc, owner, "font-size"):
        return "label"
    def px(mark):
        match = re.fullmatch(r"([\d.]+)(?:px|pt)?", inherited(doc, mark, "font-size", "16"))
        return float(match[1]) if match else 16
    values = [px(n) for n in doc.labels]
    if values and max(values) > min(values) and px(owner) == max(values):
        return max(sizes, key=sizes.get)
    if values and max(values) > min(values) and px(owner) == min(values) and len(set(values)) > 2:
        return min(sizes, key=sizes.get)
    return "label"


def displayed_labels(doc):
    return ["".join(chunk[2] for chunk in runs) for runs in doc.labels.values()]


def term_digest(mapping, label):
    return checksum(json.dumps([mapping, label], sort_keys=True, ensure_ascii=False).encode())


def bind_assets(raw, aliases, bank):
    """Bind named placeholders. A label may identify the nearest unambiguous group."""
    if not bank:
        return raw
    doc = Drawing(raw)
    edits = []
    for mark in doc.visible:
        kind = local(mark)
        if kind not in ("use", "rect", "circle", "ellipse", "image"):
            continue
        if kind == "rect" and role_for(doc, mark) == "paper":
            continue
        ref = mark.get("href", mark.get(LINK, "")).removeprefix("#")
        key = mark.get("data-art") or mark.get("data-asset")
        if not key and kind == "use" and ref in bank:
            key = ref
        if not key and kind == "use" and ref in doc.ids:
            continue
        if not key:
            for ancestor in hierarchy(doc, mark):
                if ancestor is doc.root:
                    break
                tokens = [ancestor.get("id", ""), *ancestor.get("class", "").split()]
                if local(ancestor) == "g":
                    shapes = [n for n in ancestor.iter() if local(n) in ("use", "rect", "ellipse", "circle", "image")]
                    if len(shapes) > 1 and kind != "use":
                        continue
                    tokens.extend("".join(n.itertext()).strip() for n in ancestor.iter(NS + "text"))
                found = [k for k, labels in aliases.items()
                         if {s.casefold() for s in labels} & {s.casefold() for s in tokens}]
                require(len(found) <= 1, "Ambiguous asset binding")
                if found:
                    key = found[0]
                    break
        if not key:
            continue
        require(key in bank, "No canonical asset registered for " + key)
        if kind == "use":
            edits.append(doc.tag_edit(mark, {"data-art": key}))
            continue
        require(not list(mark), "Asset placeholder contains child artwork")
        attrs = {name: value for name, value in mark.attrib.items()
                 if name in ("id", "transform", "x", "y", "width", "height", "opacity")}
        if kind in ("circle", "ellipse"):
            for axis, dimension in (("x", "width"), ("y", "height")):
                r = float(mark.get("r" + axis, mark.get("r", "0")))
                attrs[axis] = str(float(mark.get("c" + axis, "0")) - r)
                attrs[dimension] = str(2*r)
        attrs["data-art"] = key
        attrs["href"] = "#" + key
        replacement = ET.tostring(ET.Element(NS + "use", attrs), encoding="utf-8")
        edits.append((doc.start[mark][0], doc.end[mark], replacement))
    return doc.splice(edits)


def typography(doc, node, paint):
    role = infer_type(doc, node, paint)
    require(role in paint["scale"], "Undefined type role " + role)
    return {"fill": paint["text_color"], "font-family": paint["font_family"],
            "font-size": str(paint["scale"][role]) + "px"}


def role_for(doc, node):
    kind = local(node)
    if kind in {"text", "tspan", "textPath"}:
        return "type"
    if kind == "use":
        return "instance"
    if kind not in SHAPES:
        return ""
    role = next((n.get("data-part") for n in hierarchy(doc, node) if n.get("data-part")), "")
    if role:
        require(role in ("paper", "wire", "node"), "Unknown graphical role " + role)
        return role
    if kind in {"line", "polyline"} or any(
            inherited(doc, node, prop) not in ("", "none") for prop in
            ("marker", "marker-start", "marker-mid", "marker-end")):
        return "wire"
    if kind == "path":
        closed = re.search("[zZ]", node.get("d", ""))
        return "node" if closed and inherited(doc, node, "fill") != "none" else "wire"
    if kind == "rect":
        bounds = doc.root.get("viewBox", "").replace(",", " ").split()
        if len(bounds) != 4:
            bounds = ["0", "0", doc.root.get("width"), doc.root.get("height")]
        if node.get("x", "0") == bounds[0] and node.get("y", "0") == bounds[1] and all(
                node.get(dim) in ("100%", size) and node.get(dim)
                for dim, size in zip(("width", "height"), bounds[2:])):
            return "paper"
    return "node"


def paint_for(doc, node, style):
    role = role_for(doc, node)
    if role == "type":
        result = typography(doc, node, style)
        if inherited(doc, node, "stroke", "none") != "none":
            result["stroke"] = style["text_color"]
        return result
    if role == "paper":
        result = {"fill": style["background"]}
        if inherited(doc, node, "stroke", "none") != "none":
            result["stroke"] = "none"
        return result
    if role == "wire":
        ink = style["connector_color"]
        changes = {"stroke": ink}
        if "connector_width" in style:
            changes["stroke-width"] = str(style["connector_width"])
        if local(node) != "line":
            changes["fill"] = "none" if inherited(doc, node, "fill", "none") == "none" else ink
        return changes
    if role == "node":
        palette = style["primary_palette"]
        slot = next((n.get("data-slot") for n in hierarchy(doc, node) if "data-slot" in n.attrib), "0")
        require(slot.isdigit() and int(slot) < len(palette), "Invalid primary palette slot")
        ink = palette[int(slot)]
        result = {"fill": ink}
        if inherited(doc, node, "fill") == "none":
            result = {"fill": "none", "stroke": ink}
        elif inherited(doc, node, "stroke", "none") != "none":
            result["stroke"] = ink
        if "stroke" in result and "stroke_width" in style:
            result["stroke-width"] = str(style["stroke_width"])
        if local(node) == "rect" and "corner_radius" in style:
            result.update(rx=str(style["corner_radius"]), ry=str(style["corner_radius"]))
        return result
    return {}


def style_patch(doc, node, locked):
    changes = dict(locked)
    props = declarations(node)
    if "font-family" in locked:
        require("font" not in props, "Expand inline font shorthand before styling")
    if doc.css or props.keys() & locked.keys():
        props.update(locked)
        changes["style"] = ";".join(k + ":" + v for k, v in props.items())
    return changes


def marker_shapes(doc):
    for marker in doc.root.iter(NS + "marker"):
        if any(local(parent) == "symbol" for parent in hierarchy(doc, marker)):
            continue
        for shape in marker.iter():
            if local(shape) in SHAPES and not any(
                    local(parent) == "symbol" for parent in hierarchy(doc, shape)):
                yield shape


def endpoint_paint(doc, shape, hue):
    colors = {}
    if inherited(doc, shape, "fill", "black") != "none" and local(shape) != "line":
        colors["fill"] = hue
    if inherited(doc, shape, "stroke", "none") != "none":
        colors["stroke"] = hue
    return colors


def topology(doc):
    # Geometry, ordering, direction, inhibition bars and all visible node identities.
    nodes, links, markers = [], [], []
    for node in doc.visible:
        role = role_for(doc, node)
        if role not in ("instance", "wire", "node"):
            continue
        geometry = {k: v for k, v in node.attrib.items() if k not in
                    {"style", "stroke", "fill", "href", LINK, "data-part",
                     "fill-opacity", "stroke-opacity", "stroke-width"}}
        if local(node) == "rect":
            geometry.pop("rx", None)
            geometry.pop("ry", None)
        row = [local(node), role, geometry]
        if role == "wire":
            row.append([inherited(doc, node, k) for k in ("marker", "marker-start", "marker-mid",
                                                          "marker-end", "stroke-dasharray")])
            links.append(row)
        else:
            nodes.append(row)
    for node in doc.root.iter(NS + "marker"):
        if not any(local(parent) == "symbol" for parent in hierarchy(doc, node)):
            markers.append([[local(n), {k: v for k, v in n.attrib.items()
                                         if k not in {"fill", "stroke", "style", "fill-opacity", "stroke-opacity"}},
                             {k: v for k, v in declarations(n).items()
                              if k not in {"fill", "stroke", "fill-opacity", "stroke-opacity"}}] for n in node.iter()])
    return {"nodes": nodes, "links": links, "markers": markers}


def validate_refs(doc):
    uses = Counter()
    visible = set(doc.visible)
    for node in doc.root.iter():
        if node.tag == NS + "use":
            ref = node.get("href", node.get(LINK, ""))
            require(ref.startswith("#") and ref[1:] in doc.ids, "Broken SVG instance reference")
            require(node.get(LINK, ref) == ref, "Conflicting href attributes")
            if node.get("data-art"):
                require(ref == "#" + node.get("data-art") and ref[1:] in doc.symbols,
                        "Incorrect canonical asset reference")
            if node in visible and all(inherited(doc, p, "display") != "none"
                                       and inherited(doc, p, "visibility") != "hidden"
                                       for p in hierarchy(doc, node)):
                uses[ref[1:]] += 1
        references = dict(node.attrib)
        if node.tag == NS + "style":
            references["css"] = node.text or ""
        for attr, value in references.items():
            for name in REF.findall(value):
                require(name in doc.ids, "Broken local paint or marker reference " + name)
                if attr.startswith("marker"):
                    require(local(doc.ids[name]) == "marker", "Invalid marker target")
    return dict(uses)


def canonical_asset(key, raw):
    svg = Drawing(flatten_css(raw))
    if key in svg.symbols:
        return svg.symbols[key], svg.namespaces
    require(not svg.symbols, "Library must contain the declared symbol " + key)
    root = svg.root
    require(any(local(el) in SHAPES or local(el) == "use" for el in root.iter()), "Empty asset " + key)
    root.tag = NS + "symbol"
    root.set("id", key)
    if "viewBox" not in root.attrib:
        width = plan.number(root.get("width", 24))
        height = plan.number(root.get("height", 24))
        root.set("viewBox", f"0 0 {width} {height}")
    root.attrib.pop("width", None)
    root.attrib.pop("height", None)
    return ET.tostring(root, encoding="utf-8"), {}


def import_art(folder, table):
    bank = {}
    for key, filename in table.items():
        require(SAFE_ID.fullmatch(key), "Invalid library identifier")
        path = inside(folder, filename)
        require(path.is_file(), "Missing canonical asset " + key)
        bank[key] = canonical_asset(key, path.read_bytes())
    return bank


def registry_for(bank, aliases):
    return {"format": "svg-symbols-v1", "symbols": {
        key: {"svg": raw.decode(), "namespaces": ns, "sha256": checksum(raw),
              "labels": aliases.get(key, [key])} for key, (raw, ns) in bank.items()}}


def inherited_bank(registry):
    bank = {}
    for key, item in registry["symbols"].items():
        require(SAFE_ID.fullmatch(key), "Invalid inherited asset id")
        raw = item["svg"].encode()
        require(item["sha256"] == checksum(raw), "Inherited symbol checksum mismatch for " + key)
        ns = item.get("namespaces", {})
        require(all(re.fullmatch(r"xmlns:[\w.-]+", name) for name in ns), "Invalid symbol namespace")
        attrs = "".join(" " + k + "=" + quoteattr(v) for k, v in ns.items())
        wrapper = ('<svg xmlns="http://www.w3.org/2000/svg"' + attrs + ">").encode() + raw + b"</svg>"
        require(Drawing(wrapper).symbols.get(key) == raw, "Invalid inherited symbol " + key)
        bank[key] = (raw, ns)
    return bank


def additions(doc, needed, bank, paint):
    extra = []
    for key in sorted(needed):
        require(key in bank, "No canonical asset registered for " + key)
        raw, spaces = bank[key]
        if key in doc.symbols:
            require(doc.symbols[key] == raw, "Existing symbol differs from the library for " + key)
            continue
        require(key not in doc.ids, "Canonical identifier already belongs to another element")
        attrs = "".join(" " + attr + "=" + quoteattr(v) for attr, v in sorted(spaces.items()))
        extra += [('<defs xmlns="http://www.w3.org/2000/svg"' + attrs + ">").encode(), raw, b"</defs>"]
    if not any(role_for(doc, n) == "paper" for n in doc.visible):
        bounds = doc.root.get("viewBox", "").replace(",", " ").split()
        if bounds:
            require(len(bounds) == 4 and all(math.isfinite(float(n)) for n in bounds),
                    "Invalid viewBox for background")
        else:
            bounds = ["0", "0", "100%", "100%"]
        geo = "".join(" " + k + "=" + quoteattr(v) for k, v in zip(("x", "y", "width", "height"), bounds))
        hue = paint["background"]
        extra.append(('<' + doc.prefix + 'rect data-part="paper"' + geo +
                      ' fill="' + hue + '" style="fill:' + hue + '"/>').encode())
    return b"".join(extra)


def unify(raw, paint, bank, lexicon):
    paint = validate_style(paint)
    source = Drawing(flatten_css(raw))
    require(source.visible and len(source.visible) > 1 and not
            source.raw[slice(*source.start[source.root])].endswith(b"/>"), "Empty SVG")
    changes, substitutions = source.text_changes(lexicon)
    source.expected_labels = displayed_labels(Drawing(source.splice(changes)))
    normalized = dict(zip(source.labels, source.expected_labels))
    for shape in marker_shapes(source):
        ink = endpoint_paint(source, shape, paint["connector_color"])
        if ink:
            changes.append(source.tag_edit(shape, style_patch(source, shape, transfer_alpha(source, shape, ink))))
    needed = set()
    for node in source.visible:
        locked = paint_for(source, node, paint)
        if locked:
            updates = style_patch(source, node, transfer_alpha(source, node, locked))
            if node in normalized:
                if lexicon[1]:
                    updates["data-terms"] = term_digest(lexicon[1], normalized[node])
                if not node.get("data-type"):
                    updates["data-type"] = infer_type(source, node, paint)
            if local(node) in SHAPES and not any(
                    n.get("data-part") for n in hierarchy(source, node)):
                updates["data-part"] = role_for(source, node)
            changes.append(source.tag_edit(node, updates))
        elif local(node) == "use" and node.get("data-art"):
            key = node.get("data-art")
            needed.add(key)
            attrs = {"href": "#" + key}
            if LINK in node.attrib:
                attrs["xlink:href"] = "#" + key
            changes.append(source.tag_edit(node, attrs))
    payload = additions(source, needed, bank, paint)
    if payload:
        offset = source.start[source.root][1]
        changes.append((offset, offset, payload))
    return source, source.splice(changes), substitutions


def paint_evidence(source, delivered, paint):
    def elements(doc):
        for node in doc.visible:
            if role_for(doc, node) in ("wire", "node", "type"):
                yield node, paint_for(doc, node, paint)
        for node in marker_shapes(doc):
            yield node, endpoint_paint(doc, node, paint["connector_color"])

    before, after = list(elements(source)), list(elements(delivered))
    require(len(before) == len(after), "Changed number of styled marks")
    audits, widths = [], set()
    for seq, ((original, intended), (output, _)) in enumerate(zip(before, after), 1):
        role = role_for(delivered, output) if output in delivered.visible else "marker"
        if role == "wire":
            width = inherited(delivered, output, "stroke-width", "1")
            expected = str(paint.get("connector_width", inherited(source, original, "stroke-width", "1")))
            require(width == expected, "Unexpected wire width change")
            widths.add(width)
        elif role == "node":
            expected = intended.get("stroke-width", inherited(source, original, "stroke-width", "1"))
            require(expected ==
                    inherited(delivered, output, "stroke-width", "1"), "Node outline width changed")
        for channel in ("fill", "stroke"):
            hue = intended.get(channel, "none")
            if hue == "none":
                continue
            local_alpha, expected = alpha_parts(source, original, channel)
            if local_alpha != 1 or local(output) in ("tspan", "textPath"):
                require(output.get(channel + "-opacity") == css_number(local_alpha),
                        "Channel opacity attribute disagrees with the approved paint")
            _, actual = alpha_parts(delivered, output, channel)
            require(abs(expected - actual) <= opacity("1e-20"), "Changed paint opacity")
            require(inherited(delivered, output, channel) == hue, "Incorrect effective colour")
            audits.append(dict(element=output.get("id", str(seq)), role=role, channel=channel,
                               ink=hue, opacity=css_number(actual),
                               over_paper=composite(hue, paint["background"], actual)))
    return audits, sorted(widths)


def audit_markup(source, raw, paint, bank, quotas):
    paint = validate_style(paint)
    delivered = Drawing(raw)
    require(delivered.root.find(".//" + NS + "style") is None, "Legacy stylesheet remains in delivery")
    require(displayed_labels(delivered) == getattr(source, "expected_labels", displayed_labels(source)),
            "Scientific label changed or disappeared")
    before = topology(source)
    require(before == topology(delivered), "Node geometry or edge semantics changed")
    for key, symbol in source.symbols.items():
        require(delivered.symbols.get(key) == symbol, "Protected symbol changed " + key)
    used = validate_refs(delivered)
    for key, qty in quotas.items():
        require(type(qty) is int and qty >= 0 and used.get(key, 0) == qty,
                "Wrong number of instances for " + key)
    for key, pair in bank.items():
        if key in used:
            require(delivered.symbols.get(key) == pair[0], "Asset definition mismatch " + key)
    counts = Counter()
    for shape in marker_shapes(delivered):
        expected = endpoint_paint(delivered, shape, paint["connector_color"])
        require(all(effective(shape, k) == v for k, v in expected.items()), "Marker ink changed")
    for node in delivered.visible:
        role = role_for(delivered, node)
        if role == "paper":
            require(not counts, "Background obscures earlier artwork")
        if role:
            counts[role] += 1
        if role in ("node", "paper", "wire", "type"):
            palette = set(paint["primary_palette"]) | {paint[k] for k in
                                                       ("background", "text_color", "connector_color")}
            for channel in ("fill", "stroke"):
                if channel == "fill" and local(node) == "line":
                    continue
                ink = inherited(delivered, node, channel, "none")
                require(ink == "none" or ink in palette, "Off-palette " + channel)
        for prop, expected in paint_for(delivered, node, paint).items():
            require(effective(node, prop) == expected and node.get(prop) == expected,
                    "Style mismatch for " + prop)
    require(counts["paper"] > 0, "Missing background")
    require(counts["node"] or counts["wire"] or counts["instance"] or
            any(label.strip() for label in displayed_labels(delivered)), "No visible scientific artwork")
    inks, widths = paint_evidence(source, delivered, paint)
    return {"paint_evidence": inks, "connector_widths": widths,
            "role_counts": dict(counts), "node_count": counts["node"],
            "instance_count": counts["instance"],
            "edge_count": len(before["links"]), "instances": used,
            "symbol_bytes": {k: checksum(v) for k, v in delivered.symbols.items()},
            "network_digest": checksum(json.dumps(before, sort_keys=True).encode())}


def shift_labels(raw, offsets):
    drawing = Drawing(raw)
    edits = []
    for key, pair in offsets.items():
        node = drawing.ids.get(key)
        require(node in drawing.labels and isinstance(pair, list) and len(pair) == 2
                and all(type(v) in (float, int) and abs(v) <= 100 for v in pair),
                "Use bounded x and y shifts on named text only")
        moves = "translate(%s %s) %s" % (pair[0], pair[1], node.get("transform", ""))
        edits.append(drawing.tag_edit(node, {"transform": moves.rstrip()}))
    return drawing.splice(edits)


def inspect_candidate(raw, path):
    try:
        if inspect_panel is None:
            raise ImportError("Preview module unavailable")
        check = inspect_panel(raw, path)
    except (ImportError, OSError, RuntimeError) as exc:
        check = {"renderer": None, "issues": ["Preview unavailable (" + type(exc).__name__ + ")"],
                 "measurements": [], "extent": None}
    if not check["renderer"] or not path.is_file():
        check["issues"].append("No rendered preview. Check the editable SVG visually.")
        check["renderer"] = None
    # The contract independently checks any required PNG. A preview failure alone
    # says nothing about the scientific integrity of the audited vector.
    check["blockers"] = [reason for reason in check["issues"] if
                         "obscured in the rendered panel" in reason or reason.startswith(
                             ("Empty rendered panel", "Rendered panel is a single flat colour"))]
    check["warnings"] = [reason for reason in check["issues"] if reason not in check["blockers"]]
    return check


def render_vector(panel, data, paint, bank, lexicon, scratch, aliases=None):
    if isinstance(data, Path):
        data = data.read_bytes()
    data = bind_assets(data, aliases or {}, bank)
    source, raw, total = unify(data, paint, bank, lexicon)
    quotas = panel.get("quantities", {})
    check = audit_markup(source, raw, paint, bank, quotas)
    preview = scratch / "base.png"
    proof = inspect_candidate(raw, preview)
    action = "none"
    if proof["renderer"] and proof["issues"] and panel.get("nudges"):
        trial = shift_labels(raw, panel["nudges"])
        alternative = scratch / "trial.png"
        feedback = inspect_candidate(trial, alternative)
        action = "rolled back"
        if feedback["renderer"] and not feedback["issues"]:
            check = audit_markup(source, trial, paint, bank, quotas)
            proof, raw, preview, action = feedback, trial, alternative, "accepted"
    labels = displayed_labels(Drawing(raw))
    for expected in panel.get("required_labels", []):
        require(any(expected in label for label in labels), "Missing scientific label " + expected)
    check.update(visual=proof, term_changes=total, adjustment=action, svg_sha256=checksum(raw),
                 label_count=len(labels), labels=labels, editability="Editable vector")
    return raw, preview if proof["renderer"] else None, check


def contract_parts(contract):
    """Separate result keys from artifact paths without treating type hints as files."""
    fields, paths = set(), set()
    file_keys = {"expected_files", "required_files", "required_artifacts", "artifacts", "deliverables",
                 "files", "output_filename"}
    reserved = {"required", "properties", "required_fields", "additionalProperties",
                "type", "$schema", "description", "title", "allowed_files", "required_figures"}
    invalid = "<invalid artifact>"

    def collect(items, files=False):
        if isinstance(items, dict):
            if any(k in items for k in ("path", "filename", "file", "name")):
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
                item = next((item[k] for k in ("path", "filename", "file", "name") if k in item), None)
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
        collect(contract.get("required_figures", []), True)
        properties = contract.get("properties", {})
        if isinstance(properties, dict):
            fields.update(properties)
        else:
            paths.add(invalid)
        for key, value in contract.items():
            if key == "figures" and isinstance(value, list) and value:
                collect(value, True)
            elif key in file_keys and (isinstance(value, (dict, list)) or
                                     isinstance(value, str) and Path(value).suffix):
                collect(value, True)
            elif key not in reserved and isinstance(value, str) and value.endswith((".svg", ".png", ".json", ".py", ".md")):
                collect(value, True)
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
    for key in sorted(fields - {"case_id", "status", "uncertainty", "all_present", "missing_files"}):
        source = aliases.get(key, key)
        if not isinstance(source, str) or (key in facts and source != key):
            problems.append("Invalid result binding for " + key)
            source = key
        if key in optional and source not in facts:
            continue
        result[key] = facts.get(source)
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


def manifest(case, facts, gaps, bindings, folder=None):
    return delivery_result(case, facts, gaps, bindings, folder)


def route_panel(spec, inbox):
    filename = spec.get("source")
    if not filename:
        return "B", "new artwork", None
    path = inside(inbox, filename)
    if not path.exists():
        return "B", "absent attachment", None
    require(path.is_file(), "Panel source must be a file")
    if path.suffix.lower() == ".svg":
        return "A", "editable vector", path
    require(path.suffix.lower() in {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".bmp"},
            "Unrecognized panel format")
    return "B", "raster artwork", path


def commission(spec, reason, src, paint, bank, lexicon):
    return {"slug": spec["slug"], "brief": spec.get("brief", ""),
            "reason": reason, "attachment": spec.get("source"),
            "attachment_digest": checksum(src.read_bytes()) if src else None,
            "swatches": paint, "preferred_terms": lexicon[1],
            "library_fingerprints": {key: checksum(raw) for key, (raw, _) in bank.items()},
            "quantities": spec.get("quantities", {}), "target": spec["slug"] + ".svg",
            "directives": ["Preserve all supplied values, named nodes and edge directions.",
                           "Keep inhibition bars distinct from activation arrows.",
                           "Use only the supplied text and facts. Flag missing evidence.",
                           "Return editable SVG with local symbols for inspection."],
            "awaiting": "model output" if spec.get("brief") else "approved brief"}


WORKSHEET_FIELDS = {"swatches": dict, "panels": list, "library": dict, "bindings": dict,
                    "inherit": (bool, dict), "output_names": dict, "backfill": dict}
PLATFORM_RESOURCES = Path("/app/environment/resources.yaml")


def upstream(case, args, bench):
    job = dict(case)
    if args.worksheet:
        raw = inside(bench, args.worksheet).read_bytes()
        worksheet = json.loads(raw, object_pairs_hook=unique)
        require(isinstance(worksheet, dict), "Worksheet must be a JSON object")
        for key, val in worksheet.items():
            require(key in WORKSHEET_FIELDS and isinstance(val, WORKSHEET_FIELDS[key]),
                    "Invalid worksheet setting " + key)
            require(key not in job or val == job[key], "Worksheet contradicts the input")
            job[key] = val
        job["_worksheet"] = raw
    return job


def resource_summary(path):
    """Read simple capability declarations as data. Do not interpret YAML directives."""
    if not path.is_file():
        return "not found"
    declarations = []
    for line in table_text(path).splitlines():
        row = line.split("#", 1)[0].strip().removeprefix("- ").strip()
        if not re.fullmatch(r"""[\w .:,'"\[\]/-]{1,180}""", row):
            continue
        if re.search(r"password|credential|secret|token|api[-_]?key", row, re.I):
            continue
        if re.search(r"image|render|resvg|cairo|pillow|svg|png|vision|vlm|ocr|text[-_]only", row, re.I):
            declarations.append(row)
    return ", ".join(dict.fromkeys(declarations)) or "no simple image-tool declarations found"


def inspect_inputs(args, inbox, bench):
    """Prepare an editable worksheet without starting the release pipeline."""
    baseline = snapshot(inbox)
    notes = []

    def attachment(name):
        if name not in baseline:
            return {}
        try:
            obj = read_json(inside(inbox, name))
            require(isinstance(obj, dict), "Expected a JSON object")
            return obj
        except FAULTS as exc:
            notes.append(name + " needs review. " + diagnostic(exc))
            return {}

    job = attachment("case.json")
    if not job.get("case_id"):
        notes.append("Confirm the case identifier in case.json before release.")
    try:
        job = upstream(job, args, bench)
    except FAULTS as exc:
        notes.append("Review the supplied worksheet. " + diagnostic(exc))
    fields, expected = contract_parts(job.get("output_contract", {}))
    figures = [name for name in expected if Path(name).suffix.lower() in (".svg", ".png")]
    starter = {k: job[k] for k in WORKSHEET_FIELDS if k in job}
    inherit = job.get("inherit", job.get("mode") == "inherit")
    if inherit:
        starter["inherit"] = inherit
    else:
        if "swatches" not in job and "style" not in job:
            if "style.json" in baseline:
                starter["swatches"] = attachment("style.json")
            else:
                notes.append("Supply approved swatches or a style.json before release.")
        if "library" not in job and "assets_map.json" in baseline:
            starter["library"] = attachment("assets_map.json")

    try:
        library = starter.get("library", {})
        if inherit:
            opts = inherit if isinstance(inherit, dict) else {}
            default = plan.evidence_names(job, expected)["symbol_registry"]
            name = opts.get("symbol_registry", opts.get("assets",
                            default if default in baseline else "symbol_registry.json"))
            library = attachment(name) if isinstance(name, str) else name
        if library.get("format") == "svg-symbols-v1":
            files, aliases = {}, library["symbols"]
        else:
            files, aliases, _, _ = plan.asset_fields(library)
        roles = plan.svg_roles(job, inbox, baseline, figures, files, aliases, inside, safe_markup)
    except FAULTS as exc:
        notes.append("Review panel and asset assignments. " + diagnostic(exc))
        roles = plan.svg_roles({}, inbox, baseline, figures, {}, {}, inside, safe_markup)
    if "panels" not in starter:
        starter["panels"] = plan.panel_list(roles["panels"], figures)
    listed, backfill = starter["panels"], starter.get("backfill", {})
    if not isinstance(listed, list) or not isinstance(backfill, dict):
        notes.append("Use a list for panels and a mapping for backfill.")
        listed, backfill = [], {}
    declared = set(backfill)
    for row in listed:
        if not isinstance(row, dict) or not isinstance(row.get("slug"), str):
            notes.append("Each panel needs a slug.")
            continue
        source = row.get("source")
        if (isinstance(source, str) and source.replace("\\", "/") in baseline
                or row.get("nodes") or row.get("generated_svg") or row.get("generated_image")):
            declared.add(row["slug"])
    for slug in sorted({Path(name).stem for name in figures} - declared):
        notes.append("Confirm the source, composition or backfill for " + slug + ".")
    resources = []
    for path in dict.fromkeys((PLATFORM_RESOURCES, inbox / "environment/resources.yaml")):
        try:
            detail = resource_summary(path)
        except FAULTS as exc:
            detail = diagnostic(exc)
        resources.append(path.as_posix() + " - " + detail)
    settings = [p for p in baseline if Path(p).name in {"style.json", "assets_map.json", "terms.csv",
                                                        "style_lock.json", "symbol_registry.json"}]
    sections = (("Series panel SVGs", roles["panels"]), ("Icons and asset SVGs", roles["assets"]),
                ("Generated backfill SVGs", roles["backfills"]), ("Style, assets and terminology", settings),
                ("Required contract figures", figures), ("Other required files", sorted(set(expected) - set(figures))),
                ("Contract fields", sorted(fields)), ("Declared resources", resources), ("Review items", notes))
    lines = ["# Series input digest", "", "Review the inferred roles and copy `series.starter.json` to "
             "`series.json` before editing. Explicit panel selections take priority over discovered SVGs."]
    for title, entries in sections:
        lines.extend(["", "## " + title, ""])
        lines.extend("- " + item.replace("\n", " ").replace("\r", " ") for item in entries or ["None."])
    require(snapshot(inbox) == baseline, "Inputs changed during inspection")
    save(inside(bench, "series_digest.md"), ("\n".join(lines) + "\n").encode("utf-8"))
    save(inside(bench, "series.starter.json"), starter)
    print(json.dumps({"digest": "series_digest.md", "worksheet": "series.starter.json",
                      "panels": roles["panels"], "assets": roles["assets"], "issues": notes}))
    return 0


def series(job, inbox, bench, release, baseline, facts, gaps):
    contract = job.get("output_contract", {})
    _, expected = contract_parts(contract)
    allowed = plan.requirements(contract)
    names = plan.evidence_names(job, expected)
    job = plan.discover(job, inbox, baseline, expected, names, read_json, inside, safe_markup, validate_style)
    paint = job["swatches"]
    inputs = job["panels"]
    require(inputs, "Supply panels, series SVGs or required figure names")
    seen = set()
    for spec in inputs:
        slug = spec["slug"]
        require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}", slug)
                and slug.casefold() not in seen and not re.fullmatch(
                    "con|prn|aux|nul|com[1-9]|lpt[1-9]", slug, re.I), "Unsafe or duplicate panel name")
        seen.add(slug.casefold())
    require(set(job.get("backfill", {})) <= {spec["slug"] for spec in inputs}, "Unknown backfill target")
    bank = inherited_bank(job["_registry"]) if "_registry" in job else import_art(inbox, job["library"])
    registry = registry_for(bank, job["_aliases"])
    lexicon = vocabulary(inside(inbox, "terms.csv"))
    queue, log, panels, figures, output, warnings = [], [], {}, [], {}, []
    totals = Counter()
    facts.update(channel_log=log, style_lock=paint, figures=figures, warnings=warnings,
                 series_review=names["series_review"], pending_art=queue, report=names["report"],
                 symbol_registry=names["symbol_registry"], terminology_log=names["terminology_log"],
                 style_lock_file=names["style_lock"], symbol_registry_file=names["symbol_registry"],
                 asset_catalog={k: checksum(v[0]) for k, v in bank.items()})
    destinations = sorted(set(expected) | (allowed or set()))

    def target(slug, suffix):
        matches = [name for name in destinations if Path(name).name == slug + suffix]
        require(len(matches) <= 1, "Ambiguous figure destination for " + slug)
        if matches:
            return matches[0]
        other = next((name for name in destinations if Path(name).stem == slug and
                      Path(name).suffix in (".png", ".svg")), None)
        return (Path(other).with_suffix(suffix).as_posix() if other else slug + suffix)

    for spec in inputs:
        slug = spec["slug"]
        track = {"slug": slug, "path": "blocked", "mode": "blocked"}
        log.append(track)
        try:
            desired = spec.get("mode", spec.get("channel", "auto"))
            require(desired in ("auto", "restyle", "compose", "image_request", "inherit"),
                    "Unsupported panel mode")
            new = job.get("backfill", {}).get(slug, {})
            require(isinstance(new, dict) and set(new) <= {"generated_svg", "generated_image"},
                    "Backfill supplies generated_svg or generated_image")
            spec = {**spec, **new}
            channel, why, src = route_panel(spec, inbox)
            svg_name, png_name = target(slug, ".svg"), target(slug, ".png")
            raster = None
            if spec.get("generated_svg"):
                if channel == "A":
                    original = Drawing(src.read_bytes())
                    term_changes, _ = original.text_changes(lexicon)
                    labels = displayed_labels(Drawing(original.splice(term_changes)))
                    spec["required_labels"] = list(spec.get("required_labels", [])) + labels
                channel, mode, why = "C", "generated_svg", "editable backfill"
                data = inside(inbox, spec["generated_svg"]).read_bytes()
            elif spec.get("generated_image"):
                channel, mode, why = "C", "generated_image", "raster backfill"
                raster = inside(inbox, spec["generated_image"]).read_bytes()
            elif desired == "compose" or (spec.get("nodes") and channel != "A" and desired == "auto"):
                channel, mode, why = "B", "compose", "specified nodes and edges"
                data = plan.compose(spec, bank)
            elif channel == "A" and desired != "image_request":
                mode, data = "restyle", src.read_bytes()
            else:
                track.update(path="C", mode="image_request", reason=why)
                request = commission(spec, why, src, paint, bank, lexicon)
                request.update(target=svg_name, required_labels=spec.get("required_labels", []),
                               objects=spec.get("objects", spec.get("nodes", [])), edges=spec.get("edges", []))
                queue.append(request)
                gaps.append(slug + " requires " + request["awaiting"])
                continue
            track.update(path=channel, mode=mode, reason=why, inherited=bool(job.get("inherit") or job.get("mode") == "inherit"))
            if raster is not None:
                require(not any(spec["quantities"].values()) and not spec.get("required_labels"),
                        "Provide editable SVG for verifiable asset counts or required labels")
                raw, png_data = plan.raster(raster)
                notice = "Embedded raster. Labels, colors and objects require manual review and are not editable."
                warnings.append(slug + " / " + notice)
                review = {"editability": notice, "svg_sha256": checksum(raw), "raster_sha256": checksum(raster)}
            else:
                workspace = bench / ("preview-" + secrets.token_hex(6))
                workspace.mkdir()
                try:
                    raw, png, review = render_vector(spec, data, paint, bank, lexicon, workspace,
                                                    {} if mode == "compose" else job["_aliases"])
                    png_data = png.read_bytes() if png else None
                finally:
                    shutil.rmtree(workspace, ignore_errors=True)
                gaps.extend(slug + " / " + reason for reason in review["visual"]["blockers"])
                warnings.extend(slug + " / " + reason for reason in review["visual"]["warnings"])
                totals.update(review["instances"])
            panels[slug] = review
            output[svg_name] = raw
            figures.append(svg_name)
            if png_data:
                output[png_name] = png_data
                figures.append(png_name)
                review["png_sha256"] = checksum(png_data)
        except FAULTS as exc:
            detail = diagnostic(exc)
            panels[slug] = {"blocked": detail}
            gaps.append(slug + " / " + detail)
    for key, qty in job["_totals"].items():
        if type(qty) is not int or qty < 0 or totals[key] != qty:
            gaps.append("Wrong series instance count for " + key)
    encountered = {}
    widths = sorted({width for audit in panels.values() for width in audit.get("connector_widths", [])})
    if len(widths) > 1:
        warnings.append("Multiple connector widths. Confirm the source roles or declare connector_width.")
    for slug, audit in panels.items():
        for key, value in audit.get("symbol_bytes", {}).items():
            if encountered.setdefault(key, value) != value:
                gaps.append(slug + " / inconsistent series symbol " + key)
    if queue:
        output["image_model_requests.json"] = {"case_id": job["case_id"], "queue": queue}
        facts["request_file"] = "image_model_requests.json"
    require(snapshot(inbox) == baseline, "Input hashes changed while preparing panels")
    facts.update(input_unchanged=True, input_hashes=baseline)
    output[names["series_review"]] = {"case_id": job["case_id"], "swatches": paint,
        "assets": facts["asset_catalog"], "channels": log, "checks": panels, "provenance": baseline,
        "connector_widths": widths, "input_unchanged": True, "concerns": list(gaps), "warnings": warnings}
    output[names["style_lock"]] = paint
    output[names["symbol_registry"]] = registry
    output[names["terminology_log"]] = {"terms": lexicon[1], "panels": {
        k: {"replacements": v.get("term_changes", 0), "labels": v.get("labels", [])} for k, v in panels.items()}}
    output[names["report"]] = plan.report(job, paint, log, panels, warnings, gaps, lexicon[1])
    output[names["reproduce"]] = plan.replay(job.get("_worksheet"))
    if allowed is not None:
        require("result.json" in allowed, "allowed_files excludes the required result.json")
        figures[:] = [p for p in figures if p in allowed]
        if not figures and not gaps:
            gaps.append("Contract permits no delivered figure")
        for field in ("report", "series_review", "style_lock_file", "symbol_registry_file",
                      "symbol_registry", "terminology_log", "request_file"):
            if field in facts and facts[field] not in allowed:
                facts[field] = "/app/work/" + facts[field]
    for name, payload in output.items():
        root = release if allowed is None or name in allowed else bench
        save(inside(root, name), payload)


def diagnostic(exc):
    if type(exc) is ValueError:
        return str(exc)
    if isinstance(exc, KeyError):
        return "Missing field " + str(exc)
    return "Series preparation failed (" + type(exc).__name__ + ")"


def run(args):
    inbox, bench, release = roots = tuple(p.resolve() for p in
                                          (args.inbox, args.bench, args.release))
    require(len(set(roots)) == 3 and not any(a in b.parents for a in roots for b in roots),
            "Input, scratch and output must be separate directories")
    if getattr(args, "inspect", False):
        require(inbox.is_dir(), "Choose an existing input directory")
        return inspect_inputs(args, inbox, bench)
    case = read_json(inside(inbox, "case.json"))
    bench.mkdir(parents=True, exist_ok=True)
    release.mkdir(parents=True, exist_ok=True)
    require(not any(release.iterdir()), "Choose a fresh release directory")
    allowed = plan.requirements(case.get("output_contract", {}))
    result_root = release if allowed is None or "result.json" in allowed else bench
    result_path = inside(result_root, "result.json")
    save(result_path, manifest(case, {}, ["Checking case and attachments"], {}))
    facts, problems, mapping = {}, [], {}
    try:
        baseline = snapshot(inbox)
        if "task.md" in baseline:
            table_text(inside(inbox, "task.md"))
        job = upstream(case, args, bench)
        require(isinstance(job.get("bindings", {}), dict)
                and all(isinstance(v, str) for v in job.get("bindings", {}).values()),
                "Use a mapping of custom field names to result fields")
        mapping = job.get("bindings", {})
        series(job, inbox, bench, release, baseline, facts, problems)
    except FAULTS as exc:
        problems.append(diagnostic(exc))
        facts = {}
    result = manifest(case, facts, problems, mapping, release)
    save(result_path, result)
    for message in result.get("uncertainty", problems):
        print(message, file=sys.stderr)
    return 0 if result["status"] == "completed" else 2


def cli():
    parser = argparse.ArgumentParser(description="Apply a common visual vocabulary to SVG panels.")
    parser.add_argument("--inbox", type=Path, default=Path("/input"), help="Read-only case directory")
    parser.add_argument("--bench", type=Path, default=Path("/app/work"), help="Scratch directory")
    parser.add_argument("--release", type=Path, default=Path("/app/output"), help="New output directory")
    parser.add_argument("--worksheet", help="Supplementary JSON filename inside scratch")
    parser.add_argument("--inspect", action="store_true",
                        help="Inventory inputs and write a digest and starter worksheet in scratch")
    try:
        return run(parser.parse_args())
    except FAULTS as exc:
        parser.error(diagnostic(exc))


if __name__ == "__main__":
    sys.exit(cli())
