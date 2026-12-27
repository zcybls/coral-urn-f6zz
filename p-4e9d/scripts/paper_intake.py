import sys; sys.dont_write_bytecode = True

import argparse
from contextlib import redirect_stdout
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
import json
import posixpath
from pathlib import Path
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED

try:
    from lxml import etree as xml
except ImportError:
    xml = ET

from source_trace import (decoded_text, digest, normal, pdf_engine, require, safe_child,
                          Image, structured_pages, pdf_reading_order, figure_candidates, sentences_of)
from empirical_bars import decode_target, related

DESIGN = ("ppt/slideMasters/", "ppt/slideLayouts/", "ppt/theme/")
AUTO = {"normAutofit", "spAutoFit"}
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
RID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
CJK = re.compile(r"[\u2e80-\u9fff\uac00-\ud7af\uf900-\ufaff\u3040-\u30ff\U00020000-\U0002fa1f]")
CAPTION = re.compile(r"^\s*(?:fig(?:ure)?\.?|table|plate|scheme|supplementary (?:fig(?:ure)?\.?|table)|"
                     r"\u56fe|\u8868)\s*[A-Z]?\d+(?:[A-Za-z]|\.\d+)?(?:\s|[.:\u3002\uff1a]|$)", re.I)
COUNT_KEYS = ("slide_count", "page_count", "num_slides", "page_target")
TIME_KEYS = ("talk_seconds", "duration_seconds", "duration_minutes")


PAPERS = {".pdf", ".txt", ".md", ".tex", ".csv", ".tsv", ".json"}
PICTURES = {".png", ".jpg", ".jpeg"}
PAGE_ERROR = (ValueError, OSError, RuntimeError, TypeError, IndexError, KeyError, OverflowError,
              BadZipFile, ET.ParseError, RecursionError)
if Image is not None:
    PAGE_ERROR += (Image.DecompressionBombError,)


def source_names(case, inbox):
    chosen = case.get("papers") or case.get("paper") or case.get("source")
    if isinstance(chosen, (str, dict)):
        chosen = [chosen]
    if chosen:
        require(isinstance(chosen, list), "Supply relative paper filenames")
        return [item["file"] if isinstance(item, dict) else item for item in chosen]
    candidates = [p for p in sorted(inbox.rglob("*")) if p.is_file() and p.suffix.lower() in PAPERS
                  and p.name.lower() not in {"task.md", "case.json"}]
    # Prefer a paper over a data supplement when language is inferred.
    candidates.sort(key=lambda p: p.suffix.lower() in {".tsv", ".csv", ".json"})
    return [p.relative_to(inbox).as_posix() for p in candidates]


def language_of(text):
    han, latin = len(CJK.findall(text)), len(re.findall(r"[a-zA-Z]+", text))
    if han + latin:
        return "zh" if han >= latin else "en"


def primary_text(case, inbox):
    if not inbox:
        return ""
    for name in source_names(case, inbox):
        try:
            path = safe_child(inbox, name)
            if path.suffix.lower() == ".pdf" and pdf_engine:
                with redirect_stdout(sys.stderr), pdf_engine.open(str(path)) as doc:
                    if doc.needs_pass:
                        continue
                    text = "\n".join(pdf_reading_order(doc[n]) for n in range(min(3, len(doc))))
            elif path.suffix.lower() in PAPERS - {".pdf"}:
                text = "\n".join(structured_pages(path)[:3])
            else:
                continue
            if normal(text):
                return text[:12000]
        except PAGE_ERROR:
            continue
    return ""


