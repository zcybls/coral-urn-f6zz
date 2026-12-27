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
    from panel_sight import inspect_panel, contact_sheet
except ImportError:
    inspect_panel = contact_sheet = None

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
    require(":" not in key, "Invalid relative path")
    dest = base
    for part in Path(key.replace("\\", "/")).parts:
        dest = dest / part
        require(not dest.is_symlink() and not getattr(dest, "is_junction", lambda: False)(),
                "Symlinks are not allowed in attachment or output paths")
    dest = dest.resolve()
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
    if "node_stroke_color" in paint:
        locked["node_stroke_color"] = swatch(paint["node_stroke_color"])
    for key in ("color_remapping", "color_map", "identity_colors", "class_colors",
                "role_colors", "effect_colors"):
        if key not in paint:
            continue
        require(isinstance(paint[key], dict), "Expected an object for " + key)
        field = "color_remapping" if key == "color_map" else key
        mapping = locked.setdefault(field, {})
        for token, target in paint[key].items():
            require(isinstance(token, str) and token.strip(), "Empty colour key in " + key)
            if field == "color_remapping":
                token = parse_color(token)[0]
            elif field == "effect_colors":
                require(token in ("activation", "inhibition"), "Unknown edge effect " + token)
            hue = swatch(target)
            require(mapping.setdefault(token, hue) == hue, "Conflicting colour map for " + token)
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


TERM_HEADERS = (("variant", "preferred"), ("from", "to"), ("source", "target"),
                ("old", "new"), ("before", "after"), ("alias", "standard"),
                ("raw", "canonical"), ("term", "preferred"), ("原词", "新词"),
                ("原词", "目标词"), ("原术语", "统一术语"), ("原文", "译文"),
                ("旧名", "新名"), ("原词", "定稿"))
TERM_CHAR = r"[A-Za-z0-9_Α-Ωα-ω₀-₉⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻]"


def vocabulary(path, terms=None):
    mapping = {}

    def add(old, new):
        require(all(isinstance(s, str) and s.strip() and not re.search(r"[\r\n]", s)
                    for s in (old, new)), "Invalid terminology pair")
        require(mapping.setdefault(old, new) == new, "Conflicting terminology entries")

    if terms is not None:
        require(isinstance(terms, dict), "Terms must be a mapping")
        for old, new in terms.items():
            add(old, new)
    elif path.is_file():
        with StringIO(table_text(path), newline="") as src:
            rows = (row for row in csv.reader(src, strict=True) if any(s.strip() for s in row))
            header = [s.strip().casefold() for s in next(rows, [])]
            matches = [(header.index(a), header.index(b)) for a, b in TERM_HEADERS
                       if header.count(a) == header.count(b) == 1]
            require(len(matches) == 1, "Check terms.csv headers")
            a, b = matches[0]
            for row in rows:
                require(len(row) > max(a, b), "Invalid terminology pair")
                add(row[a], row[b])

    def bounded(term):
        left = f"(?<!{TERM_CHAR})" if re.fullmatch(TERM_CHAR, term[0]) else ""
        right = f"(?!{TERM_CHAR})" if re.fullmatch(TERM_CHAR, term[-1]) else ""
        return left + re.escape(term) + right

    pattern = "|".join(bounded(k) for k in sorted(mapping, key=lambda s: (-len(s), s)))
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


def font_parts(value):
    # The optional line height is not a font family. Keep quoted fallback lists intact.
    size = re.search(r"(?<!\S)([\d.]+(?:px|pt|pc|in|cm|mm|em|rem|ex|%)|0|"
                     r"(?:xx?-)?(?:small|large)|medium|smaller|larger|var\([^()]+\))"
                     r"(?:\s*/\s*\S+)?\s+(.+)$", value, re.I)
    require(size, "Expected font size and family in CSS font shorthand")
    result = {"font-style": "normal", "font-weight": "normal",
              "font-size": size[1], "font-family": size[2].strip()}
    for token in value[:size.start()].lower().split():
        if token in ("italic", "oblique"):
            result["font-style"] = token
        elif token in ("bold", "bolder", "lighter") or re.fullmatch("[1-9]00", token):
            result["font-weight"] = token
        elif token == "small-caps":
            result["font-variant"] = token
        else:
            require(token == "normal", "Unsupported CSS font modifier " + token)
    return result


