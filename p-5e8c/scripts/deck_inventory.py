"""Read slide selectors, native chart bindings and contrast directly from the OPC package."""
import sys
sys.dont_write_bytecode = True

import hashlib
from html import escape
import json
import math
import posixpath
import re
from xml.etree import ElementTree as ET
from zipfile import BadZipFile

from cache_pair import CH, LINK, SL, read_node, resolve
from delivery import encoded, files, merge_plan, read_json, replace, safe
from revision_room import ensure, inventory
from source_materials import (extract_figures, figure_bytes, inspect_materials, recreate_figure,
                              workorder_metadata)


A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
KINDS = {"sp": "text", "graphicFrame": "graphic", "pic": "picture", "grpSp": "group",
         "cxnSp": "connector", "contentPart": "content"}


def relation(parts, owner, kind, rid=None):
    """Read local targets without following hyperlinks or requiring exclusive edit ownership."""
    parent, leaf = posixpath.split(owner)
    key = posixpath.join(parent, "_rels", leaf + ".rels")
    if key not in parts:
        return None
    for edge in read_node(parts, key):
        if (edge.get("Type", "").endswith("/" + kind) and (rid is None or edge.get("Id") == rid)
                and edge.get("TargetMode", "Internal") == "Internal"):
            name = resolve(parent, edge)
            if name in parts:
                return name
    return None


def body_text(body):
    if body is None:
        return ""
    return "\n".join("".join("\n" if t.tag == A + "br" else t.text or ""
                             for t in p.iter() if t.tag in (A + "t", A + "br"))
                     for p in body.findall(A + "p"))


def notes(parts, page):
    target = relation(parts, page, "notesSlide")
    lines = []
    if target:
        for shape in read_node(parts, target).iter(SL + "sp"):
            role = shape.find("./*/" + SL + "nvPr/" + SL + "ph")
            if role is not None and role.get("type") in {"dt", "ftr", "hdr", "sldNum", "sldImg"}:
                continue
            text = body_text(shape.find(SL + "txBody"))
            if text:
                lines.append(text)
    return "\n".join(lines)


def vector(node, numeric=False):
    """Order cached points by their indices and preserve explicit gaps."""
    if node is None:
        return []
    points = {}
    for item in node.iter(CH + "pt"):
        index = int(item.get("idx", "-1"))
        ensure(0 <= index < 1048576, "Invalid chart point index")
        value = item.findtext(CH + "v")
        if numeric and value:
            try:
                parsed = float(value)
                if math.isfinite(parsed):
                    value = parsed
            except ValueError:
                pass
        points[index] = value
    extent = max(points, default=-1) + 1
    count = node.find(".//" + CH + "ptCount")
    if count is not None:
        extent = max(extent, int(count.get("val", "0")))
    ensure(extent <= 1048576, "Invalid chart cache length")
    return [points.get(i) for i in range(extent)]


def chart_details(parts, page, ref):
    target = relation(parts, page, "chart", ref.get(LINK))
    result = {"part": target, "workbook": None, "series": [], "categories": [], "values": []}
    if not target:
        return result
    chart = read_node(parts, target)
    title = chart.find(CH + "chart/" + CH + "title")
    result["title"] = "".join(t.text or "" for t in title.iter(A + "t")) if title is not None else ""
    if title is not None and not result["title"]:
        result["title"] = title.findtext(".//" + CH + "v", "")
    external = chart.find(CH + "externalData")
    book = relation(parts, target, "package", external.get(LINK) if external is not None else None)
    if book and book.lower().endswith(".xlsx"):
        result["workbook"] = book
    for number, series in enumerate(chart.iter(CH + "ser"), 1):
        name = series.findtext(CH + "tx//" + CH + "v", default="")
        categories = series.find(CH + "cat")
        if categories is None:
            categories = series.find(CH + "xVal")
        amounts = series.find(CH + "val")
        if amounts is None:
            amounts = series.find(CH + "yVal")
        labels = vector(categories)
        values = vector(amounts, numeric=True)
        result["series"].append({"series": number, "name": name, "categories": labels,
                                 "values": values, "value_range": amounts.findtext(".//" + CH + "f")
                                 if amounts is not None else None})
        if not result["categories"]:
            result["categories"] = labels
        result["values"].append(values)
    return result