def brief_constraints(case, inbox=None, paper_text=None):
    """Suggestions for the outline and digest. Only structured fields are binding."""
    task = ""
    if inbox and (inbox/"task.md").is_file():
        try:
            task = decoded_text(safe_child(inbox, "task.md"))
        except (OSError, UnicodeError):
            task = ""
    task = task.replace("**", "").replace(chr(96), "")
    brief, ambiguous = {}, set()
    def add(key, value):
        if key in ambiguous or value <= 0:
            return
        if key in brief and value != brief[key]:
            ambiguous.add(key)
            brief.pop(key)
        else:
            brief[key] = value

    limit = re.compile(r"(?:最多|至多|不超过|不得超过|上限(?:为)?|最大页数|不多于|控制在|≤|<=|"
                       r"at most|up to|no more than|not more than|not exceed(?:ing)?|maximum(?: of)?|"
                       r"max(?:imum)?\.?(?: slides?)?|limit(?:ed)? to)\s*[:：]?\s*$", re.I)
    page_expr = re.compile(r"(?<![\d.])(\d{1,4})\s*(?:[-–]\s*)?(?:slides?\b|pages?\b|页|张(?:幻灯片)?)", re.I)
    for match in page_expr.finditer(task):
        before, after = task[max(0,match.start()-45):match.start()], task[match.end():match.end()+20]
        if re.search(r"(?:at least|不少于|至少|约|about|around|[\d]\s*[-–~至])\s*$", before, re.I):
            continue
        if re.search(r"(?:第|原文|论文第)\s*$", before):
            continue
        cap = limit.search(before) or re.match(r"\s*(?:以?内|为上限|max(?:imum)?\b|or (?:fewer|less)\b)", after, re.I)
        add("max_slides" if cap else "slide_count", int(match[1]))
    for match in re.finditer(r"(页数上限|最大页数|max_slides|maximum slides|页数|幻灯片数量|slide_count|"
                             r"slides?|(?:slide|page) count)\s*[:：=]\s*(\d{1,4})(?![\d.])", task, re.I):
        if not re.match(r"\s*(?:pages?|slides?|页|张)", task[match.end():], re.I):
            add("max_slides" if re.search(r"上限|最大|max", match[1], re.I) else "slide_count", int(match[2]))
    for match in re.finditer(r"(?<![\d.])(\d{1,6}(?:\.\d{1,6})?)\s*[-–]?\s*"
                             r"(分钟|分(?=\s*\d+\s*秒)|mins?(?:utes?)?\b|seconds?\b|secs?\b|秒钟?|s\b)", task, re.I):
        before = task[max(0,match.start()-30):match.start()]
        if re.search(r"(?:每页|单页|per slide|each slide|each page)\s*[:：]?\s*$", before, re.I):
            continue
        after = task[match.end():match.end()+20]
        if re.match(r"\s*(?:per slide|each|/页|/slide)", after, re.I):
            continue
        minutes = match[2].lower().startswith(("分", "min"))
        seconds = Decimal(match[1]) * (60 if minutes else 1)
        if minutes:
            extra = re.match(r"\s*(\d+)\s*(?:秒|seconds?\b|secs?\b|s\b)", after, re.I)
            if extra:
                seconds += int(extra[1])
        elif re.search(r"\d\s*(?:分钟?|mins?(?:utes?)?)\s*$", before, re.I):
            continue
        if seconds == seconds.to_integral_value():
            add("duration_seconds", int(seconds))
    audience = re.search(r"(?:目标听众|听众|受众|汇报对象|目标观众|面向|(?:target )?audience(?: is)?|"
                         r"intended for)\s*(?:为|是|[:：=])?\s*([^\n。；，,;.!?]+)", task, re.I)
    if not audience:
        audience = re.search(r"\b(?:for|to)\s+(?!\d)(?:an? (?:audience|group) of )?([^\n,.;]+?\b(?:students|researchers|"
                             r"clinicians|engineers|specialists|scientists|peers|audience))\b", task, re.I)
    if audience:
        brief["audience"] = normal(audience[1]).strip('"“”')
    output = re.search(r"(?:输出(?:文件名称?|文件)?|文件名|命名为|保存为|另存为|提交文件|交付文件|"
                       r"(?:output|save|export|submit)(?:[ _]file(?:name)?)?(?: as)?|filename|named|deliverable)"
                       r"\s*(?:为|是|[:：=])?\s*[\"“']?([^\"”'<>\r\n:：，,；;]*?\.pptx)\b", task, re.I)
    if output:
        name = output[1].strip().replace("\\", "/")
        if (name and len(name) <= 200 and not re.search(r'[<>:"|?*\x00-\x1f]', name)
                and all(part not in {"", ".", ".."} for part in name.split("/"))):
            brief["output_filename"] = name
    if ambiguous:
        brief["ambiguous"] = sorted(ambiguous)
    declared = case.get("language") or (case.get("constraints") or {}).get("language")
    require(declared in (None, "zh", "en"), "Use language zh or en")
    if not declared:
        found = re.search(r"(?:language|语言)\s*[:：=]\s*[\"']?(zh|en|chinese|english|中文|英文)\b|"
                          r"(?:用|使用|以)(中文|英文)|\b(?:present|write|deliver|slides?) in (Chinese|English)\b", task, re.I)
        if found:
            declared = "zh" if next(x for x in found.groups() if x).lower() in ("zh", "chinese", "中文") else "en"
    brief["language"] = (declared or language_of(task) or
                         language_of(paper_text if paper_text is not None else primary_text(case, inbox)) or "en")
    return brief


def limits(case):
    """Exact counts include the cover. A maximum is a ceiling, never an extra cover allowance."""
    exact, maxima, seconds = set(), [], set()
    for source in (case, case.get("output_contract"), case.get("constraints")):
        if not isinstance(source, dict):
            continue
        for name in COUNT_KEYS + ("max_slides",) + TIME_KEYS:
            if name not in source:
                continue
            value = source[name]
            if isinstance(value, (dict, str, list)) and source is case.get("output_contract"):
                continue  # A field declaration is not a numerical constraint.
            if name == "duration_minutes" and type(value) in (int, float):
                value = Decimal(str(value))*60
                require(value.is_finite() and value == value.to_integral_value(), "Duration requires whole seconds")
                value = int(value)
            require(type(value) is int and value > 0, "Use a positive number for " + name)
            if name in COUNT_KEYS:
                exact.add(value)
            elif name == "max_slides":
                maxima.append(value)
            else:
                seconds.add(value)
    require(len(exact) <= 1, "Conflicting exact page counts")
    require(len(seconds) <= 1, "Conflicting presentation durations")
    count = next(iter(exact), None)
    cap = min(maxima, default=None)
    require(count is None or cap is None or count <= cap, "Exact count exceeds the maximum slide count")
    return dict(slide_count=count, max_slides=cap, duration_seconds=next(iter(seconds), None))


