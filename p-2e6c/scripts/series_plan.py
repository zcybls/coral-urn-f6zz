import sys; sys.dont_write_bytecode = True

"""Translate case attachments into explicit panel jobs and portable evidence."""

import base64
import io
import math
from pathlib import Path
import re
import struct
import xml.etree.ElementTree as ET
import zlib

try:
    from PIL import Image
except ImportError:
    Image = None

SVG = "{http://www.w3.org/2000/svg}"
ET.register_namespace("", SVG[1:-1])


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def number(value):
    if isinstance(value, str):
        value = float(value.strip().removesuffix("px"))
    require(type(value) in (int, float) and math.isfinite(value), "Expected a finite dimension")
    return value


def style_fields(raw):
    """Keep the case vocabulary and accept common authoring-tool exports."""
    raw = raw.get("swatches", raw.get("style", raw))
    palette = raw.get("palette", raw.get("colors", {}))
    role = palette if isinstance(palette, dict) else {}
    merged = {**role, **raw}
    colors = merged.get("primary_palette", merged.get("primary",
                        palette if isinstance(palette, list) else None))
    if colors is None:
        colors = [v for k, v in role.items() if k not in
                  {"background", "text", "text_color", "connector", "connector_color", "stroke",
                   "node_stroke_color"}
                  and isinstance(v, str)]
    elif isinstance(colors, str):
        colors = [colors]
    elif isinstance(colors, dict):
        colors = list(colors.values())
    for key in ("secondary", "accent"):
        color = merged.get(key)
        if isinstance(color, str) and color not in colors:
            colors = [*colors, color]
    sizes = merged.get("scale", merged.get("font_sizes", {"label": 16}))
    if isinstance(sizes, list):
        sizes = dict(zip(("label", "heading", "caption"), sizes))
    sizes = {k: number(v) for k, v in sizes.items()}
    sizes.setdefault("label", sizes.get("body", sizes.get("normal", 16)))
    result = {
        "primary_palette": colors, "background": merged.get("background", "white"),
        "text_color": merged.get("text_color", merged.get("text", "#172638")),
        "connector_color": merged.get("connector_color", merged.get("connector",
                           merged.get("stroke", "#364456"))),
        "font_family": merged.get("font_family", "Arial"), "scale": sizes,
    }
    for key in ("node_stroke_color", "color_remapping", "color_map", "identity_colors",
                "class_colors", "role_colors", "effect_colors"):
        if key in merged:
            result[key] = merged[key]
    for key in ("connector_width", "stroke_width", "corner_radius"):
        if key in merged:
            result[key] = number(merged[key])
    if "stroke_width" in result:
        result.setdefault("connector_width", result["stroke_width"])
    return result


def asset_fields(raw):
    """Return files, labels, per-panel counts, and series-wide totals."""
    if not raw:
        return {}, {}, {}, {}
    entries = raw.get("assets", raw.get("library", raw.get("symbols", raw)))
    if isinstance(entries, list):
        entries = {row.get("id", row.get("name")): row for row in entries}
    library, aliases, by_panel, totals = {}, {}, {}, {}
    for name, info in entries.items():
        if name in ("required_counts", "version", "description"):
            continue
        if isinstance(info, str):
            info = {"file": info}
        require(isinstance(info, dict) and "file" in info, "Missing asset file for " + str(name))
        library[name] = info["file"]
        labels = info.get("labels", info.get("label", []))
        aliases[name] = [name] + ([labels] if isinstance(labels, str) else labels)
        qty = info.get("required_counts", info.get("required_count", {}))
        if isinstance(qty, dict):
            for slug, count in qty.items():
                by_panel.setdefault(Path(slug).stem, {})[name] = count
        else:
            totals[name] = qty
    for key, qty in raw.get("required_counts", {}).items():
        if not isinstance(qty, dict):
            totals[key] = qty
        elif key in library:
            for slug, count in qty.items():
                by_panel.setdefault(Path(slug).stem, {})[key] = count
        else:
            by_panel.setdefault(Path(key).stem, {}).update(qty)
    return library, aliases, by_panel, totals


