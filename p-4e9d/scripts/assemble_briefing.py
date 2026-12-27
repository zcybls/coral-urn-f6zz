import sys; sys.dont_write_bytecode = True

import argparse
import delivery
from delivery import contract_parts, delivery_result
from copy import deepcopy
from difflib import SequenceMatcher
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile
import unicodedata
from zipfile import BadZipFile, ZipFile
import xml.etree.ElementTree as ET

try:
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
    from pptx.util import Pt
    from pptx.oxml.xmlchemy import OxmlElement
except ImportError:
    Presentation = None

try:
    from source_trace import check_evidence, capture_figure, decoded_text, normalize_speech
    from empirical_bars import (draw_bars, chart_series, audit_bars, draw_table, audit_table, wcag_contrast,
                                readable_ink, luminance, A, C)
    from paper_intake import background_color, discover_design, starter, theme_fills
    from talk_proof import inspect_talk, rehearsal_audits
    from paper_intake import (limits, resolve_plan, lock_design, inspect_case, digest_markdown,
                              inspect_template, template_stream, slide_changes, frozen_parts, autofit_conflicts)
    from evidence_bundle import package_name, replay, report
except ImportError:
    raise


BADGES = {"excerpt": "[Source passage]", "schematic": "[Schematic]", "prior": "[Prior baseline]", "measured": "[Empirical]"}
CUES = (("explain", "Interpretation"), ("qualify", "Boundary"), ("bridge", "Transition"))
ZH_BADGES = {"excerpt": "[原文摘录]", "schematic": "[示意图]", "prior": "[前人基线]", "measured": "[实测证据]"}
ZH_CUES = (("explain", "解读"), ("qualify", "适用边界"), ("bridge", "过渡衔接"))
NAVY, TEAL, SLATE, MIST = "143752", "087F79", "365366", "EAF5F3"


def need(condition, reason):
    if not condition:
        raise ValueError(reason)


def find_file(base, member):
    need(isinstance(member, str) and member and not re.search(r"^[/\\]|^[a-zA-Z]:", member)
         and ".." not in re.split(r"[/\\]", member), "Use input-relative files")
    f = (base / member).resolve()
    need(base in f.parents and f.is_file(), "Missing file or outside case directory")
    return f


def hash_content(f):
    checksum = hashlib.sha256()
    with f.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 19), b""):
            checksum.update(block)
    return checksum.hexdigest()


def seal_source(base):
    results = {}
    for item in sorted(base.rglob("*")):
        need(not item.is_symlink(), "Linked attachments cannot be verified")
        if item.is_file():
            results[item.relative_to(base).as_posix()] = hash_content(item)
    return results


def load_spec(file):
    def duplicates(pairs):
        obj = dict(pairs)
        need(len(obj) == len(pairs), "Duplicate member in talk specification")
        return obj
    return json.loads(decoded_text(file), object_pairs_hook=duplicates)


def output_text(path, obj):
    body = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        handle.write((body.rstrip("\n") + "\n").encode("utf-8"))
    pending = Path(handle.name)
    try:
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def contract_state(meta, products, gaps, folder=None):
    return delivery_result(meta, products, gaps, meta.get("aliases", {}) if products else {}, folder)


def compact(value):
    return "".join(c.casefold() for c in value if c.isalnum())


def phrase(value, max_size):
    need(isinstance(value, str) and value.strip() and len(value) <= max_size and
         not any(unicodedata.category(c) == "Cc" for c in value), "Check length or empty text")
    return value.strip()


def allocate(total, durations, weights):
    need(type(total) is int and total > 0, "Use a positive whole number of seconds")
    need(len(weights) == len(durations) and len(weights) >= 2, "A talk needs a cover and evidence")
    if any(d is not None for d in durations):
        need(all(type(d) is int and d > 0 for d in durations) and sum(durations) == total,
             "Provide a positive allocation for each page summing to the total duration")
        return durations
    need(total >= len(weights) * 5, "Fewer than five seconds per slide. Reduce the page count")
    free = total - len(weights) * 5
    shares = [free * w / sum(weights) for w in weights]
    assigned = [5 + int(x) for x in shares]
    order = sorted(range(len(weights)), key=lambda i: -(shares[i] % 1))
    for i in order[:total - sum(assigned)]:
        assigned[i] += 1
    return assigned


def distinct_cue(cue, visible):
    """Reject readings of whole labels or several bullets, allowing a term inside an explanation."""
    phrase = compact(cue)
    labels = {compact(t) for t in visible if compact(t)}
    if phrase in labels:
        return False
    for label in labels:
        if min(len(label), len(phrase)) >= .8 * max(len(label), len(phrase)):
            if SequenceMatcher(None, phrase, label, autojunk=False).ratio() >= .9:
                return False
    # Count copied text once, even for nested labels (e.g. an analyte and its full name).
    remainder = phrase
    for label in sorted(labels, key=len, reverse=True):
        if len(label) >= 4 and label in remainder:
            remainder = remainder.replace(label, " ", 1)
    return len(remainder.strip()) > .18 * len(phrase)


def on_cover(identity, words):
    token = re.escape(str(identity))
    if str(identity).isascii():
        token = r"(?<![A-Za-z0-9_])" + token + r"(?![A-Za-z0-9_])"
    return re.search(token, " ".join(words), re.I) is not None