def resolve_plan(case, inbox=None):
    brief = (brief_constraints(case, inbox) if inbox is not None else
             case.get("brief_constraints") or brief_constraints(case))
    found = limits(case)
    count = len(case["sections"]) + 1
    require(found["slide_count"] in (None, count), "Wrong requested page count. Count the cover once")
    require(found["max_slides"] is None or count <= found["max_slides"], "Too many slides including the cover")
    total = found["duration_seconds"]
    if total is None:
        times = [page.get("seconds") for page in [case["opening"], *case["sections"]]]
        if all(type(n) is int and n > 0 for n in times):
            total = sum(times)
        elif all(n is None for n in times) and 5 * count <= brief.get("duration_seconds", 0) <= 86400:
            total = brief["duration_seconds"]
        else:
            raise ValueError("Supply a duration or every page time")
    return dict(case, talk_seconds=total, page_target=count, language=brief["language"], brief_constraints=brief)


def frozen_parts(package):
    names = [s for s in package.namelist() if s.startswith(DESIGN) and s.endswith((".xml", ".rels"))]
    require(len(names) == len(set(names)), "Duplicate design part")
    return {s: package.read(s) for s in sorted(names)}


def autofit_conflicts(parts):
    return sorted(name for name, payload in parts.items() if name.endswith(".xml")
                  and any(e.tag in {A + t for t in AUTO} for e in ET.fromstring(payload).iter()))


def slide_parts(book):
    root = ET.fromstring(book.read("ppt/presentation.xml"))
    return [related(book, "ppt/presentation.xml", node.attrib[RID], "slide")
            for node in root.findall("./{*}sldIdLst/{*}sldId")]


def slide_inventory(book):
    pages = []
    for index, name in enumerate(slide_parts(book), 1):
        data = book.read(name)
        root = ET.fromstring(data)
        pages.append({"slide": index, "part": name, "sha256": sha256(data).hexdigest(),
                      "visible_text": [t.text for t in root.iter(A+"t") if t.text],
                      "shape_count": len(root.findall(".//{*}sp")),
                      "picture_count": len(root.findall(".//{*}pic")),
                      "graphic_count": len(root.findall(".//{*}graphicFrame"))})
    return pages


def slide_changes(source, target):
    with ZipFile(source) as before, ZipFile(target) as after:
        first, last = slide_inventory(before), slide_inventory(after)
    changes = []
    for i in range(max(len(first), len(last))):
        a = first[i] if i < len(first) else None
        b = last[i] if i < len(last) else None
        action = "added" if not a else "removed" if not b else "unchanged" if a["sha256"] == b["sha256"] else "rebuilt"
        changes.append(dict(slide=i+1, action=action, before=a, after=b))
    return changes


def template_stream(path):
    """Convert the main content type in memory so the source POTX remains untouched."""
    if path.suffix.lower() == ".pptx":
        return str(path)
    require(path.suffix.lower() == ".potx", "Select a PPTX presentation or POTX template")
    output = BytesIO()
    with ZipFile(path) as book, ZipFile(output, "w", ZIP_DEFLATED) as copy:
        for name in book.namelist():
            data = book.read(name)
            if name == "[Content_Types].xml":
                data = data.replace(b"presentationml.template.main+xml", b"presentationml.presentation.main+xml")
            copy.writestr(name, data)
    output.seek(0)
    return output


def normalize_text(payload, typeface):
    """Set explicit drawing text properties while keeping all template bytes outside this path."""
    tree = xml.fromstring(payload)
    changed = False
    for props in tree.iter(A+"bodyPr"):
        for node in list(props):
            if node.tag in (A+"normAutofit", A+"spAutoFit"):
                props.remove(node)
                changed = True
    for run in list(tree.iter(A+"r")) + list(tree.iter(A+"fld")):
        if not CJK.search(run.findtext(A+"t") or ""):
            continue
        props = run.find(A+"rPr")
        if props is None:
            props = xml.Element(A+"rPr")
            run.insert(0, props)
        font = props.find(A+"ea")
        if font is None:
            font = xml.Element(A+"ea")
            following = {A+n for n in ("cs", "sym", "hlinkClick", "hlinkMouseOver", "rtl", "extLst")}
            position = next((i for i, n in enumerate(props) if n.tag in following), len(props))
            props.insert(position, font)
        font.set("typeface", typeface)
        changed = True
    # Chart categories are stored in a string cache, outside ordinary drawing runs.
    if tree.tag.endswith("}chartSpace") and CJK.search(" ".join(tree.itertext())):
        for prop in tree.iter(A+"defRPr"):
            ea = prop.find(A+"ea")
            if ea is None:
                ea = xml.SubElement(prop, A+"ea")
            ea.set("typeface", typeface)
            changed = True
    return xml.tostring(tree, encoding="UTF-8", xml_declaration=True) if changed else payload


