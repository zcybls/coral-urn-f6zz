import sys; sys.dont_write_bytecode = True

import argparse
import contextlib
import json
import math
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tempfile
import unicodedata
import xml.etree.ElementTree as ET
import zipfile

try:
    with contextlib.redirect_stdout(sys.stderr):
        import pymupdf as pdf_engine
except ImportError:
    pdf_engine = None
except OSError:
    pdf_engine = None


def office_export(deck, staging):
    if deck.suffix.lower() == ".pdf":
        return deck
    office = shutil.which("soffice") or shutil.which("libreoffice")
    if not office:
        raise RuntimeError("LibreOffice is unavailable")
    profile = (staging / "office-profile").resolve().as_uri()
    command = [office, "-env:UserInstallation=" + profile, "--headless", "--nologo",
               "--nodefault", "--norestore", "--nolockcheck", "--convert-to", "pdf:impress_pdf_Export",
               "--outdir", str(staging), str(deck.resolve())]
    result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, check=False, timeout=75,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    artifact = staging / (deck.stem + ".pdf")
    if result.returncode or not artifact.is_file() or artifact.stat().st_size < 5:
        raise RuntimeError("LibreOffice produced no usable PDF")
    return artifact


def collapse(wording):
    # PDF spans often split a scientific value from its units. Keep symbols exact.
    replacements = {"ﬁ": "fi", "ﬂ": "fl", "ﬀ": "ff", "ﬃ": "ffi", "ﬄ": "ffl"}
    return "".join(replacements.get(c, c) for c in wording
                   if not c.isspace() and c not in "\u00ad\u200b\ufeff")


def glyph_stream(page, width, height):
    sx, sy = width / page.rect.width, height / page.rect.height
    flags = pdf_engine.TEXTFLAGS_RAWDICT & ~pdf_engine.TEXT_PRESERVE_IMAGES
    text, boxes = [], []
    for block in page.get_text("rawdict", flags=flags)["blocks"]:
        for line in block.get("lines", ()):
            for span in line["spans"]:
                for glyph in span["chars"]:
                    piece = collapse(glyph["c"])
                    if not piece:
                        continue
                    x0, y0, x1, y1 = pdf_engine.Rect(glyph["bbox"]) * page.rotation_matrix
                    text.append(piece)
                    boxes.extend([(x0 * sx, y0 * sy, x1 * sx, y1 * sy)] * len(piece))
    return "".join(text), boxes


def union(rectangles):
    return [min(b[0] for b in rectangles), min(b[1] for b in rectangles),
            max(b[2] for b in rectangles), max(b[3] for b in rectangles)]


def spill(bounds, area):
    return max(0.0, area[0] - bounds[0], area[1] - bounds[1],
               bounds[2] - area[2], bounds[3] - area[3])


def corners(frame):
    x, y, w, h = frame["box"]
    return [x, y, x + w, y + h]


def find_ink(frame, stream, boxes, claimed):
    # Locate identical readings in separate cells by distance to the intended cell.
    target = collapse(frame["text"])
    area = corners(frame)
    choices = []
    start = stream.find(target)
    while start >= 0:
        end = start + len(target)
        if claimed.isdisjoint(range(start, end)):
            rect = union(boxes[start:end])
            dx = rect[0] + rect[2] - area[0] - area[2]
            dy = rect[1] + rect[3] - area[1] - area[3]
            choices.append((spill(rect, area), math.hypot(dx, dy), start, end, rect))
        start = stream.find(target, start + 1)
    if not choices:
        return None
    _, _, start, end, rect = min(choices)
    claimed.update(range(start, end))
    return rect


def character_width(c):
    if unicodedata.combining(c):
        return 0
    if unicodedata.east_asian_width(c) in "WF":
        return 1.0
    if c.isspace() or c in "ilI1.,:;!|'":
        return 0.27
    if c in "WM%@":
        return 0.86
    return 0.58 if c.isupper() else 0.5