def plan_talk(job, incoming, media, warnings=None):
    def quality(ok, message):
        if not ok:
            if warnings is None:
                raise ValueError(message)
            warnings.append("Slide %d. %s" % (number, message))

    job = resolve_plan(job, incoming)
    sections = job["sections"]
    need(isinstance(sections, list) and sections, "Supply evidence for at least one content slide")
    need(len(sections) + 1 == job.get("page_target", len(sections)+1), "Wrong requested page count")
    opener = job["opening"]
    words = [phrase(opener["subject"], 115), phrase(opener["credit"], 120)]
    identity = str(job["case_id"])
    need(identity and not on_cover(identity, words + list(normalize_speech(opener["speech"]).values())),
         "Remove the internal identifier from the cover")
    cues = [opener] + sections
    proofs, routes, extras = [], ["cover"], {}
    claims, narration = set(), set()
    for number, part in enumerate(cues, 1):
        visible = words
        if number > 1:
            statement = phrase(part["assertion"], 140)
            quality(compact(statement) not in claims, "Repeated slide assertion")
            claims.add(compact(statement))
            beats = part.get("beats")
            need(isinstance(beats, list) and 1 <= len(beats) <= 4, "Provide one to four concise beats")
            visible = [statement] + [phrase(b, 140) for b in beats]
            quality(len(set(map(compact, visible))) == len(visible), "Repeated visible claim")
            routes_here = [k for k in ("plot", "illustration", "diagram", "table") if k in part]
            need(len(routes_here) <= 1, "Select a single evidence channel per slide")
            choice = routes_here[0] if routes_here else "quotation"
            routes.append(choice)
            proof = check_evidence(incoming, part)
            need(proof["kind"] in BADGES, "Unrecognized evidence class")
            if choice == "diagram":
                need(proof["kind"] == "schematic" and isinstance(part["diagram"], list)
                     and 2 <= len(part["diagram"]) <= 5, "Use two to five supplied schematic stages")
                visible.extend(phrase(s, 45) for s in part["diagram"])
            if choice == "plot":
                need(proof["kind"] != "schematic", "A schematic cannot supply measured bars")
            if choice == "quotation":
                quality(len(proof["quote"]) <= 245, "Check the long passage for readability")
                quality(compact(proof["quote"]) not in set(map(compact, visible)),
                     "Choose distinct commentary for the quoted passage")
            if choice == "illustration":
                art = proof.get("illustration") or part["illustration"]
                path = find_file(incoming, art["file"])
                standalone = path.suffix.lower() in {".png", ".jpg", ".jpeg"}
                need(standalone or (art["file"] == proof["file"] and art.get("page") == proof["page"]),
                     "Figure and evidence must be on the cited source page")
                target = media / ("excerpt-%02d.png" % number)
                crop = capture_figure(path, target, art.get("page", 1), art.get("region"), art.get("caption"))
                need(crop["dpi"] >= 220, "Insufficient figure sampling density")
                proof["image"] = dict(crop, source=art["file"], source_sha256=hash_content(path),
                                      file="figures/" + target.name, sha256=hash_content(target))
                extras[number] = (target, crop)
            if choice == "quotation":
                visible.append(proof["quote"])
            if choice == "table":
                visible += proof["table"]["headers"] + [v for row in proof["table"]["rows"] for v in row]
            if choice == "plot":
                visible.extend(part["plot"]["categories"])
                visible.extend(row["legend"] for row in chart_series(part["plot"]))
            proofs.append(dict(proof, slide=number, assertion=statement, channel=choice))
        spoken = [line for line in normalize_speech(part["speech"]).values() if line]
        need(any(distinct_cue(line, visible) for line in spoken), "Speaker notes repeat the slide")
        for cue in spoken:
            digest = compact(cue)
            quality(bool(digest) and digest not in narration, "Missing or recycled speaking cue")
            quality(distinct_cue(cue, visible), "Speaker notes repeat the slide")
            narration.add(digest)
    pacing = allocate(job["talk_seconds"], [p.get("seconds") for p in cues],
                      [1] + [4 if r in ("plot", "illustration", "table") else 3 for r in routes[1:]])
    return proofs, routes, extras, pacing


def locator(row, zh):
    attribution = row["attribution"]
    if zh and attribution == "Source paper":
        attribution = "原论文"
    page = "第 %d 页" % row["page"] if zh else "p. %d" % row["page"]
    return "  ·  ".join([attribution, row["file"], page])


def note_blocks(job, proofs, pacing):
    zh = job.get("language") == "zh"
    detail, markdown = [], ["# 演讲稿" if zh else "# Speaker notes", ""]
    for index, page in enumerate([job["opening"]] + job["sections"]):
        heading = page["assertion"] if index else page["subject"]
        body = [("时长 · %d 秒" if zh else "Time budget · %d s") % pacing[index]]
        speech = normalize_speech(page["speech"])
        body += [title + " — " + speech[key] for key, title in (ZH_CUES if zh else CUES) if speech[key]]
        if index:
            body.append(("来源 — " if zh else "Source — ") + locator(proofs[index-1], zh))
        detail.append("\n".join(body))
        markdown += ["## %d. %s" % (index+1, heading), "", detail[-1], ""]
    return detail, "\n".join(markdown)