def css_properties(text):
    """Keep the winning priority even for repeated declarations in a single block."""
    props = {}
    for piece in re.sub(r"/\*.*?\*/", "", text, flags=re.S).split(";"):
        if not piece.strip():
            continue
        key, sep, value = piece.partition(":")
        require(sep and key.strip(), "Malformed inline style")
        key = key.strip()
        key = key if key.startswith("--") else key.lower()
        priority = re.search(r"!\s*important\s*$", value, re.I)
        value = value[:priority.start() if priority else None].strip()
        require(not re.search(r"url\s*\(|@import", REF.sub("", value), re.I), "External paint reference")
        fields = font_parts(value) if key == "font" else {key: value}
        for name, field in fields.items():
            if priority or name not in props or not props[name][0]:
                props[name] = (bool(priority), field)
    return props


def declarations(node):
    return {k: value for k, (_, value) in css_properties(node.get("style", "")).items()}


# CSS is deliberately static. Reject unsupported syntax instead of applying a partial selector.
CSS_PART = re.compile(r"""([.#])([\w-]+)|(:root)|"""
                      r"""\[\s*([\w-]+)\s*(?:=\s*(?:"([^"]*)"|'([^']*)'|([\w-]+))\s*)?\]""")
CSS_TAG = re.compile(r"[A-Za-z_][\w-]*|\*")


def css_selector(selector):
    chain = []
    ids = classes = tags = 0
    pos, relation = 0, None
    while pos < len(selector):
        tag = CSS_TAG.match(selector, pos)
        if tag:
            pos = tag.end()
            tags += tag[0] != "*"
        tests = []
        while part := CSS_PART.match(selector, pos):
            pos = part.end()
            if part[1] == "#":
                ids += 1
                tests.append(("id", part[2]))
            else:
                classes += 1
                if part[1] == ".":
                    tests.append((".", part[2]))
                elif part[3]:
                    tests.append((":root", None))
                else:
                    tests.append((part[4], next((v for v in part.groups()[4:] if v is not None), None)))
        require(tag or tests, "Unsupported static CSS selector " + selector)
        chain.append((relation, tag[0] if tag else "*", tests))
        if pos == len(selector):
            break
        gap = re.compile(r"\s*>\s*|\s+").match(selector, pos)
        require(gap and gap.end() < len(selector), "Unsupported static CSS selector " + selector)
        relation, pos = gap[0].strip() or " ", gap.end()
    require(chain, "Empty CSS selector")
    return (ids, classes, tags), chain


def css_matches(doc, item, chain):
    # Work right to left. A descendant selector may have more than one matching ancestor.
    candidates = {item}
    for relation, tag, tests in reversed(chain):
        parents = set()
        for node in candidates:
            if tag not in ("*", local(node)):
                continue
            for name, value in tests:
                if name == ":root":
                    ok = node is doc.root
                elif name == ".":
                    ok = value in node.get("class", "").split()
                else:
                    ok = name in node.attrib and (value is None or value == node.get(name))
                if not ok:
                    break
            else:
                if relation is None:
                    return True
                parent = doc.parents.get(node)
                if parent is not None:
                    if relation == ">":
                        parents.add(parent)
                    else:
                        parents.update(hierarchy(doc, parent))
        candidates = parents
    return False


def css_rules(root):
    rules = []
    for sheet in root.iter(NS + "style"):
        css = re.sub(r"/\*.*?\*/", "", sheet.text or "", flags=re.S)
        pattern = re.compile(r"([^{}]+)\{([^{}]*)\}")
        require(not pattern.sub("", css).strip(), "Unsupported stylesheet syntax")
        for selectors, body in pattern.findall(css):
            props = css_properties(body)
            for selector in selectors.split(","):
                weight, chain = css_selector(selector.strip())
                rules.append((weight, chain, props))
    # Stable order breaks ties. Inline style is applied last at each priority level.
    return sorted(rules, key=lambda rule: rule[0])


def specified(doc, item):
    props = {}
    for _, chain, rule in doc.css:
        if css_matches(doc, item, chain):
            for key, pair in rule.items():
                if pair[0] or key not in props or not props[key][0]:
                    props[key] = pair
    for key, pair in css_properties(item.get("style", "")).items():
        if pair[0] or key not in props or not props[key][0]:
            props[key] = pair
    return {key: value for key, (_, value) in props.items()}


