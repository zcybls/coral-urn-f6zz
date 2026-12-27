import sys; sys.dont_write_bytecode = True

import argparse
import os
import contextlib
from pathlib import Path
import math
import json
import re
import shutil
import subprocess
import secrets
import tempfile
import unicodedata
from xml.sax.saxutils import escape
import xml.etree.ElementTree as ET

try:
    with contextlib.redirect_stdout(sys.stderr):
        import pymupdf as pdf_engine
except ImportError:
    pdf_engine = None
except OSError:
    pdf_engine = None


ALLOWED_KINDS = {"text", "chart", "picture", "diagram"}


def _number(value, label):
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
        raise ValueError("{} must be finite".format(label))
    return float(value)


def _clean(value):
    return re.sub(r"\s+", " ", str(value).replace("\u00ad", "").replace("\ufeff", "")).strip()


def _box(frame):
    box = frame.get("box")
    if not isinstance(box, list) or len(box) != 4:
        raise ValueError("Frame box must contain x, y, width and height")
    values = [_number(item, "Frame box") for item in box]
    if values[2] <= 0 or values[3] <= 0:
        raise ValueError("Frame dimensions must be positive")
    return values


def _frames(frames, width, height):
    if not isinstance(frames, list):
        raise ValueError("frames must be a list")
    checked = []
    for frame in frames:
        if not isinstance(frame, dict):
            raise ValueError("Each frame must be an object")
        page = frame.get("page")
        if type(page) is not int or page < 1:
            raise ValueError("Frame page numbers start at one")
        key = frame.get("key")
        if not isinstance(key, str) or not key.strip():
            raise ValueError("Every frame needs a key")
        kind = frame.get("kind", "text")
        if kind not in ALLOWED_KINDS:
            raise ValueError("Unsupported frame kind")
        box = _box(frame)
        text = frame.get("text", "")
        if not isinstance(text, str):
            raise ValueError("Frame text must be a string")
        points = frame.get("points", 0)
        if kind == "text" and _clean(text):
            points = _number(points, "Text size")
            if points <= 0:
                raise ValueError("Text size must be positive")
        elif points not in (None, 0):
            points = _number(points, "Frame size")
        checked.append({"page": page, "key": key, "kind": kind, "box": box,
                        "text": text, "points": points or 0})
    for n, left in enumerate(checked):
        lx, ly, lw, lh = left["box"]
        for right in checked[n + 1:]:
            if left["page"] != right["page"]:
                continue
            if left["key"] == right["key"]:
                raise ValueError("Frame keys must be unique on each page")
            rx, ry, rw, rh = right["box"]
            if max(lx, rx) < min(lx + lw, rx + rw) and max(ly, ry) < min(ly + lh, ry + rh):
                raise ValueError("Frames {} and {} overlap".format(left["key"], right["key"]))
    return checked


def _width_in_ems(word):
    total = 0
    for char in word:
        if unicodedata.combining(char):
            continue
        if unicodedata.east_asian_width(char) in {"W", "F"}:
            total += 1.0
        elif char in "ijl.,:;'|! ":
            total += .28
        elif char in "MWm@%":
            total += .85
        else:
            total += .59 if char.isupper() else .52
    return total


def _estimated_lines(frame):
    size = frame["points"]
    available = frame["box"][2]
    lines = []
    for paragraph in frame["text"].splitlines():
        line = ""
        for word in re.findall(r"\s+|[\u3400-\u9fff]|[^\s\u3400-\u9fff]+", paragraph):
            if line.strip() and not word.isspace() and _width_in_ems(line + word) * size > available:
                lines.append(line.rstrip())
                line = ""
            line += word
        lines.append(line.rstrip())
    return lines


