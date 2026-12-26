"""Localize a native canvas edit and clean light erasure fringes on a quiet background."""
import sys
from math import ceil, sqrt
sys.dont_write_bytecode = True

try:
    from PIL import Image, ImageChops, ImageFilter, ImageStat
except ImportError:
    Image = None

from review_tiles import white_rgb


def _delta(a, b):
    bands = ImageChops.difference(a, b).split()
    peak = bands[0]
    for band in bands[1:]:
        peak = ImageChops.lighter(peak, band)
    return peak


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


def _scale(box, original, size):
    return tuple(round(n * size[i % 2] / original[i % 2]) for i, n in enumerate(box))


def register_translation(base, edited, exclude=()):
    """Sample the same source pixels for all 81 displacements, ignoring edited rectangles.

    A positive offset means that the matching content moved right or down in the response.
    Newly exposed margins come from the source, never the opposite edge of the response.
    """
    if base.size != edited.size:
        raise ValueError("Align the canvas dimensions before registering translation")
    width, height = base.size
    radius = 4
    if min(width, height) <= 2 * radius:
        return edited, [0, 0], 0.0
    # Sample exact native pixels. A small skew spans all phases of the sample grid
    # so a thin horizontal or vertical axis cannot slip between regular scanlines.
    safe_w, safe_h = width - 2 * radius, height - 2 * radius
    stride = max(1, ceil(sqrt(safe_w * safe_h / 65536)))
    step_x, step_y = min(stride, safe_w), min(stride, safe_h)
    size = safe_w // step_x, safe_h // step_y
    spread_x = min(2 * (step_x - 1), size[1] / 8, safe_w / 4)
    spread_y = min(2 * (step_y - 1), size[0] / 8, safe_h / 4)
    jump_x, jump_y = (safe_w - spread_x) / size[0], (safe_h - spread_y) / size[1]
    mask = Image.new("L", size, 255)
    for left, top, right, bottom in exclude:
        # Reject locations whose response samples could overlap a marked edit at any offset.
        x = max(0, int((left - 2 * radius - spread_x) / jump_x))
        y = max(0, int((top - 2 * radius - spread_y) / jump_y))
        r = min(size[0], ceil(right / jump_x))
        b = min(size[1], ceil(bottom / jump_y))
        if x < r and y < b:
            mask.paste(0, (x, y, r, b))
    if mask.getbbox() is None:
        return edited, [0, 0], 0.0

    def sample(image, dx, dy):
        matrix = (jump_x, spread_x / size[1], radius + dx,
                  spread_y / size[0], jump_y, radius + dy)
        return white_rgb(image.transform(size, Image.Transform.AFFINE, matrix, Image.Resampling.NEAREST))

    reference = sample(base, 0, 0)

    def context_error(dx, dy):
        return ImageStat.Stat(ImageChops.difference(reference, sample(edited, dx, dy)), mask)

    def score(dx, dy):
        return sum(context_error(dx, dy).mean) / 3, abs(dx) + abs(dy), dx, dy

    initial = context_error(0, 0)
    if not any(initial.mean) or all(a == b for a, b in ImageStat.Stat(reference, mask).extrema):
        return edited, [0, 0], sum(initial.mean) / 3
    best = min(score(x, y) for y in range(-radius, radius + 1) for x in range(-radius, radius + 1))
    error, _, dx, dy = best
    if not dx and not dy:
        return edited, [0, 0], error
    # Alternating RGB jitter can bias the sampled mean by a fraction of a level.
    # Never turn subthreshold noise into a displaced axis or another strong edge.
    if all(hi <= 12 for _, hi in initial.extrema) and any(
            hi > 12 for _, hi in context_error(dx, dy).extrema):
        return edited, [0, 0], sum(initial.mean) / 3
    aligned = base.copy()
    aligned.paste(edited, (-dx, -dy))
    return aligned, [dx, dy], error