def estimate_ink(frame):
    x, y, w, _ = frame["box"]
    size = float(frame["points"])
    line_count, longest = 0, 0.0
    for paragraph in frame["text"].splitlines() or [""]:
        line_count += 1
        advance = 0.0
        for token in re.findall(r"\s+|[^\s\u3400-\u9fff]+|[\u3400-\u9fff]", paragraph):
            run = size * sum(character_width(c) for c in token)
            if token.isspace():
                advance += run
                continue
            if advance and advance + run > w:
                line_count += 1
                advance = 0
            advance += run
            longest = max(longest, advance)
    return [x, y, x + longest, y + line_count * size * 1.17]


def fault(report, frame, reason, severity=1.0):
    cost = round(max(1.0, float(severity)), 3)
    report["issues"].append({"page": frame["page"], "key": frame["key"],
                             "reason": reason, "penalty": cost})
    report["score"] = round(report["score"] + cost, 3)


def check_page(report, page, frames, width, height):
    paper = [0, 0, width, height]
    claimed = set()
    if page is not None:
        stream, boxes = glyph_stream(page, width, height)
    occupied = []
    for frame in sorted(frames, key=lambda f: -len(collapse(f.get("text", "")))):
        area = corners(frame)
        metric = {"page": frame["page"], "key": frame["key"], "frame": list(frame["box"]),
                  "source": "PDF" if page is not None else "estimate"}
        report["measurements"].append(metric)
        outside = spill(area, paper)
        if outside > 0.25:
            fault(report, frame, "Frame extends beyond the slide", outside)
        if not collapse(frame.get("text", "")):
            continue
        size = float(frame["points"])
        ink = (find_ink(frame, stream, boxes, claimed) if page is not None
               else estimate_ink(frame))
        if ink is None:
            metric["ink"] = None
            fault(report, frame, "Rendered text is missing, clipped or changed", size * 2)
            continue
        metric["ink"] = [round(n, 3) for n in ink]
        for peer, bounds in occupied:
            horizontal = min(ink[2], bounds[2]) - max(ink[0], bounds[0])
            vertical = min(ink[3], bounds[3]) - max(ink[1], bounds[1])
            if min(horizontal, vertical) > max(2, size * .2):
                fault(report, frame, "Text overlaps " + peer, min(horizontal, vertical))
        occupied.append((frame["key"], ink))
        amount = spill(ink, area)
        metric["overhang_pt"] = round(amount, 3)
        # Font ascenders and descenders can slightly exceed nominal line height.
        allowance = max(1.5, size * 0.12) if page is not None else 0.25
        if amount > allowance:
            fault(report, frame, "Text exceeds its assigned frame", amount)
        if spill(ink, paper) > allowance and outside <= 0.25:
            fault(report, frame, "Text extends beyond the slide", spill(ink, paper))


def expected_pages(deck):
    if deck.suffix.lower() != ".pptx":
        return None
    with zipfile.ZipFile(deck) as bundle:
        tree = ET.fromstring(bundle.read("ppt/presentation.xml"))
        return len(tree.findall("./{*}sldIdLst/{*}sldId"))


def report_base():
    return {"renderer": None, "reason": None, "score": 0.0, "issues": [],
            "measurements": [], "pdf": None, "previews": []}