def _raster_wireframe(path, svg, width, height):
    """Rasterize the same marked geometry without requiring Office or external fonts."""
    zoom = min(2.25, 2400 / max(width, height))
    if pdf_engine is not None:
        try:
            with pdf_engine.open(stream=svg.encode("utf-8"), filetype="svg") as document:
                image = document[0].get_pixmap(matrix=pdf_engine.Matrix(zoom, zoom), alpha=False)
                image.save(str(path))
            return True
        except (ValueError, OSError, RuntimeError, AttributeError):
            pass
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return False
    image = Image.new("RGB", (max(1, round(width*zoom)), max(1, round(height*zoom))), "white")
    draw = ImageDraw.Draw(image)
    for item in ET.fromstring(svg):
        x, y = (float(item.get(k, "0")) * zoom for k in ("x", "y"))
        if item.tag.endswith("rect"):
            w, h = (float(item.get(k)) * zoom for k in ("width", "height"))
            fill = item.get("fill")
            draw.rectangle((x, y, x+w, y+h), outline=item.get("stroke"), width=max(1, round(zoom)),
                           fill=None if fill == "none" else fill)
        elif item.tag.endswith("text") and item.text:
            size = max(1, round(float(item.get("font-size")) * zoom))
            try:
                font = ImageFont.load_default(size=size)
            except TypeError:  # Pillow before 10.1
                font = ImageFont.load_default()
            try:
                draw.text((x, y-size), item.text, fill=item.get("fill"), font=font)
            except UnicodeEncodeError:
                draw.text((x, y-size), item.text.encode("latin-1", "replace").decode("latin-1"),
                          fill=item.get("fill"), font=font)
    image.save(path)
    return True


def _wireframe(folder, frames, width, height, report):
    pages = sorted({frame["page"] for frame in frames} or {1})
    names = []
    by_page = {page: [f for f in frames if f["page"] == page] for page in pages}
    for page in pages:
        elements = [
            '<rect width="{}" height="{}" fill="#ffffff"/>'.format(width, height),
            '<rect x="0" y="0" width="220" height="20" fill="#143752"/>',
            '<text x="9" y="15" font-family="Arial" font-size="12" fill="#ffffff">'
            'WIREFRAME ONLY  |  PAGE {:03d}</text>'.format(page),
        ]
        for frame in by_page[page]:
            x, y, w, h = frame["box"]
            colour = {"text": "#355c7d", "chart": "#6c5b7b", "picture": "#c06c84",
                      "diagram": "#2a9d8f"}[frame["kind"]]
            elements.append('<rect x="{}" y="{}" width="{}" height="{}" fill="none" stroke="{}" stroke-width="1.5"/>'.format(x, y, w, h, colour))
            if frame["kind"] != "text":
                elements.append(f'<text x="{x+5}" y="{y+16}" font-family="Arial" '
                                f'font-size="11" fill="{colour}">{escape(frame["key"])}</text>')
            record = _check_frame(report, frame, width, height, "estimate")
            if _clean(frame["text"]) and frame["kind"] == "text":
                size = frame["points"]
                lines = _estimated_lines(frame)
                line_height = 1.2 * size
                top = y + max(0, (h - len(lines) * line_height) / 2)
                ink_width = size * max(_width_in_ems(line) for line in lines)
                bounds = [x, top, x + ink_width, top + len(lines) * line_height]
                _check_ink(report, frame, record, bounds, width, height, .25)
                for number, line in enumerate(lines):
                    baseline = top + number * line_height + size
                    elements.append(f'<text x="{x}" y="{baseline}" font-family="Arial" '
                                    f'font-size="{size}" fill="{colour}">{escape(line)}</text>')
        payload = '<svg xmlns="http://www.w3.org/2000/svg" width="{}pt" height="{}pt" viewBox="0 0 {} {}">{}</svg>'.format(width, height, width, height, "".join(elements))
        name = "wireframe-page-{:03d}.svg".format(page)
        (folder / name).write_bytes((payload + "\n").encode("utf-8"))
        names.append(name)
        raster = Path(name).with_suffix(".png").name
        if _raster_wireframe(folder / raster, payload, width, height):
            report["png_previews"].append(raster)
        else:
            _issue(report, {"page": page, "key": "raster"},
                   "Install Pillow or PyMuPDF to create a PNG wireframe", 1)
    return names


def _office_pdf(deck, folder):
    if deck.suffix.lower() == ".pdf":
        return deck
    office = shutil.which("soffice.com") or shutil.which("soffice") or shutil.which("libreoffice")
    if not office:
        raise RuntimeError("LibreOffice is unavailable")
    staging = folder / "office-stage"
    staging.mkdir(parents=True, exist_ok=True)
    profile = (staging / "profile").resolve().as_uri()
    command = [office, "-env:UserInstallation=" + profile, "--headless", "--nologo",
               "--nodefault", "--norestore", "--nolockcheck", "--convert-to", "pdf:impress_pdf_Export",
               "--outdir", str(staging), str(deck.resolve())]
    result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, check=False,
                            timeout=int(os.environ.get("SOFFICE_TIMEOUT", "90")),
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    target = staging / (deck.stem + ".pdf")
    if result.returncode or not target.is_file() or target.stat().st_size < 64:
        raise RuntimeError("LibreOffice produced no usable PDF")
    return target


