"""Index paper inputs and export traceable figures without changing their sources."""
import sys
sys.dont_write_bytecode = True

import contextlib
import csv
import hashlib
from io import BytesIO
import json
import math
from pathlib import Path
import re
from zipfile import BadZipFile, ZipFile

try:
    with contextlib.redirect_stdout(sys.stderr):
        import pymupdf
except (ImportError, OSError):
    pymupdf = None

try:
    from PIL import Image
except (ImportError, OSError):
    Image = None

try:
    import openpyxl
except (ImportError, OSError):
    openpyxl = None

from delivery import encoded, files, read_json, replace, safe
from revision_room import attachment, ensure, hashed, inventory, read_text


LABELS = {
    "audience": ("audience", "target audience", "受众", "听众", "目标受众"),
    "duration": ("duration", "target duration", "duration minutes", "target duration minutes",
                 "时长", "目标时长", "演讲时长", "汇报时长"),
    "page_count": ("page count", "slide count", "target slides", "target page count",
                   "target slide count", "目标页数", "页数"),
    "template": ("template", "master", "target template", "模板", "目标模板"),
    "starting_deck": ("starting", "starting deck", "prior deck", "起始稿", "原稿"),
    "constraints": ("constraints", "requirements", "约束", "限制", "要求"),
}
KEYS = {alias: field for field, aliases in LABELS.items() for alias in aliases}
MEDIA = {".png", ".jpg", ".jpeg", ".jpe", ".jfif", ".gif", ".tif", ".tiff", ".bmp", ".webp",
         ".wmf", ".emf", ".svg", ".wdp"}


def workorder_metadata(text):
    """Read named fields, preserving supplied units and structured constraints."""
    metadata = {}

    def collect(pairs):
        for name, value in pairs:
            label = re.sub(r"[_ -]+", " ", name.strip(" #*\t-\x60").lower())
            if label in ("workorder", "work order", "brief", "metadata", "task") and isinstance(value, dict):
                collect(value.items())
            if label in KEYS and value not in (None, ""):
                if isinstance(value, str):
                    value = value.strip(" *\x60\t\r\n")
                metadata[KEYS[label]] = value
                if label in ("target duration minutes", "duration minutes"):
                    metadata["target_duration_minutes"] = value

    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if isinstance(data, dict):
        collect(data.items())
    else:
        collect(re.findall(r"(?m)^([^\n:：=]{1,48})[:：=][ \t]*(.+)$", text))
    return metadata


def pixel_size(width, height):
    return {"width": width, "height": height, "aspect_ratio": width / height if height else None}


def image_size(image):
    if Image is None:
        raise ImportError("Pillow is required to read image dimensions")
    with Image.open(image) as bitmap:
        return pixel_size(*bitmap.size)


def bitmap_list(page):
    """Index each embedded XObject once per page, even when the same image is tiled."""
    return [dict(page=page.number + 1, xref=ref, **pixel_size(w, h))
            for ref, (w, h) in {r[0]: r[2:4] for r in page.get_images(full=True)}.items()]


def paper(path):
    if pymupdf is None:
        raise ImportError("PyMuPDF is required to read PDFs")
    with pymupdf.open(str(path)) as doc:
        ensure(not doc.needs_pass, "Encrypted PDF")
        pages = []
        for number, page in enumerate(doc, 1):
            row = dict(page=number, locator=f"P{number}", images=bitmap_list(page))
            if number <= 24:
                row["summary"] = " ".join(page.get_text().split())[:640]
            pages.append(row)
        return dict(page_count=len(doc), toc=doc.get_toc(), pages=pages)


def columns(header):
    values = ["" if x is None else str(x).strip() for x in header]
    units = [x for x in values if re.search(r"(?i)(?:\bunits?\b|(?:^|_)units?$|单位|單位)", x)]
    return dict(headers=values, unit_columns=units)


def tabular(path):
    if path.suffix.lower() != ".xlsx":
        with path.open(encoding="utf-8-sig", newline="") as stream:
            header = next(csv.reader(stream, delimiter="\t" if path.suffix.lower() == ".tsv" else ","), [])
        return columns(header)
    if openpyxl is None:
        raise ImportError("openpyxl is required to read XLSX files")
    book = openpyxl.load_workbook(path, read_only=True, data_only=True, keep_links=False)
    try:
        sheets = [dict(name=s.title, **columns(next(s.iter_rows(values_only=True, max_row=1), ())))
                  for s in book.worksheets]
        return dict(sheets=sheets, **columns(sheets[0]["headers"] if sheets else []))
    finally:
        book.close()