def shape_records(parts, part, root):
    for node in root.iter():
        kind = KINDS.get(node.tag.removeprefix(SL))
        if not kind:
            continue
        label = node.find("./*/" + SL + "cNvPr")
        attrs = label.attrib if label is not None else {}
        item = {"name": attrs.get("name", ""), "shape_id": int(attrs["id"]) if attrs.get("id") else None,
                "type": kind, "text": body_text(node.find(SL + "txBody"))}
        placeholder = node.find("./*/" + SL + "nvPr/" + SL + "ph")
        if placeholder is not None:
            item["placeholder"] = {"type": placeholder.get("type", "obj"), "index": placeholder.get("idx", "0")}
        if kind == "graphic":
            table = node.find(".//" + A + "tbl")
            ref = node.find(".//" + CH + "chart")
            if table is not None:
                rows = [[body_text(cell.find(A + "txBody")) for cell in row.findall(A + "tc")]
                        for row in table.findall(A + "tr")]
                item.update(type="table", table=rows, rows=len(rows), columns=max(map(len, rows), default=0))
                item["text"] = "\n".join(" | ".join(row) for row in rows)
            if ref is not None:
                chart = chart_details(parts, part, ref)
                item.update(type="chart", chart=chart, workbook=chart["workbook"])
                item["text"] = ", ".join(row["name"] for row in chart["series"])
        item["text_preview"] = item["text"][:240]
        yield item


def layouts(parts):
    """Follow presentation order across masters, matching the global plan indices."""
    main = "ppt/presentation.xml"
    result = []
    for ref in read_node(parts, main).findall("./{*}sldMasterIdLst/{*}sldMasterId"):
        master = relation(parts, main, "slideMaster", ref.get(LINK))
        if not master:
            continue
        for layout in read_node(parts, master).findall("./{*}sldLayoutIdLst/{*}sldLayoutId"):
            part = relation(parts, master, "slideLayout", layout.get(LINK))
            if not part:
                continue
            root = read_node(parts, part)
            canvas = root.find(SL + "cSld")
            name = canvas.get("name", "") if canvas is not None else ""
            roles = [ph.get("type", "obj") for ph in root.iter(SL + "ph")]
            result.append(dict(index=len(result), name=name, master=master, part=part, placeholders=roles))
    return result


def deck_media(name, parts, slides):
    """Include reused pictures and artwork inherited from the active layout and master."""
    used = {k: [] for k in sorted(parts) if re.fullmatch(r"ppt/media/[^/\\:]+", k)}
    for slide in slides:
        owner = slide["part"]
        for kind in ("slideLayout", "slideMaster", None):
            if not owner:
                break
            folder, leaf = posixpath.split(owner)
            rels = posixpath.join(folder, "_rels", leaf + ".rels")
            if rels in parts:
                for edge in read_node(parts, rels):
                    if edge.get("TargetMode") == "External" or not edge.get("Type", "").endswith(
                            ("/image", "/audio", "/video", "/media")):
                        continue
                    target = resolve(folder, edge)
                    if target in used and slide["page"] not in used[target]:
                        used[target].append(slide["page"])
            owner = relation(parts, owner, kind) if kind else None
    return [dict(file=f"{name}!{part}", part=part, pages=pages, sha256=hashlib.sha256(parts[part]).hexdigest())
            for part, pages in used.items()]