def evidence_wording(proof, zh=False):
    if proof.get("paraphrase"):
        return ("摘要 — " if zh else "Summary — ") + proof["quote"]
    return "“" + proof["quote"] + "”"


def to_rgb(hexcode):
    return RGBColor.from_string(hexcode)


def template_surface(slide):
    """Read an explicit slide, layout or master fill without editing the inherited design."""
    layout = slide.slide_layout
    master = layout.slide_master
    colors = {}
    for rel in master.part.rels.values():
        if not rel.is_external and rel.reltype.endswith("/theme"):
            theme = ET.fromstring(rel.target_part.blob)
            colors["_theme_fills"] = theme_fills(theme)
            for scheme in theme.iter(A + "clrScheme"):
                for role in scheme:
                    if len(role):
                        colors[role.tag.split("}")[-1]] = role[0].get("lastClr", role[0].get("val"))
    mapping = master._element.find("./{*}clrMap")
    if mapping is not None:
        colors.update({name: colors.get(value) for name, value in mapping.attrib.items()})
    for layer in (slide, layout, master):
        if layer._element.find("./{*}cSld/{*}bg") is not None:
            bg = background_color(layer._element, colors)
            return bg.upper() if bg and re.fullmatch("[0-9A-Fa-f]{6}", bg) else None
    return None


def carry_background(example, slide):
    """Retain a sample slide's explicit fill, including its embedded picture relationships."""
    original = example._element.find("./{*}cSld/{*}bg")
    if original is None:
        return
    bg = deepcopy(original)
    for node in bg.iter():
        for key, value in node.attrib.items():
            if key.startswith("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"):
                rel = example.part.rels[value]
                need(not rel.is_external, "Use embedded template background images")
                node.set(key, slide.part.relate_to(rel.target_part, rel.reltype))
    slide._element.find("./{*}cSld").insert(0, bg)


def contrast_entry(page, name, ink, surface):
    ratio = wcag_contrast(ink, surface)
    return dict(page=page, key=name, foreground=ink, background=surface,
                ratio=round(ratio, 4), passed=ratio >= 4.5)


def audit_contrast(deck):
    """Read the saved sRGB values, including table cells and chart labels."""
    records = []
    for page, slide in enumerate(deck.slides, 1):
        surface = template_surface(slide)
        panels = []

        def behind(shape):
            for panel in reversed(panels):
                if (panel.left <= shape.left + 2 and panel.top <= shape.top + 2 and
                    panel.left + panel.width >= shape.left + shape.width - 2 and
                    panel.top + panel.height >= shape.top + shape.height - 2):
                    return str(panel.fill.fore_color.rgb)
            need(surface, "Text on an unresolved background needs an opaque local panel")
            return surface

        for item in slide.shapes:
            if item.has_table:
                for i, row in enumerate(item.table.rows, 1):
                    for j, cell in enumerate(row.cells, 1):
                        color = str(cell.fill.fore_color.rgb)
                        for para in cell.text_frame.paragraphs:
                            for run in para.runs:
                                records.append(contrast_entry(page, f"Table row {i}, column {j}",
                                                              str(run.font.color.rgb), color))
            elif item.has_chart:
                tree = item.chart._chartSpace
                background = tree.find(C+"spPr/"+A+"solidFill/"+A+"srgbClr")
                color = background.get("val") if background is not None else behind(item)
                for font in tree.iter(A + "defRPr"):
                    ink = font.find(A + "solidFill/" + A + "srgbClr")
                    if ink is not None:
                        records.append(contrast_entry(page, item.name, ink.get("val"), color))
            elif item.has_text_frame and item.text:
                color = behind(item)
                for para in item.text_frame.paragraphs:
                    for run in para.runs:
                        records.append(contrast_entry(page, item.name, str(run.font.color.rgb), color))
            elif item.name == "Quotation panel" or item.name.startswith(("Process ", "Reading panel ")):
                panels.append(item)
    need(records, "The saved presentation has no readable text")
    return {"threshold": 4.5, "minimum": min(r["ratio"] for r in records),
            "passed": all(r["passed"] for r in records), "checks": records}