def inspect_materials(result, paths, hashes):
    result.update(materials=[], pdf_sources=[], image_sources=[], tabular_sources=[], workorder={})
    for name, path in sorted(paths.items()):
        ext = path.suffix.lower()
        if path.name.startswith("~$"):
            continue
        info = dict(file=name, sha256=hashes[name])
        try:
            if ext in (".txt", ".md", ".json"):
                text = read_text(path)
                excerpts = [dict(line=i, locator=f"L{i}", text=line[:360])
                            for i, line in enumerate(text.replace("\r\n", "\n").replace("\r", "\n").split("\n"), 1)]
                result["materials"].append(dict(info, metadata=workorder_metadata(text),
                                                line_count=len(excerpts), lines=excerpts))
            elif ext == ".pdf":
                result["pdf_sources"].append(dict(info, **paper(path)))
            elif ext in (".png", ".jpg", ".jpeg"):
                result["image_sources"].append(dict(info, **image_size(path)))
            elif ext in (".tsv", ".csv", ".xlsx"):
                result["tabular_sources"].append(dict(info, **tabular(path)))
        except (OSError, ImportError, RuntimeError, ValueError, KeyError, TypeError, SyntaxError,
                BadZipFile, csv.Error) as exc:
            result["warnings"].append(f"Cannot inspect {name}. {exc}")
    for item in sorted(result["materials"], key=lambda x: (x["file"] == "case.json", x["file"] == "task.md")):
        result["workorder"].update(item["metadata"])


def media_part(name):
    return bool(re.fullmatch(r"ppt/media/[^/\\:]+", name)) and Path(name).suffix.lower() in MEDIA


def pdf_bytes(doc, item):
    """Extract original compressed streams when possible. Only page crops are rasterized."""
    ensure(1 <= item["page"] <= len(doc), "PDF page is out of range")
    page = doc[item["page"] - 1]
    if "xref" in item:
        ref = item["xref"]
        ensure(any(image[0] == ref for image in page.get_images(full=True)), "PDF image not found on cited page")
        image = doc.extract_image(ref)
        ensure(image, "Unreadable PDF image")
        if image.get("smask"):
            if pymupdf is None:
                raise ImportError("PyMuPDF is required to apply PDF image masks")
            color = pymupdf.Pixmap(doc, ref)
            mask = pymupdf.Pixmap(doc, image["smask"])
            return pymupdf.Pixmap(color, mask).tobytes("png"), "png"
        return image["image"], image["ext"]
    if pymupdf is None:
        raise ImportError("PyMuPDF is required to crop PDF pages")
    x, y, w, h = item["rect"]
    ensure(w > 0 and h > 0 and item["dpi"] > 0 and all(math.isfinite(v) for v in item["rect"]),
           "Use a positive size and resolution for the PDF crop")
    clip = page.rect & pymupdf.Rect(x, y, x + w, y + h)
    ensure(not clip.is_empty, "PDF crop does not intersect the page")
    pix = page.get_pixmap(clip=clip, dpi=item["dpi"], alpha=False)
    return pix.tobytes("png"), "png"


def recreate_figure(provenance, inbox):
    """Regenerate a referenced image from the pinned source for verification or replay."""
    item = provenance
    path = attachment(Path(inbox), item["source"])
    ensure(hashed(path) == item["source_sha256"], "Figure source changed")
    if "part" in item:
        ensure(media_part(item["part"]), "Expected an embedded picture")
        with ZipFile(path) as archive:
            raw = archive.read(item["part"])
    elif path.suffix.lower() == ".pdf" and "page" in item:
        if pymupdf is None:
            raise ImportError("PyMuPDF is required to read PDFs")
        with pymupdf.open(str(path)) as doc:
            raw, _ = pdf_bytes(doc, item)
    else:
        raw = path.read_bytes()
    ensure(hashlib.sha256(raw).hexdigest() == item["sha256"], "Recreated figure differs from the manifest")
    return raw