def cascaded(doc, item, key):
    return specified(doc, item).get(key, item.get(key))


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
        props = specified(doc, item)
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


SVG_NUMBER = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
SVG_GAP = re.compile(r"[\s,]*")


def bezier_extrema(p, a, b, q):
    """Evaluate a cubic at the interior roots of each coordinate's derivative."""
    for attr in ("real", "imag"):
        v, u, w, z = (getattr(point, attr) for point in (p, a, b, q))
        A, B, C = z - 3*w + 3*u - v, 2*(w - 2*u + v), u - v
        if not A:
            roots = [-C/B] if B else []
        elif B*B >= 4*A*C:
            delta = math.sqrt(B*B - 4*A*C)
            roots = [(-B + sign*delta)/(2*A) for sign in (-1, 1)]
        else:
            roots = []
        for t in roots:
            if 0 < t < 1:
                yield p*(1-t)**3 + 3*a*(1-t)**2*t + 3*b*(1-t)*t*t + q*t**3


def arc_extrema(p, q, rx, ry, angle, large, sweep):
    """Convert SVG endpoint arcs to a centre and test only extrema on the swept arc."""
    if not rx or not ry or p == q:
        return
    rx, ry = abs(rx), abs(ry)
    phi = math.radians(angle)
    rotation = complex(math.cos(phi), math.sin(phi))
    offset = (p - q) / (2 * rotation)
    x, y = offset.real/rx, offset.imag/ry
    length2 = x*x + y*y
    scale = math.sqrt(max(1, length2))
    rx, ry = rx*scale, ry*scale
    k = math.sqrt(max(0, 1 / length2 - 1)) * (1 if large != sweep else -1)
    centre = (p+q)/2 + rotation*k*complex(offset.imag*rx/ry, -offset.real*ry/rx)
    def phase(point):
        local_point = (point - centre) / rotation
        return math.atan2(local_point.imag/ry, local_point.real/rx)
    start, direction = phase(p), 1 if sweep else -1
    span = (direction*(phase(q)-start)) % math.tau
    a, b = rotation*rx, rotation*ry*1j
    for t in (math.atan2(b.real, a.real), math.atan2(b.imag, a.imag)):
        for theta in (t, t + math.pi):
            if (direction*(theta-start)) % math.tau <= span:
                yield centre + a*math.cos(theta) + b*math.sin(theta)


def path_points(data):
    """Yield endpoints and true curve extrema, including relative and repeated commands."""
    pos = SVG_GAP.match(data).end()
    command = previous = ""
    p = subpath = control = 0j

    def number(flag=False):
        nonlocal pos
        pos = SVG_GAP.match(data, pos).end()
        if flag:
            require(pos < len(data) and data[pos] in "01", "Invalid SVG arc flag")
            pos += 1
            return int(data[pos-1])
        token = SVG_NUMBER.match(data, pos)
        require(token, "Invalid placeholder coordinates")
        pos = token.end()
        return plan.number(token[0])

    while pos < len(data):
        if data[pos].isalpha():
            command = data[pos]
            pos += 1
        op = command.upper()
        require(op and op in "MLHVCSQTAZ" and (previous or op == "M"), "Invalid placeholder path")
        origin = p if command.islower() else 0j
        def point():
            return origin + complex(number(), number())
        if op == "M":
            q = subpath = point()
            command = "l" if command.islower() else "L"
        elif op == "Z":
            q, command = subpath, ""
        elif op == "H":
            q = complex(origin.real + number(), p.imag)
        elif op == "V":
            q = complex(p.real, origin.imag + number())
        elif op == "L":
            q = point()
        elif op == "A":
            arc = number(), number(), number(), number(True), number(True)
            q = point()
            yield from arc_extrema(p, q, *arc)
        else:
            if op in "CS":
                a = point() if op == "C" else (2*p-control if previous in ("C", "S") else p)
                b = control = point()
                q = point()
            else:
                control = point() if op == "Q" else (2*p-control if previous in ("Q", "T") else p)
                q = point()
                a, b = (p + 2*control)/3, (q + 2*control)/3
            yield from bezier_extrema(p, a, b, q)
        if op != "M":
            yield p
            yield q
        previous, p = op, q
        pos = SVG_GAP.match(data, pos).end()


