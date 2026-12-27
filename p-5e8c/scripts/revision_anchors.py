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


NUMBER = re.compile(r"(?<![A-Za-z0-9_.+\-])([+\-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[Ee][+\-]?\d+)?)"
                    r"(?!\d|\.\d)")
UNIT = re.compile(r"\s*(%|‰|×|°C|(?:[munpMµμ]?(?:mol|g|L|M)|mm|nm|cm|km|µm|μm|m|ms|min|s|h|"
                  r"rpm|U|pp|K|eV|(?:M|G|k)?Hz|W|V|MPa|Pa|GB|MB|x)"
                  r"(?:/(?:[munpMµμ]?L|h|min|s|g|m))*(?![A-Za-zµμ]))")
PAIR = re.compile(r"(?<!\w)([A-Za-z]+[-_]?\d+|[A-Za-z][\w-]*)\s*[:=|]\s*"
                  r"([+\-]?\d+(?:\.\d+)?)(?!\d)")
CLAUSE = re.compile(r"[,，;；、。!?！？\n]|(?<!\d)\.(?=\s|$)|\.(?=\s+[A-Za-z])|"
                    r"\b(?:and|while|whereas|vs)\b\.?|\s+\+\s+|以及|而|并且|和|与", re.I)
PUNCT = str.maketrans({**{chr(i): chr(i - 0xfee0) for i in range(0xff01, 0xff5f)
                          if not chr(i - 0xfee0).isalnum()},
                       "−": "-", "ﬁ": "fi", "ﬂ": "fl", "\u00ad": "", "µ": "μ"})


def fold(text):
    """Repair words hyphenated across PDF lines, preserving ordinary negative signs."""
    return " ".join(re.sub(r"(?<=[a-zA-Z])-\s*\n\s*(?=[a-zA-Z])", "", text).split())


def readings(text):
    text = text.translate(PUNCT)
    for match in NUMBER.finditer(text):
        unit = UNIT.match(text, match.end())
        yield Decimal(match[1]), unit[1] if unit else ""


def token_in(term, text):
    if not term:
        return True
    left = r"(?<![A-Za-z0-9_])" if term[0].isascii() and term[0].isalnum() else ""
    right = r"(?![A-Za-z0-9_])" if term[-1].isascii() and term[-1].isalnum() else ""
    return bool(re.search(left + re.escape(term) + right, text, re.I))


def metric_status(source, metric, subject, value, unit):
    """Bind both orders of a metric and its reading within one clause."""
    metric, subject = (str(x or "").translate(PUNCT).strip() for x in (metric, subject))
    # Only coordinated clauses in the same sentence can establish that a
    # reading belongs to a different metric. Unrelated sentences are not proof.
    sentences = re.split(r"[。！？!?\n]|\.(?=\s|$)(?<!vs\.)", source.translate(PUNCT), flags=re.I)
    clauses = [(i, part, list(readings(part))) for i, sentence in enumerate(sentences)
               for part in CLAUSE.split(sentence)]
    related = [(i, part, vals) for i, part, vals in clauses if vals and token_in(metric, part)]
    if subject:
        local = [(i, part, vals) for i, part, vals in related if token_in(subject, part)]
        if local:
            related = local
        else:
            # A subject may govern both halves of a coordinated sentence.
            related = [item for item in related if token_in(subject, sentences[item[0]])
                       and sum(1 for row in related if row[0] == item[0]) == 1]
    candidates = [pair for _, _, vals in related for pair in vals]
    if not candidates:
        return "review_required"
    if (value, unit) in candidates:
        return "verified"
    if any(v == value and u and unit and u != unit for v, u in candidates):
        return "unit_mismatch"
    if value and (-value, unit) in candidates:
        return "sign_mismatch"
    # An unattested number is a review item. Block only a demonstrable reassignment.
    context = {i for i, _, vals in related if any(u == unit for _, u in vals)}
    if (metric or subject) and any(i in context and (value, unit) in vals for i, _, vals in clauses):
        return "metric_mismatch"
    return "review_required"


