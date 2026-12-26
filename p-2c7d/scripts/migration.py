import sys; sys.dont_write_bytecode = True

"""Migrate slide geometry while retaining the original scientific part graph."""
import argparse
import hashlib
import io
from pathlib import Path
import posixpath
import re
import xml.etree.ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED

try:
    from pptx import Presentation
    from pptx.oxml.xmlchemy import OxmlElement
    from pptx.util import Pt
    from pptx.enum.shapes import MSO_SHAPE_TYPE
    from pptx.enum.text import MSO_ANCHOR
    from pptx.dml.color import RGBColor
except ImportError:
    Presentation = None

from fit_room import insist, store
from master_map import unquote, FROZEN, choose_ink, ratio
from slide_metrology import estimate_ink

A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
EA = re.compile(r"[\u2e80-\u9fff\uac00-\ud7af\uf900-\ufaff\uff00-\uffef\U00020000-\U000323af]")
CT = "[Content_Types].xml"
AUTO = (A + "normAutofit", A + "spAutoFit")


def seal(raw):
    return hashlib.sha256(raw).hexdigest()


def rel_name(path):
    folder, name = posixpath.split(path)
    return posixpath.join(folder, "_rels", name + ".rels")


def resolve(path, target):
    target = posixpath.normpath(posixpath.join(posixpath.dirname(path), unquote(target))).lstrip("/")
    insist(not target.startswith("../") and "\\" not in target and ":" not in target, "Invalid package target")
    return target


def encode(root):
    if root.tag.startswith("{"):
        # OPC readers including Impress expect the default namespace for these parts.
        ET.register_namespace("", root.tag[1:].split("}")[0])
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def contents(path):
    with ZipFile(path) as z:
        insist(len(z.namelist()) == len(set(z.namelist())) and z.testzip() is None, "Corrupt slide package")
        return {p: z.read(p) for p in z.namelist()}


def clean_text(root, ea_font):
    """Use manual sizing in slide bodies. Do not rewrite inherited template nodes."""
    for node in list(root.iter()):
        if node.tag in AUTO:
            parent = node.getparent()
            parent.remove(node)
            if parent.find(A + "noAutofit") is None:
                parent.insert(0, OxmlElement("a:noAutofit"))
        if node.tag in (A + "r", A + "fld") and EA.search(node.findtext(A + "t") or ""):
            props = node.find(A + "rPr")
            if props is None:
                props = OxmlElement("a:rPr")
                node.insert(0, props)
            east = props.find(A + "ea")
            if east is None:
                east = OxmlElement("a:ea")
                prior = next((n for n in props if n.tag in (A + "cs", A + "sym", A + "hlinkClick",
                                                           A + "hlinkMouseOver", A + "extLst")), None)
                props.insert(props.index(prior) if prior is not None else len(props), east)
            if not east.get("typeface"):
                east.set("typeface", ea_font)


def _role(shape):
    """Map the visual object to a layout role, independent of localized shape names."""
    ph = shape._element.find("./*/" + P + "nvPr/" + P + "ph")
    if ph is not None:
        kind = ph.get("type", "obj")
        if kind in ("title", "ctrTitle"):
            return "title"
        if kind in ("subTitle", "dt", "ftr", "hdr", "sldNum"):
            return kind
    if shape._element.tag == P + "pic":
        return "pic"
    if shape.has_table:
        return "tbl"
    if shape.has_chart:
        return "chart"
    props = shape._element.find(P + "nvSpPr/" + P + "cNvSpPr")
    if shape.has_text_frame and (ph is not None or (props is not None and props.get("txBox") in ("1", "true"))):
        return "body"
    return "art"


