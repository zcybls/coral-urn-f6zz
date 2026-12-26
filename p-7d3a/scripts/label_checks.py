"""Measure label changes and optionally transcribe the saved, magnified after-images."""
import sys
sys.dont_write_bytecode = True

from pathlib import Path
import re
import shutil
import subprocess
import time


def _ocr(program, image, lines, seconds, *, sparse=False):
    language = "eng+chi_sim" if re.search(r"[\u3400-\u9fff]", "".join(lines)) else "eng"
    mode = "11" if sparse else "6" if len(lines) > 1 else "7"
    try:
        result = subprocess.run([program, str(image), "stdout", "-l", language, "--psm", mode],
                                capture_output=True, encoding="utf-8", errors="replace",
                                timeout=min(8, seconds))
    except (OSError, subprocess.SubprocessError) as error:
        return None, type(error).__name__
    if result.returncode:
        return None, "OCR failed with exit code " + str(result.returncode)
    return result.stdout.strip(), "read"


def automatic(rows, tiles, scratch, stats, *, typed=None, svg=None):
    """Keep machine observations separate from plan-based, nonvisual checks."""
    from proof_labels import demand, magnify, reading_text, record, svg_tree
    from review_tiles import Image
    readings, metadata, log, warnings = {}, {}, {}, []
    typeset = {item["tag"]: item for item in typed or []}
    elements = {e.get("id"): e for e in svg_tree(svg).iter()} if svg is not None else {}
    program = shutil.which("tesseract") if svg is None and not typeset else None
    deadline = time.monotonic() + 40
    overview = None
    for tag, row in rows.items():
        expected = "\n".join(row["lines"])
        zone = row.get("zone")
        changed = stats.get("inside_changed", {}).get(tag) if zone else stats.get("outside_changed")
        demand(svg is not None or changed, "Missing pixel difference for " + tag)
        method, actual, observation = "text_only", expected, None
        reason = "No OCR executable"
        if svg is not None:
            element = elements[tag]
            actual = "\n".join(element.itertext())
            demand(reading_text(actual) == reading_text(expected), "Incorrect SVG text for " + tag)
            method, reason = "svg_text", "Read editable text from the saved SVG"
        elif typeset:
            item = typeset[tag]
            actual = item["actual_text"]
            demand(reading_text(actual) == reading_text(expected) and item["changed_pixels"] > 0
                   and (not actual or item["ink_pixels"] > 0),
                   "Typesetting record does not match the approved lines for " + tag)
            method, reason = "pillow_typeset", "Checked rendered lines and changed pixels"
        elif program:
            seconds = deadline - time.monotonic()
            if seconds <= 0:
                reason = "OCR time budget reached"
            elif zone:
                # Read only the after-image. The adjacent source and heatmap could contaminate OCR.
                crop = scratch / tiles[tag]["revised"]["file"]
                observation, reason = _ocr(program, crop, row["lines"], seconds)
            else:
                if overview is None:
                    source = scratch / tiles["canvas-overview"]["revised"]["file"]
                    crop = scratch / "overview-3x.png"
                    with Image.open(source) as im:
                        magnify(im).save(crop)
                    all_lines = [line for entry in rows.values() for line in entry["lines"]]
                    overview, reason = _ocr(program, crop, all_lines, seconds, sparse=True)
                    overview = overview or ""
                    log["canvas_ocr"] = overview
                # Only attribute an unboxed reading when its location is unambiguous.
                matches = [line for line in overview.splitlines() if reading_text(line) == reading_text(expected)]
                unique = sum(r["lines"] == row["lines"] for r in rows.values()) == 1
                if expected and unique and len(matches) == 1:
                    observation = matches[0]
                else:
                    reason = "No unique line in the canvas reading"
            if observation is not None and (observation or not expected):
                method, actual = "tesseract", observation
                readings[tag] = {"observed_text": observation}
            else:
                observation = None
                if reason == "read":
                    reason = "Empty OCR result"
        agrees = reading_text(actual) == reading_text(expected)
        if not agrees:
            warnings.append("OCR differs from the approved wording for " + tag + ". Inspect the revised crop.")
        scope = ("source_box" if zone else "full_canvas") if svg is None else "svg_element"
        metadata[tag] = dict(verification_method=method, actual_text=actual, passed=agrees,
                             pixel_scope=scope, changed_pixels=changed,
                             notes=("Approved text checked for language and scientific notation. "
                                    "Pixel differences do not establish the bitmap spelling.")
                                   if method == "text_only" else reason)
        log[tag] = dict(method=method, reason=reason, observed_text=observation)
        if method == "text_only":
            log[tag]["diagnostic"] = "UNVERIFIABLE_BITMAP_OCR"
    record(Path(scratch) / "readback_log.json", log)
    return readings, metadata, warnings