def inspect_deck(deck: Path, scratch: Path, frames: list, width: float, height: float) -> dict:
    deck, scratch = Path(deck), Path(scratch)
    if not all(math.isfinite(i) and i > 0 for i in (width, height)):
        raise ValueError("Use finite positive slide dimensions in points")
    groups = {}
    for frame in frames:
        if (type(frame["page"]) is not int or frame["page"] < 1 or len(frame["box"]) != 4
                or not all(math.isfinite(v) for v in frame["box"]) or min(frame["box"][2:]) <= 0):
            raise ValueError("Invalid page number or frame dimensions")
        if frame.get("text") and (not math.isfinite(frame["points"]) or frame["points"] <= 0):
            raise ValueError("Specify the actual positive font size")
        groups.setdefault(frame["page"], []).append(frame)
    scratch.mkdir(parents=True, exist_ok=True)
    report = report_base()
    try:
        if not deck.is_file():
            raise RuntimeError("Deck unavailable for inspection")
        if pdf_engine is None:
            raise RuntimeError("PyMuPDF is unavailable")
        count = expected_pages(deck)
        tmp = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
        tmp.mkdir(parents=True, exist_ok=True)
        try:
            rendered = office_export(deck, tmp.resolve())
            with contextlib.redirect_stdout(sys.stderr), pdf_engine.open(str(rendered)) as document:
                if not document.page_count:
                    raise RuntimeError("Renderer returned no pages")
                if count is not None and count != document.page_count:
                    fault(report, {"page": 1, "key": "page-count"},
                          "Rendered page count differs from the deck", 100)
                for number, page in enumerate(document, 1):
                    token = f"slide-{number:03d}.png"
                    zoom = min(2.0, 1800 / max(page.rect.width, page.rect.height))
                    pixmap = page.get_pixmap(matrix=pdf_engine.Matrix(zoom, zoom), alpha=False)
                    pixmap.save(str(tmp / token))
                    if pixmap.is_unicolor:
                        fault(report, {"page": number, "key": "blank"}, "Uniform rendered page", 100)
                    report["previews"].append(token)
                    if abs((page.rect.width / page.rect.height) / (width / height) - 1) > 0.01:
                        fault(report, {"page": number, "key": "aspect"},
                              "PDF page uses a different slide aspect ratio", 100)
                    check_page(report, page, groups.get(number, []), width, height)
                for number in groups:
                    if number > document.page_count:
                        fault(report, groups[number][0], "Missing rendered slide", 100)
            for token in report["previews"] + ["proof.pdf"]:
                destination = scratch / token
                source = rendered if token == "proof.pdf" else tmp / token
                if destination.is_symlink():
                    raise ValueError("Proof destination is a symbolic link")
                if destination.resolve() != source.resolve():
                    pending = scratch / (".proof-" + secrets.token_hex(6))
                    try:
                        shutil.copyfile(source, pending)
                        pending.replace(destination)
                    finally:
                        pending.unlink(missing_ok=True)
            report["pdf"] = "proof.pdf"
            report["renderer"] = ("PyMuPDF" if deck.suffix.lower() == ".pdf"
                                  else "LibreOffice + PyMuPDF")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError, KeyError,
            zipfile.BadZipFile, ET.ParseError, AttributeError) as exc:
        report = report_base()
        if type(exc) is RuntimeError and str(exc) in {
                "Deck unavailable for inspection", "PyMuPDF is unavailable", "LibreOffice is unavailable",
                "LibreOffice produced no usable PDF", "Renderer returned no pages"}:
            report["reason"] = str(exc)
        else:
            report["reason"] = "Render verification failed (" + type(exc).__name__ + ")"
        for page_frames in groups.values():
            check_page(report, None, page_frames, width, height)
    return report


def main():
    parser = argparse.ArgumentParser(description="Compare slide frames with a PPTX or rendered PDF.")
    parser.add_argument("deck", type=Path, help="Presentation or matching PDF")
    parser.add_argument("records", type=Path, help="JSON with width, height and frames in points")
    parser.add_argument("scratch", type=Path, help="Separate folder for proofs")
    args = parser.parse_args()
    try:
        dimensions = json.loads(args.records.read_text(encoding="utf-8-sig"))
        result = inspect_deck(args.deck, args.scratch, dimensions["frames"],
                              dimensions["width"], dimensions["height"])
    except (KeyError, OSError, TypeError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=True))
    return 0 if result["renderer"] and not result["issues"] else 2


if __name__ == "__main__":
    sys.exit(main())