def audit_design(deck, expected):
    with ZipFile(deck) as result:
        require(len(result.namelist()) == len(set(result.namelist())), "Duplicate archive member")
        actual = frozen_parts(result)
        require(actual == expected, "The supplied design changed")
        for path in result.namelist():
            if re.fullmatch(r"ppt/(?:slides/slide|notesSlides/notesSlide|charts/chart)\d+\.xml", path):
                root = ET.fromstring(result.read(path))
                require(not any(node.tag in (A+"normAutofit", A+"spAutoFit") for node in root.iter()),
                        "Automatic resizing in " + path)
                for run in list(root.iter(A+"r")) + list(root.iter(A+"fld")):
                    if CJK.search(run.findtext(A+"t") or ""):
                        ea = run.find(A+"rPr/" + A+"ea")
                        require(ea is not None and ea.get("typeface"), "Missing East Asian typeface")
        return {name: sha256(data).hexdigest() for name, data in expected.items()}


def notes_theme(current, frozen):
    """Bind a newly created notes master to a supplied theme without adding a design part."""
    extra = set(frozen_parts(current)) - set(frozen)
    if not extra:
        return {}, extra
    themes = sorted(k for k in frozen if re.fullmatch(r"ppt/theme/theme\d+\.xml", k))
    require(themes and all(re.fullmatch(r"ppt/theme/theme\d+\.xml", k) for k in extra),
            "Unexpected additions to the supplied design")
    patches, linked = {}, set()
    for name in current.namelist():
        if not name.endswith(".rels"):
            continue
        root = xml.fromstring(current.read(name))
        base = posixpath.dirname(posixpath.dirname(name))
        changed = False
        for edge in root:
            if edge.get("TargetMode") == "External":
                continue
            target = posixpath.normpath(posixpath.join(base, decode_target(edge.get("Target", "")))).lstrip("/")
            if target in extra:
                require(name.startswith("ppt/notesMasters/") and edge.get("Type", "").endswith("/theme"),
                        "A new theme is referenced outside the notes master")
                edge.set("Target", posixpath.relpath(themes[0], base))
                linked.add(target)
                changed = True
        if changed:
            patches[name] = xml.tostring(root, encoding="UTF-8", xml_declaration=True)
    require(linked == extra, "Unreferenced design part appeared during generation")
    types = xml.fromstring(current.read("[Content_Types].xml"))
    for node in list(types):
        if node.get("PartName", "").lstrip("/") in extra:
            types.remove(node)
    patches["[Content_Types].xml"] = xml.tostring(types, encoding="UTF-8", xml_declaration=True)
    return patches, extra


def lock_design(deck, template=None, east_asian_font="Microsoft YaHei"):
    require(isinstance(east_asian_font, str) and east_asian_font.strip(), "Specify an East Asian typeface")
    with ZipFile(template or deck) as book:
        frozen = frozen_parts(book)
    rewritten = deck.with_suffix(".verified")
    with ZipFile(deck) as current, ZipFile(rewritten, "w", ZIP_DEFLATED) as saved:
        patches, omitted = notes_theme(current, frozen)
        for item in current.infolist():
            name = item.filename
            if name in omitted:
                continue
            raw = frozen.get(name, patches.get(name, current.read(item)))
            if re.fullmatch(r"ppt/(?:slides/slide|notesSlides/notesSlide|charts/chart)\d+\.xml", name):
                raw = normalize_text(raw, east_asian_font)
            saved.writestr(item, raw)
        for name in sorted(frozen.keys() - set(current.namelist())):
            saved.writestr(name, frozen[name])
    hashes = audit_design(rewritten, frozen)
    rewritten.replace(deck)
    return hashes