class LecturePage:
    def __init__(self, canvas, parent, page, frames, reduction, existing=None):
        self.page, self.frames, self.reduction = page, frames, reduction
        self.slide = canvas.slides.add_slide(parent) if existing is None else existing
        samples = getattr(canvas, "_background_samples", [])
        if samples:
            carry_background(samples[min(page-1, len(samples)-1)], self.slide)
        if existing is not None:
            # Rebuild the scientific layer in its original page slot and layout.
            for item in list(existing.shapes):
                item._element.getparent().remove(item._element)
            for child in list(existing._element):
                if child.tag.split("}")[-1] in ("transition", "timing"):
                    existing._element.remove(child)
            background = existing._element.find("./{*}cSld/{*}bg")
            keep = {v for node in background.iter() for v in node.attrib.values()} if background is not None else set()
            for link in list(existing.part.rels.values()):
                if link.rId not in keep and not link.reltype.endswith(("/slideLayout", "/notesSlide")):
                    existing.part.drop_rel(link.rId)
            if existing.has_notes_slide:
                for item in list(existing.notes_slide.shapes):
                    if not item.is_placeholder:
                        item._element.getparent().remove(item._element)
        for item in list(self.slide.placeholders):
            item._element.getparent().remove(item._element)
        self.zh = getattr(canvas, "_zh", False)
        width, height = canvas.slide_width.pt, canvas.slide_height.pt
        need(.5 <= min(width / 960, height / 540) <= 3, "Use a standard presentation canvas")
        part = str(self.slide.slide_layout.part.partname).lstrip("/")
        design = getattr(canvas, "_design", {})
        info = next((row for row in design.get("layout_info", []) if row["part"] == part), {})
        region = info.get("safe_region", [0, 0, 1, 1])
        need(region, "The selected layout has no free content area")
        x, y, u, v = region
        self.width, self.height = width*(u-x), height*(v-y)
        self.top = y*height
        self.scale = min(self.width / 960, self.height / 540)
        self.margin = x*width + .058*self.width
        self.room = .884*self.width
        if not design:
            self.surface = NAVY if page == 1 else "FFFFFF"
            self.fill_surface(self.surface)
            return
        actual = template_surface(self.slide)
        if actual and not info.get("complex_background"):
            self.surface = actual
            return
        # Leave margins, decoration and gaps open to the inherited gradient or image.
        self.surface = "F7FAFC"
        bands = [(.185, .88)] if page == 1 else [(.025, .315), (.327, .873), (.885, .986)]
        for n, (start, end) in enumerate(bands):
            self.patch("Reading panel %d" % n, (self.margin-.015*self.width,
                       self.top+start*self.height, self.room+.03*self.width, (end-start)*self.height), self.surface)

    def fill_surface(self, color):
        bg = self.slide.background.fill
        bg.solid()
        bg.fore_color.rgb = to_rgb(color)

    def patch(self, key, rect, hue, shape=MSO_SHAPE.RECTANGLE if Presentation else None):
        item = self.slide.shapes.add_shape(shape, *(Pt(n) for n in rect))
        item.name = key
        item.fill.solid()
        item.fill.fore_color.rgb = to_rgb(hue)
        item.line.fill.background()
        item.text_frame.auto_size = MSO_AUTO_SIZE.NONE
        return item

    def track(self, key, rect, kind, content="", size=0):
        self.frames.append({"key": key, "page": self.page, "box": list(rect),
                            "kind": kind, "text": content, "points": size})

    def label(self, key, rect, value, size, hue=NAVY, heavy=False, center=False, floor=13):
        item = self.slide.shapes.add_textbox(*(Pt(n) for n in rect))
        item.name = key
        body = item.text_frame
        body.word_wrap = True
        body.auto_size = MSO_AUTO_SIZE.NONE
        body.margin_bottom = body.margin_top = body.margin_left = body.margin_right = Pt(0)
        body.vertical_anchor = MSO_ANCHOR.MIDDLE
        points = round(max(floor*self.scale, (size-self.reduction)*self.scale), 2)
        p = body.paragraphs[0]
        p.space_before = p.space_after = Pt(0)
        p.line_spacing = 1.05
        p.alignment = PP_ALIGN.CENTER if center else PP_ALIGN.LEFT
        run = p.add_run()
        run.text = value
        run.font.bold = heavy
        run.font.name = "Calibri"
        background = MIST if key.startswith("Stage ") or key == "Evidence passage" else self.surface
        run.font.color.rgb = to_rgb(readable_ink(hue, background))
        run.font.size = Pt(points)
        self.track(key, rect, "text", value, points)

    def opening(self, intro):
        m, w, h = self.margin, self.room, self.height
        self.patch("Cover accent", (m, self.top+h*.22, w*.13, h*.012), "60D2BC")
        self.label("Subject", (m, self.top+h*.265, w*.94, h*.36), intro["subject"], 43,
                   "FFFFFF", True, floor=26)
        self.label("Credit", (m, self.top+h*.675, w, h*.17), intro["credit"], 21, "B9E2DE")

    def header(self, part, proof):
        m, w, h = self.margin, self.room, self.height
        badge = (ZH_BADGES if self.zh else BADGES)[proof["kind"]]
        if proof["kind"] == "prior":
            badge += "  " + proof["attribution"]
        self.label("Evidence class", (m, self.top+h*.045, w, h*.065), badge, 15, TEAL, True, floor=12)
        self.label("Assertion", (m, self.top+h*.115, w, h*.18), part["assertion"], 30, NAVY, True, floor=21)
        self.patch("Section keyline", (m, self.top+h*.308, w, 1.25), "B5CDCF")
        self.patch("Footer keyline", (m, self.top+h*.893, w, 1), "CEDDDD")
        self.label("Citation", (m, self.top+h*.9, w*.91, h*.074), locator(proof, self.zh), 13, SLATE, floor=10)
        self.label("Folio", (m+w*.93, self.top+h*.9, w*.07, h*.074), "%02d" % self.page,
                   13, TEAL, True, True, floor=10)

    def statements(self, notes, box, horizontal=False):
        x, y, w, h = box
        count = len(notes)
        for index, note in enumerate(notes):
            width = w/count if horizontal else w
            height = h if horizontal else h/count
            left = x + (index*width if horizontal else 0)
            top = y + (0 if horizontal else index*height)
            self.patch("Evidence tick %d" % index,
                       [left, top+height*.22, 3*self.scale, height*.56], "39A693")
            self.label("Observation %d" % (index+1), (left+13*self.scale, top+height*.04,
                       width-21*self.scale, height*.92), note, 19, SLATE, floor=14)

    def stages(self, names, box):
        x, y, w, h = box
        gap = 30*self.scale
        span = (w-gap*(len(names)-1))/len(names)
        for idx, title in enumerate(names):
            left = x + idx*(span+gap)
            self.patch("Process %d" % idx, (left, y, span, h), MIST)
            self.label("Stage %d" % idx, (left+5, y+3, span-10, h-6), title,
                       18, NAVY, True, True)
            if idx:
                self.patch("Progress %d" % idx, (left-gap*.78, y+h*.38, gap*.56, h*.24),
                           TEAL, MSO_SHAPE.CHEVRON)

    def evidence(self, part, proof, image):
        self.header(part, proof)
        m, w, h = self.margin, self.room, self.height
        route = proof["channel"]
        if route == "diagram":
            self.stages(part["diagram"], (m, self.top+h*.385, w, h*.18))
            self.statements(part["beats"], (m, self.top+h*.61, w, h*.225), True)
            return
        full = route == "table" or (route == "illustration" and image[1]["aspect"] >= 2.35)
        if full:
            left = [m, self.top+h*.335, w, h*.34]
            right = [m, self.top+h*.691, w, h*.17]
        else:
            left = [m, self.top+h*.347, w*.615, h*.5]
            right = [m+w*.645, self.top+h*.347, w*.355, h*.5]
        if route == "table":
            cells = draw_table(self.slide, left, proof["table"], self.surface, self.scale, self.reduction)
            for key, rect, value, size, _ in cells:
                self.track(key, rect, "text", value, size)
        elif route == "plot":
            draw_bars(self.slide, left, part["plot"], dark=luminance(self.surface) < .18, background=self.surface)
            self.track("原生图表" if self.zh else "Native chart", left, "chart")
        elif route == "illustration":
            src, meta = image
            x, y, dx, dy = left
            width = min(dx, dy * meta["aspect"])
            height = width / meta["aspect"]
            frame = (x+(dx-width)/2, y+(dy-height)/2, width, height)
            self.slide.shapes.add_picture(str(src), *(Pt(n) for n in frame))
            self.track("原文图件" if self.zh else "Paper crop", frame, "picture")
        else:
            self.patch("Quotation panel", left, MIST)
            x, y, dx, dy = left
            self.label("Evidence passage", (x+17, y+10, dx-34, dy-20),
                       evidence_wording(proof, self.zh), 21, NAVY, floor=14)
        self.statements(part["beats"], right, full)

    def annotate(self, wording, duration):
        self.slide.notes_slide.notes_text_frame.text = wording
        element = self.slide._element
        timing = OxmlElement("p:transition")
        timing.set("advTm", str(duration*1000))
        timing.set("advClick", "1")
        element.insert_element_before(timing, "p:timing", "p:extLst")