def render_inventory(result):
    def literal(text):
        return escape(str(text)).replace("|", "&#124;").replace("\n", "<br>")

    lines = ["# Deck inventory", "", "Page, row, column, series and point numbers start at one."]
    if result.get("workorder"):
        lines += ["", "## Work order", "", literal(json.dumps(result["workorder"], ensure_ascii=False))]
    for key, name in (("materials", "Materials"), ("pdf_sources", "PDF sources"),
                      ("image_sources", "Image sources"), ("tabular_sources", "Tabular sources")):
        if result.get(key):
            lines += ["", "## " + name]
        for item in result.get(key, []):
            lines += ["", "### " + literal(item["file"]), "", "SHA-256 " + item["sha256"]]
            if key == "materials":
                if item["metadata"]:
                    lines += ["", literal(json.dumps(item["metadata"], ensure_ascii=False))]
                lines += [f"- {row['locator']} {literal(row['text'])}" for row in item["lines"]]
            elif key == "pdf_sources":
                lines += ["", f"{item['page_count']} pages", "TOC " + literal(item["toc"])]
                for page in item["pages"]:
                    lines.append(f"- {page['locator']} {literal(page.get('summary', ''))}")
                    for img in page["images"]:
                        lines.append(f"  - Image {img['xref']} · {img['width']} × {img['height']} px · "
                                     f"ratio {img['aspect_ratio']:.4g}")
            elif key == "image_sources":
                lines.append(f"- {item['width']} × {item['height']} px · ratio {item['aspect_ratio']:.4g}")
            else:
                for sheet in item.get("sheets", [item]):
                    lines.append(f"- {literal(sheet.get('name', ''))} Headers {literal(sheet['headers'])}, "
                                 f"unit columns {literal(sheet['unit_columns'])}")
    for deck in result["decks"]:
        lines += ["", "## " + literal(deck["file"]), "", "SHA-256 " + deck["sha256"]]
        if deck.get("layouts"):
            lines += ["", "### Layouts (zero-based)", ""] + [
                f"- {row['index']} {literal(row['name'])} · {literal(row['placeholders'])}"
                for row in deck["layouts"]]
        if deck.get("media"):
            lines += ["", "### Embedded media", ""] + [
                f"- {literal(row['file'])} · pages {row['pages']}" for row in deck["media"]]
        for slide in deck["slides"]:
            lines += ["", "### Page " + str(slide["page"]), "", "Slide part " + literal(slide["part"])]
            for shape in slide["shapes"]:
                lines += ["", "#### " + literal(shape["name"]) + " (" + shape["type"] + ", ID " +
                          str(shape["shape_id"]) + ")", "", literal(shape["text_preview"])]
                if "table" in shape:
                    count = shape["columns"]
                    lines += ["", "| Row | " + " | ".join(str(i+1) for i in range(count)) + " |",
                              "|---|" + "---|" * count]
                    for index, row in enumerate(shape["table"], 1):
                        lines.append(f"| {index} | " + " | ".join(map(literal, row)) + " |")
                if "chart" in shape:
                    chart = shape["chart"]
                    if chart.get("title"):
                        lines += ["", "Chart title " + literal(chart["title"])]
                    lines += ["", "Embedded workbook " + literal(chart["workbook"] or "unavailable")]
                    for series in chart["series"]:
                        lines += ["", f"Series {series['series']} {literal(series['name'])}",
                                  "- Categories " + literal(json.dumps(series["categories"], ensure_ascii=False)),
                                  "- Values " + literal(json.dumps(series["values"], ensure_ascii=False)),
                                  "- Range " + literal(series["value_range"] or "literal values")]
            lines += ["", "#### Speaker notes", "", literal(slide["notes"]) or "No notes."]
    if result["warnings"]:
        lines += ["", "## Warnings", ""] + ["- " + literal(w) for w in result["warnings"]]
    return "\n".join(lines) + "\n"


def starter(case, decks):
    """Choose a real deck without inventing changes to its contents."""
    by_name = {row["file"]: row for row in decks}
    editable = [row for row in decks if row["page_count"] and row["file"].lower().endswith(".pptx")]
    editable.sort(key=lambda r: (bool(re.search(r"master|template|theme", r["file"], re.I)),
                                 not re.search(r"prior|source|draft|starting", r["file"], re.I),
                                 -r["page_count"], r["file"]))
    selected = case.get("starting") or case.get("starting_deck") or case.get("prior_deck")
    if not selected and isinstance(case.get("source"), str) and case["source"] in by_name:
        selected = case["source"]
    if not selected and editable and not (case.get("pages") or case.get("master") or case.get("mode") == "build"):
        selected = editable[0]["file"]
    if selected:
        plan = {"starting": selected, "edits": case.get("edits", [])}
        if case.get("page_order") is not None:
            plan["page_order"] = case["page_order"]
        if not plan["edits"] and "page_order" not in plan:
            plan["preserve_all"] = True
    else:
        choices = sorted(by_name, key=lambda n: (not n.lower().endswith(".potx"),
                                                  not re.search(r"master|template|theme", n, re.I), n))
        master = case.get("master") or case.get("template") or (choices[0] if choices else None)
        if not master and not case.get("pages"):
            return {}
        plan = {"master": master} if master else {}
        if case.get("pages"):
            plan["pages"] = case["pages"]
        else:
            # The template itself supplies no scientific findings.
            plan.update(preview_only=True, pages=[{"heading": "Design preview",
                        "remarks": ["No page content was supplied with this template."]}])
    for key in ("paper", "evidence", "quote", "source_page", "evidence_page", "mode", "result_keys"):
        if key in case:
            plan[key] = case[key]
    return plan


