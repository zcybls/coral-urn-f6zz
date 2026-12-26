import sys; sys.dont_write_bytecode = True

import secrets
import shutil
import argparse
import colorsys
import hashlib
from io import BytesIO
import json
import math
import os
from pathlib import Path
import posixpath
import re
import tempfile
import xml.etree.ElementTree as ET
from zipfile import BadZipFile, ZipFile


NS = {"p": "http://schemas.openxmlformats.org/presentationml/2006/main",
      "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
      "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}
RID = "{%s}id" % NS["r"]
PT = 12700
FROZEN = ("ppt/slideMasters/", "ppt/slideLayouts/", "ppt/theme/")


def unquote(value):
    """Decode adjacent percent-encoded UTF-8 bytes in an internal OPC target."""
    def decode(match):
        return bytes.fromhex(match.group().replace("%", "")).decode("utf-8")
    return re.sub(r"(?:%[0-9a-fA-F]{2})+", decode, value)


def _digests(archive):
    parts = [p for p in archive.namelist() if p.startswith(FROZEN) and p.endswith((".xml", ".rels"))]
    if len(set(parts)) != len(parts):
        raise ValueError("Ambiguous template XML names")
    return {p: hashlib.sha256(archive.read(p)).hexdigest() for p in sorted(parts)}


def preserve(template: Path, deck: Path):
    """Restore only protected source bytes, verify before replacement and after reopening."""
    template, deck = Path(template), Path(deck)
    if template.samefile(deck):
        raise ValueError("Template and generated presentation must be separate")
    if deck.is_symlink():
        raise ValueError("Refuse to replace a symbolic link")
    folder = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
    folder.mkdir(parents=True, exist_ok=True)
    try:
        stage = folder / "restored.pptx"
        with ZipFile(template) as original, ZipFile(deck) as built:
            locked = _digests(original)
            if not locked or locked.keys() != _digests(built).keys():
                raise ValueError("Protected template parts were added or removed")
            with ZipFile(stage, "w") as target:
                target.comment = built.comment
                for info in built.infolist():
                    data = (original.read(info.filename) if info.filename in locked
                            else built.read(info.filename))
                    target.writestr(info, data)
        with ZipFile(stage) as check:
            if check.testzip() is not None or _digests(check) != locked:
                raise ValueError("Template byte restoration failed")
        pending = deck.parent / (".restored-" + secrets.token_hex(6))
        try:
            shutil.copyfile(stage, pending)
            os.replace(pending, deck)
        finally:
            pending.unlink(missing_ok=True)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    with ZipFile(deck) as final:
        if _digests(final) != locked:
            raise ValueError("Protected XML did not survive the final save")
    return True


def _rgb(value):
    value = value.removeprefix("#")
    if not re.fullmatch(r"[0-9a-fA-F]{6}", value):
        raise ValueError("Expected a six-digit RGB colour")
    return [int(value[i:i + 2], 16) / 255 for i in (0, 2, 4)]


def _hex(values):
    return "".join(f"{min(255, max(0, round(channel * 255))):02X}" for channel in values)


def _light(value):
    channels = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
                for v in _rgb(value)]
    return sum(w * v for w, v in zip((0.2126, 0.7152, 0.0722), channels))


def ratio(fg, bg):
    low, high = sorted((_light(fg), _light(bg)))
    return (high + 0.05) / (low + 0.05)


def choose_ink(wanted, bg):
    if ratio(wanted, bg) >= 4.5:
        return wanted.removeprefix("#").upper()
    return max(("FFFFFF", "000000"), key=lambda ink: ratio(ink, bg))