def _content(slide, edits):
    active = [(obj, _role(obj)) for obj in slide.shapes if not empty_slot(obj) or obj.shape_id in edits]
    # A simple text-only cover exported without placeholders still has a heading and a byline.
    if len(active) in (1, 2) and all(role == "body" and not obj.is_placeholder for obj, role in active):
        active.sort(key=lambda row: row[0].top or 0)
        active[0] = (active[0][0], "title")
        if len(active) == 2:
            active[1] = (active[1][0], "subTitle")
    return active


def _slots(layout):
    slots = []
    for holder in layout.placeholders:
        ph = holder._element.find("./*/" + P + "nvPr/" + P + "ph")
        coords = [holder.left, holder.top, holder.width, holder.height]
        if ph is None or any(v is None for v in coords) or min(coords[2:]) <= 0:
            continue
        slots.append((ph.get("type", "obj"), holder.placeholder_format.idx, [v.pt for v in coords]))
    return slots


def _matching(active, slots):
    """Fit a simple page as a unit. Never move one label away from unmatched artwork."""
    allowed = {"title": ("title", "ctrTitle"), "subTitle": ("subTitle", "body", "obj"),
               "body": ("body", "obj"), "pic": ("pic", "obj"), "chart": ("chart", "obj"),
               "tbl": ("tbl", "obj")}
    available = list(slots)
    matches = {}
    for obj, role in active:
        choices = allowed.get(role, ())
        selected = next((s for k in choices for s in available if s[0] == k), None)
        if selected is None:
            return {}
        x, y, w, h = selected[2]
        for _, _, (a, b, c, d) in matches.values():
            if min(x+w, a+c) - max(x, a) > 1 and min(y+h, b+d) - max(y, b) > 1:
                return {}
        available.remove(selected)
        matches[obj.shape_id] = selected
    return matches


def _layout_for(slide, spec, layouts):
    edits = {e["shape_id"] for e in _changes(slide, spec)}
    active = _content(slide, edits)
    roles = [role for _, role in active]
    cover = (spec["page"] == 1 and "title" in roles and set(roles) <= {"title", "subTitle"})
    def score(layout):
        index, kind, slots = layout
        matches = _matching(active, slots)
        if not matches:
            return (0, int(kind == "blank"), 0, 0, -index)
        exact = sum(matches[obj.shape_id][0] == role for obj, role in active)
        unused = sum(s[0] not in ("dt", "ftr", "hdr", "sldNum") for s in slots) - len(matches)
        return (1, int(cover and kind == "title"), 2 * exact - unused,
                int(kind in ("obj", "picTx", "twoObj", "titleOnly")), -index)
    return max(layouts, key=score)[0]


def page_specs(job, source, target=None):
    pages = job.get("slides", job.get("pages", job.get("migration", job.get("leaves"))))
    if isinstance(pages, str) and not pages.strip():
        pages = None
    if isinstance(pages, list) and pages and all(isinstance(p, dict) and "form" in p and "mode" not in p
                                                 for p in pages):
        return None
    if isinstance(pages, dict):
        pages = [dict(settings, page=int(number)) for number, settings in pages.items()]
    total = len(source.slides)
    specs = [{"mode": "keep", "form": "keep", "page": page} for page in range(1, total + 1)]
    seen = set()
    insist(pages is None or isinstance(pages, list), "Supply a list of slide modes")
    for i, entry in enumerate(pages or [], 1):
        insist(isinstance(entry, dict), "Specify per-slide migration settings")
        page = entry.get("page", entry.get("slide", entry.get("origin_page", i)))
        mode = entry.get("mode", "keep")
        insist(type(page) is int and 1 <= page <= total and page not in seen, "Invalid or repeated source page")
        insist(mode in ("keep", "edit"), "Select keep or edit")
        seen.add(page)
        specs[page-1] = dict(entry, form=mode, mode=mode, page=page)
    if target is not None and "layout_index" not in job:
        layouts = [(i, layout._element.get("type", ""), _slots(layout))
                   for i, layout in enumerate(target.slide_layouts)]
        for spec, slide in zip(specs, source.slides):
            if "layout_index" not in spec:
                spec["layout_index"] = _layout_for(slide, spec, layouts)
    return specs