def inspect_decks(options, read_archive, page_names):
    source, work, release = (safe(p) for p in (options.inbox, options.bench, options.release))
    ensure(source.is_dir() and len({source, work, release}) == 3 and
           all(a not in b.parents for a in (source, work, release) for b in (source, work, release)),
           "Use disjoint input, work and release directories")
    paths = files(source)
    before = inventory(source)
    result = {"decks": [], "warnings": []}
    inspect_materials(result, paths, before)
    for name, path in sorted(paths.items()):
        if path.suffix.lower() not in (".pptx", ".potx") or path.name.startswith("~$"):
            continue
        try:
            parts = read_archive(path)
            slides = []
            for index, part in enumerate(page_names(parts), 1):
                root = read_node(parts, part)
                slides.append({"page": index, "part": part, "sha256": hashlib.sha256(parts[part]).hexdigest(),
                               "shapes": list(shape_records(parts, part, root)), "notes": notes(parts, part)})
            result["decks"].append({"file": name, "sha256": before[name], "page_count": len(slides),
                                    "slides": slides, "layouts": layouts(parts),
                                    "media": deck_media(name, parts, slides)})
        except (OSError, ValueError, TypeError, KeyError, ET.ParseError, BadZipFile) as exc:
            result["warnings"].append(f"Cannot inspect {name}. {exc}")
    if not result["decks"]:
        result["warnings"].append("No readable PPTX or POTX file found in the input directory.")
    case = read_json(source / "case.json") if "case.json" in paths else {}
    case = merge_plan(case, work, getattr(options, "plan", None))
    plan = starter(case, result["decks"])
    if plan.get("preview_only"):
        result["warnings"].append("Only a design preview is available. Supply pages before presenting findings.")
    if plan.get("preserve_all"):
        result["warnings"].append("The starter keeps every slide unchanged until you supply edits or a new order.")
    result["starter"] = "revision.starter.json"
    ensure(before == inventory(source), "Sources changed during inspection")
    replace(work / result["starter"], encoded(plan))
    replace(work / "deck_inventory.json", encoded(result))
    replace(work / "deck_inventory.md", render_inventory(result).encode("utf-8"))
    print(json.dumps({"decks": len(result["decks"]), "warnings": result["warnings"],
                      "starter": str(work / result["starter"]), "inventory": str(work / "deck_inventory.json")}))
    return 0


def wcag_contrast(foreground, background):
    """WCAG relative luminance of two opaque sRGB colors in hexadecimal notation."""
    def luminance(rgb):
        channels = (v / 255 for v in bytes.fromhex(rgb.lstrip("#")))
        linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in channels]
        return sum(a*b for a, b in zip(linear, (.2126, .7152, .0722)))
    low, high = sorted((luminance(foreground), luminance(background)))
    return (high + .05) / (low + .05)


def swatch(fill, palette):
    if fill is None:
        return None
    for item in fill:
        kind = item.tag.removeprefix(A)
        if kind == "schemeClr":
            color = palette.get(item.get("val"))
        elif kind in ("srgbClr", "sysClr"):
            color = item.get("lastClr", item.get("val", ""))
        else:
            continue
        if not color or not re.fullmatch(r"[0-9a-fA-F]{6}", color):
            return None
        if len(item):
            # Translucency and transformed theme colors need a rendered background sample.
            return None
        return color.upper()
    return None


