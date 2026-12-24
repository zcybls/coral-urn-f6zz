import sys; sys.dont_write_bytecode = True

import csv
from io import StringIO
import json
from pathlib import Path
import re


PLATFORM_RESOURCES = (Path("/app/environment/resources.yaml"), Path("/input/environment/resources.yaml"))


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
    glossary = {}
    for name in ("terms.csv", "terms.json"):
        if name not in inputs:
            continue
        text = _text(inputs[name])
        rows = json.loads(text) if name.endswith("json") else list(csv.DictReader(StringIO(text)))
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
                target_language=language, files={k: p.relative_to(inbox).as_posix() for k, p in inputs.items()})


def digest(info, artwork, size, required_fields, required_files):
    caps = info["capabilities"]

    def names(items):
        return ", ".join(str(v) for v in sorted(items)) or "none declared"

    def quote(value):
        return json.dumps(value, ensure_ascii=False).replace("|", r"\|")

    fmt = Path(artwork).suffix.lstrip(".").upper()
    lines = ["# Figure inspection", "", f"Source artwork: {artwork} ({fmt}, {size[0]} x {size[1]} pixels)",
             f"Target language: {info['target_language']}", "", "## Declared capabilities", "",
             "Sources: " + names(caps["sources"]), "Image editing: " + names(caps["image_edit"]),
             "VLM/OCR: " + names(caps["vision"]), "Text only: " + str(caps["text_only"]).lower(),
             "", "## Input references", "", "Discovered: " + names(info["files"].values()),
             "Font rules: " + quote(info["font_rules"]), "", "## Glossary", ""]
    if info["glossary"]:
        lines.extend(["| Source | Approved copy |", "| --- | --- |"])
        lines.extend(f"| {quote(k)} | {quote(v)} |" for k, v in sorted(info["glossary"].items()))
    else:
        lines.append("No glossary pairs supplied.")
    lines.extend(["", "## Output contract", "", "Required fields: " + names(required_fields),
                  "Required files: " + names(required_files)])
    return "\n".join(lines) + "\n"