def _changes(slide, spec):
    changes = spec.get("updates", spec.get("placeholders", spec.get("changes", [])))
    if isinstance(changes, dict):
        changes = [{"placeholder": k, "text": v} if isinstance(v, str) else dict(v, placeholder=k)
                   for k, v in changes.items()]
    insist(isinstance(changes, list) and bool(changes) == (spec["mode"] == "edit"),
           "Only edit slides may declare placeholder updates, and each edit needs a target")
    log = []
    for item in changes:
        key = str(item.get("placeholder", item.get("idx", "")))
        matches = []
        for shape in slide.placeholders:
            if not shape.has_text_frame:
                continue
            idx = shape.placeholder_format.idx
            title = slide.shapes.title
            names = {str(idx), shape.name}
            if title is not None and shape.shape_id == title.shape_id:
                names.add("title")
            elif idx == 1:
                names.add("body")
            if key in names:
                matches.append(shape)
        insist(len(matches) == 1, "Missing or ambiguous text placeholder " + key)
        shape = matches[0]
        insist(all(d["shape_id"] != shape.shape_id for d in log), "Repeated placeholder update")
        old = shape.text
        new = item.get("text", item.get("new"))
        insist(isinstance(new, str) and new.strip() and item.get("old", old) == old,
               "Invalid replacement or stale placeholder text")
        insist(shape._element.find(".//" + A + "fld") is None, "Cannot replace an automatic field")
        log.append(dict(shape_id=shape.shape_id, placeholder=shape.placeholder_format.idx, old=old, new=new))
    return log


def walk(shapes):
    for shape in shapes:
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from walk(shape.shapes)
        else:
            yield shape


def semantics(slide):
    rows = []
    for obj in walk(slide.shapes):
        data = dict(shape_id=obj.shape_id, name=obj.name)
        if obj.has_text_frame:
            data["text"] = obj.text
        if obj.has_table:
            data["table"] = [[c.text for c in row.cells] for row in obj.table.rows]
            data["merges"] = [(i, j, c.span_height, c.span_width)
                              for i, row in enumerate(obj.table.rows) for j, c in enumerate(row.cells)
                              if c.is_merge_origin]
        if obj._element.tag == P + "pic" and hasattr(obj, "image"):
            data["picture_sha256"] = seal(obj.image.blob)
            data["crop"] = [obj.crop_top, obj.crop_right, obj.crop_bottom, obj.crop_left]
        rows.append(data)
    return rows


def objects(slide):
    result = []
    for obj in walk(slide.shapes):
        if obj.has_text_frame and obj.text.strip():
            result.append(obj.text)
        if obj.has_table:
            result.extend(c.text for row in obj.table.rows for c in row.cells if c.text.strip())
    return result


def empty_slot(shape):
    """Exclude fields and populated graphic placeholders from empty text cleanup."""
    return (shape.is_placeholder and shape._element.tag == P + "sp" and
            shape.has_text_frame and not shape.text.strip() and
            shape._element.find(".//" + A + "fld") is None)


def position(dest, area):
    # Even when the bounds match the layout, serialize both off and ext on this slide.
    dest.left, dest.top, dest.width, dest.height = area


def validate_placeholders(slide):
    for shape in slide.placeholders:
        insist(not empty_slot(shape), "Unused empty placeholder on slide")
        if shape.has_text_frame and shape.text.strip():
            transform = shape._element.find(P + "spPr/" + A + "xfrm")
            insist(transform is not None and transform.find(A + "off") is not None and
                   transform.find(A + "ext") is not None, "Missing explicit placeholder bounds")