def _letters(value):
    # Restrict equivalence to display ligatures and line wrapping. Preserve scientific symbols.
    aliases = {"ﬃ": "ffi", "ﬄ": "ffl", "ﬁ": "fi", "ﬂ": "fl", "ﬀ": "ff"}
    return "".join(aliases.get(char, char) for char in value
                   if not char.isspace() and char not in "\u00ad\u200b\ufeff")


def _scan(page, width, height):
    scale_x = width / page.rect.width
    scale_y = height / page.rect.height
    sequence, boxes = [], []
    options = pdf_engine.TEXTFLAGS_RAWDICT & ~pdf_engine.TEXT_PRESERVE_IMAGES
    for block in page.get_text("rawdict", flags=options)["blocks"]:
        for line in block.get("lines", []):
            for run in line["spans"]:
                for glyph in run["chars"]:
                    token = _letters(glyph["c"])
                    if token:
                        rect = pdf_engine.Rect(glyph["bbox"]) * page.rotation_matrix
                        extent = (rect.x0 * scale_x, rect.y0 * scale_y,
                                  rect.x1 * scale_x, rect.y1 * scale_y)
                        sequence.append(token)
                        boxes.extend([extent] * len(token))
    return "".join(sequence), boxes


def _locate(frame, stream, glyphs, assigned):
    expected = _letters(frame["text"])
    if not expected:
        return None
    x, y, dx, dy = frame["box"]
    hits = []
    pos = stream.find(expected)
    while pos != -1:
        stop = pos + len(expected)
        if assigned.isdisjoint(range(pos, stop)):
            span = glyphs[pos:stop]
            left, top, right, bottom = zip(*span)
            candidate = (min(left), min(top), max(right), max(bottom))
            cx, cy = (candidate[0] + candidate[2]) / 2, (candidate[1] + candidate[3]) / 2
            distance = math.hypot(cx - x - dx/2, cy - y - dy/2)
            penalty = _excess(candidate, frame["box"])
            hits.append((penalty, distance, pos, stop, candidate))
        pos = stream.find(expected, pos + 1)
    if not hits:
        return None
    _, _, start, stop, rect = min(hits)
    assigned.update(range(start, stop))
    return rect


def _excess(bounds, area):
    x, y, w, h = area
    l, t, r, b = bounds
    return max(0, x - l, y - t, r - (x + w), b - (y + h))


def _issue(report, frame, reason, cost):
    report["issues"].append({"page": frame["page"], "key": frame["key"], "reason": reason})
    report["score"] = round(report["score"] + max(1, cost), 3)


def _check_frame(report, frame, width, height, source):
    record = {"page": frame["page"], "key": frame["key"], "frame": frame["box"],
              "kind": frame["kind"], "source": source}
    report["measurements"].append(record)
    x, y, w, h = frame["box"]
    extra = _excess((x, y, x + w, y + h), (0, 0, width, height))
    if extra > .25:
        _issue(report, frame, "Frame extends outside the slide", extra)
    return record


def _check_ink(report, frame, record, ink, width, height, tolerance):
    record["ink"] = [round(n, 3) for n in ink]
    extra = _excess(ink, frame["box"])
    record["overhang_pt"] = round(extra, 3)
    if extra > tolerance:
        _issue(report, frame, "Text exceeds its frame", extra)
    outside = _excess(ink, (0, 0, width, height))
    if outside > tolerance:
        _issue(report, frame, "Text extends outside the slide", outside)


def _render_check(document, frames, width, height, report):
    groups = {}
    for frame in frames:
        groups.setdefault(frame["page"], []).append(frame)
    if document.page_count != max(groups or {1}):
        _issue(report, {"page": 0, "key": "page-count"},
               "Rendered page count differs from frame plan", 100)
    for number, page in enumerate(document, 1):
        if abs(page.rect.width / page.rect.height - width / height) > .015:
            _issue(report, {"page": number, "key": "aspect"},
                   "Rendered slide aspect differs from plan", 100)
        contents, glyphs = _scan(page, width, height)
        assigned = set()
        # Reserve complete titles before matching short labels such as folios.
        for frame in sorted(groups.get(number, []), key=lambda f: -len(_letters(f["text"]))):
            record = _check_frame(report, frame, width, height, "PDF")
            if frame["kind"] != "text" or not _clean(frame["text"]):
                continue
            bounds = _locate(frame, contents, glyphs, assigned)
            if bounds is None:
                record["ink"] = None
                _issue(report, frame, "Rendered text is missing or changed", 2 * frame["points"])
                continue
            _check_ink(report, frame, record, bounds, width, height,
                       max(1.5, frame["points"] * .15))