def placeholder_points(mark):
    kind = local(mark)
    if kind == "path":
        yield from path_points(mark.get("d", ""))
    elif kind in ("polygon", "polyline"):
        points = mark.get("points", "")
        require(not SVG_NUMBER.sub("", points).strip(" \r\n\t,"), "Invalid placeholder point list")
        values = [plan.number(n) for n in SVG_NUMBER.findall(points)]
        require(len(values) >= 4 and not len(values) % 2, "Invalid placeholder point list")
        yield from (complex(x, y) for x, y in zip(values[::2], values[1::2]))
    elif kind in ("circle", "ellipse"):
        centre = complex(plan.number(mark.get("cx", 0)), plan.number(mark.get("cy", 0)))
        radius = complex(*(plan.number(mark.get("r" + axis, mark.get("r", 0))) for axis in "xy"))
        yield centre - radius
        yield centre + radius
    else:
        top = complex(plan.number(mark.get("x", 0)), plan.number(mark.get("y", 0)))
        yield top
        yield top + complex(plan.number(mark.get("width", 0)), plan.number(mark.get("height", 0)))


def placeholder_box(marks):
    points = [p for mark in marks for p in placeholder_points(mark)]
    require(points and all(math.isfinite(abs(p)) for p in points), "Empty or invalid asset geometry")
    x, y = min(p.real for p in points), min(p.imag for p in points)
    w, h = max(p.real for p in points)-x, max(p.imag for p in points)-y
    require(w > 0 and h > 0, "An asset placeholder needs a nonzero area")
    return {k: format(v, ".15g") for k, v in zip(("x", "y", "width", "height"), (x, y, w, h))}


def bind_assets(raw, aliases, bank):
    """Replace one placeholder or one unambiguous cluster, leaving all labels in place."""
    if not bank:
        return raw
    doc = Drawing(raw)
    edits, claimed = [], set()
    kinds = (SHAPES - {"line"}) | {"use", "image"}
    names = {k: {s.casefold() for s in [k, *aliases.get(k, [])]} for k in bank}

    def binding(item):
        key = item.get("data-art") or item.get("data-asset")
        if key:
            return key
        tokens = [item.get("id", ""), *item.get("class", "").split()]
        if local(item) == "g":
            tokens.extend("".join(n.itertext()).strip() for n in item.iter(NS + "text"))
        tokens = {s.casefold() for s in tokens if s}
        found = [k for k, labels in names.items() if tokens & labels]
        require(len(found) <= 1, "Ambiguous asset binding")
        return found[0] if found else None

    def protected(mark):
        return (local(mark) == "line" or role_for(doc, mark) == "paper" or
                any(mark.get(k) for k in ("data-source", "data-target", "data-effect")) or
                any(n.get("data-part") == "wire" or n.get("data-role") in ("edge", "wire", "connector")
                    for n in hierarchy(doc, mark)) or
                any(inherited(doc, mark, prop) not in ("", "none") for prop in
                    ("marker", "marker-start", "marker-mid", "marker-end")))

    def replace_marks(marks, key):
        first = marks[0]
        require(key in bank, "No canonical asset registered for " + key)
        require(not any(len(m) for m in marks), "Asset placeholder contains child artwork")
        attrs = {name: value for name, value in first.attrib.items()
                 if name in ("id", "transform", "x", "y", "width", "height", "opacity")}
        if len(marks) > 1 or local(first) not in ("rect", "image"):
            attrs.update(placeholder_box(marks))
        attrs.update({"data-art": key, "href": "#" + key})
        replacement = ET.tostring(ET.Element(NS + "use", attrs), encoding="utf-8")
        for mark in marks:
            edits.append((doc.start[mark][0], doc.end[mark], replacement if mark is first else b""))
            claimed.add(mark)

    # A multi-shape icon must occupy one coordinate system. Never flatten nested artwork,
    # move a label, or coalesce a named instance or connector with its neighbours.
    groups = {}
    for group in reversed(doc.visible):
        if local(group) != "g":
            continue
        marks = [n for n in group.iter() if local(n) in kinds or local(n) == "line"]
        groups[group] = marks
        if len(marks) < 2 or any(doc.parents[m] is not group or local(m) == "use" for m in marks):
            continue
        if any(n is not group and (n.get("data-art") or n.get("data-asset")) for n in group.iter()):
            continue
        if len({m.get("transform") for m in marks}) > 1 or any(protected(m) for m in marks):
            continue
        key = binding(group)
        if key and all(binding(m) in (None, key) for m in marks):
            replace_marks(marks, key)

    for mark in doc.visible:
        kind = local(mark)
        if mark in claimed or kind not in kinds or protected(mark):
            continue
        ref = mark.get("href", mark.get(LINK, "")).removeprefix("#")
        key = mark.get("data-art") or mark.get("data-asset")
        if not key and kind == "use":
            if ref in doc.ids and ref not in doc.symbols:
                continue
            if ref in bank:
                key = ref
            elif ref in doc.ids:
                continue
        if not key:
            key = binding(mark)
        if not key:
            for ancestor in hierarchy(doc, mark):
                if ancestor in groups and len(groups[ancestor]) == 1:
                    key = binding(ancestor)
                    if key:
                        break
        if not key:
            continue
        if kind == "use":
            require(key in bank, "No canonical asset registered for " + key)
            edits.append(doc.tag_edit(mark, {"data-art": key}))
        else:
            replace_marks([mark], key)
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


