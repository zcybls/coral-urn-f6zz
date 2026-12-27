import sys; sys.dont_write_bytecode = True

# Finalizing an existing, verified receipt uses only the standard library.
# Defer the presentation and PDF dependencies until an actual rebuild is needed.
if __name__ == "__main__" and "--finalize-values" in sys.argv[1:]:
    from revision_room import cli

    def deferred(action):
        def invoke(*args):
            import revise_slides
            return getattr(revise_slides, action)(*args)
        return invoke

    sys.exit(cli("Complete typed result fields or build a revision.",
                 deferred("run_pipeline"), deferred("check_delivery"), deferred("inspect")))

import secrets
import argparse
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher
from pathlib import Path
from xml.parsers import expat
from xml.sax.saxutils import escape
import hashlib
import math
import posixpath
import re
import shutil
from io import BytesIO
import tempfile
import xml.etree.ElementTree as ET
from zipfile import ZipFile

try:
    from pptx import Presentation
    from pptx.enum.shapes import PP_PLACEHOLDER
    from pptx.opc.packuri import PackURI
except ImportError:
    Presentation = None

try:
    from revision_room import attachment, cli, ensure, hashed, parse, publish
    from cache_pair import revise_point, audit_point, unquote, decimal_value, ref_target
    from delivery import output_name, Contract
    import deck_inventory as inventory
    import academic_layout as layout
    import source_materials
    from cache_pair import CH
    import revision_evidence as evidence_tools
    from revision_evidence import reports, replay, evidence_map
    from revision_anchors import audit_anchors
    from deck_inventory import inspect_decks, contrast_audit, wcag_contrast
    from slide_pixels import visual_delta, render_blocker
except ImportError:
    raise


A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
START = re.compile(rb"""(?:[^>"']|"[^"]*"|'[^']*')*>""")


def guard(ok, why):
    if not ok:
        raise ValueError(why)


class SlideBytes:
    """Resolve XML names structurally, then replace only the selected character data."""

    def __init__(self, raw, root_tag=P + "sld"):
        guard(isinstance(raw, bytes), "Slide XML must be supplied as bytes")
        raw.decode("utf-8-sig")
        guard(b"\x00" not in raw and not re.search(br"<!\s*(?:DOCTYPE|ENTITY)", raw, re.I),
              "Only static UTF-8 slide parts are supported")
        self.raw = raw
        self.bounds = {}
        try:
            self.root = ET.fromstring(raw)
            guard(self.root.tag == root_tag, "Pass an individual PowerPoint slide")
            ordered = iter(self.root.iter())
            stack = []
            reader = expat.ParserCreate()

            def enter(name, attributes):
                node = next(ordered)
                offset = reader.CurrentByteIndex
                end = START.match(raw, offset).end()
                stack.append((node, name, offset, end))

            def leave(name):
                node, original, offset, end = stack.pop()
                guard(original == name, "Inconsistent slide XML")
                self.bounds[node] = (name, offset, end, reader.CurrentByteIndex)

            reader.StartElementHandler = enter
            reader.EndElementHandler = leave
            reader.Parse(raw, True)
        except (ET.ParseError, expat.ExpatError, LookupError) as error:
            raise ValueError("Invalid slide XML") from error

    def inside(self, node, fragment):
        name, start, end, closing = self.bounds[node]
        if self.raw[end-2:end] == b"/>":
            return end-2, end, b">" + fragment + b"</" + name.encode() + b">"
        return end, closing, fragment

    def fill_blank(self, paragraph, new):
        name, _, end, closing = self.bounds[paragraph]
        prefix = name.rpartition(":")[0]
        token = (prefix + ":") if prefix else ""
        piece = ("<%sr><%st>%s</%st></%sr>" %
                 (token, token, escape(new), token, token)).encode()
        if self.raw[end-2:end] == b"/>":
            return self.inside(paragraph, piece)
        tail = paragraph.find(A + "endParaRPr")
        offset = self.bounds[tail][1] if tail is not None else closing
        return offset, offset, piece

    def revised(self, patches):
        output, cursor = [], 0
        for start, stop, replacement in sorted(patches):
            guard(start >= cursor, "Text patches overlap")
            output.extend((self.raw[cursor:start], replacement))
            cursor = stop
        output.append(self.raw[cursor:])
        result = b"".join(output)
        guard(result != self.raw, "The replacement did not change any text")
        ET.fromstring(result)
        return result


def node_span(doc, node):
    _, start, end, close = doc.bounds[node]
    if doc.raw[end-2:end] != b"/>":
        end = doc.raw.index(b">", close) + 1
    return start, end


def ghost_shapes(root):
    for shape in root.iter(P + "sp"):
        ph = shape.find(P + "nvSpPr/" + P + "nvPr/" + P + "ph")
        if ph is None or ph.get("type") in {"ftr", "dt", "sldNum"} or shape.find(".//" + A + "fld") is not None:
            continue
        if not any((t.text or "").strip() for t in shape.iter(A + "t")):
            # An image fill in a shape is scientific content even without text.
            if shape.find(".//" + A + "blip") is None:
                yield shape


CJK = re.compile(r"[\u2e80-\u9fff\uac00-\ud7af\uf900-\ufaff\uff00-\uffef\U00020000-\U000323af]")


def autofit_patches(doc):
    patches = []
    for body in doc.root.iter(A + "bodyPr"):
        fixed = body.find(A + "noAutofit") is not None
        for node in body:
            if node.tag not in (A + "normAutofit", A + "spAutoFit"):
                continue
            prefix = doc.bounds[node][0].rpartition(":")[0]
            tag = (prefix + ":" if prefix else "") + "noAutofit"
            patches.append((*node_span(doc, node), b"" if fixed else ("<" + tag + "/>").encode()))
            fixed = True
    return patches


def fixed_frames(raw):
    """Preserve existing bytes outside the active AutoFit, empty placeholders and CJK font tags."""
    doc = SlideBytes(raw)
    patches = [(*node_span(doc, s), b"") for s in ghost_shapes(doc.root)]
    if patches:
        raw = doc.revised(patches)
        doc = SlideBytes(raw)
    patches = autofit_patches(doc)
    for run in doc.root.iter(A + "r"):
        if not CJK.search(run.findtext(A + "t") or ""):
            continue
        pr = run.find(A + "rPr")
        if pr is not None and pr.find(A + "ea") is not None:
            continue
        token = doc.bounds[run][0].rpartition(":")[0]
        q = (token + ":" if token else "").encode()
        font = b"<" + q + b'ea typeface="Microsoft YaHei"/>'
        if pr is None:
            pos = doc.bounds[run][2]
            patches.append((pos, pos, b"<" + q + b"rPr>" + font + b"</" + q + b"rPr>"))
        elif raw[doc.bounds[pr][2]-2:doc.bounds[pr][2]] == b"/>":
            patches.append(doc.inside(pr, font))
        else:
            # CT_TextCharacterProperties places ea after latin and before cs, sym and links.
            tail = next((node for node in pr if node.tag in {
                A + "cs", A + "sym", A + "hlinkClick", A + "hlinkMouseOver",
                A + "rtl", A + "extLst"}), None)
            pos = doc.bounds[tail][1] if tail is not None else doc.bounds[pr][3]
            patches.append((pos, pos, font))
    return doc.revised(patches) if patches else raw


def design_conflicts(package):
    conflicts = []
    for name in protected_design(package):
        if name.endswith(".xml") and any(n.tag in (A+"normAutofit", A+"spAutoFit")
                                         for n in ET.fromstring(package[name]).iter()):
            conflicts.append(name)
    return sorted(conflicts)


def assert_frames(raw):
    root = ET.fromstring(raw)
    ensure(not list(ghost_shapes(root)), "An empty placeholder survived reopening")
    ensure(not any(n.tag in (A+"normAutofit", A+"spAutoFit") for n in root.iter()),
           "Active AutoFit on a revised slide")
    for run in root.iter(A+"r"):
        if CJK.search(run.findtext(A+"t") or ""):
            ensure(run.find(A+"rPr/"+A+"ea") is not None, "Missing East Asian font declaration")


def named_parts(root, kind, name):
    nv = {"sp": "nvSpPr", "graphicFrame": "nvGraphicFramePr", "cxnSp": "nvCxnSpPr"}
    for shape in root.iter(P + kind):
        label = shape.find(P + nv[kind] + "/" + P + "cNvPr")
        if name is None or (label is not None and label.get("name") == name):
            yield shape