def fit_title(dest, inherited, reduction=0):
    """Keep short titles inherited. Search in tenths of a point only after overflow."""
    frame = dest.text_frame
    frame.word_wrap = True
    runs = [run for para in frame.paragraphs for run in para.runs if run.text.strip()]
    points = max((run.font.size.pt if run.font.size else inherited for run in runs), default=inherited)
    width = (dest.width - frame.margin_left - frame.margin_right) / 12700
    height = (dest.height - frame.margin_top - frame.margin_bottom) / 12700

    def fits(size):
        ink = estimate_ink(dict(text=dest.text, points=size, box=[0, 0, width, height]))
        return ink[2] <= width and ink[3] <= height

    if fits(points):
        return points
    low, high = 140, min(280, int(points * 10))
    while low < high:
        mid = (low + high + 1) // 2
        if fits(mid / 10):
            low = mid
        else:
            high = mid - 1
    points = max(14, low / 10 - reduction)
    frame.vertical_anchor = MSO_ANCHOR.MIDDLE
    for run in runs:
        run.font.size = Pt(points)
    return points


def _typed_text(shape, replacement, font, fg, size):
    shape.text = replacement
    for para in shape.text_frame.paragraphs:
        for run in para.runs:
            run.font.name = font
            if size is not None:
                run.font.size = Pt(size)
            run.font.color.rgb = RGBColor.from_string(fg)


def _bounds(shape, slot, profile, source):
    sx, sy, sw, sh = profile["safe_box"]
    original = (shape.left, shape.top, shape.width, shape.height)
    if slot:
        x, y, w, h = slot[2]
        x1, y1 = max(sx, x), max(sy, y)
        x2, y2 = min(sx+sw, x+w), min(sy+sh, y+h)
        if x2 > x1 and y2 > y1:
            w, h = x2-x1, y2-y1
            if shape._element.tag == P + "pic" and shape.width and shape.height:
                scale = min(w/shape.width.pt, h/shape.height.pt)
                w, h = shape.width.pt*scale, shape.height.pt*scale
            return [(x1+x2-w)/2, (y1+y2-h)/2, w, h]
    if any(v is None for v in original):
        # A missing layout binding can leave an inherited object without a local transform.
        return [sx, sy, sw, sh]
    factor = min(sw/source.slide_width.pt, sh/source.slide_height.pt)
    ox = sx + (sw - source.slide_width.pt * factor)/2
    oy = sy + (sh - source.slide_height.pt * factor)/2
    x, y, w, h = (v.pt for v in original)
    return [ox+x*factor, oy+y*factor, w*factor, h*factor]


def _bind(shape, slot):
    """Bind text and existing placeholder objects. Standalone media keep their native type."""
    if slot is None:
        return
    props = shape._element.find("./*/" + P + "nvPr")
    if props is None:
        return
    ph = props.find(P + "ph")
    if ph is None and shape.has_text_frame:
        ph = OxmlElement("p:ph")
        props.insert(0, ph)
        shape._element.find(P + "nvSpPr/" + P + "cNvSpPr").attrib.pop("txBox", None)
    if ph is not None:
        ph.set("idx", str(slot[1]))
        ph.set("type", slot[0])


def _surface(props, default):
    rgb = props.find(A + "solidFill/" + A + "srgbClr") if props is not None else None
    if rgb is not None and re.fullmatch("[0-9a-fA-F]{6}", rgb.get("val", "")):
        return rgb.get("val").upper()
    return default


def _ink(frame, background, profile, key, records):
    pairs = set()
    for para in frame.paragraphs:
        for run in para.runs:
            if not run.text.strip():
                continue
            requested = _surface(run._r.find(A + "rPr"), profile["text_ink"])
            color = choose_ink(requested, background)
            run.font.color.rgb = RGBColor.from_string(color)
            if (requested, color) not in pairs:
                records.append(dict(key=key, original=requested, foreground=color, background=background,
                                    ratio=round(ratio(color, background), 5), changed=color != requested))
                pairs.add((requested, color))