def new_deck(job, incoming):
    base = job.get("template") or job.get("starting_deck")
    if base:
        canvas = Presentation(template_stream(find_file(incoming, base)))
        canvas._design = inspect_template(find_file(incoming, base))
        if job.get("template"):
            canvas._background_samples = list(canvas.slides)
        sequence = canvas.slides._sldIdLst
        keep = 0 if job.get("template") else len(job["sections"]) + 1
        for item in list(sequence)[keep:]:
            canvas.part.drop_rel(item.rId)
            sequence.remove(item)
    else:
        canvas = Presentation()
        canvas.slide_width, canvas.slide_height = Pt(960), Pt(540)
    layout = next((i for i, node in enumerate(canvas.slide_layouts)
                   if node._element.get("type") == "blank"), 0)
    canvas._zh = job.get("language") == "zh"
    design = getattr(canvas, "_design", {})
    position = job.get("layout_index", design.get("content_layout", layout))
    need(type(position) is int and 0 <= position < len(canvas.slide_layouts), "Bad layout index")
    cover = job.get("layout_index", design.get("cover_layout", position))
    canvas._cover_layout = canvas.slide_layouts[cover]
    return canvas, canvas.slide_layouts[position]


def verify_pages(file, job, proofs, notes, pacing):
    job = resolve_plan(job)
    zh = job.get("language") == "zh"
    badges = ZH_BADGES if zh else BADGES
    deck = Presentation(str(file))
    need(len(deck.slides) == len(notes) == len(pacing), "Saved page count changed")
    actual_time = 0
    plots = {}
    with ZipFile(file) as pkg:
        need(pkg.testzip() is None, "Invalid presentation archive")
        for ix, slide in enumerate(deck.slides, 1):
            inner = ET.fromstring(pkg.read(str(slide.part.partname).lstrip("/")))
            transition = inner.find("{*}transition")
            need(transition is not None and int(transition.get("advTm")) == pacing[ix-1]*1000,
                 "Timing was lost on page %d" % ix)
            actual_time += int(transition.get("advTm"))
            need(slide.has_notes_slide and slide.notes_slide.notes_text_frame.text == notes[ix-1],
                 "Speaker cues changed on page %d" % ix)
            items = [shape.text for shape in slide.shapes if shape.has_text_frame]
            if ix == 1:
                need(not on_cover(job["case_id"], items),
                     "Internal case identifier on the cover")
                need(all(job["opening"][key] in items for key in ("subject", "credit")), "Cover text changed")
                continue
            evidence = proofs[ix-2]
            need(all(s in items for s in job["sections"][ix-2]["beats"]), "Visible observation changed")
            if evidence["channel"] == "quotation":
                need(evidence_wording(evidence, zh) in items, "Visible quotation changed")
            if evidence["channel"] == "diagram":
                need(all(s in items for s in evidence["diagram"]), "Schematic stage changed")
            need(locator(evidence, zh) in items, "Source footer changed")
            need(items.count(evidence["assertion"]) == 1, "Missing or duplicated assertion")
            need(any(s.startswith(badges[evidence["kind"]]) for s in items),
                 "Evidence badge is missing")
            if evidence["kind"] == "prior":
                need(any(evidence["attribution"] in s and s.startswith(badges["prior"])
                         for s in items), "Prior authorship is missing")
            if evidence["channel"] == "table":
                audit_table(slide, evidence["table"])
            if evidence["channel"] == "plot":
                plots[ix] = job["sections"][ix-2]["plot"]
            if evidence["channel"] == "illustration":
                pics = [p for p in slide.shapes if p._element.tag.endswith("}pic")]
                need(len(pics) == 1 and hashlib.sha256(pics[0].image.blob).hexdigest()
                     == evidence["image"]["sha256"], "Picture no longer matches the cited crop")
    need(actual_time == job["talk_seconds"] * 1000, "Narration timing mismatch")
    return audit_bars(file, plots)