def safe_box(width, height, obstacles):
    """Maximise free body area across all vertical spans and merged horizontal blocks."""
    if not all(math.isfinite(n) and n > 0 for n in (width, height)):
        raise ValueError("Invalid slide dimensions")
    margin = min(26.0, min(width, height) * 0.045)
    gap = min(9.0, margin / 2)
    right, bottom = width - margin, height - margin
    boxes = []
    starts, ends = {margin}, {bottom}
    for x, y, w, h in obstacles:
        if not all(math.isfinite(v) for v in (x, y, w, h)) or min(w, h) < 0:
            raise ValueError("Invalid obstacle rectangle")
        x1, x2 = max(margin, x - gap), min(right, x + w + gap)
        y1, y2 = max(margin, y - gap), min(bottom, y + h + gap)
        if x2 > x1 and y2 > y1:
            boxes.append((x1, x2, y1, y2))
            starts.add(y2)
            ends.add(y1)
    boxes.sort()
    best, answer = (), None
    for top in sorted(starts):
        for lower in sorted(ends):
            if top >= lower:
                continue
            cursor = margin
            for left, stop, upper, base in boxes + [(right, right, top, lower)]:
                if upper >= lower or base <= top:
                    continue
                if left > cursor:
                    dx, dy = left - cursor, lower - top
                    score = (dx * dy, min(dx, dy), -top, -cursor)
                    if score > best:
                        best, answer = score, [cursor, top, dx, dy]
                cursor = max(cursor, stop)
    if answer is None:
        raise ValueError("Template artwork covers the usable area")
    return [round(v, 5) for v in answer]


def _links(archive, path):
    directory, name = posixpath.split(path)
    rel = posixpath.join(directory, "_rels", name + ".rels")
    result = {}
    for entry in ET.fromstring(archive.read(rel)):
        if entry.get("TargetMode") == "External":
            continue
        part = posixpath.normpath(posixpath.join(directory, unquote(entry.attrib["Target"])))
        result[entry.attrib["Id"]] = (entry.attrib["Type"].split("/")[-1], part.lstrip("/"))
    return result


def _part(links, node, expected):
    kind, name = links[node.attrib[RID]]
    if kind != expected:
        raise ValueError("Wrong relationship type for " + expected)
    return name


def _colour(holder, palette, aliases, placeholder=None):
    if holder is None:
        return None
    for child in holder:
        kind = child.tag.rsplit("}", 1)[-1]
        value = child.get("val")
        if kind == "srgbClr":
            colour = value
        elif kind == "sysClr":
            colour = child.get("lastClr")
        elif kind == "schemeClr":
            colour = (placeholder if value == "phClr" else
                      palette.get(aliases.get(value, value)))
        elif kind == "prstClr":
            colour = {"white": "FFFFFF", "black": "000000"}.get(value)
        else:
            continue
        if not colour:
            return None
        rgb = _rgb(colour)
        for mod in child:
            key = mod.tag.rsplit("}", 1)[-1]
            factor = float(mod.get("val", "100000")) / 100000
            if key in ("lumMod", "lumOff"):
                h, lightness, sat = colorsys.rgb_to_hls(*rgb)
                level = lightness * factor if key == "lumMod" else lightness + factor
                rgb = colorsys.hls_to_rgb(h, min(1, max(0, level)), sat)
            elif key == "shade":
                rgb = [v * factor for v in rgb]
            elif key == "tint":
                rgb = [1 - (1 - v) * factor for v in rgb]
        return _hex(rgb)
    return None


def _surface(bg, theme, palette, aliases, warnings):
    if bg is None:
        return palette.get(aliases["bg1"], "FFFFFF")
    props = bg.find("p:bgPr", NS)
    if props is not None:
        solid = _colour(props.find("a:solidFill", NS), palette, aliases)
        if solid:
            return solid
        warnings.append("Non-solid background needs visual contrast review")
        sample = props.find(".//a:gs", NS)
        return _colour(sample, palette, aliases) or palette.get(aliases["bg1"], "FFFFFF")
    ref = bg.find("p:bgRef", NS)
    base = _colour(ref, palette, aliases) or palette.get(aliases["bg1"], "FFFFFF")
    if ref is None:
        return base
    index = int(ref.get("idx", 0))
    family, position = (("bgFillStyleLst", index - 1001) if index > 1000 else
                        ("fillStyleLst", index - 1))
    fills = theme.find(".//a:fmtScheme/a:" + family, NS)
    if fills is not None and 0 <= position < len(fills):
        fill = fills[position]
        if fill.tag.endswith("}solidFill"):
            return _colour(fill, palette, aliases, base) or base
        warnings.append("Theme background is non-solid, inspect its rendered contrast")
    return base