def islands(paragraph):
    """Fields, hard line breaks and any other non-run are immutable boundaries."""
    block = []
    for child in paragraph:
        if child.tag == A + "r":
            strings = child.findall(A + "t")
            guard(len(strings) == 1 and len(strings[0]) == 0, "Unsupported text run structure")
            block.append(strings[0])
        elif block:
            yield block
            block = []
    if block:
        yield block


def joined(tokens):
    return "".join(t.text or "" for t in tokens)


def one_match(root, op):
    name = op.get("shape")
    shapes = [s for kind in ("sp", "cxnSp") for s in named_parts(root, kind, name)]
    if name is not None:
        guard(len(shapes) == 1, "Text shape name is missing or ambiguous")
    old, hit = op["old"], None
    guard(old, "A text replacement requires a nonempty search string")
    for shape in shapes:
        for p in shape.findall(P + "txBody/" + A + "p"):
            for tokens in islands(p):
                phrase = joined(tokens)
                place = phrase.find(old)
                if place < 0:
                    continue
                guard(hit is None and phrase.find(old, place+1) < 0,
                      "The requested text is ambiguous")
                hit = (tokens, place)
    guard(hit is not None, "No eligible text matched across ordinary runs")
    return hit


def one_cell(root, op):
    guard(op.get("shape"), "Name the target table")
    matches = list(named_parts(root, "graphicFrame", op["shape"]))
    guard(len(matches) == 1, "Table name is missing or ambiguous")
    grids = matches[0].findall(A + "graphic/" + A + "graphicData/" + A + "tbl")
    guard(len(grids) == 1, "The named object is not one native table")
    node = grids[0]
    for key, tag in (("row", "tr"), ("column", "tc")):
        index = op.get(key)
        children = node.findall(A + tag)
        guard(type(index) is int and 1 <= index <= len(children), "Invalid one-based " + key)
        node = children[index-1]
    guard(not any(node.get(k) in ("true", "1") for k in ("hMerge", "vMerge")),
          "Address the merged cell by its owning corner")
    paragraphs = node.findall(A + "txBody/" + A + "p")
    guard(len(paragraphs) == 1, "The cell needs exactly one paragraph")
    p = paragraphs[0]
    guard(all(c.tag in (A + "r", A + "pPr", A + "endParaRPr") for c in p),
          "A field or hard break prevents a whole-cell edit")
    blocks = list(islands(p))
    guard(len(blocks) <= 1, "The cell contains fragmented runs")
    runs = blocks[0] if blocks else []
    guard(joined(runs) == op["old"], "The cell's original value differs from the request")
    return p, runs


def aligned_pieces(old, new):
    # A shared numeral in two different assay terms must not move a format boundary.
    # Align corresponding words before resolving local insertions or deletions.
    left = list(re.finditer(r"\s+|\S+", old))
    right = list(re.finditer(r"\s+|\S+", new))
    if len(left) == len(right) and all(x[0].isspace() == y[0].isspace()
                                       for x, y in zip(left, right)):
        for x, y in zip(left, right):
            for kind, a, b, c, d in SequenceMatcher(None, x[0], y[0], autojunk=False).get_opcodes():
                yield kind, a+x.start(), b+x.start(), c+y.start(), d+y.start(), x.start()
    else:
        for change in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
            yield (*change, 0)


def redistribute(values, pos, old, new):
    # Retain the run of every matched character, including unchanged units and suffixes.
    phrase = "".join(values)
    owners = [i for i, s in enumerate(values) for _ in s]
    if not owners:
        return [new] + [""] * (len(values) - 1)
    rebuilt = [[] for _ in values]
    for ix in range(pos):
        rebuilt[owners[ix]].append(phrase[ix])
    for kind, a, b, c, d, origin in aligned_pieces(old, new):
        if kind == "insert":
            run = owners[pos + a - 1] if a > origin else owners[pos + a]
            rebuilt[run].append(new[c:d])
        else:
            for j in range(c, d):
                slot = a + (j-c) * (b-a) // (d-c)
                rebuilt[owners[pos + slot]].append(new[j])
    for ix in range(pos+len(old), len(phrase)):
        rebuilt[owners[ix]].append(phrase[ix])
    strings = ["".join(parts) for parts in rebuilt]
    guard("".join(strings) == phrase[:pos] + new + phrase[pos+len(old):],
          "Replacement would reorder adjacent content")
    return strings


def paragraph_target(root, op):
    guard(op.get("shape"), "Name the paragraph's shape")
    shapes = [s for kind in ("sp", "cxnSp") for s in named_parts(root, kind, op["shape"])]
    guard(len(shapes) == 1, "Text shape name is missing or ambiguous")
    paragraphs = shapes[0].findall(P+"txBody/"+A+"p")
    index = op.get("paragraph", 1)
    guard(type(index) is int and 1 <= index <= len(paragraphs), "Invalid paragraph index")
    guard("paragraph" in op or len(paragraphs) == 1, "Select a paragraph by number")
    paragraph = paragraphs[index-1]
    guard(all(c.tag in (A+"r", A+"pPr", A+"endParaRPr") for c in paragraph),
          "Field or hard break inside the requested paragraph")
    blocks = list(islands(paragraph))
    guard(len(blocks) <= 1, "Ambiguous paragraph runs")
    tokens = blocks[0] if blocks else []
    guard("old" not in op or joined(tokens) == op["old"], "Paragraph differs from old text")
    return paragraph, tokens


def display_value(value):
    """Preserve zero and finite numbers without turning nulls or booleans into labels."""
    if type(value) in (int, float):
        guard(type(value) is int or math.isfinite(value), "Supply a finite numeric value")
        return str(value)
    return value


def text_operation(raw, op):
    guard(isinstance(op, dict) and op.get("action") in ("replace", "paragraph", "cell"),
          "Choose replace, paragraph or cell")
    guard("shape" not in op or isinstance(op["shape"], str) and op["shape"].strip(),
          "Provide a nonempty shape name")
    op = {k: display_value(v) if k in ("old", "new") else v for k, v in op.items()}
    guard(isinstance(op.get("new"), str), "Supply the new text")
    for key in ("old", "new"):
        if key in op:
            guard(isinstance(op[key], str) and not re.search(r"[\x00-\x1f\ud800-\udfff\ufffe\uffff]", op[key]),
                  "Provide single-line plain text for old and new")
    doc = SlideBytes(raw)
    if op["action"] == "cell":
        guard("old" in op, "Supply the complete old table value")
        paragraph, tokens = one_cell(doc.root, op)
        pos, old = 0, op["old"]
    elif op["action"] == "paragraph" or "paragraph" in op or "old" not in op:
        paragraph, tokens = paragraph_target(doc.root, op)
        pos, old = 0, joined(tokens)
    else:
        tokens, pos = one_match(doc.root, op)
        old = op["old"]
    if old == op["new"]:
        return raw, old
    if not tokens:
        return doc.revised([doc.fill_blank(paragraph, op["new"])]), old
    prior = [node.text or "" for node in tokens]
    after = redistribute(prior, pos, old, op["new"])
    return doc.revised([doc.inside(node, escape(value).encode("utf-8"))
                        for node, before, value in zip(tokens, prior, after) if before != value]), old


def revise_part(raw: bytes, op: dict) -> bytes:
    revised, _ = text_operation(raw, op)
    if revised == raw:
        return raw
    doc = SlideBytes(revised)
    patches = autofit_patches(doc)
    return doc.revised(patches) if patches else revised


def main(argv=None):
    cli = argparse.ArgumentParser(description="Apply one exact text or table edit to slide XML.")
    cli.add_argument("slide", type=Path)
    cli.add_argument("operation", type=Path, help="UTF-8 or BOM-marked UTF-16 JSON edit")
    cli.add_argument("destination", type=Path, help="New XML file in scratch")
    opts = cli.parse_args(argv)
    try:
        args = parse(opts.operation)
        revised = revise_part(opts.slide.read_bytes(), args)
        with opts.destination.open("xb") as handle:
            handle.write(revised)
    except (OSError, ValueError) as error:
        cli.error(str(error))


RID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
MAIN = "ppt/presentation.xml"
T = "{http://schemas.openxmlformats.org/drawingml/2006/main}t"


def read_archive(source):
    with ZipFile(source) as archive:
        names = archive.namelist()
        ensure(len(names) == len(set(names)) and archive.testzip() is None, "Damaged or ambiguous PPTX")
        return {name: archive.read(name) for name in names}


