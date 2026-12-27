import sys; sys.dont_write_bytecode = True

import argparse
import atexit
import threading
import os
import contextlib
import hashlib
import json
import math
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from zipfile import BadZipFile, ZipFile

try:
    with contextlib.redirect_stdout(sys.stderr):
        import pymupdf as pdf
except ImportError:
    pdf = None
except OSError:
    pdf = None

try:
    from PIL import Image, ImageChops
except ImportError:
    Image = None
except OSError:
    Image = None


def _slide_count(path):
    if not path.is_file():
        raise ValueError("Presentation file is missing")
    if path.suffix.lower() == ".pdf":
        return None
    with ZipFile(path) as deck:
        root = ET.fromstring(deck.read("ppt/presentation.xml"))
    return len(root.findall("./{*}sldIdLst/{*}sldId"))


_profile = None
_office_lock = threading.Lock()


def _reset_profile():
    global _profile
    folder, _profile = _profile, None
    if folder and folder.name.startswith(f"ferm_lo_{os.getpid()}_"):
        shutil.rmtree(folder, ignore_errors=True)


def _profile_uri():
    global _profile
    prefix = f"ferm_lo_{os.getpid()}_"
    if not _profile or not _profile.name.startswith(prefix) or not _profile.is_dir():
        _profile = Path(tempfile.gettempdir()) / (prefix + secrets.token_hex(8))
        _profile.mkdir(mode=0o700)
    return _profile.resolve().as_uri()


atexit.register(_reset_profile)


def office_executable():
    return next((path for name in ("soffice.com", "soffice.exe", "soffice", "libreoffice")
                 if (path := shutil.which(name))), None)


def _convert(inputs, folder):
    """Export both decks in one private office session with distinct basenames."""
    outputs, sources = {}, []
    for side, path in inputs.items():
        if path.suffix.lower() == ".pdf":
            outputs[side] = path
        else:
            duplicate = folder / (side + ".pptx")
            shutil.copyfile(path, duplicate)
            sources.append(str(duplicate))
            outputs[side] = duplicate.with_suffix(".pdf")
    if sources:
        executable = office_executable()
        if not executable:
            raise RuntimeError("LibreOffice unavailable")
        with _office_lock:
            try:
                args = [executable, "-env:UserInstallation=" + _profile_uri(), "--headless", "--norestore",
                        "--nolockcheck", "--nologo", "--nodefault", "--convert-to", "pdf:impress_pdf_Export",
                        "--outdir", str(folder)] + sources
                run = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, check=False,
                                     env={**os.environ, "SAL_DISABLE_OPENCL": "1"},
                                     timeout=int(os.environ.get("SOFFICE_TIMEOUT", "90")),
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                if run.returncode or not all(f.is_file() and f.stat().st_size > 16 for f in outputs.values()):
                    raise RuntimeError("LibreOffice did not export the requested pages")
            except Exception:
                _reset_profile()
                raise
    return outputs, bool(sources)


def _save_plane(doc, index, zoom, folder, side, record):
    if doc is None or index >= doc.page_count:
        return None
    pix = doc[index].get_pixmap(matrix=pdf.Matrix(zoom, zoom), colorspace=pdf.csRGB,
                               alpha=False, annots=False)
    frame = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    name = "%s-%03d.png" % (side, index + 1)
    frame.save(folder / name, format="PNG")
    record[side] = name
    record[side + "_size"] = list(frame.size)
    record[side + "_rgb_sha256"] = hashlib.sha256(frame.tobytes()).hexdigest()
    return frame


def _compare(left, right, record, folder):
    diff = ImageChops.difference(left, right)
    r, g, b = diff.split()
    maximum = ImageChops.lighter(r, ImageChops.lighter(g, b))
    total = maximum.width * maximum.height
    changed = total - maximum.histogram()[0]
    bounds = maximum.getbbox()
    # Amplify even a one-level difference in any RGB channel for visual review.
    mask = maximum.point([0] + [255] * 255)
    overlay = Image.new("RGB", mask.size, "#f8f9fb")
    overlay.paste((188, 32, 94), (0, 0, mask.width, mask.height), mask)
    filename = "delta-%03d.png" % record["page"]
    overlay.save(folder / filename, format="PNG")
    record.update(delta=filename, changed_pixels=changed, total_pixels=total,
                  bbox=list(bounds) if bounds else None, peak_delta=maximum.getextrema()[1],
                  changed_fraction=changed / total)