def _shape_bounds(shape):
    xf = shape.find("p:spPr/a:xfrm", NS)
    if xf is None:
        xf = shape.find("p:grpSpPr/a:xfrm", NS)
    if xf is None:
        xf = shape.find("p:xfrm", NS)
    if xf is None:
        return None
    anchor, extent = xf.find("a:off", NS), xf.find("a:ext", NS)
    if anchor is None or extent is None:
        return None
    x, y = (float(anchor.get(k, 0)) / PT for k in ("x", "y"))
    dx, dy = (float(extent.get(k, 0)) / PT for k in ("cx", "cy"))
    angle = math.radians(float(xf.get("rot", 0)) / 60000)
    c, s = abs(math.cos(angle)), abs(math.sin(angle))
    w, h = max(0.5, dx * c + dy * s), max(0.5, dx * s + dy * c)
    return x + (dx - w) / 2, y + (dy - h) / 2, w, h


def _chrome(owner, width, height, palette, aliases):
    blocked, surface = [], None
    tree = owner.find("p:cSld/p:spTree", NS)
    if tree is None:
        return blocked, surface
    for shape in tree:
        if shape.tag.rsplit("}", 1)[-1] not in ("sp", "grpSp", "graphicFrame", "cxnSp", "pic"):
            continue
        if shape.find("*/p:nvPr/p:ph", NS) is not None:
            continue
        identification = shape.find("*/p:cNvPr", NS)
        if identification is not None and identification.get("hidden") in ("1", "true"):
            continue
        geometry = _shape_bounds(shape)
        if geometry is None:
            continue
        x, y, w, h = geometry
        left, top = max(0, x), max(0, y)
        w = min(x + w, width) - left
        h = min(y + h, height) - top
        if w <= 0 or h <= 0:
            continue
        if w >= 0.91 * width and h >= 0.91 * height:
            fill = shape.find("p:spPr/a:solidFill", NS)
            surface = _colour(fill, palette, aliases) or surface
            continue
        blocked.append([round(v, 5) for v in (left, top, w, h)])
    return blocked, surface


def _title_points(layout, master):
    """Resolve an inherited title size without writing it on a slide run."""
    for owner in (layout, master):
        for shape in owner.findall("p:cSld/p:spTree/p:sp", NS):
            ph = shape.find("p:nvSpPr/p:nvPr/p:ph", NS)
            if ph is None or ph.get("type") not in ("title", "ctrTitle"):
                continue
            props = shape.find("p:txBody/a:lstStyle/a:lvl1pPr/a:defRPr", NS)
            if props is not None and props.get("sz"):
                return int(props.get("sz")) / 100
    props = master.find("p:txStyles/p:titleStyle/a:lvl1pPr/a:defRPr", NS)
    return int(props.get("sz")) / 100 if props is not None and props.get("sz") else 32


def prior_name(case):
    names = []
    for key in ("prior_deck", "starting_deck", "source_deck", "draft_deck"):
        value = case.get(key)
        if not value:
            continue
        if isinstance(value, dict):
            value = value.get("path") or value.get("file") or value.get("filename")
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Supply a prior deck filename")
        names.append(value.replace("\\", "/"))
    if len(set(names)) > 1:
        raise ValueError("Conflicting prior deck filenames")
    return names[0] if names else None


def discover_template(root, case):
    """Honor an explicit design before ranking input decks by their filenames."""
    root = Path(root).resolve()
    explicit = case.get("canvas") or case.get("template")
    if isinstance(explicit, dict):
        explicit = explicit.get("path") or explicit.get("filename") or explicit.get("file")
        if not explicit:
            raise ValueError("Supply a template filename")
    if explicit:
        if (not isinstance(explicit, str) or re.match(r"^[/\\]|^[A-Za-z]:", explicit)
                or ".." in re.split(r"[/\\]", explicit)):
            raise ValueError("Use an input-relative template path")
        path = root / explicit.replace("\\", "/")
        if path.is_symlink() or root not in path.resolve().parents or not path.is_file():
            raise ValueError("Missing or out-of-scope template")
        return path.relative_to(root).as_posix()
    prior = (prior_name(case) or "").casefold()
    ranked = []
    for path in root.rglob("*"):
        suffix = path.suffix.lower()
        if (suffix not in (".potx", ".pptx") or not path.is_file() or path.is_symlink()
                or path.name.startswith("~$") or root not in path.resolve().parents):
            continue
        name = path.relative_to(root).as_posix()
        if name.casefold() == prior:
            continue
        stem = path.stem.casefold()
        design = any(key in stem for key in ("template", "master", "theme"))
        draft = any(key in stem for key in ("source", "draft", "prior"))
        ranked.append((not (design or suffix == ".potx"), draft, not design,
                       suffix != ".potx", name.casefold(), name))
    if not ranked:
        raise ValueError("Supply a template in canvas or template, or provide a PPTX or POTX design")
    return min(ranked)[-1]