def tone_match(base_patch, revised_patch):
    """Correct a consistent RGB cast from the paired, three-pixel boundary ring.

    Only background-like drift that improves against the source is corrected. Keep strong
    strokes and transparency intact. A large or inconsistent rim needs visual review.
    """
    if base_patch.size != revised_patch.size:
        raise ValueError("Use equal patch sizes for tone matching")
    w, h = revised_patch.size
    if not w or not h:
        return revised_patch, [0, 0, 0]
    first, second = white_rgb(base_patch), white_rgb(revised_patch)
    ring = Image.new("L", (w, h), 255)
    if min(w, h) > 6:
        ring.paste(0, (3, 3, w - 3, h - 3))
    # Offset makes modest signed RGB differences exactly representable in eight bits.
    residual = ImageChops.subtract(first, second, offset=128)
    bias = [value - 128 for value in ImageStat.Stat(residual, ring).median]
    if not any(bias) or max(map(abs, bias)) > 24:
        return revised_patch, [0, 0, 0]
    center = Image.new("RGB", (w, h), tuple(128 + n for n in bias))
    errors = _delta(residual, center).histogram(ring)
    if sum(errors[:3]) * 3 < sum(errors) * 2:
        return revised_patch, [0, 0, 0]
    channels = list(revised_patch.split())
    for i, amount in enumerate(bias):
        if amount:
            channels[i] = channels[i].point(lambda value: value + amount)
    corrected = Image.merge(revised_patch.mode, channels)
    current = _delta(first, second)
    improved = _delta(first, white_rgb(corrected))
    better = ImageChops.subtract(current, improved).point(lambda value: 255 if value else 0)
    area = ImageChops.darker(better, improved.point(lambda value: 255 if value <= 12 else 0))
    return Image.composite(corrected, revised_patch, area), bias


def _edge_plane(base, box):
    """Estimate a shallow background gradient from narrow strips outside the erased label."""
    x, y, r, b = box
    width, height = r - x, b - y
    samples = [(max(0, x - 3), y, x, b), (r, y, min(base.width, r + 3), b),
               (x, max(0, y - 3), r, y), (x, b, r, min(base.height, b + 3))]
    edges = []
    for left, top, right, bottom in samples:
        if left >= right or top >= bottom:
            edges.append(None)
            continue
        strip = base.crop((left, top, right, bottom))
        stats = ImageStat.Stat(strip)
        # Do not paint over a gradient break, a nearby illustration or a textured panel.
        edges.append(stats.median if max(stats.stddev) <= 18 else None)
    pairs = [(a, b) for a, b in (edges[:2], edges[2:]) if a and b]
    if not pairs:
        return None
    bands = []
    for i in range(len(base.getbands())):
        values = [edge[i] for edge in edges if edge]
        if max(values) - min(values) > 48:
            return None
        center = sum(a[i] + b[i] for a, b in pairs) / (2 * len(pairs))
        dx, dy = (b[i] - a[i] if a and b else 0 for a, b in (edges[:2], edges[2:]))
        # Add horizontal and vertical ramps at native precision to avoid a rectangular patch.
        row = bytes(min(255, max(0, round(center + dx * ((k + .5) / width - .5))))
                    for k in range(width))
        col = bytes(round(128 + dy * ((k + .5) / height - .5)) for k in range(height))
        horizontal = Image.frombytes("L", (width, 1), row).resize((width, height), Image.Resampling.NEAREST)
        vertical = Image.frombytes("L", (1, height), col).resize((width, height), Image.Resampling.NEAREST)
        bands.append(ImageChops.add(horizontal, vertical, offset=-128))
    return Image.merge(base.mode, bands)


def _erase_fringe(base, result, box, strong, allowed):
    """Smooth a two-pixel fringe without removing high-contrast details from the response."""
    if box[0] >= box[2] or box[1] >= box[3]:
        return 0
    footprint = strong.crop(box)
    if footprint.getbbox() is None:
        return 0
    surface = _edge_plane(base, box)
    if surface is None:
        return 0
    patch = result.crop(box)
    residual = _delta(white_rgb(patch), white_rgb(surface))
    # Fully repair subtle gray ink. Preserve strong strokes and taper between the two.
    opacity = residual.point(lambda v: min(255, max(0, (64 - v) * 8)))
    neighborhood = footprint.filter(ImageFilter.MaxFilter(5))
    mask = ImageChops.darker(opacity, ImageChops.darker(neighborhood, allowed.crop(box)))
    cleaned = _blend(patch, surface, mask)
    result.paste(cleaned, box)
    return patch.width * patch.height - _delta(patch, cleaned).histogram()[0]


