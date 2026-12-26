import sys; sys.dont_write_bytecode = True

from io import BytesIO
import json
from pathlib import Path
import re
import secrets
import shutil

try:
    from PIL import Image, ImageDraw
except ImportError:
    Image = None

from review_tiles import canvas_views, white_rgb
from local_restore import register_translation, restore_local_edits, tone_match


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
        report["outside_changed_pixels"] = restoration["outside_changed_pixels"]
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
    aligned, offset, error = register_translation(context, revised, [inner])
    original = context.crop(inner)
    patch, bias = tone_match(original, aligned.crop(inner))
    w, h = patch.size
    feather = max(1, min(6, min(w, h) // 6))
    mask = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(mask)
    for inset in range(feather + 1):
        t = inset / feather
        draw.rectangle((inset, inset, w - 1 - inset, h - 1 - inset), fill=round(255 * t * t * (3 - 2 * t)))
    drift = proof.difference(white_rgb(original), white_rgb(patch))
    rim = Image.new("L", (w, h), 255)
    rim.paste(0, (feather, feather, w - feather, h - feather))
    # A uniform color offset in the returned context can be removed from the patch.
    seam = error > 8 + sum(map(abs, bias)) / 3 or sum(drift.histogram(rim)[41:]) > 0
    result = base.copy()
    result.paste(patch, meta["zone"], mask)
    outside = proof.difference(base, result)
    outside.paste(0, meta["zone"])
    _require(outside.getbbox() is None, "Unexpected change outside the repair rectangle")
    dest = _target(bench, args.out or "native_composite.png")
    _require(dest.suffix.lower() == ".png" and dest.parent == bench and not dest.exists(),
             "Choose a new PNG filename in the work root")
    _save(dest, result)
    return dict(output=dest.name, tag=tag, alignment_offset=offset, dx=offset[0], dy=offset[1],
                context_error=error, context_mae=error, tone_match={"rgb_offset": bias},
                outside_changed_pixels=0,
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
    if prepared["job"].get("hold"):
        lines.append("Keep these spellings unchanged: " + json.dumps(prepared["job"]["hold"], ensure_ascii=False))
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
    lines.append("For erasures remove even faint ghosts, restoring local lines and background.")
    if prepared["info"]["scenario"] == "glossary_translate" and len(defects) <= 3:
        lines.extend([
            "Pass 2: lock every passing box. Never regenerate the full canvas.",
            "Locate each failed tag on the accepted candidate and confirm its box before cropping.",
            "Work on one crop at a time. Use its edit_zone and only the target lines for that tag.",
            "Return the complete square crop with unchanged context. Composite only the failed box."
        ])
    else:
        lines.append("Return one full canvas.")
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

if __name__ == "__main__":
    from proof_labels import command_line
    sys.exit(command_line())