def page_names(parts):
    index = ET.fromstring(parts[MAIN])
    rels = ET.fromstring(parts["ppt/_rels/presentation.xml.rels"])
    links = {n.get("Id"): unquote(n.get("Target")) for n in rels
             if n.get("Type", "").endswith("/slide") and n.get("TargetMode") != "External"}
    names = [posixpath.normpath(posixpath.join("ppt", links[n.get(RID)])).lstrip("/")
             for n in index.findall("./{*}sldIdLst/{*}sldId")]
    ensure(len(set(names)) == len(names) and all(s in parts for s in names), "Broken page relationship")
    return names


def write_revision(previous, target, changes, omit=()):
    omit = set(omit) | {key for key, data in changes.items() if data is None}
    with ZipFile(previous) as origin, ZipFile(target, "w") as new:
        new.comment = origin.comment
        for item in origin.infolist():
            key = item.filename
            if key in omit:
                continue
            new.writestr(item, changes[key] if key in changes else origin.read(key))
        for key in sorted(changes.keys() - set(origin.namelist()) - set(omit)):
            new.writestr(key, changes[key])


def protected_design(package):
    return {name: digest(value) for name, value in package.items()
            if name.startswith(("ppt/slideLayouts/", "ppt/slideMasters/", "ppt/theme/"))
            and name.endswith((".xml", ".rels"))}


def _reachable(parts):
    """Walk internal OPC edges, including each owner's relationship part."""
    found, pending = set(), [""]
    while pending:
        owner = pending.pop()
        if owner in found:
            continue
        found.add(owner)
        parent, name = posixpath.split(owner)
        rel = posixpath.join(parent, "_rels", name + ".rels")
        if rel not in parts:
            continue
        found.add(rel)
        for node in ET.fromstring(parts[rel]):
            if node.get("TargetMode") == "External":
                continue
            path = unquote(node.get("Target", "").split("#")[0])
            endpoint = posixpath.normpath(posixpath.join(parent, path)).lstrip("/")
            if endpoint in parts:
                pending.append(endpoint)
    return found


def opc_xml(root):
    """Keep default OPC namespaces for readers that reject prefixed metadata roots."""
    data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    return data.replace(b"xmlns:ns0=", b"xmlns=").replace(b"<ns0:", b"<").replace(b"</ns0:", b"</")


def revise_order(previous, target, order):
    """Select original slide IDs and remove only parts made unreachable by the operation."""
    package = read_archive(previous)
    old = page_names(package)
    ensure(isinstance(order, list) and order and all(type(i) is int and 1 <= i <= len(old)
           for i in order) and len(order) == len(set(order)), "Use distinct original page numbers")
    if order == list(range(1, len(old)+1)):
        shutil.copyfile(previous, target)
        ensure(hashed(previous) == hashed(target), "No-op order changed the source")
        return {"action": "page_order", "source_pages": order, "removed": [], "parts": [],
                "retired_parts": [], "unchanged_verified": True}
    sequence = ET.fromstring(package[MAIN])
    ids = sequence.find("./{*}sldIdLst")
    existing = list(ids)
    ensure(len(existing) == len(old), "Unsupported slide list extension")
    removed = [i for i in range(1, len(old) + 1) if i not in order]
    ensure(not any(node.tag.rsplit("}", 1)[-1] in {"custShowLst", "sectionLst"}
                   for node in sequence.iter()), "Review custom shows or sections before changing page order")
    # Preserve namespace declarations, compatibility attributes and all other presentation bytes.
    source = package[MAIN]
    match = re.search(rb"<((?:[\w.-]+:)?sldIdLst)\b[^>]*>(.*?)</\1\s*>", source, re.S)
    ensure(match, "Cannot locate the presentation slide list")
    pieces = re.findall(rb"<(?:[\w.-]+:)?sldId\b[^>]*?/>", match[2])
    ensure(len(pieces) == len(existing), "Use standard slide IDs without extension children")
    updated = source[:match.start(2)] + b"".join(pieces[i-1] for i in order) + source[match.end(2):]
    changes = {MAIN: updated}
    if removed:
        relname = "ppt/_rels/presentation.xml.rels"
        links = ET.fromstring(package[relname])
        dropped = {existing[i-1].get(RID) for i in removed}
        for link in list(links):
            if link.get("Id") in dropped:
                links.remove(link)
        changes[relname] = opc_xml(links)
    unreachable = _reachable(package) - _reachable({**package, **changes})
    ensure(all(old[i-1] in unreachable for i in removed),
           "A retained slide links to a removed page. Resolve the link first")
    ensure(not unreachable.intersection(protected_design(package)), "Page deletion would detach design XML")
    if unreachable:
        manifest = "[Content_Types].xml"
        types = ET.fromstring(package[manifest])
        for item in list(types):
            if unquote(item.get("PartName", "")).lstrip("/") in unreachable:
                types.remove(item)
        changes[manifest] = opc_xml(types)
    write_revision(previous, target, changes, unreachable)
    saved = read_archive(target)
    expected = [old[i-1] for i in order]
    ensure(page_names(saved) == expected and all(saved[p] == package[p] for p in expected),
           "Saved page order or retained XML differs")
    ensure(not unreachable.intersection(saved), "Deleted media is still present")
    return {"action": "page_order", "source_pages": order, "removed": removed,
            "parts": sorted(changes), "retired_parts": sorted(unreachable)}


def choose(job):
    if job.get("starting"):
        ensure(not job.get("pages"), "A starting deck accepts only targeted operations")
        ensure(isinstance(job.get("edits", []), list) and
               (job.get("edits") or job.get("page_order") or job.get("append_pages") or job.get("preserve_all") is True),
               "Supply the requested edits or a revised page order")
        route = "surgical_edit"
    else:
        ensure(job.get("pages") and not job.get("append_pages") and not job.get("edits") and "page_order" not in job,
               "Provide pages or a starting deck with edits")
        route = "build"
    ensure(job.get("mode", route) == route, "Requested mode conflicts with the supplied source")
    return route


def duplicate_check(text):
    ensure(isinstance(text, str) and text.strip(), "Empty or non-text slide content")
    return text


def put_notes(slide, speaker):
    text = duplicate_check(speaker)
    # The public accessor creates the notes part and its relationship on first use.
    notes = slide.notes_slide
    frame = notes.notes_text_frame
    if frame is None:
        # A custom notes master can omit its body. Add it only to this notes page.
        shapes = notes.shapes
        index = 1 + max((p.placeholder_format.idx for p in notes.placeholders), default=0)
        shapes._spTree.add_placeholder(shapes._next_shape_id, "Speaker notes",
                                       PP_PLACEHOLDER.BODY, "horz", "full", index)
        frame = notes.notes_text_frame
    ensure(frame is not None, "Missing speaker notes body")
    frame.text = text


def presentation_source(path):
    if path.suffix.lower() != ".potx":
        return str(path)
    # python-pptx expects the presentation content type even when the design is a template.
    stream = BytesIO()
    with ZipFile(path) as source, ZipFile(stream, "w") as view:
        for item in source.infolist():
            content = source.read(item)
            if item.filename == "[Content_Types].xml":
                content = content.replace(b"presentationml.template.main+xml", b"presentationml.presentation.main+xml")
            view.writestr(item, content)
    stream.seek(0)
    return stream