def font_check(names):
    check = shutil.which("fc-match")
    selected, absent, notices = {}, [], []
    if not check:
        return {"available": False, "selected": selected, "missing": absent,
                "warnings": ["fc-match unavailable. Check font substitution in the rendering environment."]}
    for name in sorted(set(names)):
        try:
            result = subprocess.run([check, "-f", "%{family}", "--", name], timeout=3,
                                    capture_output=True, check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            matched = result.stdout.decode("utf-8", "replace").strip()
            if result.returncode or not matched:
                notices.append("No font lookup result for " + name)
                continue
            selected[name] = matched
            if name.casefold() not in [f.strip().casefold() for f in matched.split(",")]:
                absent.append(name)
                notices.append("Font substitution for " + name + " uses " + matched)
        except (OSError, subprocess.SubprocessError):
            notices.append("Could not inspect font " + name)
    return dict(available=True, selected=selected, missing=absent, warnings=notices)


def theme_fills(theme):
    """Resolve both ordinary and background style matrix indices in a theme."""
    fills = {}
    for name, offset in (("fillStyleLst", 1), ("bgFillStyleLst", 1001)):
        container = theme.find(".//"+A+"fmtScheme/"+A+name)
        if container is not None:
            fills.update(enumerate(container, offset))
    return fills


def background_color(root, colors):
    background = root.find(".//{*}bg")
    if background is None:
        return None
    reference = background.find(P+"bgRef")
    modifiers = {A+name for name in ("gradFill", "blipFill", "pattFill", "alpha", "tint",
                                      "shade", "lumMod", "lumOff", "satMod", "hueMod")}
    if reference is not None:
        index = int(reference.get("idx", "0"))
        fill = colors.get("_theme_fills", {}).get(index)
        if fill is None:
            if index not in (1, 1001):
                return None
        elif fill.tag != A+"solidFill" or any(n.tag in modifiers for n in fill.iter()):
            return None
        elif not any(n.tag == A+"schemeClr" and n.get("val") == "phClr" for n in fill):
            background = fill
    if any(n.tag in modifiers for n in background.iter()):
        return None
    for el in background.iter():
        if el.tag == A+"srgbClr":
            return el.get("val")
        if el.tag == A+"sysClr":
            return el.get("lastClr")
        if el.tag == A+"schemeClr":
            key = el.get("val")
            mapping = root.find("./{*}clrMapOvr/{*}overrideClrMapping")
            if mapping is None:
                mapping = root.find(".//{*}clrMap")
            if mapping is not None:
                key = mapping.get(key, key)
            return colors.get(key)
    return None


def decoration_boxes(root, width, height, colors):
    """Bounding boxes in slide fractions. Background artwork stays behind the content."""
    boxes = []
    bg = root.find("./{*}cSld/{*}bg")
    complex_fill = bg is not None and not background_color(root, colors)
    for shape in root.findall("./{*}cSld/{*}spTree/*"):
        if shape.find("./{*}nvSpPr/{*}nvPr/{*}ph") is not None:
            continue
        if shape.find("./{*}nvPicPr/{*}nvPr/{*}ph") is not None:
            continue
        xfrm = shape.find("./{*}spPr/{*}xfrm")
        if xfrm is None:
            xfrm = shape.find("./{*}grpSpPr/{*}xfrm")
        if xfrm is None:
            xfrm = shape.find("./{*}xfrm")
        if xfrm is None:
            continue
        off, ext = xfrm.find(A+"off"), xfrm.find(A+"ext")
        if off is None or ext is None:
            continue
        x, y = int(off.get("x")), int(off.get("y"))
        dx, dy = int(ext.get("cx")), int(ext.get("cy"))
        if xfrm.get("rot"):
            from math import radians, cos, sin
            theta = radians(int(xfrm.get("rot"))/60000)
            w, h = abs(dx*cos(theta))+abs(dy*sin(theta)), abs(dx*sin(theta))+abs(dy*cos(theta))
            x, y, dx, dy = x+(dx-w)/2, y+(dy-h)/2, w, h
        if (dx <= 0 and dy <= 0) or x >= width or y >= height or x+dx < 0 or y+dy < 0:
            continue
        box = [max(0., x/width), max(0., y/height), min(1., (x+dx)/width), min(1., (y+dy)/height)]
        if (box[2]-box[0])*(box[3]-box[1]) >= .7:
            complex_fill = True
        else:
            boxes.append(box)
    return boxes, complex_fill


def safe_region(boxes):
    """Choose a large unobstructed rectangle, reserving a small gutter around the artwork."""
    regions = {(0., 0., 1., 1.)}
    def score(rect):
        w, h = rect[2]-rect[0], rect[3]-rect[1]
        return w*h, min(w, h)
    for left, top, right, bottom in sorted(boxes, key=score, reverse=True):
        a, b, c, d = left-.008, top-.012, right+.008, bottom+.012
        options = set()
        for x, y, u, v in regions:
            if not (x < c and u > a and y < d and v > b):
                options.add((x, y, u, v))
                continue
            for region in ((x,y,a,v), (c,y,u,v), (x,y,u,b), (x,d,u,v)):
                if region[2] > region[0] and region[3] > region[1]:
                    options.add(region)
        regions = set(sorted(options, key=score, reverse=True)[:128])
        if not regions:
            return []
    return list(max(regions, key=score))


def design_layouts(book, roots, width, height, colors):
    """Follow the master relationship order used by Presentation.slide_layouts."""
    main = "ppt/presentation.xml"
    ppt = ET.fromstring(book.read(main))
    master_id = ppt.find("./{*}sldMasterIdLst/{*}sldMasterId")
    require(master_id is not None, "Template has no slide master")
    path = related(book, main, master_id.get(RID), "slideMaster")
    master = roots[path]
    base_boxes, base_complex = decoration_boxes(master, width, height, colors)
    details = []
    for i, ref in enumerate(master.findall("./{*}sldLayoutIdLst/{*}sldLayoutId")):
        part = related(book, path, ref.get(RID), "slideLayout")
        layout = roots[part]
        name, kind = layout.find(P+"cSld").get("name", ""), layout.get("type", "")
        cover = kind == "title" or bool(re.search(r"封面|首页|title slide|cover", name, re.I))
        boxes, complex_fill = decoration_boxes(layout, width, height, colors)
        if layout.get("showMasterSp", "1") not in {"0", "false"}:
            boxes += base_boxes
        region = safe_region(boxes)
        details.append(dict(index=i, part=part, name=name, type=kind, role="cover" if cover else "content",
                            decorations=boxes, safe_region=region,
                            complex_background=complex_fill or base_complex))
    require(any(row["safe_region"] for row in details), "Template has no unobstructed layout")
    def rank(row, role):
        if not row["safe_region"]:
            return (-1,0,0)
        x, y, u, v = row["safe_region"]
        area = (u-x)*(v-y)
        preferred = row["type"] in ("obj", "tx") or re.search(r"正文|内容|content", row["name"], re.I)
        return row["role"] == role, bool(preferred) if role == "content" else True, area
    cover = max(details, key=lambda row: rank(row, "cover"))
    content = max(details, key=lambda row: rank(row, "content"))
    return dict(layout_info=details, cover_layout=cover["index"], content_layout=content["index"],
                safe_region=content["safe_region"], complex_background=content["complex_background"])


def inspect_template(path):
    with ZipFile(path) as book:
        parts = frozen_parts(book)
        pages = slide_inventory(book)
        roots = {k: ET.fromstring(v) for k, v in parts.items() if k.endswith(".xml")}
        colors, backgrounds, fonts = {}, [], {"Calibri"}
        for name, root in roots.items():
            if name.startswith("ppt/theme/"):
                colors.setdefault("_theme_fills", theme_fills(root))
                for scheme in root.iter(A+"clrScheme"):
                    for role in scheme:
                        if len(role):
                            colors.setdefault(role.tag.split("}")[-1], role[0].get("lastClr", role[0].get("val")))
        for role, default in (("bg1", "lt1"), ("bg2", "lt2"), ("tx1", "dk1"), ("tx2", "dk2")):
            colors.setdefault(role, colors.get(default))
        for name, root in roots.items():
            if name.startswith("ppt/slideMasters/"):
                mapping = root.find("./{*}clrMap")
                if mapping is not None:
                    colors.update({k:colors[v] for k, v in mapping.attrib.items() if v in colors})
                break
        for page in pages:
            roots[page["part"]] = ET.fromstring(book.read(page["part"]))
        for name, root in roots.items():
            color = background_color(root, colors)
            if color and re.fullmatch("[a-fA-F0-9]{6}", color):
                r, g, b = bytes.fromhex(color)
                backgrounds.append(dict(part=name, rgb=color, dark=.2126*r+.7152*g+.0722*b < 128))
            # Theme fallback lists include fonts for scripts that a talk may never use.
            for elem in root.iter():
                family = elem.get("typeface", "").strip()
                if family and not family.startswith("+") and elem.tag in {A+"latin", A+"ea"}:
                    fonts.add(family)
        sizes = ET.fromstring(book.read("ppt/presentation.xml")).find(P+"sldSz")
        design = design_layouts(book, roots, int(sizes.get("cx")), int(sizes.get("cy")), colors)
        layout_names = [row["name"] for row in design["layout_info"]]
    return dict(file=path.name, layouts=layout_names, width_emu=int(sizes.get("cx")), height_emu=int(sizes.get("cy")),
                backgrounds=backgrounds, dark_background=any(t["dark"] for t in backgrounds),
                protected_design={k:sha256(v).hexdigest() for k,v in parts.items()},
                frozen_autofit=autofit_conflicts(parts), fonts=font_check(fonts), slides=pages, **design)


def indexed_page(page, body, candidates=None, uncertainty=None):
    captions = [normal(line) for line in body.splitlines() if CAPTION.search(line)]
    captions.extend(normal(text) for text in re.findall(
        r"\\caption\*?(?:\[[^\]]*\])?\{((?:[^{}]|\{[^{}]*\})*)\}", body))
    return dict(page=page, text=body, captions=captions, figure_candidates=candidates or [],
                uncertainty=uncertainty or [])


def page_index(path):
    ext = path.suffix.lower()
    if ext in PICTURES:
        require(Image is not None, "Install Pillow for standalone image inspection")
        with Image.open(path) as image:
            require(image.format in {"PNG", "JPEG"}, "Expected a PNG or JPEG image")
            width, height = image.size
            image.verify()
        return [indexed_page(1, "", [dict(region=[0,0,1,1], caption="", width=width, height=height)])]
    if ext != ".pdf":
        return [indexed_page(i, body) for i, body in enumerate(structured_pages(path), 1)]
    require(pdf_engine is not None, "Install PyMuPDF for PDF intake or use a reviewed text transcription")
    pages = []
    with redirect_stdout(sys.stderr), pdf_engine.open(str(path)) as doc:
        if doc.needs_pass:
            return [indexed_page(i, "", uncertainty=["Encrypted PDF. Provide a readable copy or transcription."])
                    for i in range(1, max(1, doc.page_count)+1)]
        for i in range(len(doc)):
            body, candidates, issues = "", [], []
            try:
                page = doc[i]
                try:
                    body = pdf_reading_order(page)
                except PAGE_ERROR as exc:
                    issues.append("Text extraction failed: " + str(exc))
                if not normal(body):
                    # A grayscale text scan is monochrome too. Only a uniform raster is blank.
                    pix = page.get_pixmap(matrix=pdf_engine.Matrix(.5,.5), alpha=False, annots=False)
                    issues.append("Blank page." if pix.is_unicolor else
                                  "No extractable text. Check the scan or supply a transcription.")
                try:
                    candidates = figure_candidates(page, CAPTION)
                except PAGE_ERROR as exc:
                    issues.append("Automatic crop unavailable, inspect the region manually: " + str(exc))
            except PAGE_ERROR as exc:
                issues.append("Page inspection failed: " + str(exc))
            pages.append(indexed_page(i+1, body, candidates, issues))
    return pages


def discover_design(case, inbox):
    """Select a design only when its role is clear from the case or input files."""
    if case.get("template") or case.get("starting_deck"):
        return case
    decks = sorted(p.relative_to(inbox).as_posix() for p in inbox.rglob("*") if p.is_file()
                   and p.suffix.lower() in (".potx", ".pptx") and not p.name.startswith("~$"))
    templates = [name for name in decks if name.lower().endswith(".potx") or
                 re.search(r"template|theme|master", Path(name).stem, re.I)]
    if len(templates) == 1:
        return dict(case, template=templates[0])
    if len(decks) == 1:
        role = "starting_deck" if re.search(r"prior|draft|starting|original", decks[0], re.I) else "template"
        return dict(case, **{role: decks[0]})
    return case


def excerpts(index):
    """Prefer complete, compact sentences from different physical pages."""
    pages = []
    for paper in index["papers"]:
        for page in paper["pages"]:
            body = page["text"].strip()
            if not body:
                continue
            spans = []
            for piece in sentences_of(body):
                # A very long sentence can supply several contiguous word-bounded excerpts.
                piece = piece.strip()
                while piece:
                    end = len(piece)
                    if len(normal(piece)) > 195:
                        boundaries = [m.start() for m in re.finditer(r"\s+", piece[:195])]
                        if not boundaries and not CJK.search(piece[:195]):
                            break
                        end = boundaries[-1] if boundaries else 195
                    chunk, piece = piece[:end].strip(), piece[end:].strip()
                    if chunk and any(ch.isalnum() for ch in chunk):
                        spans.append(chunk)
            if spans:
                spans.sort(key=lambda line: (len(normal(line)) < 25, not any(c.isdigit() for c in line)))
                pages.append([(paper["file"], page["page"], line) for line in spans])
    return [group[k] for k in range(max(map(len, pages), default=0)) for group in pages if k < len(group)]


def starter(case, index):
    """Create a runnable review outline without supplying unreported findings."""
    plan = {key: value for key, value in case.items() if key not in ("case_id", "output_contract")}
    for role in ("template", "starting_deck"):
        if role not in index["templates"]:
            plan.pop(role, None)  # Never promote an unreadable auto-discovered design into a plan.
    brief = index["brief_constraints"]
    plan.setdefault("language", brief["language"])
    zh = plan["language"] == "zh"
    files = [row["file"] for row in index["papers"] if any(normal(p["text"]) for p in row["pages"])]
    if not files:
        index["warnings"].append("No readable passage was found. Supply a reviewed text transcription.")
        return plan
    if not any(key in plan for key in ("paper", "papers", "source")):
        if len(files) == 1:
            plan["paper"] = files[0]
        else:
            plan["papers"] = files
    if not plan.get("opening"):
        title = normal(Path(files[0]).stem.replace("_", " ").replace("-", " "))
        if (not title or len(title) > 90 or str(case["case_id"]).casefold() in title.casefold()
                or title.casefold() in {"paper", "article", "source"}):
            title = "Review of the supplied paper"
        plan["opening"] = dict(subject=title, credit="Research seminar",
                               speech=dict(explain="Introduce the source and its research question.",
                                           qualify="Distinguish the authors’ findings from interpretation.",
                                           bridge="Begin with the evidence in its original context."))
        if zh:
            plan["opening"] = dict(subject="论文研读" if title == "Review of the supplied paper" else title,
                                   credit="学术报告", speech=dict(explain="介绍论文提出的研究问题。",
                                   qualify="区分作者的实测结果与解释。", bridge="先回到论文中的原始证据。"))
    limits = index["limits"]
    if not plan.get("sections"):
        excerpts_found = excerpts(index)
        if not excerpts_found:
            index["warnings"].append("No readable passage was found. Supply a reviewed text transcription.")
            return plan
        hint = brief.get("slide_count", 0)
        cap = min(limits["max_slides"] or 100, (limits["duration_seconds"] or 500)//5,
                  brief.get("max_slides", 100))
        count = limits["slide_count"] or max(2, min(cap, hint or min(5, len(excerpts_found)+1)))
        if count > len(excerpts_found)+1:
            index["warnings"].append("The requested count reuses passages. Review each slide's emphasis.")
        plan["sections"] = []
        prompts = (
            ("Study context", "Read the passage in its original setting",
             "Identify the question addressed by this passage.", "Keep the scope of the source in view."),
            ("Reported observations", "Check what the authors recorded",
             "Explain how the authors describe their observation.", "Identify any uncertainty the passage leaves open."),
            ("Interpretation", "Separate observation from inference",
             "Relate the passage to the research question.", "Avoid extending the claim beyond the cited setting."),
            ("Evidence limits", "Consider what remains unresolved",
             "Discuss which questions the excerpt can answer.", "Keep any untested explanation provisional."))
        if zh:
            prompts = (
                ("研究背景", "结合上下文阅读原文", "说明这一段试图回答的问题。", "交代原文讨论的范围。"),
                ("观察结果", "核对作者记录的现象", "解释作者如何描述这一现象。", "指出原文未交代的不确定性。"),
                ("研究解释", "区分观察与推断", "将证据与研究问题联系起来。", "避免将结论外推到其他条件。"),
                ("证据边界", "说明尚待解决的问题", "概括现有证据能够回答的问题。", "保留尚未验证的解释。"))
        for ix in range(max(1, count-1)):
            file, page, quote = excerpts_found[ix % len(excerpts_found)]
            heading, beat, explain, qualify = prompts[ix % len(prompts)]
            if ix >= len(prompts):
                heading += f"（{ix+1}）" if zh else f" in passage {ix+1}"
            bridge = ("Close with the limits of the cited evidence." if ix == count-2
                      else "Turn to the next passage for context.")
            if zh:
                bridge = "最后归纳证据的适用边界。" if ix == count-2 else "接下来结合下一段原文继续分析。"
            plan["sections"].append(dict(assertion=heading, beats=[beat],
                                         support=dict(file=file, page=page, kind="excerpt",
                                                      attribution="原论文" if zh else "Source paper", quote=quote),
                                         speech=dict(explain=explain, qualify=qualify, bridge=bridge)))
    supplied = [plan["opening"], *plan["sections"]]
    if not limits["duration_seconds"] and not all(page.get("seconds") for page in supplied):
        duration = brief.get("duration_seconds", 0)
        plan["talk_seconds"] = duration if 5*len(supplied) <= duration <= 86400 else 30 * len(supplied)
    return plan


def inspect_case(case, inbox):
    sources = source_names(case, inbox)
    images = [p.relative_to(inbox).as_posix() for p in sorted(inbox.rglob("*"))
              if p.is_file() and p.suffix.lower() in PICTURES]
    require(sources or images, "Supply a readable paper for intake")
    files, warnings, templates, figures = [], [], {}, []
    for name in dict.fromkeys(sources + images):
        path = safe_child(inbox, name)
        image = path.suffix.lower() in PICTURES
        try:
            pages = page_index(path)
        except PAGE_ERROR as exc:
            pages = [indexed_page(1, "", uncertainty=[f"Cannot inspect attachment ({type(exc).__name__}): {exc}"])]
        record = dict(file=name, sha256=digest(path), pages=pages)
        (figures if image else files).append(record)
        for row in pages:
            if not image and not normal(row["text"]) and not row["uncertainty"]:
                row["uncertainty"].append("No extractable text. Supply a reviewed transcription.")
            warnings.extend(f'{name} page {row["page"]}: {issue}' for issue in row["uncertainty"])
    for key in ("template", "starting_deck"):
        if case.get(key):
            path = safe_child(inbox, case[key])
            try:
                summary = inspect_template(path)
            except PAGE_ERROR as exc:
                warnings.append(f'{case[key]}: template inspection failed ({type(exc).__name__}): {exc}')
                continue
            templates[key] = summary
            warnings.extend(summary["fonts"]["warnings"])
            warnings.extend("Frozen AutoFit conflict in " + name for name in summary["frozen_autofit"])
    text = next((text for paper in files
                 if normal(text := "\n".join(page["text"] for page in paper["pages"][:3])[:12000])), "")
    brief = brief_constraints(case, inbox, text)
    if "ambiguous" in brief:
        warnings.append("Check conflicting suggestions in task.md: " + ", ".join(brief["ambiguous"]))
    return dict(limits=limits(case), brief_constraints=brief, language=brief["language"], papers=files,
                illustrations=figures, templates=templates, warnings=warnings)


def digest_markdown(index):
    lines = ["# Paper intake", "", "## Brief suggestions (task.md)", ""]
    def esc(s):
        return str(s).replace("|", "&#124;").replace("\n", " ")
    for key, value in index["brief_constraints"].items():
        lines.append(f"- {key} = {esc(value)}")
    lines += ["", "## Physical pages and figure_candidates", "",
              "| Paper | Physical page | Caption or opening text | Normalized regions and captions |",
              "|---|---:|---|---|"]
    for paper in index["papers"] + index["illustrations"]:
        for row in paper["pages"]:
            text = " / ".join(row["captions"]) or normal(row["text"])[:180] or "No text found"
            crops = " / ".join(f'{json.dumps(c["region"])} {esc(c["caption"])}' for c in row["figure_candidates"])
            lines.append(f'| {esc(paper["file"])} | {row["page"]} | {esc(text)} | {crops} |')
    for name, template in index["templates"].items():
        lines += ["", "## " + name.replace("_"," ").title(), "",
                  f'{esc(template["file"])} contains {len(template["slides"])} slides and {len(template["layouts"])} layouts.',
                  f'Cover layout {template["cover_layout"]}, content layout {template["content_layout"]}, '
                  f'safe_region {template["safe_region"]}.',
                  "Dark background detected." if template["dark_background"] else "No dark solid background detected."]
    lines += ["", "## Structured constraints", ""]
    for key, value in index["limits"].items():
        if value is not None:
            lines.append(f'- {key.replace("_"," ").capitalize()} = {value}')
    lines.extend("- " + esc(w) for w in index["warnings"])
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Index physical paper pages, captions and design parts.")
    parser.add_argument("--inbox", type=Path, default=Path("/input"))
    parser.add_argument("--bench", type=Path, default=Path("/app/work"))
    args = parser.parse_args()
    try:
        from assemble_briefing import intake
        intake(args.inbox.resolve(), args.bench.resolve())
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.error(str(exc))