def _empty_report():
    return {"mode": "wireframe", "score": 0.0, "issues": [], "pdf": None,
            "previews": [], "png_previews": [], "measurements": [], "note": None}


def inspect_talk(deck: Path, folder: Path, frames: list, width: float, height: float) -> dict:
    deck, folder = Path(deck), Path(folder)
    width, height = _number(width, "width"), _number(height, "height")
    if width <= 0 or height <= 0:
        raise ValueError("Slide dimensions must be positive")
    checked = _frames(frames, width, height)
    folder.mkdir(parents=True, exist_ok=True)
    scratch = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
    scratch.mkdir(parents=True, exist_ok=True)
    try:
        report = _empty_report()
        try:
            if not deck.is_file():
                raise RuntimeError("Presentation is unavailable")
            if pdf_engine is None:
                raise RuntimeError("PyMuPDF is unavailable")
            pdf_path = _office_pdf(deck, scratch)
            with contextlib.redirect_stdout(sys.stderr), pdf_engine.open(str(pdf_path)) as document:
                if not document.page_count:
                    raise RuntimeError("Renderer returned no pages")
                for number, page in enumerate(document, 1):
                    name = "talk-page-{:03d}.png".format(number)
                    zoom = min(1.8, 2000 / max(page.rect.width, page.rect.height))
                    pixmap = page.get_pixmap(matrix=pdf_engine.Matrix(zoom, zoom), alpha=False)
                    pixmap.save(str(scratch / name))
                    if pixmap.is_unicolor:
                        _issue(report, {"page": number, "key": "blank"}, "Uniform rendered page", 100)
                    report["previews"].append(name)
                _render_check(document, checked, width, height, report)
            report["pdf"] = "talk-proof.pdf"
            shutil.copyfile(pdf_path, scratch / report["pdf"])
            report["mode"] = "render"
            report["note"] = ("Rendered with LibreOffice/PyMuPDF" if deck.suffix.lower() != ".pdf"
                              else "Measured from supplied PDF/PyMuPDF")
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError,
                KeyError, AttributeError, OverflowError) as error:
            report = _empty_report()
            label = str(error) if type(error) is RuntimeError and str(error) in {
                "Presentation is unavailable", "PyMuPDF is unavailable", "Renderer returned no pages",
                "LibreOffice is unavailable", "LibreOffice produced no usable PDF"
            } else "Renderer failure (" + type(error).__name__ + ")"
            report["note"] = label + ". Wireframes show estimated positions."
            _issue(report, {"page": 0, "key": "renderer"}, report["note"], 5)
            report["previews"] = _wireframe(scratch, checked, width, height, report)
        names = report["previews"] + report["png_previews"]
        destination = folder
        if report["mode"] == "wireframe" and (folder / "talk-proof.pdf").exists():
            # Keep estimates visibly separate from an older, still valid rendered proof.
            destination = folder / "wireframes"
            if destination.is_symlink():
                raise ValueError("Proof destination is a symbolic link")
            destination.mkdir(exist_ok=True)
            for key in ("previews", "png_previews"):
                report[key] = ["wireframes/" + name for name in report[key]]
        if report["pdf"] is not None:
            names.append(report["pdf"])
        for name in names:
            target = destination / name
            if target.resolve() == deck.resolve():
                continue
            if target.is_symlink():
                raise ValueError("Proof destination is a symbolic link")
            pending = folder / (".proof-" + secrets.token_hex(6))
            try:
                shutil.copyfile(scratch / name, pending)
                pending.replace(target)
            finally:
                pending.unlink(missing_ok=True)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    return report