def generate(job, path, target, inbox=None, work=None, append=False):
    """Keep the source package authoritative for every locked design and retained slide."""
    ensure(Presentation is not None, "Generation needs python-pptx")
    book = Presentation(presentation_source(path))
    original = read_archive(path)
    old_names = page_names(original)
    previous = list(book.slides)
    if not append:
        slide_ids = book.slides._sldIdLst
        for old in list(slide_ids):
            book.part.drop_rel(old.rId)
            slide_ids.remove(old)
    pages = job["append_pages" if append else "pages"]
    ensure(isinstance(pages, list) and pages, "Provide one or more pages")
    warnings = layout.add_pages(book, pages, original, standalone=not append and not job.get("master"),
                                load_image=lambda ref: source_materials.figure_bytes(ref, inbox or path.parent, work)[0],
                                put_notes=put_notes)
    if append:
        # python-pptx normalizes the old slide filenames on first access. Undo that
        # renumbering, including gaps left by page_order, before serializing any rels.
        for slide, name in zip(previous, old_names):
            slide.part.partname = PackURI("/" + name)
        # A removed original slide must never be mistaken for a newly appended page.
        reserved = set(original)
        if job.get("page_order") and inbox and job.get("starting"):
            with ZipFile(attachment(inbox, job["starting"])) as source:
                reserved.update(source.namelist())
        next_id = 1
        for slide in list(book.slides)[len(previous):]:
            while f"ppt/slides/slide{next_id}.xml" in reserved:
                next_id += 1
            slide.part.partname = PackURI(f"/ppt/slides/slide{next_id}.xml")
            next_id += 1
    book.save(str(target))
    built = read_archive(target)
    locked = restore_design(original, built)
    if append:
        controls = {MAIN, "ppt/_rels/presentation.xml.rels", "[Content_Types].xml"}
        locked.update({k: v for k, v in original.items() if k not in controls})
    for name in page_names(built)[len(previous) if append else 0:]:
        locked[name] = fixed_frames(built[name])
    saved = target.with_suffix(".restored")
    write_revision(target, saved, locked, set(protected_design(built)) - set(protected_design(original)))
    saved.replace(target)
    fresh = read_archive(target)
    ensure(all(fresh[k] == v for k, v in locked.items()), "Design inheritance failed")
    ensure(protected_design(original) == protected_design(fresh), "Design part inventory changed")
    return warnings or []


def restore_design(original, built):
    locked = {k: original[k] for k in protected_design(original)}
    ensure(locked.keys() <= built.keys(), "Template lost protected design parts")
    extras = set(protected_design(built)) - set(locked)
    if extras:
        # Some writers create a second default theme solely for a new notes master.
        # Link those notes to the existing template theme and remove that duplicate.
        themes = sorted(k for k in locked if k.startswith("ppt/theme/") and k.endswith(".xml"))
        ensure(themes and all(re.fullmatch(r"ppt/theme/theme\d+\.xml", name) for name in extras),
               "Unexpected template additions")
        for part, data in built.items():
            if not part.endswith(".rels"):
                continue
            edges = ET.fromstring(data)
            changed = False
            parent = posixpath.dirname(posixpath.dirname(part))
            for edge in edges:
                if edge.get("TargetMode") == "External":
                    continue
                item = posixpath.normpath(posixpath.join(parent, unquote(edge.get("Target", "")))).lstrip("/")
                if item in extras:
                    ensure(part.startswith("ppt/notesMasters/"), "The generated theme changes the slide design")
                    edge.set("Target", posixpath.relpath(themes[0], parent))
                    changed = True
            if changed:
                locked[part] = opc_xml(edges)
        manifest = ET.fromstring(built["[Content_Types].xml"])
        for node in list(manifest):
            if node.get("PartName", "").lstrip("/") in extras:
                manifest.remove(node)
        locked["[Content_Types].xml"] = opc_xml(manifest)
    return locked


def edits_for(op):
    kind = op["action"]
    ensure(kind in ("replace", "paragraph", "cell", "point", "reading"), "Unknown surgical operation")
    if kind == "reading":
        point = dict(op, action="point")
        if "chart" in op:
            point["shape"] = op["chart"]
        return [dict(op, action="cell", shape=op["table"]), point]
    return [op]


def relationship_part(owner):
    parent, name = posixpath.split(owner)
    return posixpath.join(parent, "_rels", name + ".rels")


def image_ref(op):
    return next((op[key] for key in ("file", "image", "figure", "source", "new") if key in op), None)


def image_operation(op):
    return op["action"] in ("picture", "replace_picture", "insert_picture") or (
        op["action"] == "replace" and ("image" in op or "file" in op))


def figure_sources(job, inbox, work, stage=None):
    records, extracted = [], {}
    for scope in ("pages", "edits", "append_pages"):
        for index, spec in enumerate(job.get(scope, []), 1):
            ref = image_ref(spec) if scope == "edits" and image_operation(spec) else (
                (spec.get("figure") or spec.get("image")) if scope != "edits" else None)
            if ref is None:
                continue
            content, proof = source_materials.figure_bytes(ref, inbox, work)
            page = spec.get("page", index)
            order = job.get("page_order")
            if scope == "edits" and order and page in order:
                page = order.index(page) + 1
            if scope == "append_pages":
                page += len(order) if order else len(page_names(read_archive(attachment(inbox, job["starting"]))))
            records.append(dict(proof, scope=scope, index=index, slide_page=page))
            name = proof["file"]
            if name.startswith("extracted_figures/"):
                ensure(Path(name).parent.as_posix() == "extracted_figures", "Invalid extraction path")
                if stage is not None:
                    target = stage / name
                    target.parent.mkdir(exist_ok=True)
                    target.write_bytes(content)
                    extracted[name] = proof
                else:
                    ensure(source_materials.recreate_figure(proof, inbox) == content, "Figure does not match its source")
    if extracted:
        publish(stage / "extracted_figures/manifest.json", {"figures": list(extracted.values()), "warnings": []})
    return records


def patch_runs(doc, parent, old, new):
    """Locate a single literal phrase in ordinary runs without crossing fields or breaks."""
    guard(isinstance(old, str) and old and isinstance(new, str), "Provide a nonempty before and a text after")
    hits = []
    for p in parent.iter(A + "p"):
        for group in islands(p):
            phrase = joined(group)
            pos = phrase.find(old)
            if pos >= 0:
                guard(phrase.find(old, pos + 1) < 0, "Ambiguous phrase")
                hits.append((group, pos))
    guard(len(hits) == 1, "Missing or ambiguous phrase in notes or chart title")
    if old == new:
        return doc.raw
    group, pos = hits[0]
    prior = [node.text or "" for node in group]
    values = redistribute(prior, pos, old, new)
    return doc.revised([doc.inside(node, escape(value).encode()) for node, a, value in zip(group, prior, values)
                        if a != value])


def title_patch(package, part, op):
    guard(op.get("shape"), "Select the chart by shape")
    slide = ET.fromstring(package[part])
    frames = list(named_parts(slide, "graphicFrame", op["shape"]))
    guard(len(frames) == 1, "Missing or ambiguous chart")
    ref = frames[0].find(".//" + CH + "chart")
    guard(ref is not None and sum(c.get(RID) == ref.get(RID) for c in slide.iter(CH + "chart")) == 1,
          "Missing or shared chart reference")
    name = ref_target(package, part, ref.get(RID), "chart")
    doc = SlideBytes(package[name], CH + "chartSpace")
    chart = doc.root.find(CH + "chart")
    title = chart.find(CH + "title")
    old = inventory.body_text(title.find(CH + "tx/" + CH + "rich")) if title is not None else ""
    if "old" in op:
        guard(title is not None, "The chart has no title")
        data = patch_runs(doc, title, display_value(op["old"]), display_value(op["new"]))
    else:
        text = op["text"]
        guard(isinstance(text, str), "Provide a chart title")
        if old == text and title is not None:
            data = doc.raw
        elif old and "\n" not in old and "\n" not in text:
            data = patch_runs(doc, title, old, text)
        else:
            fragment = ET.Element(CH + "title")
            rich = ET.SubElement(ET.SubElement(fragment, CH + "tx"), CH + "rich")
            ET.SubElement(rich, A + "bodyPr")
            ET.SubElement(rich, A + "lstStyle")
            for line in text.split("\n"):
                ET.SubElement(ET.SubElement(ET.SubElement(rich, A + "p"), A + "r"), T).text = line
            start, stop = node_span(doc, title) if title is not None else (doc.bounds[chart][2],) * 2
            data = doc.revised([(start, stop, ET.tostring(fragment, encoding="utf-8"))])
    auto = ET.fromstring(data).find(CH + "chart/" + CH + "autoTitleDeleted")
    if auto is not None and auto.get("val", "1") in ("1", "true"):
        fresh = SlideBytes(data, CH + "chartSpace")
        flag = fresh.root.find(CH + "chart/" + CH + "autoTitleDeleted")
        data = fresh.revised([(*node_span(fresh, flag), b"")])
    after = ET.fromstring(data).find(CH + "chart/" + CH + "title/" + CH + "tx/" + CH + "rich")
    return {name: data}, {"before": old, "after": inventory.body_text(after)}