def check_values(claim, source, label):
    """Keep explicit key, sign and unit conflicts hard. Return unsupported readings for review."""
    origin = list(readings(source))
    unsupported = []
    for value, unit in readings(claim):
        matches = [u for v, u in origin if v == value]
        if matches:
            ensure(not unit or unit in matches or "" in matches,
                   f"{label} conflicts with the cited unit for {value} {unit}")
        else:
            ensure(not any(v == -value and (not unit or u == unit) for v, u in origin),
                   f"{label} conflicts with the cited sign for {value}")
            unsupported.append(str(value) + unit)
    bindings = {}
    for key, value in PAIR.findall(source.translate(PUNCT)):
        bindings.setdefault(key, set()).add(Decimal(value))
    for key, value in PAIR.findall(claim.translate(PUNCT)):
        ensure(key not in bindings or Decimal(value) in bindings[key] or
               not any(v == Decimal(value) for v, _ in origin),
               f"metric_mismatch: {label} conflicts with the cited reading for {key}")
    # Recognize explicit, repeated metric labels in legacy, unstructured page anchors.
    for clause in CLAUSE.split(claim.translate(PUNCT)):
        pairs = list(readings(clause))
        if len(pairs) != 1:
            continue
        names = re.findall(r"\b(?:recovery|yield|accuracy|precision|recall|AUC|F1|R2)\b|"
                           r"回收率|产率|收率|准确率|精确率|召回率", clause, re.I)
        for name in names:
            if name == "收率" and "回收率" in source and "收率" not in source.replace("回收率", ""):
                continue
            ensure(metric_status(source, name, "", *pairs[0]) != "metric_mismatch",
                   f"metric_mismatch: {label} conflicts with the cited reading for {name}")
    return unsupported


def passage(path, page):
    """Read a one-based physical page, line span, page span or Markdown section."""
    suffix = path.suffix.lower()
    text_file = suffix in (".txt", ".md", ".csv", ".tsv", ".json")
    if isinstance(page, str):
        locator = page.strip()
        line = re.fullmatch(r"L([1-9]\d*)(?:\s*-\s*L?([1-9]\d*))?", locator, re.I)
        if line and text_file:
            lines = read_text(path).replace("\r\n", "\n").replace("\r", "\n").split("\n")
            first, last = int(line[1]), int(line[2] or line[1])
            return "\n".join(lines[first-1:last]) if first <= last <= len(lines) else ""
        if locator.startswith("#") and text_file:
            heading = locator.lstrip("#").strip().casefold()
            lines, level = [], 0
            for row in read_text(path).splitlines():
                title = re.match(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$", row)
                if title and level and len(title[1]) <= level:
                    break
                if title and not level and title[2].casefold() == heading:
                    level = len(title[1])
                if level:
                    lines.append(row)
            return "\n".join(lines)
        span = re.fullmatch(r"P?([1-9]\d*)(?:\s*-\s*P?([1-9]\d*))?", locator, re.I)
        if not span:
            return ""
        page, last = int(span[1]), int(span[2] or span[1])
    elif type(page) is int:
        last = page
    else:
        return ""
    if page < 1 or last < page:
        return ""
    if suffix == ".pdf":
        if pdf is None:
            return ""
        try:
            with pdf.open(str(path)) as doc:
                if last <= len(doc):
                    return "\n".join(fold(doc[i].get_text()) for i in range(page-1, last))
        except (RuntimeError, OSError, ValueError):
            pass
        return ""
    if text_file:
        pages = read_text(path).split("\f")
        return "\n".join(pages[page-1:last]) if last <= len(pages) else ""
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
               "quote": str(quote or ""), "locator": entry.get("locator", item.get("locator", number))}


def item_text(item):
    """Check only new assertions. Old values are expected to differ from their corrections."""
    if "action" in item:
        if item.get("action") in ("replace_picture", "picture", "reset_crop", "insert_picture") or "image" in item:
            return ""
        return str(next((item[k] for k in ("new", "after", "text", "set", "replace_all") if k in item), ""))
    remarks = item.get("remarks", [])
    values = [item.get("heading", ""), item.get("speaker", ""), item.get("takeaway", ""),
              *(remarks if isinstance(remarks, list) else [remarks])]
    table = item.get("table", [])
    for row in table.get("rows", []) if isinstance(table, dict) else table:
        values.extend(row)
    values.extend(item.get("columns", {}).get("readings", []))
    for series in item.get("chart", {}).get("series", []):
        values.extend(series.get("values", []))
    metrics = item.get("metrics", [])
    if isinstance(metrics, dict):
        metrics = [{"label": k, "value": v} for k, v in metrics.items()]
    for row in metrics:
        if isinstance(row, dict):
            values.append(f"{row.get('label', '')} {row.get('value', '')}{row.get('unit', '')}")
        else:
            values.append(" ".join(map(str, row)))
    return "\n".join(str(val) for val in values)