def _table(obj, box, profile, key, no, frames, contrasts):
    columns, rows = obj.table.columns, obj.table.rows
    original_width = sum(c.width for c in columns)
    original_height = sum(r.height for r in rows)
    if original_width and original_height:
        for column in columns:
            column.width = Pt(box[2] * column.width / original_width)
        for row in rows:
            row.height = Pt(box[3] * row.height / original_height)
    yy = box[1]
    for i, row in enumerate(rows):
        xx = box[0]
        for j, cell in enumerate(row.cells):
            if cell.text.strip() and not cell.is_spanned:
                cell_key = f"{key}-{i}-{j}"
                width = sum(columns[k].width.pt for k in range(j, j+cell.span_width))
                height = sum(rows[k].height.pt for k in range(i, i+cell.span_height))
                surface = _surface(cell._tc.find(A + "tcPr"), profile["background"])
                cell.fill.solid()
                cell.fill.fore_color.rgb = RGBColor.from_string(surface)
                _ink(cell.text_frame, surface, profile, cell_key, contrasts)
                frames.append(dict(page=no, key=cell_key, text=cell.text, points=14,
                                   box=[xx, yy, width, height], kind="cell"))
            xx += columns[j].width.pt
        yy += row.height.pt


def migrate(deck, source, leaves, profiles, reductions, font):
    transfers, frames, pages, checks = [], [], [], []
    insist(len(source.slides) == len(leaves) == len(profiles), "The migration must account for every source slide")
    for no, (src, spec, profile) in enumerate(zip(source.slides, leaves, profiles), 1):
        layout = deck.slide_layouts[profile["layout_index"]]
        dst = deck.slides.add_slide(layout)
        if src.has_notes_slide:
            dst.notes_slide
        edits = _changes(src, spec)
        expected = {entry["shape_id"]: entry["new"] for entry in edits}
        active = _content(src, expected)
        matches = _matching(active, _slots(layout))
        roles = {obj.shape_id: role for obj, role in active}
        pictures, contrasts, bindings = [], [], []
        reduction = reductions.get(no, 0)
        # Drop slide-local background overrides so the selected design is visible.
        canvas = src._element.find(P + "cSld")
        for holder, tag in ((canvas, "bg"), (src._element, "clrMapOvr")):
            node = holder.find(P + tag)
            if node is not None:
                holder.remove(node)
        src._element.attrib.pop("showMasterSp", None)
        for obj in list(src.shapes):
            if obj.shape_id not in roles:
                obj._element.getparent().remove(obj._element)
                continue
            slot = matches.get(obj.shape_id)
            aspect = obj.width/obj.height if obj.width and obj.height else None
            box = _bounds(obj, slot, profile, source)
            key = "object-" + str(obj.shape_id)
            position(obj, [Pt(n) for n in box])
            _bind(obj, slot)
            if slot is not None:
                bindings.append(dict(shape_id=obj.shape_id, role=slot[0], index=slot[1], box=box))
            is_title = roles[obj.shape_id] == "title"
            if obj.shape_id in expected:
                size = None if is_title else max(13, 17-reduction)
                _typed_text(obj, expected[obj.shape_id], profile["font_family"], profile["text_ink"], size)
            if obj.has_text_frame and obj.text.strip():
                role = "title" if is_title else "body"
                surface = _surface(obj._element.find(P + "spPr"), profile["background"])
                _ink(obj.text_frame, surface, profile, key, contrasts)
                size = 17
                if is_title:
                    size = fit_title(obj, profile["title_points"], reduction if obj.shape_id in expected else 0)
                else:
                    for para in obj.text_frame.paragraphs:
                        for run in para.runs:
                            size = run.font.size.pt if run.font.size else size
                            run.font.size = Pt(size)
                frames.append(dict(page=no, key=key, text=obj.text, box=box, points=size, kind=role))
            if obj.has_table:
                _table(obj, box, profile, key, no, frames, contrasts)
            if obj.shape_type == MSO_SHAPE_TYPE.GROUP:
                for child in walk(obj.shapes):
                    if child.has_text_frame and child.text.strip():
                        surface = _surface(child._element.find(P + "spPr"), profile["background"])
                        _ink(child.text_frame, surface, profile, key + "-" + str(child.shape_id), contrasts)
            if obj._element.tag == P + "pic" and hasattr(obj, "image"):
                drift = abs((obj.width/obj.height)/aspect-1) if aspect and obj.height else 0
                insist(drift <= .02, "Migrated picture distortion exceeds two percent")
                checks.append(dict(page=no, distortion=drift))
                pictures.append(dict(box=box, placement="standalone", crop=dict(source_page=no,
                                     source_sha256=seal(obj.image.blob))))
        clean_text(src._element, font)
        transfers.append((str(src.part.partname).lstrip("/"), str(dst.part.partname).lstrip("/"), src.part.blob))
        pages.append(dict(page=no, form=spec["mode"], layout_index=profile["layout_index"],
                          pictures=pictures, contrasts=contrasts, slot_matches=bindings, changes=edits,
                          reduction_pt=reduction))
    return transfers, frames, pages, checks