def open_for_addition(package, part):
    ensure(Presentation is not None, "Creating notes or pictures needs python-pptx")
    stream = BytesIO()
    with ZipFile(stream, "w") as archive:
        for name, value in package.items():
            archive.writestr(name, value)
    stream.seek(0)
    book = Presentation(stream)
    # Do not access book.slides here; the accessor renumbers existing slide parts.
    slide = next(p.slide for p in book.part.package.iter_parts() if str(p.partname) == "/" + part)
    return book, slide


def added_parts(package, book, owners):
    stream = BytesIO()
    book.save(stream)
    built = read_archive(stream)
    locked = restore_design(package, built)
    keys = (built.keys() - package.keys()) | set(owners) | {"[Content_Types].xml"}
    return {key: locked.get(key, built[key]) for key in keys if key in built and key not in protected_design(built)}


def notes_patch(package, part, op):
    name = inventory.relation(package, part, "notesSlide")
    before = inventory.notes(package, part)
    if op.get("mode") in ("set", "replace_all") and op["mode"] not in op:
        op = {**op, op["mode"]: op.get("text", op.get("new"))}
    if "before" in op:
        guard(name, "Missing original speaker notes")
        doc = SlideBytes(package[name], P + "notes")
        bodies = [s for s in doc.root.iter(P + "sp")
                  if any(n.get("type") == "body" for n in s.iter(P + "ph"))]
        guard(len(bodies) == 1, "Missing or ambiguous speaker notes body")
        updates = {name: patch_runs(doc, bodies[0], op["before"], op["after"])}
    else:
        if "set" in op:
            guard(not before.strip(), "Use replace_all for existing notes")
            text = op["set"]
        else:
            text = op["replace_all"]
        if type(text) is bool and text:
            text = op.get("text", op.get("new"))
        guard(isinstance(text, str), "Supply the speaker notes text")
        if text == before:
            return {}, {"before": before, "after": text}
        book, slide = open_for_addition(package, part)
        if text.strip():
            put_notes(slide, text)
        else:
            slide.notes_slide.notes_text_frame.clear()
        if name:
            updates = {name: slide.notes_slide.part.blob}
        else:
            owners = [relationship_part(part)]
            if not inventory.relation(package, MAIN, "notesMaster"):
                owners.extend((MAIN, relationship_part(MAIN)))
            updates = added_parts(package, book, owners)
    after = inventory.notes({**package, **updates}, part)
    return updates, {"before": before, "after": after}


def insert_picture(package, part, op, inbox, work):
    from lxml import etree
    area = op.get("region", op.get("box", op.get("rect", op.get("area"))))
    guard(isinstance(area, (list, tuple)) and len(area) == 4 and
          all(type(v) in (int, float) and 0 <= v <= 1 for v in area), "Supply a normalized picture region")
    x, y, w, h = area
    guard(w > 0 and h > 0 and x + w <= 1.00000001 and y + h <= 1.00000001, "Picture outside canvas")
    book, slide = open_for_addition(package, part)
    content, proof = source_materials.figure_bytes(image_ref(op), inbox, work)
    width, height = book.slide_width.pt, book.slide_height.pt
    box = (x * width, y * height, w * width, h * height)
    doc = SlideBytes(package[part])
    _, bg = inventory.backdrop(package, part, doc.root)
    dark = bool(bg and wcag_contrast(bg, "FFFFFF") > wcag_contrast(bg, "000000"))
    count = len(slide.shapes)
    layout.add_picture(slide, box, content, op.get("caption"), op.get("shape", "Figure"), dark)
    fragments = b"".join(etree.tostring(s._element) for s in list(slide.shapes)[count:])
    tree = doc.root.find(P + "cSld/" + P + "spTree")
    tail = tree.find(P + "extLst")
    pos = doc.bounds[tail][1] if tail is not None else doc.bounds[tree][3]
    updates = added_parts(package, book, [relationship_part(part)])
    updates[part] = doc.revised([(pos, pos, fragments)])
    return updates, {"after": proof["sha256"], "region": area}


def image_patch(package, part, op, inbox, work=None):
    """Change a single local picture without applying an obsolete crop to its replacement."""
    doc = SlideBytes(package[part])
    guard(isinstance(op.get("shape"), str) and op["shape"], "Select a named picture")
    pictures = [p for p in doc.root.iter(P+"pic") if any(
        n.get("name") == op["shape"] for n in p.findall(P+"nvPicPr/"+P+"cNvPr"))]
    guard(len(pictures) == 1, "Missing or ambiguous picture")
    picture = pictures[0]
    ref = picture.find(P+"blipFill/"+A+"blip")
    embedded = RID.removesuffix("id") + "embed"
    guard(ref is not None and ref.get(embedded), "An embedded picture is required")
    rid = ref.get(embedded)
    guard(sum(b.get(embedded) == rid for b in doc.root.iter(A+"blip")) == 1,
          "Shared picture binding would affect another object")
    item = ref_target(package, part, rid, "image")
    updates, target_item = {}, item
    if op["action"] != "reset_crop":
        content, _ = source_materials.figure_bytes(image_ref(op), inbox, work)
        from PIL import Image
        with Image.open(BytesIO(content)) as replacement:
            fmt = replacement.format
            replacement.verify()
        guard(fmt in ("PNG", "JPEG"), "Provide a PNG or JPEG picture")
        suffix = Path(item).suffix.lower()
        if (fmt == "PNG" and suffix != ".png") or (fmt == "JPEG" and suffix not in (".jpg", ".jpeg")):
            # Bind the original shape to a new, correctly typed part without transcoding pixels.
            ext = "png" if fmt == "PNG" else "jpg"
            new = "ppt/media/patch-" + digest(item.encode() + content)[:24] + "." + ext
            guard(new not in package, "A new image would overwrite another media part")
            target_item = new
            key = relationship_part(part)
            rels = ET.fromstring(package[key])
            for edge in rels:
                if edge.get("Id") == rid:
                    edge.set("Target", posixpath.relpath(new, posixpath.dirname(part)))
            updates[key] = opc_xml(rels)
            types = ET.fromstring(package["[Content_Types].xml"])
            for node in list(types):
                if unquote(node.get("PartName", "")).lstrip("/") == item:
                    types.remove(node)
            if not any(node.get("Extension", "").lower() == ext for node in types):
                types.insert(0, ET.Element(types.tag.removesuffix("Types") + "Default",
                                          Extension=ext, ContentType="image/" + fmt.lower()))
            updates["[Content_Types].xml"] = opc_xml(types)
            updates[item] = None  # Exclusive ownership was checked before retiring this media.
            updates[new] = content
        else:
            updates[item] = content
    crop = picture.find(P+"blipFill/"+A+"srcRect")
    guard(type(op.get("reset_crop", True)) is bool, "reset_crop must be a boolean")
    reset = crop is not None and (op.get("reset_crop", True) or op["action"] == "reset_crop")
    if reset:
        updates[part] = doc.revised([(*node_span(doc, crop), b"")])
    return updates, {"part": target_item, "reset_crop": reset, "before": digest(package[item]),
                     "after": digest(package[item] if op["action"] == "reset_crop" else content)}


def planned_parts(package, requested, inbox, work=None):
    names = page_names(package)
    number = requested["page"]
    ensure(type(number) is int and 1 <= number <= len(names), "Edit page is out of range")
    part = names[number-1]
    updates, chart_ops = {}, []
    event = {"page": number, "action": requested["action"], "before": display_value(requested.get("old")),
             "after": display_value(requested.get("new"))}
    action = requested["action"]
    if action in ("notes", "chart_title", "insert_picture", "reset_crop") or image_operation(requested):
        if action == "notes":
            updates, details = notes_patch(package, part, requested)
        elif action == "chart_title":
            updates, details = title_patch(package, part, requested)
        elif action == "insert_picture":
            updates, details = insert_picture(package, part, requested, inbox, work)
        else:
            updates, details = image_patch(package, part, requested, inbox, work)
        event.update(details)
    else:
        for op in edits_for(requested):
            if op["action"] == "point":
                guard("_writer_round_trip" not in op, "Invalid point option")
                if decimal_value(op["old"]) == decimal_value(op["new"]):
                    # Verify the writer's original 16-digit spelling without rounding a new edit.
                    op = dict(op, _writer_round_trip=True)
                    audit_point(package, part, op)
                else:
                    updates.update(revise_point(package, part, op))
                chart_ops.append(op)
            else:
                updates[part], event["before"] = text_operation(package[part], op)
    updates = {k: v for k, v in updates.items() if package.get(k) != v}
    if updates and action not in ("notes", "chart_title"):
        after = fixed_frames(updates.get(part, package[part]))
        if after != package[part]:
            updates[part] = after
        else:
            updates.pop(part, None)
    event.update(parts=sorted(updates), unchanged_verified=not updates)
    return part, updates, chart_ops, event