def compose_attempt(job, incoming, proofs, images, pacing, notes, reductions, trial):
    canvas, layout = new_deck(job, incoming)
    frames = []
    for index, page in enumerate([job["opening"]] + job["sections"], 1):
        old = canvas.slides[index-1] if index <= len(canvas.slides) else None
        parent = canvas._cover_layout if index == 1 else layout
        artist = LecturePage(canvas, parent, index, frames, reductions.get(index, 0), old)
        if index == 1:
            artist.opening(page)
        else:
            artist.evidence(page, proofs[index-2], images.get(index))
        artist.annotate(notes[index-1], pacing[index-1])
    file = trial / "paper-talk.pptx"
    canvas.save(str(file))
    base = job.get("template") or job.get("starting_deck")
    template = find_file(incoming, base) if base else None
    protected = lock_design(file, template, job.get("east_asian_font", "Microsoft YaHei"))
    charts = verify_pages(file, job, proofs, notes, pacing)
    contrast = audit_contrast(Presentation(str(file)))
    geometry = dict(width=canvas.slide_width.pt, height=canvas.slide_height.pt, frames=frames)
    proof = inspect_talk(file, trial, frames, geometry["width"], geometry["height"])
    return {"root": trial, "deck": file, "render": proof, "charts": charts, "geometry": geometry,
            "protected_design": protected, "sha256": hash_content(file), "wcag_contrast": contrast}


def fit_talk(job, incoming, proofs, images, pacing, notes, scratch):
    selected, steps, reductions = None, [], {}
    for attempt in range(3):
        trial = scratch / ("attempt-%d" % attempt)
        trial.mkdir()
        try:
            product = compose_attempt(job, incoming, proofs, images, pacing, notes, reductions, trial)
        except (ValueError, OSError, RuntimeError) as exc:
            if selected is None:
                raise
            steps.append(dict(round=attempt, retained=False, faults=[type(exc).__name__],
                              changes_pt=dict(reductions)))
            break
        review = product["render"]
        accepted = selected is None or (review["mode"] == selected["render"]["mode"]
                                        and review["score"] < selected["render"]["score"])
        steps.append({"round": attempt, "retained": accepted, "score": review["score"],
                      "changes_pt": dict(reductions), "faults": review["issues"]})
        if not accepted:
            break
        selected = product
        pages = {item["page"] for item in review["issues"] if item["page"] > 0}
        if not pages or review["mode"] == "wireframe":
            break
        for page in pages:
            reductions[page] = reductions.get(page, 0) + 1.5
    return selected, steps