def requirements(contract):
    allowed = contract.get("allowed_files") if isinstance(contract, dict) else None
    if allowed is None:
        return None
    require(isinstance(allowed, list) and all(isinstance(s, str) for s in allowed),
            "allowed_files must be a list of relative paths")
    if "*" in allowed:
        return None
    return {s.replace("\\", "/").removeprefix("/app/output/") for s in allowed}


def evidence_names(job, expected):
    keys = {"style_lock": "style_lock.json", "symbol_registry": "symbol_registry.json",
            "terminology_log": "terminology_log.json", "report": "report.md",
            "series_review": "series_review.json", "reproduce": "reproduce.py"}
    patterns = {"style_lock": r"style|swatch|palette|theme", "symbol_registry": r"asset|symbol|icon|library",
                "terminology_log": r"term|glossary", "series_review": r"review|audit|checks"}
    names = sorted(set(expected) | (requirements(job.get("output_contract")) or set()))
    for key, value in keys.items():
        for name in names:
            path = Path(name)
            if path.name == value or (key == "report" and path.suffix == ".md") or (
                    key in patterns and path.suffix == ".json" and re.search(patterns[key], path.stem, re.I)):
                keys[key] = name
                break
    contract = job.get("output_contract", {})
    if isinstance(contract, dict):
        for section in ("required_artifacts", "artifacts", "files", "deliverables", "required_files"):
            values = contract.get(section)
            if not isinstance(values, dict):
                continue
            for role, value in values.items():
                if isinstance(value, dict):
                    value = value.get("path", value.get("filename", value.get("file")))
                if isinstance(value, str):
                    for key, pattern in patterns.items():
                        if re.search(pattern, role, re.I) and value.endswith(".json"):
                            keys[key] = value.removeprefix("/app/output/")
        for k in keys:
            requested = contract.get(k + "_file", contract.get(k))
            if isinstance(requested, str) and requested.endswith(Path(keys[k]).suffix):
                keys[k] = requested.removeprefix("/app/output/")
    keys.update(job.get("output_names", {}))
    require(len(set(keys.values())) == len(keys) and "result.json" not in keys.values(),
            "Evidence filenames must be distinct from result.json and one another")
    return keys


def backfill_path(inbox, bench, filename, inside):
    """A present workspace entry must be safe. Never bypass it via input fallback."""
    if bench is not None:
        path = inside(bench, filename)
        if path.exists():
            require(path.is_file(), "Backfill must be a regular file")
            return path
    return inside(inbox, filename)


def svg_roles(job, inbox, baseline, expected, files, aliases, inside, parse, bench=None):
    """Use the same input roles during inspection and automatic panel selection."""
    assets = {inside(inbox, filename) for filename in files.values()}
    listed = job.get("panels", [])
    sources = {inside(inbox, row["source"]) for row in listed if row.get("source")}
    backfills = {backfill_path(inbox, bench, row[key], inside)
                 for row in [*job.get("backfill", {}).values(), *listed]
                 for key in ("generated_svg", "generated_image") if row.get(key)}
    required = {Path(path).stem for path in expected if Path(path).suffix.lower() in (".svg", ".png")}
    roles = {"panels": [], "assets": [], "backfills": []}
    if bench is not None:
        roles["backfills"].extend(sorted("/app/work/" + path.relative_to(bench).as_posix()
                                         for path in backfills if bench in path.parents))
    for filename in baseline:
        file = Path(filename)
        if file.suffix.lower() != ".svg":
            continue
        path = inside(inbox, filename)
        if path in sources:
            role = "panels"
        elif path in backfills:
            role = "backfills"
        elif (path in assets or file.stem in aliases or
              any(part.lower() in {"assets", "icons", "symbols", "library"} for part in file.parts[:-1]) or
              re.search(r"(^|[-_.])(asset|symbol|icon|sprite)s?($|[-_.])", file.stem, re.I)):
            role = "assets"
        else:
            role = "panels"
            try:
                tree = parse(path.read_bytes())
                bounds = tree.get("viewBox", "").replace(",", " ").split()
                size = bounds[2:] if len(bounds) == 4 else [tree.get("width"), tree.get("height")]
                small = (all(value and re.fullmatch(r"[0-9.]+(?:px)?", value) for value in size)
                         and max(map(number, size)) <= 96 and tree.find(".//" + SVG + "text") is None
                         and file.stem not in required)
                if small or all(child.tag in {SVG + name for name in
                        ("title", "desc", "metadata", "defs", "symbol", "style")} for child in tree):
                    role = "assets"
            except (ValueError, ET.ParseError):
                pass  # Retain malformed candidates for the normal per-panel error report.
        roles[role].append(filename)
    return roles