def verify_step(package, current, requested, inbox, work=None):
    """Reconstruct authorized part changes from the preceding version, then read saved values."""
    part, updates, chart_ops, event = planned_parts(package, requested, inbox, work)
    retired = {name for name, content in updates.items() if content is None}
    ensure(current.keys() == (package.keys() | updates.keys()) - retired,
           "Package member inventory changed during an edit")
    for name, content in current.items():
        ensure(content == updates.get(name, package.get(name)), "Reopened part differs from the edit plan: " + name)
    if part in updates:
        assert_frames(current[part])
    event["chart_audit"] = [audit_point(current, part, op) for op in chart_ops]
    return event


def apply_one(previous, target, requested, inbox=None, work=None):
    package = read_archive(previous)
    _, updates, _, _ = planned_parts(package, requested, inbox, work)
    if updates:
        write_revision(previous, target, updates)
    else:
        shutil.copyfile(previous, target)
        ensure(hashed(previous) == hashed(target), "No-op version differs from its source")
    return verify_step(package, read_archive(target), requested, inbox, work)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def verify_xml(baseline, final, touched, mode, order=None):
    origin = read_archive(baseline)
    saved = read_archive(final)
    left, right = page_names(origin), page_names(saved)
    if mode == "surgical_edit":
        expected = left if order is None else [left[i-1] if i is not None else None for i in order]
        ensure(len(expected) == len(right) and all((target not in left if old is None else old == target)
               for old, target in zip(expected, right)), "Slide order or count changed")
    design = protected_design(saved)
    ensure(design == protected_design(origin),
           "Master, layout or theme changed")
    records, mapping = [], []
    for index, path in enumerate(right, 1):
        source_index = order[index-1] if order is not None else index
        prior = digest(origin[left[source_index-1]]) if source_index and source_index <= len(left) else None
        current = digest(saved[path])
        protected = mode == "surgical_edit" and index not in touched
        ensure(not protected or prior == current, "Unexpected slide XML change on page %d" % index)
        records.append({"page": index, "part": path, "protected": protected, "source_page": source_index,
                        "original_hash": prior, "reopened_hash": current, "equal": prior == current})
        if not protected and (mode == "build" or prior != current):
            assert_frames(saved[path])
        root = ET.fromstring(saved[path])
        item_list = []
        for shape in root.iter():
            if shape.tag.rsplit("}", 1)[-1] not in {"sp", "graphicFrame", "pic"}:
                continue
            descriptor = shape.find("./*/{*}cNvPr")
            name = descriptor.get("name") if descriptor is not None else None
            wording = ["".join(t.text or "" for t in p.iter(T)) for p in shape.iterfind(".//{*}p")]
            item_list.append({"shape": name, "text": wording,
                              "chart": shape.find(".//{*}chart") is not None})
        mapping.append({"page": index, "source_page": source_index, "objects": item_list})
    return records, mapping


def version(stage, index):
    folder = stage / "versions" / ("v%d" % index)
    folder.mkdir(parents=True)
    return folder / "slides.pptx"


def append_event(job, previous, current):
    old, new = page_names(previous), page_names(current)
    count = len(job["append_pages"])
    ensure(new[:len(old)] == old and len(new) == len(old) + count, "Unplanned append or reordering")
    controls = {MAIN, relationship_part(MAIN), "[Content_Types].xml"}
    ensure(all(current.get(k) == value for k, value in previous.items() if k not in controls),
           "Appending pages changed an existing package part")
    build_values({"pages": job["append_pages"]}, current, len(old))
    return dict(action="append_pages", count=count, before=len(old), after=len(new))


def appended_order(order, event):
    return list(order or range(1, event["before"] + 1)) + [None] * event["count"]


NUMBER = re.compile(r"(?<![\d.])[-+−]?(?:\d+(?:\.\d+)?|\.\d+)(?:[Ee][+-]?\d+)?(?!\d|\.\d)")
SUMMARY = re.compile(r"\b(?:summary|overview|conclusions?)\b|总结|结论|汇总", re.I)


def numeric_tokens(value):
    result = {}
    for token in NUMBER.findall("" if value is None else str(value)):
        try:
            result[Decimal(token.replace("−", "-"))] = token
        except InvalidOperation:
            continue
    return result


def stale_values(package, records, events):
    """Flag surviving old readings only in relevant visible prose, chart titles and notes."""
    changes = {}
    for event in events:
        if event["action"] not in {"replace", "cell", "point", "reading"} or event.get("unchanged_verified"):
            continue
        old = numeric_tokens(event.get("before"))
        new = numeric_tokens(event.get("after"))
        for token in old.keys() - new.keys():
            changes.setdefault(token, {"text": old[token], "pages": set()})["pages"].add(event["page"])
    findings = []
    if not changes:
        return findings
    for row in records:
        part = row["part"]
        shapes = list(inventory.shape_records(package, part, ET.fromstring(package[part])))
        texts = [s for s in shapes if s["type"] == "text" and s["text"].strip()]
        heading = next((s["text"] for s in texts if s["name"].casefold() in ("heading", "title") or
                        s.get("placeholder", {}).get("type") in ("title", "ctrTitle")),
                       texts[0]["text"] if texts else "")
        summary = bool(SUMMARY.search(heading))
        fields = [("notes", "Speaker notes", inventory.notes(package, part))]
        for shape in shapes:
            if shape.get("chart"):
                fields.append(("chart_title", shape["name"], shape["chart"].get("title", "")))
            elif shape["text"]:
                fields.append(("body", shape["name"], shape["text"]))
        for field, shape, text in fields:
            tokens = numeric_tokens(text)
            for old, change in sorted(changes.items()):
                origins = change["pages"]
                if old in tokens and (summary or row["source_page"] in origins):
                    findings.append(dict(page=row["page"], field=field, shape=shape, old=change["text"],
                                         source_pages=sorted(origins), excerpt=text[:220]))
    return findings


def check_opc(parts):
    """Check internal OPC targets on full decks, allowing external links and fragment IDs."""
    if "[Content_Types].xml" not in parts:
        ensure("_rels/.rels" not in parts, "OPC content type manifest is missing")
        # The low-level byte editor also accepts a set of loose XML parts.
        return False
    ensure("_rels/.rels" in parts, "Missing root package relationships")
    for node in ET.fromstring(parts["[Content_Types].xml"]):
        if node.get("PartName"):
            ensure(unquote(node.get("PartName")).lstrip("/") in parts, "Missing declared part " + node.get("PartName"))
    for key, data in parts.items():
        if not key.endswith(".rels"):
            continue
        parent = posixpath.dirname(posixpath.dirname(key))
        ids = set()
        for edge in ET.fromstring(data):
            ensure(edge.get("Id") not in ids, "Duplicate relationship in " + key)
            ids.add(edge.get("Id"))
            if edge.get("TargetMode") == "External":
                continue
            name = unquote(edge.get("Target", "").split("#")[0])
            if name:
                target = posixpath.normpath(posixpath.join(parent, name)).lstrip("/")
                ensure(target in parts, "Missing internal package part " + target)
    return True


def assess(job, inbox, saved, records, edits, rolled_back, citation_check):
    citation_check["opc_valid"] = check_opc(saved)
    citation_check.update(evidence_tools.review_deck(job, saved, page_names(saved), inbox))
    stale = [] if rolled_back else stale_values(saved, records, edits)
    citation_check["stale_value_findings"] = stale
    for row in stale:
        citation_check["review_warnings"].append(
            f"Page {row['page']} {row['field']} ({row['shape']}) still contains old value {row['old']}.")
    return stale