def node_keys(doc, node):
    """Use semantic names before exporter IDs and class tokens, including enclosing groups."""
    for item in hierarchy(doc, node):
        if item is doc.root:
            break
        for name in ("data-node", "id"):
            if item.get(name):
                yield name, item.get(name)
        for token in sorted(item.get("class", "").split()):
            yield "class", token


def locked_node_ink(doc, node, style, hollow):
    """Choose explicit identity, original paint, or a specified palette slot in that order."""
    identity = style.get("identity_colors", {})
    roles, classes = style.get("role_colors", {}), style.get("class_colors", {})
    slot = None
    for item in hierarchy(doc, node):
        if slot is None:
            slot = item.get("data-slot")
        for key in ("id", "data-node", "data-slot", "data-role"):
            value = item.get(key)
            if value in identity:
                return identity[value]
        if item.get("data-role") in roles:
            return roles[item.get("data-role")]
        for token in item.get("class", "").split():
            if token in identity or token in classes:
                return identity.get(token, classes.get(token))
    remap = style.get("color_remapping")
    if remap:
        original = inherited(doc, node, "stroke" if hollow else "fill", "none" if hollow else "black")
        if original.lower() == "currentcolor":
            original = inherited(doc, node, "color", "black")
        if original not in ("none", "context-fill", "context-stroke") and not REF.fullmatch(original):
            hue = parse_color(original)[0]
            if hue in remap:
                return remap[hue]
    palette = style["primary_palette"]
    if slot is not None:
        require(slot.isdigit() and int(slot) < len(palette), "Invalid primary palette slot")
        return palette[int(slot)]
    return None


def series_identity_slots(job, inbox, bench, bank):
    """Count each identity once per panel and rank recurring keys independent of file order."""
    paint = job["swatches"]
    size = len(paint["primary_palette"])
    if size == 1 or len(job["panels"]) == 1:
        return {}
    appearances, candidates = Counter(), []
    for spec in job["panels"]:
        try:
            spec = {**spec, **job.get("backfill", {}).get(spec["slug"], {})}
            desired = spec.get("mode", spec.get("channel", "auto"))
            channel, _, src = route_panel(spec, inbox)
            if spec.get("generated_svg"):
                raw = plan.backfill_path(inbox, bench, spec["generated_svg"], inside).read_bytes()
            elif spec.get("generated_image"):
                continue
            elif desired == "compose" or (spec.get("nodes") and channel != "A" and desired == "auto"):
                raw = plan.compose(spec, bank)
            elif channel == "A" and desired != "image_request":
                raw = src.read_bytes()
            else:
                continue
            raw = bind_assets(raw, {} if desired == "compose" else job["_aliases"], bank)
            doc = Drawing(flatten_css(raw))
            keys = [tuple(node_keys(doc, n)) for n in doc.visible if role_for(doc, n) == "node"
                    and locked_node_ink(doc, n, paint, inherited(doc, n, "fill") == "none") is None]
            appearances.update({key for row in keys for key in row})
            candidates.extend(keys)
        except FAULTS:
            # The delivery pass records the original panel-specific diagnostic.
            continue
    shared = {next((k for k in row if appearances[k] > 1), None) for row in candidates}
    shared.discard(None)
    return {key: i % size for i, key in enumerate(sorted(shared))}