def backdrop(parts, part, root):
    chain = [root]
    owner = part
    for kind in ("slideLayout", "slideMaster", "theme"):
        owner = relation(parts, owner, kind)
        if not owner:
            break
        chain.append(read_node(parts, owner))
    palette = {"dk1": "000000", "lt1": "FFFFFF", "dk2": "1F497D", "lt2": "EEECE1"}
    aliases = {"tx1": "dk1", "bg1": "lt1", "tx2": "dk2", "bg2": "lt2"}
    for parent in reversed(chain):
        for token in parent.findall(".//" + A + "clrScheme/*"):
            color = swatch(token, palette)
            if color:
                palette[token.tag.removeprefix(A)] = color
        for key in (SL + "clrMap", SL + "clrMapOvr/" + A + "overrideClrMapping"):
            mapping = parent.find(key)
            if mapping is not None:
                aliases.update(mapping.attrib)
    palette.update({k: palette.get(v) for k, v in aliases.items()})
    for parent in chain:
        bg = parent.find(SL + "cSld/" + SL + "bg")
        if bg is not None:
            fill = bg.find(SL + "bgPr/" + A + "solidFill")
            if fill is None:
                fill = bg.find(SL + "bgRef")
            return palette, swatch(fill, palette)
    return palette, palette["bg1"]


def contrast_audit(parts, pages):
    """Report actual run pairs separately from unsupported textured or inherited fills."""
    checks, inherited = [], []
    for number, part in enumerate(pages, 1):
        root = read_node(parts, part)
        palette, canvas = backdrop(parts, part, root)
        if canvas and palette.get("tx1"):
            score = wcag_contrast(palette["tx1"], canvas)
            if score < 4.5:
                inherited.append(f"Page {number} inherited theme text contrast {score:.2f} is below 4.5. "
                                 "Check inherited elements independently of explicit run colors.")
        for shape in root.iter():
            if shape.tag not in (SL + "sp", SL + "graphicFrame", SL + "cxnSp"):
                continue
            descriptor = shape.find("./*/" + SL + "cNvPr")
            name = descriptor.get("name", "") if descriptor is not None else ""
            elements = [(shape.find(SL + "txBody"), shape.find(SL + "spPr"), None)]
            for r, row in enumerate(shape.iter(A + "tr"), 1):
                elements.extend((cell.find(A + "txBody"), cell.find(A + "tcPr"), [r, c])
                                for c, cell in enumerate(row.findall(A + "tc"), 1))
            for body, props, cell in elements:
                if body is None:
                    continue
                bg = canvas
                if props is not None and any(props.find(A + x) is not None for x in
                                             ("solidFill", "pattFill", "gradFill", "blipFill")):
                    bg = swatch(props.find(A + "solidFill"), palette)
                elif cell:
                    bg = None  # The table style may assign banding or a header fill.
                for p in body.findall(A + "p"):
                    for run in p:
                        text = run.findtext(A + "t")
                        if not text or not text.strip():
                            continue
                        fill = run.find(A + "rPr/" + A + "solidFill")
                        if fill is None:
                            fill = p.find(A + "pPr/" + A + "defRPr/" + A + "solidFill")
                        if fill is None:
                            fill = shape.find(SL + "style/" + A + "fontRef")
                        ink = swatch(fill, palette) if fill is not None else palette["tx1"]
                        ratio = wcag_contrast(ink, bg) if ink and bg else None
                        checks.append({"page": number, "shape": name, "cell": cell, "text": text[:100],
                                       "foreground": ink, "background": bg,
                                       "assumed_theme_text": fill is None,
                                       "ratio": round(ratio, 3) if ratio is not None else None,
                                       "passes": ratio >= 4.5 if ratio is not None else None})
    ratios = [r["ratio"] for r in checks if r["ratio"] is not None]
    low = [r for r in checks if r["passes"] is False]
    warnings = sorted({f"Page {r['page']}, {r['shape']} has contrast {r['ratio']:.2f} below 4.5."
                       for r in low})
    if len(ratios) < len(checks):
        warnings.append("Inspect text over unresolved table styles, artwork or transformed colors visually.")
    warnings.extend(inherited)
    return {"threshold": 4.5, "checked": len(ratios), "unresolved": len(checks) - len(ratios),
            "below_threshold": len(low), "minimum": min(ratios, default=None),
            "runs": checks, "warnings": warnings}