def rehearsal_audits(job, schedule, render, contrast, warnings=(), proofs=None):
    """Estimate rehearsal load and report title, evidence and layout repairs per slide."""
    pages = [job["opening"], *job["sections"]]
    repairs, pacing, storyline, seen = [], [], [], {}

    def fix(page, category, detail, action, severity="warning"):
        repairs.append(dict(page=page, severity=severity, category=category, detail=detail,
                            suggested_action=action))

    for number, (part, timing) in enumerate(zip(pages, schedule), 1):
        title = part["subject"] if number == 1 else part["assertion"]
        speech = part["speech"]
        text = speech if isinstance(speech, str) else " ".join(
            speech.get(key, "") for key in ("explain", "qualify", "bridge"))
        han = len(re.findall(r"[\u3400-\u9fff]", text))
        words = len(re.findall(r"[^\W_\u3400-\u9fff]+(?:[.'’-][^\W_\u3400-\u9fff]+)*", text))
        seconds = timing["seconds"]
        estimate = 60 * (han / 240 + words / 130)
        status = "ok"
        if estimate > seconds * 1.15:
            status = "rushed"
            fix(number, "pacing", f"About {estimate:.0f} seconds of speech in {seconds} seconds.",
                "Shorten the explanation or transfer time from a less dense slide.")
        elif seconds >= 15 and estimate < seconds * .35:
            status = "sparse"
            fix(number, "pacing", f"About {estimate:.0f} seconds of speech in {seconds} seconds.",
                "Rehearse the pause for reading evidence or reallocate unused time.", "info")
        pacing.append(dict(page=number, seconds=seconds, han_characters=han, words=words,
                           estimated_seconds=round(estimate, 1), status=status))

        key = "".join(ch.casefold() for ch in title if ch.isalnum())
        flags = []
        if key in seen:
            flags.append(f"Repeated title from slide {seen[key]}")
        seen.setdefault(key, number)
        if number > 1 and key in {"results", "discussion", "conclusion", "conclusions", "methods",
                                  "introduction", "background", "结果", "结论", "讨论", "方法", "背景"}:
            flags.append("Topic heading without a finding")
        if _width_in_ems(title) > 45:
            flags.append("Long title")
        for flag in flags:
            fix(number, "storyline", flag + " — " + title,
                "State one distinct finding and read the sequence of titles aloud.")
        storyline.append(dict(page=number, title=title, flags=flags))
        if isinstance(speech, dict) and number > 1 and not speech.get("qualify"):
            fix(number, "boundary", "No explicit scope cue.",
                "Explain which samples or conditions the evidence covers.", "info")

    for issue in render.get("issues", []):
        key, detail = issue["key"], issue["reason"]
        targets = [issue["page"]] if issue["page"] else range(1, len(pages)+1)
        for page in targets:
            if key in {"renderer", "raster"}:
                fix(page, "preview", detail, "Open the slide in a presentation viewer and check text and figures.")
            elif key in {"blank", "aspect", "page-count"}:
                fix(page, "render", detail, "Check slide size, page order and export settings.", "error")
            else:
                fix(page, "layout", f"{key} — {detail}",
                    "Shorten this text or adjust its frame and inspect the next render.", "error")
    for row in contrast.get("checks", []):
        if not row["passed"]:
            fix(row["page"], "contrast", f'{row["key"]} — contrast {row["ratio"]} to 1.',
                "Choose a foreground or a local backing with contrast of at least 4.5 to 1.", "error")
    for item in proofs or []:
        for warning in item.get("warnings", []):
            fix(item["slide"], "evidence", warning,
                "Compare the quotation or summary with the cited physical page.")
    for warning in warnings:
        match = re.match(r"Slide (\d+)\. (.+)", warning)
        if match:
            fix(int(match[1]), "narration", match[2],
                "Give an interpretation and a specific caveat in your own words.")
    repairs.sort(key=lambda item: item["page"])
    return {
        "repair_plan": repairs,
        "pacing_audit": {"pages": pacing, "budget_seconds": sum(row["seconds"] for row in pacing),
                         "estimated_seconds": round(sum(row["estimated_seconds"] for row in pacing), 1),
                         "assumed_han_per_minute": 240, "assumed_words_per_minute": 130},
        "storyline_audit": {"pages": storyline, "titles": [row["title"] for row in storyline],
                            "passed": not any(row["flags"] for row in storyline)},
    }


def main():
    parser = argparse.ArgumentParser(description="Render and geometrically inspect an academic talk.")
    parser.add_argument("deck", type=Path)
    parser.add_argument("frames", type=Path, help="JSON containing width, height and frames")
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    try:
        if not args.deck.is_file():
            parser.error("The input presentation is missing")
        spec = json.loads(args.frames.read_text(encoding="utf-8-sig"))
        result = inspect_talk(args.deck, args.folder, spec["frames"], spec["width"], spec["height"])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))
    result["warnings"] = [issue["reason"] for issue in result["issues"]]
    print(json.dumps(result, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