def task_figures(text, baseline, destinations):
    """Recognize explicit drawing requests, keeping file lists and negations clause-local."""
    positive = re.compile(r"新增|新建|添加|补绘|补画|补充|补齐|加绘|绘制|生成|制作|"
                          r"\b(?:add|create|draw|generate|supply|backfill|produce|illustrate)\b", re.I)
    negative = re.compile(r"不要|无需|不需|禁止|不得|不用|不必|切勿|请勿|"
                          r"\b(?:do\s+not|don['’]t|never|no\s+need\s+to|must\s+not)\b", re.I)
    filename = re.compile(r"(?<![A-Za-z0-9_./\\:-])(?:/app/output/)?"
                          r"((?:[A-Za-z0-9][A-Za-z0-9_.-]*/)*[A-Za-z0-9][A-Za-z0-9_.-]*\.(?:svg|png))"
                          r"(?![A-Za-z0-9_/\\])", re.I)
    existing = {Path(n).name.casefold() for n in baseline}
    required = set()
    for sentence in re.split(r"[。！？!?；;\r\n]|\.(?=\s|$)", text):
        requested = False
        for clause in re.split(r"[,，]", sentence):
            if negative.search(clause):
                requested = False
                continue
            if positive.search(clause):
                requested = True
            if not requested:
                continue
            for name in filename.findall(clause):
                if Path(name).name.casefold() in existing:
                    continue
                matches = [n for n in destinations if Path(n).name == name]
                required.add(matches[0] if len(matches) == 1 else name)
    return sorted(required)


def panel_list(filenames, expected):
    panels = [{"slug": Path(name).stem, "source": name} for name in filenames]
    return include_required(panels, expected)


def include_required(panels, expected):
    required = {Path(path).stem for path in expected if Path(path).suffix.lower() in (".svg", ".png")}
    missing = required - {spec["slug"] for spec in panels}
    return [*panels, *({"slug": slug, "mode": "image_request"} for slug in sorted(missing))]


def inherited_path(role, opts, names, baseline):
    alias, fallback = {"style_lock": ("style", "style.json"),
                       "symbol_registry": ("assets", "assets_map.json")}[role]
    if role in opts or alias in opts:
        return opts.get(role, opts.get(alias))
    return next((n for n in (names[role], role + ".json", fallback) if n in baseline), None)