def _types(parts):
    root = ET.fromstring(parts[CT])
    defaults = {e.get("Extension"): e.get("ContentType") for e in root if e.get("Extension")}
    overrides = {e.get("PartName").lstrip("/"): e.get("ContentType") for e in root if e.get("PartName")}
    return defaults, overrides


def transplant(target, template, prior=None, transfers=()):
    """Move only slide-related parts. Layout and notes-master relationships point into the target."""
    parts, original = contents(target), contents(template)
    types = ET.fromstring(parts[CT])
    ctns = types.tag.split("}")[0] + "}"
    # python-pptx may generate a private notes theme. The supplied theme tree is immutable.
    extras = {p for p in parts if p.startswith(FROZEN) and p not in original}
    if not transfers and not extras:
        return
    if extras:
        insist(all(re.fullmatch(r"ppt/theme/theme\d+\.xml", p) for p in extras), "Unexpected template part")
        theme = next(p for p in original if re.fullmatch(r"ppt/theme/theme\d+\.xml", p))
        for p in [k for k in parts if k.startswith("ppt/notesMasters/") and k.endswith(".rels")]:
            links = ET.fromstring(parts[p])
            for rel in links:
                if rel.attrib["Type"].endswith("/theme"):
                    rel.set("Target", posixpath.relpath(theme, "ppt/notesMasters"))
            parts[p] = encode(links)
        for p in extras:
            parts.pop(p)
        for node in list(types):
            if node.get("PartName", "").lstrip("/") in extras:
                types.remove(node)
    if transfers:
        source = contents(prior)
        defaults, overrides = _types(source)
        assigned = {old: new for old, new, data in transfers}
        namespace = set(parts)
        notes_master = next((p for p in parts if re.fullmatch(r"ppt/notesMasters/notesMaster\d+\.xml", p)), None)

        def copy_part(old):
            if old in assigned:
                return assigned[old]
            insist(old in source and old != "ppt/presentation.xml", "Broken source dependency " + old)
            new = old
            if new in namespace or old.startswith(FROZEN):
                new = "ppt/imported/" + old.removeprefix("ppt/")
            insist(new not in namespace, "Ambiguous imported part " + new)
            namespace.add(new)
            assigned[old] = new
            parts[new] = source[old]
            kind = overrides.get(old, defaults.get(old.rsplit(".", 1)[-1]))
            insist(kind, "Missing source content type")
            ET.SubElement(types, ctns + "Override", PartName="/" + new, ContentType=kind)
            links(old, new, None)
            return new

        def links(old, new, layout):
            rels = rel_name(old)
            if rels not in source:
                return
            records = ET.fromstring(source[rels])
            for rel in records:
                if rel.get("TargetMode") == "External":
                    continue
                kind = rel.attrib["Type"].rsplit("/", 1)[-1]
                if kind == "slideLayout":
                    target_part = layout
                elif kind == "notesMaster":
                    target_part = notes_master
                else:
                    target_part = copy_part(resolve(old, rel.attrib["Target"]))
                insist(target_part, "Missing destination layout or notes master")
                rel.set("Target", posixpath.relpath(target_part, posixpath.dirname(new)))
            parts[rel_name(new)] = encode(records)

        for old, new, data in transfers:
            layout = next(resolve(new, r.attrib["Target"]) for r in ET.fromstring(parts[rel_name(new)])
                          if r.attrib["Type"].endswith("/slideLayout"))
            parts[new] = data
            links(old, new, layout)
        # The temporary notes shells are unreachable after replacement. Remove them.
        for p in list(parts):
            if re.fullmatch(r"ppt/notesSlides/notesSlide\d+\.xml", p) and p not in assigned.values():
                parts.pop(p)
                parts.pop(rel_name(p), None)
                for node in list(types):
                    if node.get("PartName") == "/" + p:
                        types.remove(node)
    parts[CT] = encode(types)
    buf = io.BytesIO()
    with ZipFile(buf, "w", ZIP_DEFLATED) as archive:
        for name, data in parts.items():
            archive.writestr(name, data)
    store(target, buf.getvalue())