def discover_inputs(root, case):
    """Find a design, candidate source decks and physical paper files without editing inputs."""
    root = Path(root).resolve()
    design = discover_template(root, case)
    source = prior_name(case)
    if source:
        if not isinstance(source, str) or ".." in source.replace("\\", "/").split("/"):
            raise ValueError("Use a relative path for the prior deck")
        source = source.replace("\\", "/")
    drafts, papers = [], []
    for path in sorted(root.rglob("*")):
        if (not path.is_file() or path.is_symlink() or root not in path.resolve().parents
                or path.name.startswith("~$")):
            continue
        name = path.relative_to(root).as_posix()
        if path.suffix.lower() == ".pptx" and name.casefold() != design.casefold():
            drafts.append(name)
        elif path.suffix.lower() in (".pdf", ".md", ".txt", ".csv") and name.casefold() != "task.md":
            papers.append(name)
    if source and source not in drafts:
        raise ValueError("Prior deck must be an input PPTX distinct from the design")
    def rank(name):
        stem = Path(name).stem.casefold()
        if any(term in stem for term in ("prior", "draft", "source", "original", "old")):
            return 0
        return 2 if any(term in stem for term in ("theme", "master", "template")) else 1
    drafts.sort(key=lambda name: (rank(name), name.casefold()))
    warnings = []
    if not source and drafts and rank(drafts[0]) < 2:
        if len(drafts) == 1 or rank(drafts[0]) < rank(drafts[1]):
            source = drafts[0]
        else:
            warnings.append("Multiple draft decks have equal priority. Select prior_deck for migration.")
    return {"canvas": design, "prior_deck": source, "drafts": drafts,
            "papers": sorted(papers, key=lambda name: (not name.lower().endswith(".pdf"), name.casefold())),
            "warnings": warnings}


def layout_directory(path):
    with ZipFile(path) as archive:
        main = "ppt/presentation.xml"
        first = ET.fromstring(archive.read(main)).find("p:sldMasterIdLst/p:sldMasterId", NS)
        if first is None:
            raise ValueError("No slide master in the template")
        master = _part(_links(archive, main), first, "slideMaster")
        ids = ET.fromstring(archive.read(master)).findall("p:sldLayoutIdLst/p:sldLayoutId", NS)
        names = _links(archive, master)
        results = []
        for index, node in enumerate(ids):
            part = _part(names, node, "slideLayout")
            layout = ET.fromstring(archive.read(part))
            data = layout.find("p:cSld", NS)
            slots = [{"index": int(ph.get("idx", "0")), "role": ph.get("type", "obj")}
                     for ph in layout.findall(".//p:ph", NS)]
            results.append({"index": index, "name": data.get("name", "") if data is not None else "",
                            "type": layout.get("type", ""), "placeholders": slots})
        return results


def presentation_source(path):
    """Open a POTX as a presentation without rewriting the supplied template."""
    if path.suffix.lower() != ".potx":
        return str(path)
    content = BytesIO()
    with ZipFile(path) as source, ZipFile(content, "w") as target:
        for entry in source.infolist():
            data = source.read(entry)
            if entry.filename == "[Content_Types].xml":
                data = data.replace(b"presentationml.template.main+xml",
                                    b"presentationml.presentation.main+xml")
            target.writestr(entry, data)
    content.seek(0)
    return content


