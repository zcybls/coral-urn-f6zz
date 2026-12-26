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


def _wireframe(folder, frames, width, height, report):
    pages = sorted({frame["page"] for frame in frames} or {1})
    names = []
    by_page = {page: [f for f in frames if f["page"] == page] for page in pages}
    for page in pages:
        elements = [
            '<rect width="{}" height="{}" fill="#ffffff"/>'.format(width, height),
            '<text x="18" y="24" font-family="Arial" font-size="12" fill="#555">wireframe page {}</text>'.format(page),
        ]
        for frame in by_page[page]:
            x, y, w, h = frame["box"]
            colour = {"text": "#355c7d", "chart": "#6c5b7b", "picture": "#c06c84",
                      "diagram": "#2a9d8f"}[frame["kind"]]
            elements.append('<rect x="{}" y="{}" width="{}" height="{}" fill="none" stroke="{}" stroke-width="1.5"/>'.format(x, y, w, h, colour))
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
    return names


def _office_pdf(deck, folder):
    if deck.suffix.lower() == ".pdf":
        return deck
    office = shutil.which("soffice") or shutil.which("libreoffice")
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
            "previews": [], "measurements": [], "note": None}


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
        names = list(report["previews"])
        if report["pdf"] is not None:
            names.append(report["pdf"])
        for name in names:
            target = folder / name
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
