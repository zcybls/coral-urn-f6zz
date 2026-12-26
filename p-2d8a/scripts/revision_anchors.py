"""Check the wording and reported measurements behind a requested revision."""
import sys
sys.dont_write_bytecode = True

from decimal import Decimal
import re
import xml.etree.ElementTree as ET
from zipfile import ZipFile

from delivery import safe
from revision_room import attachment, ensure, hashed, read_text
from slide_pixels import pdf


NUMBER = re.compile(r"(?<![\w.+\-])([+\-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[Ee][+\-]?\d+)?)"
                    r"(?!\d|\.\d)")
UNIT = re.compile(r"\s*((?:[munpM\u00b5\u03bc]?g|[munpM\u00b5\u03bc]?mol|[munpM\u00b5\u03bc]?L|"
                  r"mg|rpm|mM|h|min|s|U|%|\u00b0C)(?:/(?:[munpM\u00b5\u03bc]?L|h|min|g))*)(?!\w)")
PAIR = re.compile(r"(?<!\w)([A-Za-z]+[-_]?\d+|[A-Za-z][\w-]*)\s*[:=|]\s*"
                  r"([+\-]?\d+(?:\.\d+)?)(?!\d)")
PUNCT = str.maketrans({**{chr(i): chr(i - 0xfee0) for i in range(0xff01, 0xff5f)
                          if not chr(i - 0xfee0).isalnum()},
                       "\u2212": "-", "\ufb01": "fi", "\ufb02": "fl", "\u00ad": ""})


def readings(text):
    text = text.translate(PUNCT)
    for match in NUMBER.finditer(text):
        unit = UNIT.match(text, match.end())
        yield Decimal(match[1]), unit[1] if unit else ""


def check_values(claim, source, label):
    """A typographic difference cannot justify a substituted value, sign or measured unit."""
    origin = list(readings(source))
    if not origin:
        return
    for value, unit in readings(claim):
        matches = [u for v, u in origin if v == value]
        ensure(matches and (not unit or unit in matches or "" in matches),
               f"{label} conflicts with the cited measurement {value} {unit}".strip())
    bindings = {}
    for key, value in PAIR.findall(source.translate(PUNCT)):
        bindings.setdefault(key, set()).add(Decimal(value))
    for key, value in PAIR.findall(claim.translate(PUNCT)):
        ensure(key not in bindings or Decimal(value) in bindings[key],
               f"{label} conflicts with the cited reading for {key}")


def passage(path, page):
    if type(page) is not int or page < 1:
        return ""
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        if pdf is None:
            return ""
        try:
            with pdf.open(str(path)) as doc:
                return doc[page-1].get_text() if page <= len(doc) else ""
        except (RuntimeError, OSError, ValueError):
            return ""
    if suffix in (".pptx", ".potx"):
        from deck_inventory import shape_records, notes
        from cache_pair import LINK, read_node, resolve
        with ZipFile(path) as archive:
            parts = {item: archive.read(item) for item in archive.namelist()}
        order = read_node(parts, "ppt/presentation.xml").findall("./{*}sldIdLst/{*}sldId")
        if page > len(order):
            return ""
        link = order[page-1].get(LINK)
        relationships = read_node(parts, "ppt/_rels/presentation.xml.rels")
        part = next((resolve("ppt", item) for item in relationships if item.get("Id") == link), None)
        if part is None:
            return ""
        blocks = []
        for row in shape_records(parts, part, ET.fromstring(parts[part])):
            blocks.append(row["text"])
            for series in row.get("chart", {}).get("series", []):
                blocks.extend(map(str, series["categories"] + series["values"]))
        return "\n".join(blocks + [notes(parts, part)])
    if suffix in (".txt", ".md", ".csv", ".tsv", ".json"):
        pages = read_text(path).split("\f")
        return pages[page-1] if page <= len(pages) else ""
    return ""


def anchors_for(item, default_source):
    raw = item.get("evidence")
    if raw is None and (item.get("quote") is not None or item.get("support") is not None):
        raw = item.get("support") or {}
    if raw is None:
        return
    for entry in raw if isinstance(raw, list) else [raw]:
        if isinstance(entry, str):
            if re.search(r"\.(pdf|txt|md|csv|tsv|pptx|potx|json)$", entry, re.I):
                entry = {"file": entry}
            else:
                entry = {"quote": entry}
        if not isinstance(entry, dict):
            entry = {}
        source = (entry.get("source") or entry.get("file") or entry.get("path") or
                  item.get("source") or item.get("paper") or default_source)
        number = entry.get("page", entry.get("source_page", item.get("source_page", item.get("evidence_page", 1))))
        quote = entry.get("quote", entry.get("text", item.get("quote", "")))
        yield {"source": source if isinstance(source, str) else None, "page": number,
               "quote": str(quote or "")}


def item_text(item):
    """Check only new assertions. Old values are expected to differ from their corrections."""
    if "action" in item:
        if item.get("action") in ("replace_picture", "picture", "reset_crop") or "image" in item:
            return ""
        return str(item.get("new", ""))
    values = [item.get("heading", ""), item.get("speaker", ""), *item.get("remarks", [])]
    for row in item.get("table", []):
        values.extend(row)
    values.extend(item.get("columns", {}).get("readings", []))
    return "\n".join(str(val) for val in values)


def audit_anchors(job, inbox):
    checks, warnings, sources, pages = [], [], {}, {}
    default = job.get("paper") or job.get("evidence_file")
    if not default:
        choices = [p.relative_to(inbox).as_posix() for p in inbox.rglob("*") if p.is_file()
                   and p.name != "task.md" and p.suffix.lower() in (".pdf", ".md", ".txt")]
        if len(choices) == 1:
            default = choices[0]
    requests = [("case", 0, job)]
    requests += [("edit", n, request) for n, request in enumerate(job.get("edits", []), 1)]
    requests += [("page", n, request) for n, request in enumerate(job.get("pages", []), 1)]
    for kind, index, request in requests:
        label = f"{kind.capitalize()} {index}" if kind != "case" else "Case"
        originals, local = [], []
        for ref in anchors_for(request, default):
            name, page, quote = ref["source"], ref["page"], ref["quote"]
            text = ""
            if name and not re.match(r"^(?:https?://|doi:)", name, re.I):
                ensure(not re.search(r"^[/\\]|:|(?:^|[/\\])\.\.(?:[/\\]|$)", name),
                       "Use an input-relative evidence path")
                path = safe(inbox / name)
                if path.is_file():
                    path = attachment(inbox, name)
                    if name not in sources:
                        sources[name] = hashed(path)
                    ref["sha256"] = sources[name]
                    if type(page) is int:
                        if (name, page) not in pages:
                            pages[name, page] = passage(path, page)
                        text = pages[name, page]
            if text:
                check_values(quote, text, label)
                originals.append(text)
            exact = bool(quote.strip() and quote in text)
            ref.update(scope=kind, index=index, anchor_status="verified" if exact else "unverified_warning")
            if not exact:
                where = f"{name}, page {page}" if name else "unspecified source"
                warning = f"{label} anchor_status=unverified_warning. Check the wording against {where}."
                warnings.append(warning)
                ref["warning"] = warning
            local.append(ref)
        if local:
            if kind != "case":
                check_values(item_text(request), "\n".join(originals), label)
            checks.extend(local)
    return {"anchors": checks, "warnings": list(dict.fromkeys(warnings)), "sources": sources}
