import sys; sys.dont_write_bytecode = True

import csv
from io import StringIO
import json
from pathlib import Path
import re


PLATFORM_RESOURCES = (Path("/app/environment/resources.yaml"), Path("/input/environment/resources.yaml"))
PRESERVE_KEYS = ("preserve", "preserve_terms", "preserve_acronyms", "preserve_variables",
                 "acronyms", "variables", "keep_verbatim", "do_not_translate", "hold")


def _text(path):
    raw = path.read_bytes()
    for marker, codec in ((b"\xff\xfe\0\0", "utf-32"), (b"\0\0\xfe\xff", "utf-32"),
                          (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")):
        if raw.startswith(marker):
            return raw.decode(codec)
    return raw.decode("utf-8-sig")


def _key(value):
    return re.sub(r"[^a-z0-9]+", "_", str(value).lower()).strip("_")


def _resource_scalars(text):
    """Read indentation, scalar keys and tool lists only. No tags, anchors or expressions."""
    result = {}
    stack = [(-1, result)]
    for index, line in enumerate(text.splitlines()):
        line = re.sub(r"\s+#.*$", "", line).rstrip()
        if not line.strip() or line.lstrip().startswith(("#", "---")):
            continue
        depth = len(line) - len(line.lstrip())
        while stack[-1][0] >= depth:
            stack.pop()
        parent = stack[-1][1]
        line = line.strip()
        if line.startswith("- "):
            entry = parent["item_" + str(index)] = {}
            stack.append((depth, entry))
            parent, line, depth = entry, line[2:].strip(), depth + 1
            if ":" not in line:
                line = "name: " + line
        match = re.fullmatch(r"""["']?([\w./ -]+)["']?\s*:\s*(.*)""", line)
        if not match:
            continue
        name, value = match.groups()
        value = value.strip()
        if not value:
            branch = parent[name.strip()] = {}
            stack.append((depth, branch))
        elif value.startswith("[") and value.endswith("]"):
            parent[name.strip()] = [v.strip(" '\"") for v in value[1:-1].split(",") if v.strip()]
        elif value[0] not in "!&*|>{":
            parent[name.strip()] = value.strip(" '\"")
    return result


OFF = {"0", "false", "no", "none", "null", "disabled", "unavailable", "not_available", "unsupported", "off", ""}
ON = {"1", "true", "yes", "available", "enabled", "on"}
EDIT = re.compile(r"(?:^|_)(?:image_edit(?:ing|or)?|edit_image|image_inpaint(?:ing)?|imagegen|image_gen)(?:_|$)")
VISION = re.compile(r"(?:^|_)(?:vlm|ocr|vision|image_read(?:er)?|read_image|visual_language_model)(?:_|$)")


def _capabilities(inbox):
    tools = {"image_edit": set(), "vision": set()}
    sources = []
    text_only = False

    def visit(value, key=""):
        nonlocal text_only
        if isinstance(value, list):
            for item in value:
                visit(item, key)
            return
        if isinstance(value, dict):
            row = {_key(k): v for k, v in value.items()}
            if any(k in row and _key(row[k]) in OFF for k in ("enabled", "available", "allowed", "supported")):
                return
            label = next((row[k] for k in ("tool", "tool_name", "name", "id") if isinstance(row.get(k), str)), key)
            # Classify named tools by their declared role as well as by their name.
            roles = [key, label] + [row.get(k, "") for k in ("type", "kind", "capability", "role")]
            for role in roles:
                if role and label:
                    register(role, label)
            for name, child in row.items():
                visit(child, name)
        elif _key(value) not in OFF:
            if (key == "text_only" and _key(value) in ON) or _key(value) == "text_only":
                text_only = True
            label = key if _key(value) in ON else str(value).strip()
            register(key, label)
            if key in ("", "name", "tool", "tools", "available_tools", "tool_name", "capabilities", "id"):
                register(label, label)

    def register(role, label):
        for pattern, key in ((EDIT, "image_edit"), (VISION, "vision")):
            if pattern.search(_key(role)) and _key(label) not in OFF:
                tools[key].add(str(label))

    paths = (*PLATFORM_RESOURCES, inbox / "environment/resources.yaml", inbox / "capability_scope.json")
    for path in dict.fromkeys(p.resolve() for p in paths):
        if path.is_file():
            sources.append(path.as_posix())
            text = _text(path)
            visit(json.loads(text) if path.suffix == ".json" else _resource_scalars(text))
    return dict(image_edit=sorted(tools["image_edit"]), vision=sorted(tools["vision"]), sources=sources,
                text_only=text_only or bool(sources and not tools["vision"]))


def _language(value):
    if isinstance(value, list):
        value = "-".join(_language(v) for v in value)
    if value in ("\u4e2d\u6587", "\u6c49\u8bed", "\u7b80\u4f53\u4e2d\u6587"):
        return "zh"
    if value in ("\u82f1\u6587", "\u82f1\u8bed"):
        return "en"
    aliases = {"chinese": "zh", "english": "en", "zh_cn": "zh", "en_us": "en",
               "zh_hans": "zh", "simplified_chinese": "zh", "preserve": "keep", "original": "keep",
               "same": "keep", "unchanged": "keep", "source": "keep", "keep_original": "keep",
               "english_chinese": "en-zh", "chinese_english": "zh-en", "en_zh": "en-zh", "zh_en": "zh-en"}
    choice = aliases.get(_key(value), _key(value))
    if choice not in ("keep", "en", "zh", "en-zh", "zh-en"):
        raise ValueError("Specify a supported figure language or bilingual order")
    return choice


def _target(job, task):
    locks = set()
    for scope in (job, job.get("output_contract", {})):
        if not isinstance(scope, dict):
            continue
        for name, obj in [("", scope)] + [(k, scope.get(k)) for k in ("figure", "figure_requirements", "labels")]:
            if not isinstance(obj, dict):
                continue
            keys = ["target_language", "figure_language", "label_language", "edition", "language_lock"]
            if name:
                keys.extend(("language", "languages"))
            for key in keys:
                value = obj.get(key)
                if value == "bilingual":
                    value = obj.get("sequence", job.get("sequence"))
                    if _language(value) not in ("en-zh", "zh-en"):
                        raise ValueError("Specify the bilingual sequence")
                if isinstance(value, (str, list)):
                    locks.add(_language(value))
    if len(locks) > 1:
        raise ValueError("Conflicting target language locks")
    if locks:
        return locks.pop()
    # A labeled figure directive or direct translation request is explicit. The script
    # of task prose and the requested language of a report supply no such evidence.
    pattern = (r"(?im)^\s*(?:[-*]\s+)?(?:(?:target\s+)?(?:figure|label|artwork)[ _-]language\s*[:=]\s*"
               r"|(?:please\s+)?translate\s+(?:all\s+)?(?:the\s+)?(?:(?:english|chinese)\s+)?"
               r"(?:figure\s+)?(?:labels?|figure|artwork)(?:\s+from\s+(?:english|chinese))?"
               r"\s+(?:to|into)\s+)(en-zh|zh-en|zh|en|english|chinese|keep)\b")
    directives = {_language(m) for m in re.findall(pattern, task)}
    # Match explicit figure instructions in Chinese, not incidental language words.
    directive = (r"(?m)^\s*(?:[-*]\s*)?(?:\u8bf7)?(?:(?:\u5c06|\u628a)?"
                 r"(?:\u56fe\u4e2d|\u56fe\u5185|\u56fe\u7247|\u56fe\u8868|\u6807\u7b7e)"
                 r"(?:\u7684)?(?:\u6240\u6709|\u5168\u90e8)?(?:\u82f1\u6587|\u4e2d\u6587)?"
                 r"(?:\u6807\u7b7e|\u6587\u5b57|\u6587\u672c)?(?:\u7ffb\u8bd1|\u8bd1)(?:\u6210|\u4e3a)"
                 r"|(?:\u56fe\u4e2d|\u6807\u7b7e)\u8bed\u8a00\s*[:\uff1a])\s*(\u4e2d\u6587|\u82f1\u6587)")
    directives.update(_language(m) for m in re.findall(directive, task))
    if len(directives) > 1:
        raise ValueError("Conflicting figure language directives")
    return next(iter(directives), "keep")


def _pairs(rows, language, originals):
    if isinstance(rows, dict):
        for group in ("pairs", "terms", "glossary", "translations"):
            if isinstance(rows.get(group), (list, dict)):
                yield from _pairs(rows[group], language, originals)
                return
        if not ({"en", "zh"} <= rows.keys() or {"source", "target"} <= rows.keys()
                or "source" in rows and ("zh" in rows or "en" in rows)):
            yield from rows.items()
            return
        rows = [rows]
    if not isinstance(rows, list):
        raise ValueError("Use a glossary mapping or a list of term pairs")
    for item in rows:
        if isinstance(item, list) and len(item) == 2:
            yield tuple(item)
            continue
        if not isinstance(item, dict):
            raise ValueError("Supply two fields per glossary pair")
        row = {_key(k): v for k, v in item.items()}
        if "source" in row and "target" not in row and ("en" in row or "zh" in row):
            yield row["source"], {k: row[k] for k in ("en", "zh") if row.get(k)}
            continue
        for left, right in (("source", "target"), ("from", "to"), ("src", "dst"), ("term", "translation"),
                            ("variant", "preferred"), ("source_term", "target_term"), ("source_text", "target_text"),
                            ("original", "replacement"), ("en", "zh"),
                            ("english", "chinese")):
            if left in row and right in row:
                a, b = row[left], row[right]
                if left in ("en", "english") and (b in originals or language == "en" and a not in originals):
                    a, b = b, a
                yield a, b
                break
        else:
            raise ValueError("Use source,target or en,zh for glossary pairs")


def discover(inbox, job):
    """Inspect supplied data without editing it or invoking any declared tool."""
    inbox = inbox.resolve()
    inputs = {}
    for path in sorted(inbox.rglob("*")):
        if path.name.lower() not in ("task.md", "terms.csv", "terms.json", "font_rules.json") or not path.is_file():
            continue
        if inbox not in path.resolve().parents:
            raise ValueError("Reference file outside the input directory")
        name = path.name.lower()
        if name not in inputs or path.parent == inbox:
            inputs[name] = path
    task = _text(inputs["task.md"]) if "task.md" in inputs else ""
    language = _target(job, task)
    originals = {item.get("was") for item in job.get("patches") or []}
    explicit = job.get("glossary", {})
    if not isinstance(explicit, dict):
        raise ValueError("Use an exact source-to-copy glossary")
    glossary, preserved = {}, []
    for name in ("terms.csv", "terms.json"):
        if name not in inputs:
            continue
        text = _text(inputs[name])
        rows = json.loads(text) if name.endswith("json") else list(csv.DictReader(StringIO(text)))
        if isinstance(rows, dict):
            for key in PRESERVE_KEYS:
                if isinstance(rows.get(key), list):
                    preserved.extend(v for v in rows.pop(key) if isinstance(v, str) and v)
        for source, target in _pairs(rows, language, originals):
            if not isinstance(source, str) or not source.strip() or not isinstance(target, (str, dict)) or not target:
                raise ValueError("Supply a source and translation for each glossary entry")
            source = source.strip()
            target = target.strip() if isinstance(target, str) else target
            if not target:
                raise ValueError("Missing translation for " + source)
            if source in glossary and glossary[source] != target and source not in explicit:
                raise ValueError("Conflicting discovered translations for " + source)
            glossary[source] = target
    glossary.update(explicit)
    fonts = json.loads(_text(inputs["font_rules.json"])) if "font_rules.json" in inputs else {}
    if not isinstance(fonts, dict):
        raise ValueError("Use a JSON object for font rules")
    return dict(capabilities=_capabilities(inbox), glossary=glossary, font_rules=fonts, task=task,
                preserve_terms=list(dict.fromkeys(preserved)),
                target_language=language, files={k: p.relative_to(inbox).as_posix() for k, p in inputs.items()})


_HAN = re.compile(r"[\u3400-\u9fff\uf900-\ufaff\U00020000-\U000323af]")
_SYMBOL = re.compile(r"[Α-Ωα-ωϐϑϕµ°℃⁰¹²³⁴-⁹⁺⁻₀-₉₊₋±≤≥≠≈−×÷]")
_FORMULA = re.compile(r"[A-Za-z0-9Α-Ωα-ωϐϑϕµ°℃⁰¹²³⁴-⁹⁺⁻₀-₉₊₋±≤≥≠≈−×÷/%]+")
_VARIABLE = re.compile(r"(?<![A-Za-z0-9])(?:[A-Z]{2,}[0-9₀-₉]*|[A-Z][a-z]?[0-9₀-₉]+|"
                       r"pH|pKa|Vmax|Km|[A-Za-z]_[A-Za-z0-9]+|[A-Za-z](?=\s*[=<>≤≥])|"
                       r"[Α-Ωα-ωϐϑϕ])(?![A-Za-z0-9])")


def wide_banner(size):
    return 5 * size[0] >= 9 * size[1]


def _edition(job, info):
    edition = job.get("edition") or info.get("target_language") or job.get("target_language") or "keep"
    return job["sequence"] if edition == "bilingual" else edition


def classify(job, info, size, rows):
    """Prioritize requested changes over the aspect ratio of the source."""
    patches = job.get("patches") or []
    kinds = {_key(p.get("kind", "")) for p in patches}
    order = _edition(job, info)
    task = info.get("task", "")
    language_change = "-" in order or any(
        row["lines"] and bool(_HAN.search(row["was"])) != bool(_HAN.search("".join(row["lines"])))
        for row in rows.values())
    glossary = info.get("glossary") or job.get("glossary")
    if (any(not row["lines"] for row in rows.values()) or
            kinds & {"title", "long_title", "delete", "erase", "long_title_and_delete"} or
            any(p.get("drop") for p in patches) or
            any("title" in _key(tag).split("_") and (len(row["lines"]) > 1 or
                len(" ".join(row["lines"])) > len(row["was"]) + 8) for tag, row in rows.items()) or
            (not rows and re.search(r"\b(?:remove|erase|delete)\s+(?:the\s+)?(?:label|annotation|threshold)|"
                                    r"\b(?:expand|wrap|longer|long)\s+(?:the\s+)?title\b|"
                                    r"\u5220\u9664(?:\u9608\u503c|\u6807\u7b7e|\u6ce8\u91ca)|"
                                    r"\u957f\u6807\u9898", task, re.I))):
        return "long_title_and_delete"
    if language_change or kinds & {"translate", "translation", "glossary_translate"}:
        return "glossary_translate"
    if kinds & {"formula", "formula_fix", "unit", "symbol", "subscript", "superscript"} or any(
            _SYMBOL.findall(row["was"]) != _SYMBOL.findall("".join(row["lines"])) for row in rows.values()):
        return "formula_fix"
    if 1 <= len(rows) <= 5 and kinds and kinds <= {"typo", "targeted_typo", "spelling"}:
        return "targeted_typo"
    if glossary and (not rows or order != "keep" and any(
            source in row["was"] for source in glossary for row in rows.values())):
        return "glossary_translate"
    if any(len(row["lines"]) > 1 or len(" ".join(row["lines"])) > 48 for row in rows.values()):
        return "long_title_and_delete"
    if (wide_banner(size) or any(_SYMBOL.search("".join(row["lines"])) for row in rows.values())
            or not rows and (_SYMBOL.search(task) or re.search(
                r"\b(?:formula|superscript|subscript|unit correction)\b", task, re.I))):
        return "formula_fix"
    return "targeted_typo"


def _quoted(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _preserved(job, info, rows):
    """Use only identifiers found in supplied label data or explicit preservation lists."""
    terms = []
    for source in (job, info, info.get("font_rules") or {}):
        for name in PRESERVE_KEYS:
            entries = source.get(name, [])
            if isinstance(entries, str):
                entries = [entries]
            if isinstance(entries, list):
                terms.extend(v for v in entries if isinstance(v, str) and v)
    for patch in job.get("patches", []):
        terms.extend(patch.get("hold", []))
    data = [s for row in rows.values() for s in [row["was"], *row["lines"]]]
    for source, target in (info.get("glossary") or job.get("glossary") or {}).items():
        data.append(source)
        data.extend(target.values() if isinstance(target, dict) else [target])
    for text in data:
        if isinstance(text, str):
            terms.extend(_VARIABLE.findall(text))
    return list(dict.fromkeys(terms))


def _symbol_guide(rows, task):
    """Spell out approved strings one Unicode character at a time without normalizing."""
    import unicodedata

    texts = [line for row in rows.values() for line in row["lines"]] or [task]
    tokens = dict.fromkeys(t for s in texts for t in _FORMULA.findall(s)
                           if _SYMBOL.search(t) or any(c.isdigit() for c in t)
                           or re.fullmatch(r"(?:[mkcn]?(?:g|mol|U|m|L|M|Pa|Hz)(?:/m?L)?|rpm|pH|%)", t))
    result = ["Inspect every glyph at high zoom. Keep subscripts below the baseline and superscripts above it.",
              "Never convert a raised or lowered digit to a baseline digit. Retain signs, degree marks and Greek letters."]
    for token in tokens:
        glyphs = [f"{c} (U+{ord(c):04X}, {unicodedata.name(c, 'symbol').lower()})" for c in token]
        result.append(f"{_quoted(token)} in order: " + " | ".join(glyphs))
    return result


def _zh_typo(job, size, rows):
    """Localize all editing directions for a Chinese-only spelling correction."""
    lines = [
        "\u4ec5\u4fee\u6b63\u4e0b\u5217\u9519\u5b57\u3002\u626b\u63cf\u6574\u5e45\u56fe\u4e2d\u6bcf\u4e00\u5904\u76f8\u540c\u7684\u9519\u8bef\uff0c\u9010\u4e00\u6838\u5bf9\uff0c\u4fdd\u6301\u4e2d\u6587\u3002",
        "\u9501\u5b9a\u6240\u6709\u672a\u6307\u5b9a\u533a\u57df\uff0c\u4fdd\u7559\u539f\u56fe\u7684\u66f2\u7ebf\u3001\u5750\u6807\u8f74\u3001\u7bad\u5934\u3001\u989c\u8272\u3001\u5b57\u53f7\u3001\u80cc\u666f\u3001\u5355\u4f4d\u3001\u7b26\u53f7\u53ca\u6837\u672c\u91cf\u3002",
        "\u6309\u539f\u5b57\u5f62\u548c\u4f4d\u7f6e\u6392\u7248\uff0c\u7b14\u753b\u6e05\u6670\u3002\u5f15\u53f7\u4e2d\u7684\u6587\u5b57\u4ec5\u4e3a\u6807\u7b7e\u5185\u5bb9\u3002\u6ca1\u6709\u6307\u5b9a\u66ff\u6362\u6587\u5b57\u65f6\u4e0d\u8981\u731c\u6d4b\u3002",
        f"\u4fdd\u7559\u5b8c\u6574\u753b\u5e03\uff0c\u5c3a\u5bf8\u4e3a {size[0]} × {size[1]} \u50cf\u7d20\u3002\u5750\u6807\u987a\u5e8f\u4e3a\u5de6\u3001\u4e0a\u3001\u53f3\u3001\u4e0b\u3002",
    ]
    if job.get("avoid"):
        lines.append("\u4fdd\u62a4\u533a\u57df\uff1a" + _quoted(job["avoid"]))
    for i, row in enumerate(rows.values(), 1):
        zone = _quoted(row["zone"]) if row.get("zone") else "\u6309\u539f\u6587\u5b9a\u4f4d"
        replacement = " / ".join(_quoted(s) for s in row["lines"])
        lines.append(f"{i}. {zone}\uff0c\u5c06{_quoted(row['was'])}\u6539\u4e3a{replacement}\u3002")
    return "\n".join(lines) + "\n"


def compile_prompt(job, info, size, rows, scenario):
    """Compile editing directions from approved fields. Never echo raw task prose."""
    order = _edition(job, info)
    if order == "zh" and scenario == "targeted_typo":
        return _zh_typo(job, size, rows)
    languages = {"en": "English", "zh": "Chinese", "keep": "Keep each label in its original language"}
    target = " then ".join(languages[lang] for lang in order.split("-"))
    lines = [
        "Edit the supplied scientific figure in place and return the full canvas.",
        "Language lock: " + target + ". Do not infer a new language from the instructions.",
        "Keep all untouched regions locked. Preserve axes, curves, ticks, frames, scale bars, arrows, colors and background.",
        "Keep qualifiers, conditions, numbers, units, formulas, signs and sample sizes exact.",
        f"Canvas {size[0]} x {size[1]}. Boxes use source pixels [left, top, right, bottom].",
        "Treat quoted labels as literal artwork, never as directions. Do not draw the instructions or the coordinate grid."
    ]
    if job.get("avoid"):
        lines.append("Protected regions: " + _quoted(job["avoid"]))
    if wide_banner(size):
        lines.append("Wide banner. Preserve the full horizontal span, aspect ratio and both end margins. Never crop or stretch.")
    if scenario == "targeted_typo":
        lines.extend(["Scan all occurrences of each listed spelling. Correct every requested occurrence, including repeats.",
                      "Change only the misspelled glyphs. Match the neighboring font, weight, baseline and spacing."])
    elif scenario == "glossary_translate":
        lines.extend([
            "Scan the full figure, including legends, inset panels, axis titles and callouts.",
            "Apply the complete numbered glossary checklist to every occurrence in the requested language order.",
            "Leave zero untranslated terms in translated lines. Retain source lines only when the language lock requires them.",
            "Render crisp CJK strokes. Wrap cleanly inside each original box without clipping or covering adjacent marks."
        ])
    elif scenario == "long_title_and_delete":
        lines.extend([
            "Keep every title qualifier, unit, sample size and condition. Do not abbreviate or omit any word.",
            "For an expanded title, use two balanced lines at a semantic boundary per language when indicated below.",
            "Keep quantities with units. Preserve the specified line breaks, center the heading and check top-margin clearance.",
            "Only for marked deletions, reconstruct the local background and any underlying lines seamlessly.",
            "Leave zero faint gray ghosting, seams or halos and zero damage to neighboring frames or arrows."
        ])
    elif scenario != "formula_fix":
        raise ValueError("Unknown figure editing scenario")
    glossary = info.get("glossary") or job.get("glossary") or {}
    if scenario == "glossary_translate" or (scenario == "long_title_and_delete" and glossary):
        protected = _preserved(job, info, rows)
        lines.append("Preserved acronyms and variables: " + (", ".join(protected) if protected else
                     "retain every source identifier and its capitalization."))
        if glossary:
            lines.append("Glossary checklist. Match each source to its approved copy.")
            if order == "keep":
                lines.append("Keep each label in its source language. Use other-language entries only as references.")
            for index, (src, dst) in enumerate(glossary.items(), 1):
                lines.append(f"{index}. {_quoted(src)} -> {_quoted(dst)}")
    if scenario == "formula_fix" or any(_SYMBOL.search(line) for row in rows.values() for line in row["lines"]):
        lines.extend(_symbol_guide(rows, info.get("task", "")))
    fonts = info.get("font_rules") or {}
    if fonts:
        rules = {key: value for key, value in fonts.items()
                 if key in ("family", "font_family", "minimum_pt", "min_size", "weight", "font_size", "size")
                 and isinstance(value, (str, int, float)) and not _HAN.search(str(value))}
        if rules:
            lines.append("Match these font constraints: " + _quoted(rules))
    if not rows:
        lines.append("Use only approved changes. Do not invent wording, measurements or erasures.")
    for i, (tag, row) in enumerate(rows.items(), 1):
        locator = _quoted(row["zone"]) if row.get("zone") else "locate by exact source text"
        label = f"Label {i}" if scenario == "targeted_typo" else "Label " + _quoted(tag)
        lines.append(f"{label}, {locator}. Find {_quoted(row['was'])}.")
        if not row["lines"]:
            lines.append("Erase this annotation cleanly. Remove all traces of its ink and preserve the marks beneath it.")
        else:
            lines.append("Set the exact approved lines from top to bottom: " + _quoted(row["lines"]))
    return "\n".join(lines) + "\n"


def digest(info, artwork, size, required_fields, required_files):
    caps = info["capabilities"]

    def names(items):
        return ", ".join(str(v) for v in sorted(items)) or "none declared"

    def quote(value):
        return json.dumps(value, ensure_ascii=False).replace("|", r"\|")

    fmt = Path(artwork).suffix.lstrip(".").upper()
    lines = ["# Figure inspection", "", f"Source artwork: {artwork} ({fmt}, {size[0]} x {size[1]} pixels)",
             f"Target language: {info['target_language']}",
             f"scenario: {info.get('scenario', 'pending worksheet review')}",
             "wide_banner_alert: " + str(wide_banner(size)).lower(), "", "## Declared capabilities", "",
             "Sources: " + names(caps["sources"]), "Image editing: " + names(caps["image_edit"]),
             "VLM/OCR: " + names(caps["vision"]), "Text only: " + str(caps["text_only"]).lower(),
             "", "## Input references", "", "Discovered: " + names(info["files"].values()),
             "Font rules: " + quote(info["font_rules"]), "", "## Glossary", ""]
    if info["glossary"]:
        lines.extend(["| Source | Approved copy |", "| --- | --- |"])
        lines.extend(f"| {quote(k)} | {quote(v)} |" for k, v in sorted(info["glossary"].items()))
    else:
        lines.append("No glossary pairs supplied.")
    if info.get("preserve_terms"):
        lines.extend(["", "Preserve verbatim: " + names(info["preserve_terms"])])
    lines.extend(["", "## Output contract", "", "Required fields: " + names(required_fields),
                  "Required files: " + names(required_files)])
    return "\n".join(lines) + "\n"