def _blend(base, edited, weight):
    if base.mode == edited.mode == "RGBA" and min(base.getextrema()[3][0], edited.getextrema()[3][0]) < 255:
        # Use premultiplied alpha only at seams. An RGBa round trip can alter hidden RGB.
        result = Image.composite(edited.convert("RGBa"), base.convert("RGBa"), weight).convert("RGBA")
        result.paste(base, mask=weight.point(lambda v: 255 if v == 0 else 0))
        result.paste(edited, mask=weight.point(lambda v: 255 if v == 255 else 0))
        return result
    return Image.composite(edited, base, weight)


def restore_local_edits(before, edited, scenario, rows=None, avoid=()):
    """Return the local composite and measured diagnostics, or pass a global response through."""
    w, h = edited.size
    # Leave invalid inputs to the resolution and blank-canvas guards.
    if scenario == "glossary_translate" or 20 * abs(w * before.height - h * before.width) > h * before.width:
        return edited, None
    viewed = white_rgb(edited)
    if all(lo == hi for lo, hi in viewed.getextrema()):
        return edited, None
    base = before if before.size == edited.size else before.resize(edited.size, Image.Resampling.BILINEAR)
    if base.mode != edited.mode:
        base, edited = base.convert("RGBA"), edited.convert("RGBA")
    zones = [_scale(row["zone"], before.size, edited.size) for row in (rows or {}).values()
             if row.get("zone") and not row.get("not_in_figure")]
    response = edited
    edited, offset, error = register_translation(base, edited, zones)
    if edited is not response:
        viewed = white_rgb(edited)
    delta = _delta(white_rgb(base), viewed)
    strong = delta.point(lambda v: 255 if v > 12 else 0)
    count = strong.histogram()[255]
    if 100 * count > 45 * w * h:
        return response, None

    pad, feather = 10, 3
    allowed = Image.new("L", edited.size)
    boxes = []
    for x, y, right, bottom in _change_boxes(strong):
        box = (max(0, x - pad), max(0, y - pad), min(w, right + pad), min(h, bottom + pad))
        allowed.paste(255, box)
        boxes.append(box)
    for box in avoid:
        allowed.paste(0, _scale(box, before.size, edited.size))
    info = dict(strong_pixels=count, changed_ratio=count / (w * h), clusters=len(boxes),
                threshold=12, padding_px=pad, feather_px=feather, delete_cleanup={},
                alignment_offset=offset, dx=offset[0], dy=offset[1], context_mae=error, tone_match=[])
    if not boxes:
        info["outside_changed_pixels"] = 0
        return before, info

    # Feather the union inward so neighboring clusters never compound partial blends.
    blurred = allowed.filter(ImageFilter.GaussianBlur(feather))
    weight = ImageChops.lighter(strong, blurred.point(lambda v: max(0, 2 * v - 255)))
    weight = ImageChops.darker(allowed, weight)
    # Keep original alpha where the editor merely flattened the background.
    weight = ImageChops.darker(weight, delta.point(lambda v: 255 if v else 0))
    # Always measure from the registered candidate. Overlaps cannot accumulate a correction.
    # A named zone can reveal a local cast that ends before the padded cluster boundary.
    matched = None
    for box in dict.fromkeys(boxes + zones):
        if not allowed.crop(box).getbbox():
            continue
        patch, bias = tone_match(base.crop(box), edited.crop(box))
        if any(bias):
            if matched is None:
                matched = edited.copy()
            matched.paste(patch, box)
            info["tone_match"].append({"box": list(box), "rgb_offset": bias})
    result = _blend(base, matched if matched is not None else edited, weight)
    for tag, row in (rows or {}).items():
        deletion = row.get("drop") or row.get("lines") == [] or row.get("kind", row.get("action")) == "delete"
        if not deletion or not row.get("zone") or row.get("not_in_figure"):
            continue
        box = _scale(row["zone"], before.size, edited.size)
        info["delete_cleanup"][tag] = _erase_fringe(base, result, box, strong, allowed)

    # Measure all channels, including invisible alpha differences, after every correction.
    outside = _delta(base, result)
    outside.paste(0, mask=allowed)
    info["outside_changed_pixels"] = w * h - outside.histogram()[0]
    if info["outside_changed_pixels"]:
        raise ValueError("Local restoration changed pixels beyond the padded clusters")
    return result, info