def deliver_talk(job, incoming, stage, work):
    job = resolve_plan(job, incoming)
    expected = contract_parts(job.get("output_contract", {}))[1]
    media = stage / "figures"
    media.mkdir(exist_ok=True)
    warnings = []
    proofs, routes, images, pacing = plan_talk(job, incoming, media, warnings)
    notes, markdown = note_blocks(job, proofs, pacing)
    output_text(stage / "reproduce.py", replay(job))
    anchor_status = ("unverified_warning" if any(p["anchor_status"] == "unverified_warning" for p in proofs)
                     else "verified" if proofs else "not_applicable")
    if Presentation is None:
        output_text(stage / "speaker_notes.md", markdown)
        output_text(stage / "evidence_map.json", {"anchor_status": anchor_status, "pages": proofs, "routes": routes, "charts": []})
        return {"notes": "speaker_notes.md", "evidence": "evidence_map.json", "duration": sum(pacing),
                "page_count": len(notes), "channels": routes, "render_mode": "evidence_only"}, [
                    "Install python-pptx to build the editable talk. Evidence and notes are available."]
    chosen, history = fit_talk(job, incoming, proofs, images, pacing, notes, work)
    render = chosen["render"]
    warnings.extend(warning for proof in proofs for warning in proof["warnings"])
    if len(render["previews"]) != len(notes):
        warnings.append("Preview count differs from the saved deck. Check the slide sequence manually.")
    for name in render["previews"] + render.get("png_previews", []) + ([render["pdf"]] if render["pdf"] else []):
        (stage / delivery.relative(name)).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(find_file(chosen["root"], name), stage / name)
    deck_name = package_name(job, expected, ".pptx", chosen["deck"].name)
    deck = stage / deck_name
    deck.parent.mkdir(exist_ok=True, parents=True)
    if render["pdf"]:
        requested = package_name(job, expected, ".pdf", render["pdf"])
        if requested != render["pdf"]:
            (stage / requested).parent.mkdir(exist_ok=True, parents=True)
            (stage / render["pdf"]).replace(stage / requested)
            render["pdf"] = requested
    shutil.copyfile(chosen["deck"], deck)
    need(hash_content(deck) == chosen["sha256"], "The selected proof changed during handoff")
    output_text(stage / "speaker_notes.md", markdown)
    exported = (stage / "speaker_notes.md").read_text(encoding="utf-8")
    need(all(exported.count(block) == 1 for block in notes), "Exported notes differ from PPTX notes")
    output_text(stage / "evidence_map.json", {"anchor_status": anchor_status, "pages": proofs, "routes": routes,
                                             "charts": chosen["charts"]})
    output_text(stage / "talk_frames.json", chosen["geometry"])
    schedule, start = [], 0
    for index, (duration, route) in enumerate(zip(pacing, routes), 1):
        schedule.append({"page": index, "from_second": start, "seconds": duration, "route": route})
        start += duration
    problems, changes = [], []
    contrast = chosen["wcag_contrast"]
    if not contrast["passed"]:
        warnings.append("Some saved text has contrast below 4.5. Check the color audit.")
    if any(f["key"].startswith("Table row ") and f["points"] < 10 for f in chosen["geometry"]["frames"]):
        warnings.append("Small table text. Split this table across additional slides if the count permits.")
    if render["mode"] != "render":
        warnings.append(render["note"] or "Only wireframe evidence is available.")
    for item in render["issues"]:
        if item["page"] > 0 or item.get("key") != "renderer":
            issue = "Page %d / %s" % (item["page"], item["reason"])
            warnings.append(issue)
    base = job.get("template") or job.get("starting_deck")
    if base:
        design = inspect_template(find_file(incoming, base))
        warnings.extend(design["fonts"]["warnings"])
        conflicts = design["frozen_autofit"]
    else:
        with ZipFile(deck) as pkg:
            conflicts = autofit_conflicts(frozen_parts(pkg))
    warnings.extend("Frozen AutoFit conflict in " + name for name in conflicts)
    if job.get("starting_deck"):
        changes = slide_changes(find_file(incoming, job["starting_deck"]), deck)
        output_text(stage / "slide_changes.json", changes)
    output_text(stage / "report.md", report(job, proofs, schedule, warnings, changes, contrast))
    audits = rehearsal_audits(job, schedule, render, contrast, warnings, proofs)
    output_text(stage / "validation.json", {**audits, "anchor_status": anchor_status, "warnings": warnings, "wcag_contrast": contrast,
                                             "render_mode": render["mode"], "page_count": len(notes)})
    hashes = {p.relative_to(stage).as_posix(): hash_content(p) for p in stage.rglob("*") if p.is_file()}
    output_text(stage / "talk_review.json", {**audits, "plan": job, "wcag_contrast": contrast, "schedule": schedule, "duration": start, "passes": history,
                                             "inspection": render, "verified_files": hashes, "warnings": warnings,
                                             "protected_design": chosen["protected_design"],
                                             "frozen_autofit": conflicts, "slide_changes": changes})
    previews = render["previews"]
    pngs = render.get("png_previews", [])
    allowed = delivery.allowed_files(job.get("output_contract"))
    if len(pngs) == len(notes) and (set(pngs) <= set(expected) or
            (allowed is not None and set(pngs) <= allowed and not set(previews) <= allowed)):
        previews = pngs
    values = {"anchor_status": anchor_status, "validation": "validation.json", "deck": deck_name, "notes": "speaker_notes.md", "evidence": "evidence_map.json",
              "review": "talk_review.json", "geometry": "talk_frames.json", "pdf": render["pdf"],
              "previews": previews, "png_previews": pngs, "render_mode": render["mode"], "page_count": len(notes),
              "duration": start, "schedule": schedule, "channels": routes, "chart_checks": chosen["charts"],
              "slide_count": len(notes), "num_slides": len(notes), "duration_seconds": start,
              "talk_seconds": start, "duration_minutes": start / 60, "warnings": warnings,
              "report": "report.md", "reproduce": "reproduce.py", "evidence_map": "evidence_map.json",
              "speaker_notes": "speaker_notes.md", "mode": "adaptation" if job.get("starting_deck") else "new"}
    if job.get("starting_deck"):
        values["slide_changes"] = "slide_changes.json"
    return values, problems


def supplied_value(key, value):
    return not (key in {"sections", "opening", "template", "starting_deck", "paper", "papers"}
                and value in (None, [], {}, ""))


def resolve_job(case, work, plan):
    job = dict(case)
    if plan:
        supplied = load_spec(find_file(work, plan))
        for key, value in supplied.items():
            need(key not in {"case_id", "output_contract"} and
                 (key not in case or not supplied_value(key, case[key]) or case[key] == value),
                 "Plan conflicts with case")
            job[key] = value
    return job