def payloads(parts, page):
    """Follow relationship IDs recursively, including chart caches and embedded workbooks."""
    result, seen = {}, set()
    def visit(part, route):
        if part in seen:
            return
        seen.add(part)
        rels = rel_name(part)
        if rels not in parts:
            return
        for edge in ET.fromstring(parts[rels]):
            kind = edge.attrib["Type"].split("/")[-1]
            if kind in ("slideLayout", "notesMaster", "slideMaster", "slide"):
                continue
            label = route + "/" + edge.attrib["Id"] + "-" + kind
            if edge.get("TargetMode") == "External":
                result[label] = seal(edge.attrib["Target"].encode())
                continue
            name = resolve(part, edge.attrib["Target"])
            insist(name in parts, "Broken object relationship " + name)
            result[label] = seal(parts[name])
            visit(name, label)
    visit(page, "")
    return result


def compare_prior(prior, output, leaves):
    source, delivered = Presentation(str(prior)), Presentation(str(output))
    raw, saved = contents(prior), contents(output)
    insist(len(source.slides) == len(delivered.slides) == len(leaves), "Migrated page count changed")
    changes = []
    for i, (a, b, leaf) in enumerate(zip(source.slides, delivered.slides, leaves), 1):
        before, after = semantics(a), semantics(b)
        edits = _changes(a, leaf)
        targeted = {entry["shape_id"] for entry in edits}
        unused = {s.shape_id for s in a.shapes if empty_slot(s) and s.shape_id not in targeted}
        before = [row for row in before if row["shape_id"] not in unused]
        for entry in edits:
            next(r for r in before if r["shape_id"] == entry["shape_id"])["text"] = entry["new"]
        insist(before == after, f"Scientific object or placeholder changed on page {i}")
        validate_placeholders(b)
        first = payloads(raw, str(a.part.partname).lstrip("/"))
        second = payloads(saved, str(b.part.partname).lstrip("/"))
        insist(first == second, f"Notes, media or chart payload changed on page {i}")
        changes.append(dict(page=i, mode=leaf["mode"], changes=edits, object_count=len(after),
                            payload_sha256=second, unchanged_verified=not edits or all(
                                e["old"] == e["new"] for e in edits)))
    return changes


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Inspect source object relationships without authoring.")
    parser.add_argument("deck", type=Path)
    args = parser.parse_args()
    bundle = contents(args.deck)
    for path in sorted(p for p in bundle if re.fullmatch(r"ppt/slides/slide\d+\.xml", p)):
        print(path, len(payloads(bundle, path)), "payloads")
