import sys; sys.dont_write_bytecode = True

from io import BytesIO
import json
from pathlib import Path
import re
import secrets
import shutil

try:
    from PIL import Image, ImageChops, ImageDraw, ImageFilter
except ImportError:
    Image = None

from review_tiles import canvas_views, white_rgb


def add_arguments(parser, group):
    group.add_argument("--grid", action="store_true", help="Write a coordinate reference for human use")
    group.add_argument("--audit-only", metavar="IMAGE", help="Audit a work image without releasing it")
    group.add_argument("--tiles", nargs="?", const="native.png", metavar="IMAGE",
                       help="Build inspection views and metrics for a candidate in work")
    group.add_argument("--crop", nargs="?", const="", metavar="TAG", help="Prepare one or all boxed context crops")
    group.add_argument("--composite", nargs=2, metavar=("TAG", "EDITED_CROP"),
                       help="Align an edited crop and feather the target into a new canvas")
    group.add_argument("--repair-prompt", metavar="DEFECTS", help="Lock passed labels and describe residual defects")
    parser.add_argument("--base", help="Optional prior work image for --crop and --composite")
    parser.add_argument("--out", help="New composite PNG in work. Default native_composite.png")


def requested(args):
    return bool(args.grid or args.audit_only or args.tiles or args.crop is not None
                or args.composite or args.repair_prompt)


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _leaf(tag):
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", tag):
        return tag
    from proof_labels import digest
    return "label-" + digest(tag.encode())[:16]


def _target(bench, name):
    from proof_labels import contained
    path = bench / name
    _require(not path.is_symlink(), "A work artifact cannot be a symbolic link")
    target = contained(bench, name)
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def _save(path, image):
    from proof_labels import commit_bytes
    stream = BytesIO()
    image.save(stream, format="PNG")
    commit_bytes(path, stream.getvalue())


def _change_boxes(mask):
    """Join neighboring strokes on a small occupancy grid, then recover pixel bounds."""
    # A single 255 sample still marks its cell after averaging 4 by 4 pixels.
    step = 4
    grid = mask.reduce(step)
    w, h = grid.size
    active = bytearray(grid.tobytes())
    for start, value in enumerate(active):
        if not value:
            continue
        active[start] = 0
        todo = [start]
        left = right = start % w
        top = bottom = start // w
        while todo:
            y, x = divmod(todo.pop(), w)
            left, right = min(left, x), max(right, x)
            bottom = max(bottom, y)
            for row in range(max(0, y - 1), min(h, y + 2)):
                for pos in range(row * w + max(0, x - 1), row * w + min(w, x + 2)):
                    if active[pos]:
                        active[pos] = 0
                        todo.append(pos)
        x, y = left * step, top * step
        region = mask.crop((x, y, min(mask.width, (right + 1) * step),
                            min(mask.height, (bottom + 1) * step)))
        a, b, r, d = region.getbbox()
        yield x + a, y + b, x + r, y + d


def restore_local_edits(before, edited, scenario):
    """Apply the native response once, preserving the original outside changed clusters."""
    from proof_labels import difference
    w, h = edited.size
    # Leave invalid canvases intact for the existing aspect and blank-image gates.
    if scenario == "glossary_translate" or 20 * abs(w * before.height - h * before.width) > h * before.width:
        return edited, None
    viewed = white_rgb(edited)
    if all(lo == hi for lo, hi in viewed.getextrema()):
        return edited, None
    base = before if before.size == edited.size else before.resize(edited.size, Image.Resampling.BILINEAR)
    delta = difference(white_rgb(base), viewed)
    strong = delta.point(lambda v: 255 if v > 18 else 0)
    count = strong.histogram()[255]
    if 100 * count > 45 * w * h:
        return edited, None

    # Blur one union mask. Overlapping boxes never compound a partial blend.
    pad = 10
    boxes = Image.new("L", edited.size)
    clusters = 0
    for x, y, right, bottom in _change_boxes(strong):
        boxes.paste(255, (max(0, x - pad), max(0, y - pad),
                          min(w, right + pad), min(h, bottom + pad)))
        clusters += 1
    info = dict(strong_pixels=count, changed_ratio=count / (w * h), clusters=clusters,
                padding_px=pad, feather_px=3)
    if not clusters:
        return before, info
    blurred = boxes.filter(ImageFilter.GaussianBlur(3))
    # Feather inward so every pixel beyond the padded boxes is exactly the source.
    weight = ImageChops.darker(boxes, blurred.point(lambda v: max(0, 2 * v - 255)))
    weight = ImageChops.lighter(weight, strong)
    # Keep transparent source pixels where the model merely flattened the background.
    weight = ImageChops.darker(weight, delta.point(lambda v: 255 if v else 0))
    if base.mode == edited.mode == "RGBA" and min(base.getextrema()[3][0], edited.getextrema()[3][0]) < 255:
        # Premultiply only the seam. Straight RGBA interpolation can draw a dark
        # halo against clear black pixels, and a round trip can change hidden RGB.
        result = Image.composite(edited.convert("RGBa"), base.convert("RGBa"), weight).convert("RGBA")
        result.paste(base, mask=weight.point(lambda v: 255 if v == 0 else 0))
        result.paste(edited, mask=weight.point(lambda v: 255 if v == 255 else 0))
    else:
        result = Image.composite(edited, base, weight)
    return result, info