def intake(incoming, work, plan=None):
    need(work != incoming and incoming not in work.parents and work not in incoming.parents,
         "Use disjoint input and work directories")
    case = load_spec(find_file(incoming, "case.json"))
    job = resolve_job(case, work, plan)
    before = seal_source(incoming)
    job = discover_design(job, incoming)
    index = inspect_case(job, incoming)
    outline = starter(job, index)
    need(seal_source(incoming) == before, "Source changed during intake")
    work.mkdir(parents=True, exist_ok=True)
    delivery.replace(work / "talk.starter.json", delivery.encoded(outline))
    output_text(work / "paper_index.json", index)
    output_text(work / "paper_digest.md", digest_markdown(index))
    print(json.dumps(dict(index["limits"], starter="talk.starter.json", warnings=index["warnings"]), ensure_ascii=True))
    return 0


def run_talk(args):
    return delivery.run(args, "paper-evidence-talk",
                        lambda case, src, work: resolve_job(case, work, args.plan),
                        lambda job, src, scratch, stage: deliver_talk(job, src, stage, scratch),
                        snapshot=seal_source, aliases="aliases")


def verify_release(args):
    """Reopen the exact saved deliverables using the resolved build plan and original evidence."""
    incoming, work, release = (delivery.safe(p) for p in (args.inbox, args.bench, args.release))
    case = delivery.read_json(incoming / "case.json")
    receipt = delivery.read_json(release / "result.json")
    sources = seal_source(incoming)
    delivery.verify_receipt(receipt, "paper-evidence-talk", case, sources, release, work / "evidence")
    info = receipt["output_contract_check"]
    allowed = delivery.allowed_files(case.get("output_contract"))
    if allowed is not None:
        need(set(delivery.files(release)) <= allowed, "Unexpected files in restricted output")

    def artifact(name):
        root = release if name in info["artifact_sha256"] else work / "evidence"
        need(name in info["artifact_sha256"] or name in info["evidence_sha256"], "Missing " + name)
        return delivery.safe(root / delivery.relative(name))

    if receipt.get("render_mode", receipt.get("fields", {}).get("render_mode")) == "evidence_only":
        print(json.dumps({"status": receipt["status"], "contract_valid": receipt["contract_valid"],
                          "render_mode": "evidence_only", "uncertainty": receipt["uncertainty"]}))
        return 2
    review = load_spec(artifact("talk_review.json"))
    plan = review["plan"]
    need(all(plan.get(key) == value or not supplied_value(key, value) for key, value in case.items()),
         "Resolved plan differs from case")
    if args.plan:
        need(resolve_plan(resolve_job(case, work, args.plan), incoming) == plan, "Supplemental plan changed")
    evidence = load_spec(artifact("evidence_map.json"))
    proofs = evidence["pages"]
    need(len(proofs) == len(plan["sections"]), "Evidence page count changed")
    for part, recorded in zip(plan["sections"], proofs):
        current = check_evidence(incoming, part)
        need(all(recorded.get(k) == v for k, v in current.items()), "Evidence differs from the cited paper")
    timings = [row["seconds"] for row in review["schedule"]]
    notes, markdown = note_blocks(plan, proofs, timings)
    need(artifact("speaker_notes.md").read_bytes() == markdown.encode("utf-8"), "Exported notes changed")
    file = artifact(package_name(plan, contract_parts(plan.get("output_contract", {}))[1], ".pptx", "paper-talk.pptx"))
    need(Presentation is not None, "Install python-pptx to verify the editable presentation")
    need(verify_pages(file, plan, proofs, notes, timings) == evidence["charts"], "Native chart review changed")
    need(audit_contrast(Presentation(str(file))) == review["wcag_contrast"], "Contrast audit changed")
    need(seal_source(incoming) == sources, "The source changed during verification")
    print(json.dumps({"status": receipt["status"], "pages": len(notes), "warnings": review["warnings"],
                      "contract_valid": receipt["contract_valid"],
                      "needs_agent_mapping": info["needs_agent_mapping"]}))
    return 0 if receipt["status"] == "completed" and receipt["contract_valid"] else 2


def main():
    parser = argparse.ArgumentParser(description="Build an evidence-linked academic paper talk.")
    parser.add_argument("--inbox", "--input", dest="inbox", type=Path, default=Path("/input"))
    parser.add_argument("--bench", "--work", dest="bench", type=Path, default=Path("/app/work"))
    parser.add_argument("--release", "--output", dest="release", type=Path, default=Path("/app/output"))
    parser.add_argument("--finalize-values", help="JSON field values in the work directory")
    parser.add_argument("--plan", help="Plan filename inside the scratch folder")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--verify", "--review", action="store_true", help="Reopen the saved talk and source evidence")
    actions.add_argument("--inspect", "--intake", action="store_true", help="Index papers and template without authoring")
    args = parser.parse_args()
    try:
        if args.inspect:
            return intake(delivery.safe(args.inbox), delivery.safe(args.bench), args.plan)
        if args.verify:
            return verify_release(args)
        return run_talk(args)
    except (ValueError, OSError, TypeError, KeyError, BadZipFile, ET.ParseError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