def discover(job, inbox, baseline, expected, names, load, inside, parse, validate, bench=None):
    job = dict(job)
    inherit = job.get("inherit", job.get("mode") == "inherit")
    locked = {}
    if inherit:
        opts = inherit if isinstance(inherit, dict) else {}
        for role in ("style_lock", "symbol_registry"):
            source = inherited_path(role, opts, names, baseline)
            require(source, "Missing inherited " + role)
            locked[role] = load(inside(inbox, source)) if isinstance(source, str) else source
        if "terms" not in job and "terms.csv" not in baseline:
            log = next((n for n in (names["terminology_log"], "terminology_log.json") if n in baseline), None)
            if log:
                job["terms"] = load(inside(inbox, log))["terms"]
    if "terms" in job:
        require(isinstance(job["terms"], dict), "Terms must be a mapping")
    config = job.get("swatches", job.get("style"))
    # Discover defaults only for omitted settings. An inherited pair is itself explicit.
    if not inherit and "swatches" not in job and "style" not in job and "style.json" in baseline:
        config = load(inside(inbox, "style.json"))
    if inherit:
        confirmed = validate(style_fields(locked["style_lock"]))
        require(config is None or validate(style_fields(config)) == confirmed,
                "Cannot override the inherited style lock")
        config = locked["style_lock"]
    require(isinstance(config, dict), "Supply swatches, style.json or an inherited style lock")
    job["swatches"] = validate(style_fields(config))
    assets = job.get("library")
    explicit_library = assets is not None
    if not inherit and "library" not in job and "assets_map.json" in baseline:
        assets = load(inside(inbox, "assets_map.json"))
    if inherit:
        registry = locked["symbol_registry"]
        if registry.get("format") == "svg-symbols-v1":
            if assets is not None:
                raise ValueError("Cannot override the inherited symbol registry")
            job["_registry"] = registry
            # Read historical quotas without requiring any of the original icon files.
            assets = {"assets": {k: {**row, "file": None} for k, row in registry["symbols"].items()},
                      "required_counts": registry.get("required_counts", {})}
        else:
            require(assets is None or assets == registry, "Cannot override the inherited symbol registry")
            assets = registry
    files, aliases, counts, totals = asset_fields(assets)
    if job.get("_registry"):
        files = {}
        aliases = {key: row.get("labels", [key]) for key, row in job["_registry"]["symbols"].items()}
    job.update(library=files, _aliases=aliases, _totals=totals, _panel_counts=counts)
    panels = job.get("panels")
    if "panels" not in job:
        inventory = svg_roles(job, inbox, baseline, expected, files, aliases, inside, parse, bench)
        panels = panel_list(inventory["panels"], expected)
    else:
        require(isinstance(panels, list), "panels must be a list")
        panels = include_required([dict(spec) for spec in panels], expected)
    for spec in panels:
        slug = spec["slug"]
        quotas = dict(counts.get("*", {}))
        quotas.update(counts.get(slug, {}))
        for key, count in spec.get("quantities", spec.get("required_counts", {})).items():
            require(key not in quotas or count == quotas[key], "Conflicting asset count for " + key)
            quotas[key] = count
        spec["quantities"] = quotas
    if not inherit or explicit_library:
        require(set(counts) <= {p["slug"] for p in panels} | {"*"}, "Count refers to a missing panel")
    job["panels"] = panels
    return job