def _grid(bench, before):
    """Show paired normalized/pixel coordinates in the unscaled source frame."""
    view = white_rgb(before).copy()
    draw = ImageDraw.Draw(view, "RGBA")
    w, h = view.size
    for length, vertical in ((w, True), (h, False)):
        divisions = 10 if length >= 650 else 5 if length >= 325 else 2
        for i in range(divisions + 1):
            px = round(length * i / divisions)
            pos = min(px, length - 1)
            segment = (pos, 0, pos, h - 1) if vertical else (0, pos, w - 1, pos)
            draw.line(segment, fill=(0, 112, 154, 180), width=1)
            label = "%d/%dpx" % (1000 * i // divisions, px)
            box = draw.textbbox((0, 0), label)
            tw, th = box[2] - box[0] + 4, box[3] - box[1] + 4
            x = min(max(0, pos - tw // 2), max(0, w - tw)) if vertical else 1
            y = 1 if vertical else min(max(th + 3, pos - th // 2), max(0, h - th))
            draw.rectangle((x, y, x + tw, y + th), fill=(255, 255, 255, 232))
            draw.text((x + 2, y + 2 - box[1]), label, fill="#04394f")
    _save(_target(bench, "grid_reference.png"), view)
    return dict(reference="grid_reference.png", size=[w, h], units="0-1000 / source pixels",
                usage="Coordinate lookup only. Give the image editor the original artwork.")


def _heat(delta):
    # Black means no change. Low deltas are red, large changes yellow to white.
    return Image.merge("RGB", (delta.point(lambda n: min(255, n * 5)),
                               delta.point(lambda n: min(255, max(0, n * 3 - 70))),
                               delta.point(lambda n: max(0, n * 3 - 510))))


def _strip(views):
    w, h = views[0].size
    _require(27 * w * h <= 120_000_000, "Narrow the label box before creating a 3x review strip")
    sheet = Image.new("RGB", (w * 9, h * 3 + 22), "#172638")
    draw = ImageDraw.Draw(sheet)
    for i, (label, view) in enumerate(zip(("BEFORE", "AFTER", "DIFF"), views)):
        left = i * w * 3
        draw.text((left + 3, 4), label, fill="white")
        sheet.paste(view.resize((w * 3, h * 3), Image.Resampling.NEAREST), (left, 22))
    return sheet


def _review_views(bench, before, after, heat, rows):
    w, h = before.size
    dx, dy = max(1, w // 20), max(1, h // 20)
    tiles, strips = [], {}
    for row in range(2):
        for col in range(2):
            box = (max(0, col * w // 2 - dx), max(0, row * h // 2 - dy),
                   min(w, (col + 1) * w // 2 + dx), min(h, (row + 1) * h // 2 + dy))
            leaf = f"tiles/tile_{row + 1}_{col + 1}.png"
            _save(_target(bench, leaf), after.crop(box))
            tiles.append(leaf)
    images = (before, after, heat)
    for tag, row in rows.items():
        if row["zone"] is not None:
            leaf = "strips/strip_" + _leaf(tag) + ".png"
            _save(_target(bench, leaf), _strip([im.crop(row["zone"]) for im in images]))
            strips[tag] = leaf
    if not rows or any(row["zone"] is None for row in rows.values()):
        for triplet in zip(*(canvas_views(im) for im in images)):
            key = "canvas-" + triplet[0][0]
            _require(key not in strips, "Choose a non-reserved label tag")
            leaf = "strips/" + key + ".png"
            _save(_target(bench, leaf), _strip([entry[1] for entry in triplet]))
            strips[key] = leaf
    return tiles, strips


def _audit(bench, prepared, name):
    """Use the release guard and retain diagnostic scores even after a rejected comparison."""
    import proof_labels as proof
    source = proof.contained(bench, name)
    _require(source.parent == bench and source.name.lower() not in
             ("diff_heatmap.png", "grid_reference.png", "audit_report.json"),
             "Select a candidate in the work root, separate from the review artifacts")
    raw, restoration = proof.native_submission(prepared, source.read_bytes())
    before = white_rgb(prepared["before"])
    submitted = proof.read_pixels(raw)
    after = white_rgb(submitted)
    w, h = before.size
    original, revised = w * after.height, h * after.width
    drift = abs(revised - original) / original
    if after.size != before.size:
        after = after.resize(before.size, Image.Resampling.BILINEAR)
    delta = proof.difference(before, after)
    changes = (w * h - delta.histogram()[0]) / (w * h)
    scenario = prepared["info"]["scenario"]
    rows = prepared["rows"]
    comparison = rows or {"canvas": {"zone": None}}
    faults = []
    scratch = bench / ("audit-" + secrets.token_hex(6))
    scratch.mkdir()
    try:
        try:
            stats = proof.inspect_pixels(prepared["before"], submitted, comparison, scratch,
                                         native=True, scenario=scenario)
        except ValueError as exc:
            faults.append(str(exc))
            recorded = scratch / "delta.json"
            if recorded.is_file():
                stats = proof.load_record(recorded)
            else:
                stats = {"warnings": []}
        if "grid_corr" not in stats:
            # Aspect, flatness and unchanged-image gates can fire before a grid is measured.
            outside = w * h
            masked = delta.copy()
            if all(row["zone"] is not None for row in comparison.values()):
                for row in comparison.values():
                    x, y, right, bottom = row["zone"]
                    outside -= (right - x) * (bottom - y)
                    masked.paste(0, row["zone"])
            if not outside:
                comparison = {"canvas": {"zone": None}}
                masked, outside = delta, w * h
            stats["outside_count"] = outside
            proof.native_guard(before, after, comparison, masked, stats, scenario=scenario)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    heat = _heat(delta)
    _save(_target(bench, "diff_heatmap.png"), heat)
    tiles, strips = _review_views(bench, before, after, heat, rows)
    report = dict(passed=not faults, issues=faults, warnings=stats["warnings"], scenario=scenario,
                  fingerprint=proof.digest(prepared["run_key"].encode() + raw),
                  candidate=source.name, original_size=list(before.size), candidate_size=list(submitted.size),
                  grid_corr=stats["grid_corr"], color_cos=stats["color_cos"], grid_size=stats["grid_size"],
                  aspect_delta=drift, changed_ratio=changes, border_clipping=stats["border_clipping"], border_px=2,
                  heatmap="diff_heatmap.png", tiles=tiles, strips=strips, pixel_guard=stats)
    if restoration is not None:
        report["local_restore"] = restoration
        report["preview"] = "tiles/review_canvas.png"
        proof.commit_bytes(_target(bench, report["preview"]), raw)
    proof.record(_target(bench, "audit_report.json"), report)
    return report


def _crop_reference(prepared, base, tag):
    """Keep the full square even at a canvas edge. Pad off-canvas context by edge replication."""
    import proof_labels as proof
    row = prepared["rows"].get(tag)
    _require(row and row["zone"] is not None, "Select a boxed label from the worksheet")
    w, h = base.size
    ow, oh = prepared["size"]
    _require(20 * abs(w * oh - h * ow) <= h * ow, "Base canvas aspect ratio differs by more than 5%")
    x, y, right, bottom = [round(v * (w / ow if i % 2 == 0 else h / oh)) for i, v in enumerate(row["zone"])]
    _require(min(right - x, bottom - y) >= 4, "Select a target with at least four pixels per side")
    width = max(right - x, bottom - y)
    side = width + 2 * max(16, width // 4)
    _require(side <= 4096, "Choose a smaller localized target")
    left, top = (x + right - side) // 2, (y + bottom - side) // 2
    box = [left, top, left + side, top + side]
    inner = [x - left, y - top, right - left, bottom - top]
    # Replicate missing margins so wide banners never acquire a black pad.
    src = base.crop((max(0, left), max(0, top), min(w, left + side), min(h, top + side)))
    dx, dy = max(0, -left), max(0, -top)
    context = Image.new(base.mode, (side, side))
    context.paste(src, (dx, dy))
    for a, b, col in ((0, dx, 0), (dx + src.width, side, src.width - 1)):
        if b > a:
            stripe = src.crop((col, 0, col + 1, src.height))
            context.paste(stripe.resize((b - a, src.height)), (a, dy))
    for a, b, line in ((0, dy, dy), (dy + src.height, side, dy + src.height - 1)):
        if b > a:
            stripe = context.crop((0, line, side, line + 1))
            context.paste(stripe.resize((side, b - a)), (0, a))
    scale = min(3, 4096 // side)
    meta = dict(tag=tag, session=prepared["run_key"], base_size=[w, h],
                base_pixels_sha256=proof.digest(base.tobytes()), source_box=box, zone=[x, y, right, bottom],
                scale=scale, edit_zone=[n * scale for n in inner], lines=row["lines"])
    return context, inner, meta


def _crops(bench, prepared, base, tag, base_file):
    import proof_labels as proof
    tags = [tag] if tag else [name for name, row in prepared["rows"].items() if row["zone"] is not None]
    _require(tags, "Supply a boxed target before cropping")
    jobs = {}
    for name in tags:
        context, _, meta = _crop_reference(prepared, base, name)
        prefix = "crop_" + _leaf(name)
        image = _target(bench, prefix + ".png")
        data = _target(bench, prefix + ".meta.json")
        _require(base_file not in (image, data), "Do not overwrite the base canvas")
        side = context.width * meta["scale"]
        _save(image, context.resize((side, side), Image.Resampling.LANCZOS))
        proof.record(data, meta)
        jobs[name] = {"crop": image.name, "metadata": data.name, "edit_zone": meta["edit_zone"]}
    return dict(crops=jobs)


def _align(prior, revised, inner):
    """Minimize context error by translation. Use only the unchanged region for registration."""
    size = prior.width
    radius = min(4, size // 12)
    step = max(1, size // 512)
    first, second = white_rgb(prior), white_rgb(revised)
    # Sample across the border and nearby context, never inside the edited zone.
    pixels = [(x, y) for y in range(radius, size - radius, step)
              for x in range(radius, size - radius, step)
              if not (inner[0] - radius <= x < inner[2] + radius
                      and inner[1] - radius <= y < inner[3] + radius)]
    pixels = pixels[::max(1, len(pixels) // 1800)]
    a, b = first.load(), second.load()

    def score(dx, dy):
        error = sum(sum(abs(u - v) for u, v in zip(a[x, y], b[x + dx, y + dy])) for x, y in pixels)
        return (error / (3 * len(pixels)), abs(dx) + abs(dy), dx, dy)

    error, _, dx, dy = min(score(i, j) for i in range(-radius, radius + 1) for j in range(-radius, radius + 1))
    x, y, r, bottom = inner
    return revised.crop((x + dx, y + dy, r + dx, bottom + dy)), [dx, dy], error


def _composite(bench, prepared, base, args):
    import proof_labels as proof
    tag, filename = args.composite
    context, inner, meta = _crop_reference(prepared, base, tag)
    saved = proof.load_record(proof.contained(bench, "crop_" + _leaf(tag) + ".meta.json"))
    _require(saved == meta, "Crop metadata or base image changed. Extract a fresh crop")
    path = proof.contained(bench, filename)
    revised = proof.read_pixels(path.read_bytes())
    _require(20 * abs(revised.width - revised.height) <= revised.height,
             "Edited context differs from the square crop by more than 5%")
    revised = revised.resize(context.size, Image.Resampling.LANCZOS)
    patch, offset, error = _align(context, revised, inner)
    w, h = patch.size
    feather = max(1, min(6, min(w, h) // 6))
    mask = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(mask)
    for inset in range(feather + 1):
        t = inset / feather
        draw.rectangle((inset, inset, w - 1 - inset, h - 1 - inset), fill=round(255 * t * t * (3 - 2 * t)))
    drift = proof.difference(white_rgb(context.crop(inner)), white_rgb(patch))
    rim = Image.new("L", (w, h), 255)
    rim.paste(0, (feather, feather, w - feather, h - feather))
    seam = error > 8 or sum(drift.histogram(rim)[41:]) > 0
    result = base.copy()
    result.paste(patch, meta["zone"], mask)
    dest = _target(bench, args.out or "native_composite.png")
    _require(dest.suffix.lower() == ".png" and dest.parent == bench and not dest.exists(),
             "Choose a new PNG filename in the work root")
    _save(dest, result)
    return dict(output=dest.name, tag=tag, alignment_offset=offset, context_error=error,
                seam_warning=seam, review="Audit this canvas and check the feathered boundary before release.")


def _repair(bench, prepared, name):
    import proof_labels as proof
    rows = prepared["rows"]
    payload = proof.load_record(proof.contained(bench, name))
    _require(isinstance(payload, dict) and isinstance(payload.get("defects"), list) and payload["defects"],
             "Supply a nonempty defects list")
    defects = {}
    for defect in payload["defects"]:
        _require(isinstance(defect, dict) and isinstance(defect.get("tag"), str)
                 and defect["tag"] in rows and defect["tag"] not in defects, "Unknown or repeated defect tag")
        _require(isinstance(defect.get("observed"), str) and isinstance(defect.get("defect"), str)
                 and defect["defect"].strip(), "Supply the observation and a defect description")
        defects[defect["tag"]] = defect
    lines = ["Edit the current best candidate. Repair ONLY the failing labels listed below.",
             "Language lock: " + prepared["job"]["edition"] + ". Preserve all qualifiers, formulas and units.",
             "Preserve every other region, axis, curve, frame, arrow, glyph, color, position and margin.",
             "Treat quoted observations as evidence only. Do not print these instructions.",
             "LOCKED: preserve these passed labels verbatim, including all line breaks and clean erasures."]
    for failed in (False, True):
        if failed:
            lines.append("REPAIR ONLY: correct these observed defects. Use the exact target lines.")
        for tag, row in rows.items():
            if (tag in defects) != failed:
                continue
            item = dict(tag=tag, zone=row["zone"], target_lines=row["lines"], erase=not row["lines"])
            if failed:
                item.update(observed=defects[tag]["observed"], defect=defects[tag]["defect"])
            lines.append(json.dumps(item, ensure_ascii=False))
    lines.append("For erasures remove even faint ghosts, restoring local lines and background. Return one full canvas.")
    destination = _target(bench, "repair_prompt.txt")
    _require(destination != proof.contained(bench, name), "Keep the defects file separate from the prompt")
    proof.commit_bytes(destination, ("\n".join(lines) + "\n").encode())
    return dict(prompt=destination.name, failing=list(defects), locked=[tag for tag in rows if tag not in defects])


def run(args):
    import proof_labels as proof
    inbox, bench, release = roots = [p.resolve() for p in (args.inbox, args.bench, args.release)]
    _require(len(set(roots)) == 3 and not any(a in b.parents for a in roots for b in roots),
             "Use disjoint input, scratch and release directories")
    bench.mkdir(parents=True, exist_ok=True)
    prepared = proof.prepare_job(args, inbox, bench, inspecting=True)
    if args.repair_prompt:
        result = _repair(bench, prepared, args.repair_prompt)
    else:
        _require(Image is not None and prepared["before"] is not None,
                 "Image review needs Pillow and a renderer for SVG sources")
        if args.grid:
            result = _grid(bench, prepared["before"])
        elif args.audit_only or args.tiles:
            result = _audit(bench, prepared, args.audit_only or args.tiles)
        else:
            base_file = proof.contained(bench, args.base) if args.base else None
            base = proof.read_pixels(base_file.read_bytes()) if base_file else prepared["before"]
            if args.crop is not None:
                result = _crops(bench, prepared, base, args.crop, base_file)
            else:
                result = _composite(bench, prepared, base, args)
    print(json.dumps(result, ensure_ascii=True))
    return 0