def audit_anchors(job, inbox):
    checks, claims, warnings, sources, pages = [], [], [], {}, {}
    default = job.get("paper") or job.get("evidence_file")
    if not default:
        choices = [p.relative_to(inbox).as_posix() for p in inbox.rglob("*") if p.is_file()
                   and p.name != "task.md" and p.suffix.lower() in (".pdf", ".md", ".txt")]
        if len(choices) == 1:
            default = choices[0]

    def lookup(ref):
        name, locator = ref.get("source"), ref.get("locator", 1)
        if not isinstance(name, str) or re.match(r"^(?:https?://|doi:)", name, re.I):
            return ""
        ensure(not re.search(r"^[/\\]|:|(?:^|[/\\])\.\.(?:[/\\]|$)", name),
               "Use an input-relative evidence path")
        path = safe(inbox / name)
        if not path.is_file() or type(locator) not in (str, int):
            return ""
        path = attachment(inbox, name)
        if name not in sources:
            sources[name] = hashed(path)
        ref["sha256"] = sources[name]
        if (name, locator) not in pages:
            try:
                pages[name, locator] = passage(path, locator)
            except (UnicodeError, OSError):
                pages[name, locator] = ""
        return pages[name, locator]

    requests = [("case", 0, job)]
    for scope, key in (("edit", "edits"), ("page", "pages"), ("append", "append_pages")):
        requests += [(scope, n, item) for n, item in enumerate(job.get(key, []), 1)]
    for kind, index, request in requests:
        label = f"{kind.capitalize()} {index}" if kind != "case" else "Case"
        originals, local = [], []
        for ref in anchors_for(request, default):
            name, locator, quote = ref["source"], ref["locator"], ref["quote"]
            text = lookup(ref)
            if text:
                check_values(quote, text, label)
                originals.append(text)
            if name and name.lower().endswith(".pdf"):
                quote, text = fold(quote), fold(text)
            exact = bool(quote.strip() and quote in text)
            ref.update(scope=kind, index=index, anchor_status="verified" if exact else "unverified_warning")
            if not exact:
                where = f"{name}, {locator}" if name else "unspecified source"
                warning = f"{label} anchor_status=unverified_warning. Check the wording against {where}."
                warnings.append(warning)
                ref["warning"] = warning
            local.append(ref)
        if local and kind != "case" and originals:
            unmatched = check_values(item_text(request), "\n".join(originals), label)
            if unmatched:
                warning = f"{label} review_required. Unverified readings: " + ", ".join(unmatched)
                warnings.append(warning)
                local[0].update(anchor_status="unverified_warning", warning=warning)
        checks.extend(local)

    for index, claim in enumerate(job.get("claims", []), 1):
        ref = dict(claim, source=claim.get("source") or default,
                   locator=claim.get("locator", claim.get("source_page", 1)))
        text = lookup(ref)
        metric, subject = claim.get("metric"), claim.get("subject")
        quote = str(claim.get("quote") or "")
        unit = str(claim.get("unit") or "").strip().translate(PUNCT)
        reading = str(claim.get("value", "")).strip().translate(PUNCT)
        status = "review_required"
        if text and metric and NUMBER.fullmatch(reading):
            status = metric_status(text, metric, subject, Decimal(reading), unit)
        if status.endswith("_mismatch"):
            raise ValueError(f"{status}: Claim {index} ({metric} {reading}{unit}) conflicts with "
                             f"{ref['source']} at {ref['locator']}")
        exact = bool(text and (not quote.strip() or fold(quote) in fold(text)))
        ref.update(status=status, anchor_status="verified" if exact else "unverified_warning")
        if status != "verified" or not exact:
            reason = status if status != "verified" else ref["anchor_status"]
            ref["warning"] = (f"Claim {index} {reason}. Check {metric} {reading}{unit} "
                              f"against {ref['source']} at {ref['locator']}.")
            warnings.append(ref["warning"])
        claims.append(ref)
    return {"anchors": checks, "claims": claims, "warnings": list(dict.fromkeys(warnings)),
            "sources": sources, "factual_verification_status": "review_required" if warnings else
            "verified" if checks or claims else "not_requested"}