def probe(path: Path, layout_index: int = 0):
    with ZipFile(path) as archive:
        hashes = _digests(archive)
        conflicts = [name for name in hashes if name.endswith(".xml") and
                     any(node.tag in ("{%s}normAutofit" % NS["a"], "{%s}spAutoFit" % NS["a"])
                         for node in ET.fromstring(archive.read(name)).iter())]
        main = "ppt/presentation.xml"
        presentation = ET.fromstring(archive.read(main))
        size = presentation.find("p:sldSz", NS)
        master_id = presentation.find("p:sldMasterIdLst/p:sldMasterId", NS)
        if master_id is None or size is None:
            raise ValueError("Missing presentation master or dimensions")
        width, height = (int(size.attrib[k]) / PT for k in ("cx", "cy"))
        master_file = _part(_links(archive, main), master_id, "slideMaster")
        master = ET.fromstring(archive.read(master_file))
        links = _links(archive, master_file)
        layouts = master.findall("p:sldLayoutIdLst/p:sldLayoutId", NS)
        if type(layout_index) is not int or not 0 <= layout_index < len(layouts):
            raise ValueError("Selected layout is not on the first slide master")
        layout_file = _part(links, layouts[layout_index], "slideLayout")
        layout = ET.fromstring(archive.read(layout_file))
        theme_files = [name for kind, name in links.values() if kind == "theme"]
        if len(theme_files) != 1:
            raise ValueError("Slide master needs one theme")
        theme = ET.fromstring(archive.read(theme_files[0]))

    colours = {"dk1": "000000", "lt1": "FFFFFF", "accent1": "216758"}
    colour_tree = theme.find(".//a:clrScheme", NS)
    if colour_tree is not None:
        for swatch in colour_tree:
            value = _colour(swatch, colours, {})
            if value:
                colours[swatch.tag.rsplit("}", 1)[-1]] = value
    aliases = {"bg1": "lt1", "tx1": "dk1", "bg2": "lt2", "tx2": "dk2"}
    for mapping in (master.find("p:clrMap", NS), layout.find("p:clrMapOvr/a:overrideClrMapping", NS)):
        if mapping is not None:
            aliases.update(mapping.attrib)
    base = layout.find("p:cSld/p:bg", NS)
    if base is None:
        base = master.find("p:cSld/p:bg", NS)
    warnings = (["Frozen template AutoFit conflict. Preserved original parts: " + ", ".join(conflicts)]
                if conflicts else [])
    background = _surface(base, theme, colours, aliases, warnings)
    obstacles = []
    layers = [layout] if layout.get("showMasterSp") in ("0", "false") else [master, layout]
    for owner in layers:
        boxes, backdrop = _chrome(owner, width, height, colours, aliases)
        obstacles.extend(boxes)
        background = backdrop or background
    body = layout.find("p:cSld", NS)
    font = theme.find(".//a:fontScheme/a:minorFont/a:latin", NS)
    light = _light(background)
    return {"hashes": hashes, "frozen_autofit": conflicts, "width": width, "height": height, "layout_index": layout_index,
            "layout_name": body.get("name", layout.get("type", "")) if body is not None else "",
            "master_part": master_file, "layout_part": layout_file, "background": background,
            "luminance": light, "dark": light < 0.179, "obstacles": obstacles,
            "safe_box": safe_box(width, height, obstacles), "warnings": warnings,
            "accent": colours.get(aliases.get("accent1", "accent1"), "216758"),
            "text_ink": choose_ink(colours.get(aliases["tx1"], "000000"), background),
            "font_family": (font.get("typeface") if font is not None else None) or "Arial",
            "title_points": _title_points(layout, master)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Inspect template colours, protected parts and free space.")
    parser.add_argument("presentation", type=Path)
    parser.add_argument("--layout-index", type=int, default=0, help="Zero-based position on the first master")
    args = parser.parse_args()
    try:
        source = args.presentation
        if source.is_dir():
            case_file = source / "case.json"
            case = json.loads(case_file.read_text(encoding="utf-8-sig")) if case_file.is_file() else {}
            source = source / discover_template(source, case)
        print(json.dumps(probe(source, args.layout_index), indent=2))
    except (BadZipFile, ET.ParseError, OSError, KeyError, ValueError) as error:
        parser.error(str(error))