def compose(spec, bank):
    """Create editable nodes and directed links on a deterministic rectangular grid."""
    nodes = spec["nodes"]
    require(isinstance(nodes, list) and nodes, "compose needs nonempty nodes")
    layout = spec.get("layout", "row")
    opts = layout if isinstance(layout, dict) else {}
    mode = opts.get("type", opts.get("mode", layout))
    require(mode in ("row", "column", "grid"), "Unknown layout")
    n = len(nodes)
    cols = {"row": n, "column": 1, "grid": opts.get("columns", spec.get("columns", math.ceil(math.sqrt(n))))}[mode]
    require(type(cols) is int and 1 <= cols <= n, "Invalid grid column count")
    w, h = cols * 240, math.ceil(n / cols) * 170
    root = ET.Element(SVG + "svg", width=str(w), height=str(h), viewBox=f"0 0 {w} {h}")
    positions = {}
    for i, node in enumerate(nodes):
        key = node["id"]
        require(isinstance(key, str) and key and key not in positions, "Duplicate or empty node id")
        positions[key] = (120 + 240 * (i % cols), 71 + 170 * (i // cols))
    edges = spec.get("edges", [])
    if edges:
        defs = ET.SubElement(root, SVG + "defs")
        for key, shape in (("series-arrow", "M0 0L8 4L0 8Z"), ("series-bar", "M6 0V8")):
            marker = ET.SubElement(defs, SVG + "marker", id=key, orient="auto", markerWidth="8",
                                   markerHeight="8", refX="7", refY="4", viewBox="0 0 8 8")
            ET.SubElement(marker, SVG + "path", d=shape, fill="none" if key.endswith("bar") else "black",
                          stroke="black")
    for edge in edges:
        if isinstance(edge, list):
            edge = {"from": edge[0], "to": edge[1]}
        source, target = edge.get("from", edge.get("source")), edge.get("to", edge.get("target"))
        require(source in positions and target in positions and source != target, "Invalid edge endpoint")
        x, y = positions[source]
        a, b = positions[target]
        length = math.hypot(a - x, b - y)
        dx, dy = (a - x) / length, (b - y) / length
        tip = edge.get("type", "arrow")
        require(tip in ("arrow", "activation", "bar", "inhibition", "line"), "Unknown edge type")
        attrs = {"data-part": "wire", "data-source": source, "data-target": target}
        if tip in ("activation", "inhibition"):
            attrs["data-effect"] = tip
        if tip != "line":
            attrs["marker-end"] = "url(#series-" + ("bar" if tip in ("bar", "inhibition") else "arrow") + ")"
        ET.SubElement(root, SVG + "line", x1=str(x + 39*dx), y1=str(y + 39*dy),
                      x2=str(a - 45*dx), y2=str(b - 45*dy), **attrs)
    for node in nodes:
        key = node["id"]
        x, y = positions[key]
        group = ET.SubElement(root, SVG + "g", id=key)
        asset = node.get("asset", node.get("symbol"))
        if asset:
            require(asset in bank, "Unregistered asset " + asset)
            ET.SubElement(group, SVG + "use", x=str(x-33), y=str(y-33), width="66", height="66",
                          **{"data-art": asset})
        else:
            attrs = {"data-slot": str(node["slot"])} if "slot" in node else {}
            ET.SubElement(group, SVG + "circle", cx=str(x), cy=str(y), r="32", **attrs)
        label = node.get("label", key)
        require(isinstance(label, str) and label.strip(), "Empty node label")
        ET.SubElement(group, SVG + "text", x=str(x), y=str(y+59), **{"text-anchor": "middle"}).text = label
    return ET.tostring(root, encoding="utf-8")


def raster(data):
    """Validate a local raster before embedding it, without trusting its extension."""
    if Image:
        with Image.open(io.BytesIO(data)) as image:
            kind = image.format
            require(kind in ("PNG", "JPEG"), "Backfill must be PNG or JPEG")
            w, h = image.size
            require(0 < w*h <= 24000000, "Invalid or oversized raster")
            image.load()
            preview = io.BytesIO()
            image.save(preview, format="PNG")
            png = data if kind == "PNG" else preview.getvalue()
    else:
        require(data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 45,
                "Supply PNG or install Pillow to validate JPEG")
        i, chunks, kind, png = 8, [], "PNG", data
        while i + 12 <= len(data):
            size = int.from_bytes(data[i:i+4], "big")
            block = data[i+4:i+8+size]
            require(len(block) == 4 + size and zlib.crc32(block) ==
                    int.from_bytes(data[i+8+size:i+12+size], "big"), "Invalid PNG checksum")
            chunks.append(block[:4])
            i += size + 12
        require(chunks[:1] == [b"IHDR"] and b"IDAT" in chunks and chunks[-1] == b"IEND" and i == len(data),
                "Incomplete PNG")
        w, h = struct.unpack(">II", data[16:24])
        require(0 < w*h <= 24000000, "Invalid or oversized raster")
    canvas = ET.Element(SVG + "svg", width=str(w), height=str(h), viewBox=f"0 0 {w} {h}")
    ET.SubElement(canvas, SVG + "image", width=str(w), height=str(h),
                  href="data:image/" + kind.lower() + ";base64," + base64.b64encode(data).decode("ascii"))
    return ET.tostring(canvas, encoding="utf-8"), png


def report(job, paint, log, panels, warnings, gaps, terms):
    def field(value):
        return str(value).replace("|", r"\|").replace("\n", " ").replace("\r", " ")
    count = sum("svg_sha256" in row for row in panels.values())
    lines = ["# Scientific figure series", "", f"Case {field(job['case_id'])} produced {count} of "
             f"{len(log)} planned panels. The input snapshot was checked again after processing.", "",
             "## Shared style", "", f"The typeface is {field(paint['font_family'])}. "
             f"The canvas uses {paint['background']} and labels use {paint['text_color']}. "
             f"The primary colors are {', '.join(paint['primary_palette'])}.", "",
             "## Panel evidence", "", "| Panel | Route | Labels | Links | Asset uses | Term edits | Review |",
             "|---|---|---:|---:|---:|---:|---|"]
    for track in log:
        slug = track["slug"]
        row = panels.get(slug, {})
        state = row.get("blocked", row.get("editability", "Awaiting artwork"))
        lines.append(f"| {slug} | {track['mode']} | {row.get('label_count', 'n/a')} | "
                     f"{row.get('edge_count', 'n/a')} | {row.get('instance_count', 'n/a')} | "
                     f"{row.get('term_changes', 'n/a')} | {field(state)} |")
    lines.extend(["", "## Approved terminology", "", "| Source | Preferred |", "|---|---|"])
    lines.extend(f"| {field(k)} | {field(v)} |" for k, v in terms.items())
    if not terms:
        lines.append("| No replacements supplied | Original wording retained |")
    for heading, entries in (("Warnings", warnings), ("Outstanding requirements", gaps)):
        lines.extend(["", "## " + heading, ""])
        lines.extend("- " + field(s) for s in entries or ["None recorded."])
    lines.extend(["", "## Interpretation", "",
                  "The audit compares XML labels, references, styles and geometry. Inspect panel placement, "
                  "font substitution and visual attribution at publication size. Embedded rasters preserve "
                  "pixels and require separate human review of their labels and colors.", ""])
    return "\n".join(lines).encode("utf-8")


def replay(worksheet=None, work_files=None, finalize=None):
    """Recreate only the approved workspace inputs alongside a fresh copy of the runner."""
    folder = Path(__file__).parent
    files = {name: (folder / name).read_text(encoding="utf-8") for name in
             ("unify_svg_series.py", "series_plan.py", "paint_math.py", "panel_sight.py")}
    packed = {k: base64.b64encode(data).decode("ascii") for k, data in sorted((work_files or {}).items())}
    return ("""import sys; sys.dont_write_bytecode = True
import base64
import argparse
from pathlib import Path
import subprocess
import tempfile

parser = argparse.ArgumentParser(description="Rebuild this series from the original input directory.")
parser.add_argument("--inbox", type=Path, default=Path("/input"))
parser.add_argument("--release", type=Path, default=Path("replayed"))
args = parser.parse_args()
with tempfile.TemporaryDirectory() as scratch:
    root = Path(scratch)
    for filename, text in %r.items():
        (root / filename).write_bytes(text.encode("utf-8"))
    work = root / "work"
    work.mkdir()
    for name, data in %r.items():
        path = (work / name).resolve()
        if work.resolve() not in path.parents or ":" in name or ".." in Path(name).parts:
            parser.error("Invalid embedded backfill path")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(base64.b64decode(data, validate=True))
    command = [sys.executable, "-B"] + %r + [str(root / "unify_svg_series.py"), "--inbox", str(args.inbox),
               "--bench", str(work), "--release", str(args.release)]
    for flag, data in (("--worksheet", %r), ("--finalize-values", %r)):
        if data is not None:
            with tempfile.NamedTemporaryFile(dir=work, suffix=".json", delete=False) as f:
                f.write(data)
            command.extend([flag, Path(f.name).name])
    sys.exit(subprocess.call(command))
""" % (files, packed, ["-S"] if sys.flags.no_site else [], worksheet, finalize)).encode("utf-8")