def run_pipeline(job, inbox, scratch, stage):
    """The transaction supplies its work root as scratch, separate from the isolated stage."""
    route = choose(job)
    work = scratch
    citation_check = audit_anchors(job, inbox)
    citation_check["figures"] = figure_sources(job, inbox, work, stage)
    first = version(stage, 0)
    source = job.get("starting") or job.get("master")
    if source:
        base = attachment(inbox, source)
        ensure(base.suffix.lower() == ".pptx" or route == "build" and base.suffix.lower() == ".potx",
               "Use an editable PPTX source or a POTX master")
        shutil.copyfile(base, first)
        ensure(hashed(base) == hashed(first), "Original snapshot differs from the input")
    else:
        layout.new_book().save(str(first))
        base = first
    edits, touched, previous, layout_warnings = [], set(), first, []
    order = job.get("page_order")
    if route == "build":
        previous = version(stage, 1)
        layout_warnings = generate(job, base, previous, inbox, work)
        touched.update(range(1, len(job["pages"])+1))
        edits.append({"action": "build", "count": len(touched)})
    else:
        for idx, op in enumerate(job.get("edits", []), 1):
            target = version(stage, idx)
            change = apply_one(previous, target, op, inbox, work)
            edits.append(change)
            if not change["unchanged_verified"]:
                touched.add(change["page"])
            previous = target
        if order is not None:
            target = version(stage, len(edits) + 1)
            edits.append(revise_order(previous, target, order))
            ensure(all(op["page"] in order for op in job.get("edits", [])), "An edited slide was also removed")
            touched = {i for i, old in enumerate(order, 1) if old in touched}
            previous = target
        if job.get("append_pages"):
            target = version(stage, len(edits) + 1)
            layout_warnings = generate(job, previous, target, inbox, work, append=True)
            event = append_event(job, read_archive(previous), read_archive(target))
            edits.append(event)
            order = appended_order(order, event)
            touched.update(range(event["before"] + 1, event["after"] + 1))
            previous = target
    final = stage / output_name(job, "revised.pptx")
    ensure(not final.exists(), "The deck name overlaps a protected version")
    final.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(previous, final)
    check_cover(job, first, final, route)
    if route == "surgical_edit":
        audit_final_points(read_archive(final), job, edits)
    records, mapping = verify_xml(first, final, touched, route, order)
    images = stage / "visuals"
    images.mkdir()
    visual = visual_delta(first, final, images, touched, route, source_order=order)
    issues = list(visual["issues"])
    warnings = layout_warnings + list(visual.get("warnings", []))
    conflicts = design_conflicts(read_archive(first))
    if conflicts:
        warnings.append("Frozen template parts contain AutoFit. These parts were preserved and listed in slide_diff.json.")
    if not visual["renderer"]:
        notices = issues or ["Render comparison unavailable. Review the deck manually."]
        issues = []
    else:
        # Font substitution, updated fields and minor text reflow require a visual check.
        # Blank or missing pages mean the requested content did not survive the edit.
        notices = [entry for entry in issues if not render_blocker(entry)]
        issues = [entry for entry in issues if entry not in notices]
    warnings = list(dict.fromkeys(warnings + notices))
    visual.update(warnings=list(dict.fromkeys(visual.get("warnings", []) + notices)), issues=list(issues))
    rolled_back = bool(route == "surgical_edit" and issues)
    if rolled_back:
        shutil.copyfile(first, final)
        ensure(hashed(first) == hashed(final), "Rollback was not byte exact")
        touched.clear()
        records, mapping = verify_xml(first, final, touched, route)
        issues.append("Render regression. Restored the original deck. Review the attempted version.")
    pdf_name, previews = None, []
    if visual.get("pdf"):
        rendered = images / visual["pdf"]
        if rolled_back:
            rendered.unlink()
            visual["pdf"] = None
        else:
            pdf_name = output_name(job, final.relative_to(stage).with_suffix(".pdf").as_posix())
            destination = stage / pdf_name
            destination.parent.mkdir(parents=True, exist_ok=True)
            rendered.replace(destination)
            visual["pdf"] = pdf_name
            visual["pdf_sha256"] = hashed(destination)
    if not rolled_back:
        previews = ["visuals/" + row["after"] for row in visual.get("pages", []) if row.get("after")]
    overview = None
    if not rolled_back and visual.get("overview"):
        overview = "overview.png"
        (images / visual["overview"]).replace(stage / overview)
    unchanged = all(row["equal"] for row in records if row["protected"])
    saved = read_archive(final)
    design = protected_design(saved)
    contrast = contrast_audit(saved, page_names(saved))
    warnings.extend(contrast["warnings"])
    warnings.extend(citation_check["warnings"])
    stale = assess(job, inbox, saved, records, edits, rolled_back, citation_check)
    warnings.extend(citation_check["review_warnings"])
    if job.get("preview_only"):
        warnings.append("Template preview only. Supply the requested content before presenting scientific findings.")
    warnings = list(dict.fromkeys(warnings))
    schema = Contract(job.get("output_contract", {}))
    speaker = None
    if citation_check["speaker_notes"] or schema.fields & {"speaker_notes", "notes"} or "speaker_notes.md" in schema.paths:
        speaker = "speaker_notes.md"
        publish(stage / speaker, citation_check["speaker_notes"] or "# Speaker notes\n\nNo speaker notes supplied.")
    publish(stage / "slide_plan.json", citation_check["slide_plan"])
    for keys, output in (({"export_artifact", "pdf", "deck_pdf"}, pdf_name), ({"overview"}, overview)):
        if not output and keys & schema.required:
            issues.append("Missing required export " + ", ".join(sorted(keys & schema.required)))
    compliance = dict(opc_valid=citation_check["opc_valid"], unchanged_slides_locked=unchanged, design_preserved=True,
                      file_integrity_passed=True, factual_verification_status=citation_check["factual_verification_status"],
                      renderer=visual["renderer"], stale_value_count=len(stale),
                      workorder_passed=citation_check["workorder_passed"])
    evidence = evidence_map(job, base, final, records, edits, rolled_back, stage, design, citation_check)
    evidence.update(stale_value_findings=stale, warnings=warnings)
    publish(stage / "validation.json", {"wcag_contrast": contrast, "warnings": warnings,
            "anchor_status": evidence["anchor_status"], "anchors": evidence["anchors"], "claims": evidence["claims"],
            "workorder_checks": citation_check["workorder_checks"], "time_budget": citation_check["time_budget"],
            "compliance_checks": compliance, "stale_value_findings": stale,
            "issues": issues, "untouched_verified": unchanged})
    publish(stage / "evidence_map.json", evidence)
    publish(stage / "slide_diff.json", {"mode": route, "slides": records, "visuals": visual,
            "rolled_back": rolled_back, "protected_design": design,
            "template_autofit_conflicts": conflicts, "warnings": warnings, "unchanged_verified": unchanged})
    publish(stage / "content_map.json", {"slides": mapping, "revisions": edits})
    reports(stage, edits, records, warnings, issues, rolled_back, conflicts, contrast)
    publish(stage / "replay.json", {k: v for k, v in job.items() if k in
            {"master", "starting", "pages", "edits", "page_order", "result_keys", "mode",
             "paper", "source", "quote", "source_page", "evidence_page", "evidence", "support",
             "evidence_file", "preserve_all", "preview_only", "append_pages", "claims", "workorder_checks",
             "target_duration_minutes", "duration_minutes", "duration", "workorder", "locator"}})
    replay(job, inbox, stage, citation_check["sources"], citation_check["figures"])
    required_missing = sorted(name for name in schema.paths - {"result.json"}
                              if not (stage / name).is_file() or not (stage / name).stat().st_size)
    exceptions = list(issues)
    if required_missing:
        exceptions.append("Missing or empty artifacts: " + ", ".join(required_missing))
    return {"deck": final.relative_to(stage).as_posix(), "mode": route, "diff": "slide_diff.json", "content": "content_map.json",
            "evidence_map": "evidence_map.json", "validation": "validation.json",
            "anchor_status": evidence["anchor_status"], "compliance_checks": compliance, "exceptions": exceptions,
            "speaker_notes": speaker, "slide_plan": "slide_plan.json", "overview": overview,
            "time_budget": citation_check["time_budget"],
            "wcag_contrast": {k: v for k, v in contrast.items() if k != "runs"},
            "history": "change_log.md", "replay": "reproduce.sh", "versions": len(edits)+1,
            "revised_pages": sorted(touched), "renderer": visual["renderer"],
            "pdf": pdf_name, "previews": previews,
            "rolled_back": rolled_back, "source_pages": [row["source_page"] for row in records],
            "untouched_verified": unchanged, "unchanged_verified": unchanged,
            "report": "report.md", "reproduce": "reproduce.py", "warnings": warnings,
            "template_autofit_conflicts": conflicts,
            "deck_sha256": hashed(final)}, issues


