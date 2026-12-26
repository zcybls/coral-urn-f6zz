import sys; sys.dont_write_bytecode = True

import argparse
from collections import Counter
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
from zipfile import ZipFile, ZIP_DEFLATED

try:
    from lxml import etree as xml
except ImportError:
    xml = ET

from source_trace import decoded_text, digest, normal, pdf_engine, require, safe_child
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


def resolve_plan(case):
    found = limits(case)
    count = len(case["sections"]) + 1
    require(found["slide_count"] in (None, count), "Wrong requested page count. Count the cover once")
    require(found["max_slides"] is None or count <= found["max_slides"], "Too many slides including the cover")
    total = found["duration_seconds"]
    if total is None:
        times = [page.get("seconds") for page in [case["opening"], *case["sections"]]]
        require(all(type(n) is int and n > 0 for n in times), "Supply a duration or every page time")
        total = sum(times)
    return dict(case, talk_seconds=total, page_target=count)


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


def background_color(root, colors):
    background = root.find(".//{*}bg")
    if background is None:
        return None
    for el in background.iter():
        if el.tag == A+"srgbClr":
            return el.get("val")
        if el.tag == A+"schemeClr":
            key = el.get("val")
            mapping = root.find(".//{*}clrMap")
            if mapping is not None:
                key = mapping.get(key, key)
            return colors.get(key)
    return None


def inspect_template(path):
    with ZipFile(path) as book:
        parts = frozen_parts(book)
        pages = slide_inventory(book)
        roots = {k: ET.fromstring(v) for k, v in parts.items() if k.endswith(".xml")}
        colors, backgrounds, fonts = {}, [], {"Calibri"}
        for name, root in roots.items():
            if name.startswith("ppt/theme/"):
                for scheme in root.iter(A+"clrScheme"):
                    for role in scheme:
                        if len(role):
                            colors.setdefault(role.tag.split("}")[-1], role[0].get("lastClr", role[0].get("val")))
        colors.setdefault("bg1", colors.get("lt1"))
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
        layout_names = [node.get("name", "") for k, root in roots.items()
                        if k.startswith("ppt/slideLayouts/") for node in root.findall(P+"cSld")]
    return dict(file=path.name, layouts=layout_names, width_emu=int(sizes.get("cx")), height_emu=int(sizes.get("cy")),
                backgrounds=backgrounds, dark_background=any(t["dark"] for t in backgrounds),
                protected_design={k:sha256(v).hexdigest() for k,v in parts.items()},
                frozen_autofit=autofit_conflicts(parts), fonts=font_check(fonts), slides=pages)


def page_index(path):
    if path.suffix.lower() == ".pdf":
        require(pdf_engine is not None, "Install PyMuPDF for PDF intake or use a reviewed text transcription")
        with redirect_stdout(sys.stderr), pdf_engine.open(str(path)) as doc:
            pages = [page.get_text("text") for page in doc]
    else:
        require(path.suffix.lower() in (".txt", ".md"), "Use a PDF, TXT or Markdown paper")
        pages = decoded_text(path).split("\f")
    return [dict(page=i, text=body, captions=[normal(line) for line in body.splitlines() if CAPTION.search(line)])
            for i, body in enumerate(pages, 1)]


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
            for piece in re.split(r"(?<=[.!?])\s+|\n\s*\n", body):
                # A very long sentence can supply several contiguous word-bounded excerpts.
                piece = piece.strip()
                while piece:
                    end = len(piece)
                    if len(normal(piece)) > 195:
                        boundaries = [m.start() for m in re.finditer(r"\s+", piece[:195])]
                        if not boundaries:
                            break
                        end = boundaries[-1]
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
    files = [row["file"] for row in index["papers"]]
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
    limits = index["limits"]
    if not plan.get("sections"):
        excerpts_found = excerpts(index)
        if not excerpts_found:
            index["warnings"].append("No readable passage was found. Supply a reviewed text transcription.")
            return plan
        cap = min(limits["max_slides"] or 5, (limits["duration_seconds"] or 300)//5)
        count = limits["slide_count"] or max(2, min(cap, len(excerpts_found)+1))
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
        for ix in range(max(1, count-1)):
            file, page, quote = excerpts_found[ix % len(excerpts_found)]
            heading, beat, explain, qualify = prompts[ix % len(prompts)]
            if ix >= len(prompts):
                heading += " in the cited passage"
            bridge = ("Close with the limits of the cited evidence." if ix == count-2
                      else "Turn to the next passage for context.")
            plan["sections"].append(dict(assertion=heading, beats=[beat],
                                         support=dict(file=file, page=page, kind="excerpt",
                                                      attribution="Source paper", quote=quote),
                                         speech=dict(explain=explain, qualify=qualify, bridge=bridge)))
    supplied = [plan["opening"], *plan["sections"]]
    if not limits["duration_seconds"] and not all(page.get("seconds") for page in supplied):
        plan["talk_seconds"] = 30 * len(supplied)
    return plan


def inspect_case(case, inbox):
    sources = case.get("papers", case.get("paper", case.get("source")))
    if sources is None:
        sources = [p.relative_to(inbox).as_posix() for p in sorted(inbox.rglob("*"))
                   if p.is_file() and p.suffix.lower() in {".pdf",".txt",".md"} and p.name.lower() != "task.md"]
    if isinstance(sources, str):
        sources = [sources]
    require(isinstance(sources, list) and sources, "Supply a readable paper for intake")
    files, warnings, templates = [], [], {}
    for name in sources:
        if isinstance(name, dict):
            name = name["file"]
        path = safe_child(inbox, name)
        pages = page_index(path)
        files.append(dict(file=name, sha256=digest(path), pages=pages))
        warnings.extend(f'No extractable text on {name} page {p["page"]}' for p in pages if not normal(p["text"]))
    for key in ("template", "starting_deck"):
        if case.get(key):
            summary = inspect_template(safe_child(inbox, case[key]))
            templates[key] = summary
            warnings.extend(summary["fonts"]["warnings"])
            warnings.extend("Frozen AutoFit conflict in " + name for name in summary["frozen_autofit"])
    return dict(limits=limits(case), papers=files, templates=templates, warnings=warnings)


def digest_markdown(index):
    lines = ["# Paper intake", "", "| Paper | Physical page | Caption or opening text |", "|---|---:|---|"]
    def esc(s):
        return str(s).replace("|", "&#124;").replace("\n", " ")
    for paper in index["papers"]:
        for row in paper["pages"]:
            text = " / ".join(row["captions"]) or normal(row["text"])[:180] or "No text found"
            lines.append(f'| {esc(paper["file"])} | {row["page"]} | {esc(text)} |')
    for name, template in index["templates"].items():
        lines += ["", "## " + name.replace("_"," ").title(), "",
                  f'{esc(template["file"])} contains {len(template["slides"])} slides and {len(template["layouts"])} layouts.',
                  "Dark background detected." if template["dark_background"] else "No dark solid background detected."]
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