def figure_bytes(spec, inbox, work=None):
    """Return unmodified image bytes and source evidence, accepting only scoped attachment names."""
    if isinstance(spec, dict):
        spec = next((spec[k] for k in ("file", "path", "src", "image", "source") if spec.get(k)), None)
    ensure(isinstance(spec, str) and spec, "Supply a figure path")
    ref = spec.replace("\\", "/")
    inbox, work = Path(inbox), safe(work or "/app/work")
    for prefix in (work.as_posix().rstrip("/") + "/", "/app/work/"):
        if ref.startswith(prefix):
            ref = ref[len(prefix):]
            ensure(ref.startswith("extracted_figures/"), "Only extracted figures may be read from work")
            break
    if ref.startswith("extracted_figures/"):
        manifest = read_json(attachment(work, "extracted_figures/manifest.json"))
        item = next((row for row in manifest["figures"] if row["file"] == ref), None)
        ensure(item, "Figure missing from extraction manifest")
        raw = attachment(work, ref).read_bytes()
        ensure(hashlib.sha256(raw).hexdigest() == item["sha256"] and
               hashed(attachment(inbox, item["source"])) == item["source_sha256"], "Extracted figure changed")
        return raw, item
    ref = ref.removeprefix("/input/")
    key, sep, part = ref.partition("!ppt/media/")
    path = attachment(inbox, key)
    item = dict(file=ref, source=key, source_sha256=hashed(path))
    if sep:
        part = "ppt/media/" + part
        ensure(media_part(part) and path.suffix.lower() in (".pptx", ".potx"), "Invalid deck picture reference")
        with ZipFile(path) as archive:
            ensure(archive.namelist().count(part) == 1, "Missing or ambiguous embedded picture")
            raw = archive.read(part)
        item["part"] = part
    else:
        raw = path.read_bytes()
    item["sha256"] = hashlib.sha256(raw).hexdigest()
    return raw, item


def extract_figures(options):
    source, work, release = (safe(p) for p in (options.inbox, options.bench, options.release))
    ensure(source.is_dir() and len({source, work, release}) == 3 and
           all(a not in b.parents for a in (source, work, release) for b in (source, work, release)),
           "Use disjoint input, work and release directories")
    ensure(not options.rect or options.page, "Specify --page with --rect")
    ensure(options.dpi > 0, "Use a positive DPI")
    before = inventory(source)
    paths = files(source)
    selected = options.extract_figures.replace("\\", "/").removeprefix("/input/")
    if selected:
        ensure(selected in paths and paths[selected].suffix.lower() in (".pptx", ".potx", ".pdf"),
               "Specify an input PDF, PPTX or POTX")
        ensure(options.page is None or paths[selected].suffix.lower() == ".pdf", "Only PDF pages may be cropped")
        paths = {selected: paths[selected]}
    manifest = work / "extracted_figures/manifest.json"
    rows, warnings = {}, []
    if safe(manifest).is_file():
        for item in read_json(manifest).get("figures", []):
            if (item.get("source_sha256") == before.get(item.get("source")) and
                    re.fullmatch(r"extracted_figures/[\w.-]+", item["file"]) and safe(work / item["file"]).is_file()):
                rows[item["file"]] = item

    def emit(name, coordinates, raw, extension):
        digest = hashlib.sha256(raw).hexdigest()
        token = hashlib.sha256(encoded([name, coordinates, digest])).hexdigest()[:16]
        ensure(re.fullmatch("[a-zA-Z0-9]+", extension), "Invalid figure type")
        leaf = f"extracted_figures/figure_{token}.{extension.lower()}"
        item = dict(file=leaf, source=name, source_sha256=before[name], sha256=digest, **coordinates)
        try:
            item.update(image_size(BytesIO(raw)))
        except (OSError, ImportError, ValueError):
            pass  # Preserve vector artwork even when Pillow cannot decode the original.
        replace(work / leaf, raw)
        rows[leaf] = item

    for name, path in sorted(paths.items()):
        if path.name.startswith("~$"):
            continue
        try:
            if path.suffix.lower() == ".pdf":
                if pymupdf is None:
                    raise ImportError("PyMuPDF is required to read PDFs")
                with pymupdf.open(str(path)) as doc:
                    if options.page is not None:
                        ensure(1 <= options.page <= len(doc), "PDF page is out of range")
                        page = doc[options.page - 1]
                        rect = options.rect or [0, 0, page.rect.width, page.rect.height]
                        item = dict(page=options.page, rect=rect, dpi=options.dpi)
                        emit(name, item, *pdf_bytes(doc, item))
                    else:
                        seen = set()
                        for page in doc:
                            for item in bitmap_list(page):
                                if item["width"] < 120 or item["height"] < 80 or item["xref"] in seen:
                                    continue
                                emit(name, item, *pdf_bytes(doc, item))
                                seen.add(item["xref"])
            elif path.suffix.lower() in (".pptx", ".potx") and options.page is None:
                with ZipFile(path) as archive:
                    for part in sorted(filter(media_part, archive.namelist())):
                        emit(name, {"part": part}, archive.read(part), Path(part).suffix[1:])
        except (ImportError, RuntimeError, OSError, ValueError, BadZipFile, KeyError) as exc:
            if selected:
                raise ValueError(f"Cannot extract {name}. {exc}") from exc
            warnings.append(f"Cannot extract {name}. {exc}")
    ensure(before == inventory(source), "Sources changed during figure extraction")
    replace(manifest, encoded(dict(figures=list(rows.values()), warnings=warnings)))
    print(json.dumps(dict(manifest=str(manifest), figures=len(rows), warnings=warnings)))
    return 0