def _text_faults(sheet):
    """Count off-canvas words and substantial intersections of independent text lines."""
    words = sorted(sheet.get_text("words", clip=pdf.INFINITE_RECT()), key=lambda w: w[1])
    edges = sheet.rect * sheet.derotation_matrix
    active, outside, collisions = [], 0, 0
    for x0, y0, x1, y1, content, block, line, _ in words:
        if not content.strip() or x1 <= x0 or y1 <= y0:
            continue
        outside += int(x0 < edges.x0-1 or y0 < edges.y0-1 or x1 > edges.x1+1 or y1 > edges.y1+1)
        active = [previous for previous in active if previous[3] > y0]
        for l, t, r, b, group, row in active:
            if (group, row) == (block, line):
                continue
            overlap = max(0, min(x1, r) - max(x0, l)) * (min(y1, b) - y0)
            if overlap > .55 * min((x1-x0)*(y1-y0), (r-l)*(b-t)):
                collisions += 1
        active.append((x0, y0, x1, y1, block, line))
    return {"off_canvas": outside, "overlaps": collisions}


def _measure(docs, counts, folder, touched, mode, source_order=None):
    lengths = {side: doc.page_count if doc is not None else 0 for side, doc in docs.items()}
    issues, pages = [], []
    for side in ("before", "after"):
        if counts[side] is not None and lengths[side] != counts[side]:
            issues.append("Rendered %s page count differs from the slide inventory" % side)
    if not lengths["after"]:
        issues.append("No final slides to compare")
    if source_order is not None:
        mapped = [i for i in source_order if i is not None]
        if (len(source_order) != lengths["after"] or len(set(mapped)) != len(mapped)
                or any(type(i) is not int or not 1 <= i <= lengths["before"] for i in mapped)):
            issues.append("Rendered page count differs from requested page mapping")
    elif mode == "surgical_edit" and lengths["before"] != lengths["after"]:
        issues.append("Surgical edit changed the number of pages")
    for page in sorted(touched):
        if page > lengths["after"]:
            issues.append("Requested slide %d is absent from the final render" % page)
    for index in range(len(source_order) if source_order else max(lengths.values())):
        number = index + 1
        origin = source_order[index] if source_order else number
        old = origin - 1 if origin is not None else lengths["before"]
        fact = dict(page=number, touched=number in touched, before=None, after=None, delta=None,
                    before_size=None, after_size=None, changed_pixels=None, total_pixels=None,
                    bbox=None, peak_delta=None, changed_fraction=None)
        fact["source_page"] = origin
        dims = [docs[side][i].rect for side, i in (("before", old), ("after", index))
                if docs[side] is not None and i < docs[side].page_count]
        if not dims:
            continue
        largest = max(max(box.width, box.height) for box in dims)
        if largest <= 0:
            raise ValueError("Empty rendered slide extent")
        zoom = min(2.0, 2304.0 / largest)
        left = _save_plane(docs["before"], old, zoom, folder, "before", fact)
        right = _save_plane(docs["after"], index, zoom, folder, "after", fact)
        if right is not None:
            prior = (_text_faults(docs["before"][old]) if left is not None and mode == "surgical_edit"
                     else {"off_canvas": 0, "overlaps": 0})
            observed = _text_faults(docs["after"][index])
            fact["word_bounds"] = {"reference": prior, "observed": observed}
            for key, count in observed.items():
                if count > prior[key]:
                    issues.append("New text %s on slide %d" % (key, number))
            fact["blank"] = all(low == high for low, high in right.getextrema())
            if fact["blank"] and (mode == "build" or left is None or any(low != high for low, high in left.getextrema())):
                issues.append("New blank rendered slide %d" % number)
        if left is None or right is None:
            fact["comparison"] = "added" if left is None else "removed"
            if mode == "surgical_edit" and origin is not None:
                issues.append("Slide %d has no matching rendered counterpart" % number)
        elif left.size != right.size:
            fact["comparison"] = "resized"
            if mode == "surgical_edit":
                issues.append("Slide %d changed dimensions" % number)
        else:
            _compare(left, right, fact, folder)
            changed = fact["changed_pixels"] > 0
            fact["comparison"] = "changed" if changed else "identical"
            if mode == "surgical_edit" and changed != fact["touched"]:
                if changed:
                    issues.append("Untouched slide %d changed visually" % number)
                else:
                    issues.append("Requested edit on slide %d has no visible change" % number)
        pages.append(fact)
    return pages, lengths, issues