def wire_ink(doc, node, style):
    effect = next((n.get("data-effect") for n in hierarchy(doc, node) if n.get("data-effect")), None)
    return style.get("effect_colors", {}).get(effect, style["connector_color"])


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
        ink = wire_ink(doc, node, style)
        changes = {"stroke": ink}
        if "connector_width" in style:
            changes["stroke-width"] = str(style["connector_width"])
        if local(node) != "line":
            changes["fill"] = "none" if inherited(doc, node, "fill", "none") == "none" else ink
        return changes
    if role == "node":
        hollow = inherited(doc, node, "fill") == "none"
        ink = locked_node_ink(doc, node, style, hollow)
        if ink is None:
            slots = getattr(doc, "identity_slots", {})
            slot = next((slots[k] for k in node_keys(doc, node) if k in slots), 0)
            ink = style["primary_palette"][slot]
        result = {"fill": ink}
        if hollow:
            result = {"fill": "none", "stroke": ink}
        elif inherited(doc, node, "stroke", "none") != "none":
            result["stroke"] = style.get("node_stroke_color", style["connector_color"])
        if "stroke" in result and "stroke_width" in style:
            result["stroke-width"] = str(style["stroke_width"])
        if local(node) == "rect" and "corner_radius" in style:
            result.update(rx=str(style["corner_radius"]), ry=str(style["corner_radius"]))
        return result
    return {}


def style_patch(doc, node, locked):
    changes = dict(locked)
    props = declarations(node)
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


def marker_paints(doc, style):
    """A marker can be shared only by edges requiring the same ink."""
    colors = {}
    if style.get("effect_colors"):
        for wire in doc.visible:
            if role_for(doc, wire) != "wire":
                continue
            hue = wire_ink(doc, wire, style)
            for prop in ("marker", "marker-start", "marker-mid", "marker-end"):
                ref = REF.fullmatch(inherited(doc, wire, prop))
                if ref:
                    require(colors.setdefault(ref[1], hue) == hue,
                            "Shared marker has conflicting effect colours: " + ref[1])
    for shape in marker_shapes(doc):
        owner = next(n for n in hierarchy(doc, shape) if local(n) == "marker")
        hue = colors.get(owner.get("id"), style["connector_color"])
        yield shape, endpoint_paint(doc, shape, hue)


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


def unify(raw, paint, bank, lexicon, identity_slots=None):
    paint = validate_style(paint)
    source = Drawing(flatten_css(raw))
    source.identity_slots = identity_slots or {}
    require(source.visible and len(source.visible) > 1 and not
            source.raw[slice(*source.start[source.root])].endswith(b"/>"), "Empty SVG")
    changes, substitutions = source.text_changes(lexicon)
    source.expected_labels = displayed_labels(Drawing(source.splice(changes)))
    normalized = dict(zip(source.labels, source.expected_labels))
    for shape, ink in marker_paints(source, paint):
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
    # Remaps are single-pass. Derive every expected value from the source, since
    # an approved target colour can itself be a source key in the same map.
    def marks(doc):
        return [n for n in doc.visible if role_for(doc, n) in ("wire", "node", "type")]

    before = [(n, paint_for(source, n, paint)) for n in marks(source)]
    before.extend(marker_paints(source, paint))
    after = marks(delivered) + list(marker_shapes(delivered))
    require(len(before) == len(after), "Changed number of styled marks")
    audits, widths = [], set()
    visible = set(delivered.visible)
    for seq, ((original, intended), output) in enumerate(zip(before, after), 1):
        role = role_for(delivered, output) if output in visible else "marker"
        for prop, value in intended.items():
            require(effective(output, prop) == value and output.get(prop) == value,
                    "Style mismatch for " + prop)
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
    palette = set(paint["primary_palette"]) | {paint[k] for k in
                                               ("background", "text_color", "connector_color")}
    if "node_stroke_color" in paint:
        palette.add(paint["node_stroke_color"])
    for key in ("color_remapping", "identity_colors", "class_colors", "role_colors", "effect_colors"):
        palette.update(paint.get(key, {}).values())
    for node in delivered.visible:
        role = role_for(delivered, node)
        if role == "paper":
            require(not counts, "Background obscures earlier artwork")
        if role:
            counts[role] += 1
        if role in ("node", "paper", "wire", "type"):
            for channel in ("fill", "stroke"):
                if channel == "fill" and local(node) == "line":
                    continue
                ink = inherited(delivered, node, channel, "none")
                require(ink == "none" or ink in palette, "Off-palette " + channel)
        if role == "paper":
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