def check_cover(job, source, final, mode):
    result = read_archive(final)
    cover = page_names(result)[0]
    key = str(job["case_id"]).strip()
    if not key:
        return
    def occurrences(data):
        root = ET.fromstring(data)
        identifier = re.compile(r"(?<![A-Za-z0-9])" + re.escape(key) + r"(?![A-Za-z0-9])")
        return sum(len(identifier.findall(joined(p.iter(T)))) for p in root.iter(A+"p"))
    before = read_archive(source)
    existing = occurrences(before[cover]) if mode == "surgical_edit" and cover == page_names(before)[0] else 0
    ensure(occurrences(result[cover]) <= existing, "Remove the case identifier from visible cover text")


def build_values(job, package, offset=0):
    """Compare native text, table and chart values to the original page declarations."""
    pages = page_names(package)[offset:]
    ensure(len(pages) == len(job["pages"]), "Wrong generated slide count")
    for path, spec in zip(pages, job["pages"]):
        root = ET.fromstring(package[path])
        assert_frames(package[path])
        expected = {key.capitalize(): layout.plain(spec[key])
                    for key in ("heading", "remarks", "subtitle", "citation", "takeaway") if spec.get(key)}
        if spec.get("speaker"):
            ensure(inventory.notes(package, path) == layout._lines(spec["speaker"]), "Generated notes differ")
        for key, wording in expected.items():
            shapes = list(named_parts(root, "sp", key))
            ensure(len(shapes) == 1, "Generated shape changed: " + key)
            text = "\n".join(joined(p.iter(T)) for p in shapes[0].iter(A+"p"))
            ensure(text == wording, "Generated text differs from the plan: " + key)
        if "table" in spec:
            rows = [[inventory.body_text(cell.find(A + "txBody")) for cell in row.findall(A + "tc")]
                    for row in root.iter(A + "tr")]
            ensure(rows == [[layout.plain(x) for x in row] for row in layout.table_rows(spec)],
                   "Generated table values differ")
        if "columns" in spec or "chart" in spec:
            chart = layout.chart_spec(spec)
            for series, row in enumerate(chart["series"], 1):
                for number, value in enumerate(row["values"], 1):
                    audit_point(package, path, dict(action="point", shape=chart["name"], series=series,
                                                    point=number, new=value, _writer_round_trip=True))


def audit_final_points(package, job, revisions):
    """Reopen each surviving point once, after all edits to its workbook."""
    pages = page_names(package)
    original = job.get("page_order") or range(1, len(pages) + 1)
    parts = dict(zip(original, pages))
    latest = {}
    for requested, event in zip(job.get("edits", []), revisions):
        if not event["chart_audit"]:
            continue
        points = [item for item in edits_for(requested) if item["action"] == "point"]
        ensure(len(points) == len(event["chart_audit"]), "Missing chart audit evidence")
        for op, proof in zip(points, event["chart_audit"]):
            part = parts[requested["page"]]
            # The chart part identifies the same shape even across name and ID selectors.
            key = (part, proof["chart"], op["series"], op["point"])
            latest[key] = (op, proof)
    for (part, _, _, _), (op, proof) in latest.items():
        if decimal_value(op["old"]) == decimal_value(op["new"]):
            op = dict(op, _writer_round_trip=True)
        ensure(audit_point(package, part, op) == proof, "Final chart binding changed")


def check_delivery(job, inbox, stage):
    mode = choose(job)
    source = job.get("starting") or job.get("master")
    base = attachment(inbox, source) if source else stage / "versions/v0/slides.pptx"
    log = parse(stage / "slide_diff.json")
    if log["visuals"].get("pdf"):
        proof = attachment(stage, log["visuals"]["pdf"])
        ensure(hashed(proof) == log["visuals"]["pdf_sha256"], "Rendered PDF changed")
    history = parse(stage / "content_map.json")
    ensure(mode == log["mode"], "The revision route changed")
    order = job.get("page_order")
    previous = stage / "versions/v0/slides.pptx"
    ensure(hashed(base) == hashed(previous), "Original snapshot changed")
    previous_parts = read_archive(previous)
    touched = set()
    verified = []
    if mode == "build":
        previous = stage / "versions/v1/slides.pptx"
        previous_parts = read_archive(previous)
        build_values(job, previous_parts)
        touched = set(range(1, len(job["pages"])+1))
        verified.append({"action": "build", "count": len(touched)})
    else:
        for index, op in enumerate(job.get("edits", []), 1):
            path = stage / f"versions/v{index}/slides.pptx"
            current = read_archive(path)
            event = verify_step(previous_parts, current, op, inbox, stage)
            if not event["unchanged_verified"]:
                touched.add(event["page"])
            else:
                ensure(hashed(path) == hashed(previous), "No-op changed the original bytes")
            verified.append(event)
            previous, previous_parts = path, current
        if order is not None:
            path = stage / f"versions/v{len(verified)+1}/slides.pptx"
            tmp = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
            tmp.mkdir(parents=True, exist_ok=True)
            try:
                check = Path(tmp) / "ordered.pptx"
                event = revise_order(previous, check, order)
                ensure(read_archive(check) == read_archive(path), "Page selection or data payload changed")
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
            verified.append(event)
            touched = {i for i, old in enumerate(order, 1) if old in touched}
            previous = path
        if job.get("append_pages"):
            path = stage / f"versions/v{len(verified)+1}/slides.pptx"
            event = append_event(job, read_archive(previous), read_archive(path))
            verified.append(event)
            order = appended_order(order, event)
            touched.update(range(event["before"] + 1, event["after"] + 1))
            previous = path
    ensure(history["revisions"] == verified, "Revision records changed")
    final = stage / output_name(job, "revised.pptx")
    if log["rolled_back"]:
        touched, order = set(), None
        ensure(hashed(base) == hashed(final), "Rollback was altered")
    else:
        ensure(hashed(previous) == hashed(final), "Final deck differs from the last verified version")
        if mode == "surgical_edit":
            audit_final_points(read_archive(final), job, verified)
        check_cover(job, base, final, mode)
    records, mapping = verify_xml(base, final, touched, mode, order)
    ensure(mapping == history["slides"], "Slide content map changed")
    ensure(protected_design(read_archive(final)) == log["protected_design"], "Design verification changed")
    ensure(records == log["slides"], "Reopened slide hashes differ from the diff")
    ensure(log["template_autofit_conflicts"] == design_conflicts(read_archive(base)), "Template conflicts changed")
    citation_check = audit_anchors(job, inbox)
    citation_check["figures"] = figure_sources(job, inbox, stage)
    saved = read_archive(final)
    stale = assess(job, inbox, saved, records, verified, log["rolled_back"], citation_check)
    proofs = evidence_map(job, base, final, records, verified, log["rolled_back"], stage, log["protected_design"],
                          citation_check)
    ensure(all(note in log["warnings"] for note in proofs["warnings"]), "Missing evidence warning")
    proofs.update(stale_value_findings=stale, warnings=log["warnings"])
    ensure(parse(stage / "evidence_map.json") == proofs, "Revision evidence changed")
    ensure(parse(stage / "slide_plan.json") == citation_check["slide_plan"], "Narrative budget changed")
    if citation_check["speaker_notes"]:
        ensure((stage / "speaker_notes.md").read_text(encoding="utf-8").rstrip("\n") ==
               citation_check["speaker_notes"].rstrip("\n"), "Speaker script changed")
    validation = parse(stage / "validation.json")
    ensure(validation["stale_value_findings"] == stale and validation["claims"] == citation_check["claims"]
           and validation["workorder_checks"] == citation_check["workorder_checks"], "Review evidence changed")
    ensure(validation["wcag_contrast"] == contrast_audit(saved, page_names(saved)), "Contrast evidence changed")
    ensure(validation["warnings"] == log["warnings"], "Review warnings changed")
    ensure(validation["anchor_status"] == proofs["anchor_status"] and validation["anchors"] == proofs["anchors"]
           and all(item in validation["warnings"] for item in proofs["warnings"]), "Citation review changed")
    receipt = parse(stage / "result.json")
    for key, value in receipt.items():
        if job.get("result_keys", {}).get(key, key) == "deck_sha256":
            ensure(value == hashed(final), "Final presentation digest changed")


def inspect(options):
    return inspect_decks(options, read_archive, page_names)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--edit-xml"]:
        sys.exit(main(sys.argv[2:]))
    sys.exit(cli("Build a template deck or apply versioned local PPTX corrections.",
                 run_pipeline, check_delivery, inspect))