def overview(previews, target):
    """A numbered contact sheet from the final pages, keeping every canvas intact."""
    from PIL import ImageDraw
    columns = min(4, max(1, math.ceil(math.sqrt(len(previews)))))
    rows = (len(previews) + columns - 1) // columns
    width, height = 380, 240
    canvas = Image.new("RGB", (columns * width, rows * height), "#e7edf2")
    draw = ImageDraw.Draw(canvas)
    for index, path in enumerate(previews):
        x, y = (index % columns) * width, (index // columns) * height
        with Image.open(path) as sample:
            sample.thumbnail((width - 16, height - 28), Image.Resampling.LANCZOS)
            canvas.paste(sample, (x + (width - sample.width)//2, y + (height - 16 - sample.height)//2))
        draw.text((x + 9, y + height - 17), str(index + 1), fill="#163751")
    canvas.save(target, format="PNG")


def render_blocker(message):
    """Only a lost, extra or newly blank rendered page invalidates a visual comparison."""
    return any(fragment in message.lower() for fragment in (
        "blank", "no final slides", "absent from the final render", "no matching rendered counterpart",
        "changed the number of pages", "page count differs"))


def visual_delta(before: Path, after: Path, dest: Path, touched: set, mode: str, source_order=None) -> dict:
    """Compare rendered slides by presentation index. All image paths are relative to dest."""
    if mode not in ("build", "surgical_edit"):
        raise ValueError("Use build or surgical_edit")
    if any(type(n) is not int or n < 1 for n in touched):
        raise ValueError("Slide numbers must be positive integers")
    assets = {"before": Path(before).resolve(), "after": Path(after).resolve()}
    dest = Path(dest).resolve()
    result = {"renderer": None, "issues": [], "pages": [], "source_counts": {},
              "render_counts": {}, "mode": mode, "pdf": None}
    try:
        counts = {key: _slide_count(path) for key, path in assets.items()}
        result["source_counts"] = counts
        if counts["after"] == 0:
            raise ValueError("Final presentation is empty")
        if mode == "surgical_edit" and counts["before"] == 0:
            raise ValueError("Starting presentation is empty")
        if pdf is None or Image is None:
            raise RuntimeError("PyMuPDF and Pillow are required for visual comparison")
        dest.mkdir(exist_ok=True, parents=True)
        area = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
        area.mkdir(parents=True, exist_ok=True)
        try:
            inputs = {key: path for key, path in assets.items() if counts[key] != 0}
            exports, office = _convert(inputs, area)
            with contextlib.redirect_stdout(sys.stderr), contextlib.ExitStack() as stack:
                docs = {key: stack.enter_context(pdf.open(str(exports[key]))) if key in exports else None
                        for key in assets}
                pages, actual, issues = _measure(docs, counts, area, touched, mode, source_order)
            names = [item[k] for item in pages for k in ("before", "after", "delta") if item[k]]
            files = {name: area / name for name in names}
            previews = [area / row["after"] for row in pages if row["after"]]
            if previews:
                try:
                    overview(previews, area / "overview.png")
                    files["overview.png"] = area / "overview.png"
                except (OSError, ValueError, AttributeError, ImportError) as error:
                    result.setdefault("warnings", []).append("Overview unavailable. " + str(error))
            if assets["after"].suffix.lower() == ".pptx":
                files["revised.pdf"] = exports["after"]
            for name in files:
                target = dest / name
                if target.resolve() in assets.values() or target.is_symlink():
                    raise ValueError("Preview name aliases a source or link")
            for name, source in files.items():
                pending = dest / (".proof-" + secrets.token_hex(6))
                try:
                    shutil.copyfile(source, pending)
                    pending.replace(dest / name)
                finally:
                    pending.unlink(missing_ok=True)
            if "overview.png" in files:
                result["overview"] = "overview.png"
            if "revised.pdf" in files:
                result["pdf"] = "revised.pdf"
            # Keep the raw observations available to existing comparison callers.
            # The CLI and the delivery pipeline share the same rollback threshold.
            result.setdefault("warnings", []).extend(row for row in issues if not render_blocker(row))
            result.update(renderer="LibreOffice + PyMuPDF" if office else "PyMuPDF",
                          pages=pages, render_counts=actual, issues=issues)
        finally:
            shutil.rmtree(area, ignore_errors=True)
    except (OSError, KeyError, ValueError, RuntimeError, ET.ParseError, BadZipFile,
            subprocess.SubprocessError, OverflowError, AttributeError) as exc:
        failure = (str(exc) if type(exc) in (ValueError, RuntimeError) else type(exc).__name__)
        result["render_failed"] = failure not in {"LibreOffice unavailable",
                                                 "PyMuPDF and Pillow are required for visual comparison"}
        result["issues"].append("Render comparison incomplete: " + failure)
        if isinstance(exc, (RuntimeError, subprocess.SubprocessError, OSError)):
            result["warnings"] = list(result["issues"])
    return result


def command():
    cli = argparse.ArgumentParser(description="Measure slide changes in two PowerPoint or PDF files.")
    cli.add_argument("original", type=Path)
    cli.add_argument("revision", type=Path)
    cli.add_argument("proofs", type=Path)
    cli.add_argument("--edited-pages", type=int, nargs="*", default=[])
    cli.add_argument("--generation", action="store_true", help="Allow new or replaced slides")
    args = cli.parse_args()
    try:
        result = visual_delta(args.original, args.revision, args.proofs, set(args.edited_pages),
                              "build" if args.generation else "surgical_edit")
    except ValueError as exc:
        cli.error(str(exc))
    print(json.dumps(result, ensure_ascii=True, indent=2))
    if result["renderer"]:
        return 2 if any(render_blocker(row) for row in result["issues"]) else 0
    return 2 if result["issues"] and not result.get("warnings") else 0


if __name__ == "__main__":
    sys.exit(command())