def render_vector(panel, data, paint, bank, lexicon, scratch, aliases=None, identity_slots=None):
    if isinstance(data, Path):
        data = data.read_bytes()
    data = bind_assets(data, aliases or {}, bank)
    source, raw, total = unify(data, paint, bank, lexicon, identity_slots)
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


def add_task_figures(case, inbox, baseline):
    case["_task_figures"] = []
    if "task.md" in baseline:
        contract = case.get("output_contract", {})
        _, expected = contract_parts(contract)
        destinations = set(expected) | (plan.requirements(contract) or set())
        case["_task_figures"] = plan.task_figures(table_text(inside(inbox, "task.md")), baseline, destinations)


def case_requirements(case):
    fields, expected = contract_parts(case.get("output_contract", {}))
    return fields, sorted(set(expected) | set(case.get("_task_figures", [])))


def delivery_result(case, facts, problems, aliases, folder=None):
    """Measure required artifacts separately from scientific quality and review status."""
    contract = case.get("output_contract", {})
    fields, expected = case_requirements(case)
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
                    "inherit": (bool, dict), "output_names": dict, "backfill": dict, "terms": dict}
PLATFORM_RESOURCES = Path("/app/environment/resources.yaml")


def upstream(case, args, bench):
    job = {k: v for k, v in case.items() if not k.startswith("_") or k == "_task_figures"}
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
    add_task_figures(job, inbox, baseline)
    fields, expected = case_requirements(job)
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
            name = plan.inherited_path("symbol_registry", opts, plan.evidence_names(job, expected), baseline)
            require(name, "Missing inherited symbol_registry")
            library = attachment(name) if isinstance(name, str) else name
        if library.get("format") == "svg-symbols-v1":
            files, aliases = {}, library["symbols"]
        else:
            files, aliases, _, _ = plan.asset_fields(library)
        roles = plan.svg_roles(job, inbox, baseline, figures, files, aliases, inside, safe_markup, bench)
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
    paths = [inbox / "environment/resources.yaml"]
    if PLATFORM_RESOURCES.is_absolute():
        paths.insert(0, PLATFORM_RESOURCES)
    for path in dict.fromkeys(paths):
        try:
            detail = resource_summary(path)
        except FAULTS as exc:
            detail = diagnostic(exc)
        resources.append(path.as_posix() + " - " + detail)
    settings = [p for p in baseline if Path(p).name in {"style.json", "assets_map.json", "terms.csv",
                                                        "style_lock.json", "symbol_registry.json", "terminology_log.json"}]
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
    _, expected = case_requirements(job)
    allowed = plan.requirements(contract)
    names = plan.evidence_names(job, expected)
    job = plan.discover(job, inbox, baseline, expected, names, read_json, inside, safe_markup,
                        validate_style, bench)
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
    registry = job.get("_registry") or registry_for(bank, job["_aliases"])
    if job["_panel_counts"] and "_registry" not in job:
        registry["required_counts"] = job["_panel_counts"]
    lexicon = vocabulary(inside(inbox, "terms.csv"), job.get("terms"))
    queue, log, panels, figures, output, warnings = [], [], {}, [], {}, []
    totals = Counter()
    identity_slots = series_identity_slots(job, inbox, bench, bank)
    facts.update(channel_log=log, style_lock=paint, figures=figures, warnings=warnings,
                 series_review=names["series_review"], pending_art=queue, report=names["report"],
                 symbol_registry=names["symbol_registry"], terminology_log=names["terminology_log"],
                 style_lock_file=names["style_lock"], symbol_registry_file=names["symbol_registry"],
                 asset_catalog={k: checksum(v[0]) for k, v in bank.items()})
    destinations = sorted(set(expected) | (allowed or set()))
    work_files, previews = {}, {}

    def read_backfill(filename):
        path = plan.backfill_path(inbox, bench, filename, inside)
        require(path.is_file(), "Missing backfill " + filename)
        data = path.read_bytes()
        if bench in path.parents:
            work_files[path.relative_to(bench).as_posix()] = data
        return data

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
                data = read_backfill(spec["generated_svg"])
            elif spec.get("generated_image"):
                channel, mode, why = "C", "generated_image", "raster backfill"
                raster = read_backfill(spec["generated_image"])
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
                                                    {} if mode == "compose" else job["_aliases"], identity_slots)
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
                previews[slug] = png_data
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
    if len(previews) >= 2:
        try:
            require(contact_sheet is not None, "Contact sheet renderer unavailable")
            save(inside(bench, "contact_sheet.png"), contact_sheet(previews))
            output[names["series_review"]]["contact_sheet"] = "/app/work/contact_sheet.png"
        except FAULTS as exc:
            warnings.append("Contact sheet unavailable. " + diagnostic(exc))
    output[names["style_lock"]] = paint
    output[names["symbol_registry"]] = registry
    output[names["terminology_log"]] = {"terms": lexicon[1], "panels": {
        k: {"replacements": v.get("term_changes", 0), "labels": v.get("labels", [])} for k, v in panels.items()}}
    output[names["report"]] = plan.report(job, paint, log, panels, warnings, gaps, lexicon[1])
    output[names["reproduce"]] = plan.replay(job.get("_worksheet"), work_files, job.get("_finalize"))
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


PROTECTED_FIELDS = {"case_id", "status", "all_present", "missing_files", "uncertainty",
                    "sources", "input_unchanged", "input_hashes", "figures", "channel_log",
                    "style_lock", "style_lock_file", "symbol_registry", "symbol_registry_file",
                    "series_review", "report", "request_file", "pending_art", "terminology_log",
                    "asset_catalog", "warnings"}


def finalize_values(job, filename, bench):
    contract = job.get("output_contract", {})
    require(not isinstance(contract, dict) or contract.get("additionalProperties") is not False,
            "--finalize-values requires an open contract")
    path = Path(filename)
    if not path.is_absolute():
        path = inside(bench, str(filename))
    require(path.is_file() and not path.is_symlink(), "Supply a regular finalize-values JSON file")
    raw = path.read_bytes()
    values = json.loads(raw, object_pairs_hook=unique)
    require(isinstance(values, dict) and all(k.strip() for k in values),
            "Finalize values must be a JSON object with nonempty keys")
    json.dumps(values, allow_nan=False)
    forbidden = set(values) & (PROTECTED_FIELDS | set(job.get("bindings", {})))
    require(not forbidden, "Protected result fields: " + ", ".join(sorted(forbidden)))
    job["_finalize"] = raw
    return values


def run(args):
    require(not args.bench.is_symlink() and not getattr(args.bench, "is_junction", lambda: False)(),
            "Use a regular workspace directory")
    inbox, bench, release = roots = tuple(p.resolve() for p in
                                          (args.inbox, args.bench, args.release))
    require(len(set(roots)) == 3 and not any(a in b.parents for a in roots for b in roots),
            "Input, scratch and output must be separate directories")
    if getattr(args, "inspect", False):
        require(inbox.is_dir(), "Choose an existing input directory")
        return inspect_inputs(args, inbox, bench)
    case = read_json(inside(inbox, "case.json"))
    case.pop("_task_figures", None)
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
        add_task_figures(case, inbox, baseline)
        job = upstream(case, args, bench)
        require(isinstance(job.get("bindings", {}), dict)
                and all(isinstance(v, str) for v in job.get("bindings", {}).values()),
                "Use a mapping of custom field names to result fields")
        mapping = job.get("bindings", {})
        filename = getattr(args, "finalize_values", None)
        extras = finalize_values(job, filename, bench) if filename is not None else {}
        series(job, inbox, bench, release, baseline, facts, problems)
        require(not (extras.keys() & facts.keys()), "Cannot override computed evidence")
        facts.update(extras)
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
    parser.add_argument("--finalize-values", metavar="FILE",
                        help="Extra open-contract JSON values, absolute or relative to scratch")
    parser.add_argument("--inspect", action="store_true",
                        help="Inventory inputs and write a digest and starter worksheet in scratch")
    try:
        return run(parser.parse_args())
    except FAULTS as exc:
        parser.error(diagnostic(exc))


if __name__ == "__main__":
    sys.exit(cli())
