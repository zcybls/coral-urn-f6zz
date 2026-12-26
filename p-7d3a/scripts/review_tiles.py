import sys; sys.dont_write_bytecode = True

import argparse
import hashlib
import json
from pathlib import Path

try:
    from PIL import Image
except ImportError:
    Image = None


def _seal(raw):
    return hashlib.sha256(raw).hexdigest()


def white_rgb(image):
    """Render transparency consistently for indexed, gray, RGB and RGBA sources."""
    if Image is None:
        raise ValueError("Pillow unavailable for image inspection")
    if image.mode == "RGB" and "transparency" not in image.info:
        return image
    layer = image.convert("RGBA")
    white = Image.new("RGB", layer.size, "white")
    white.paste(layer, mask=layer.getchannel("A"))
    return white


def border_check(before, after):
    """Check each formerly uniform outer two-pixel band for new, contrasting ink."""
    w, h = before.size
    if after.size != (w, h):
        raise ValueError("Align both canvases before inspecting borders")
    dx, dy = min(w, 2), min(h, 2)
    for box in ((0, 0, w, dy), (0, h - dy, w, h), (0, 0, dx, h), (w - dx, 0, w, h)):
        prior = before.crop(box).getextrema()
        # Existing edge artwork is not evidence of new clipping.
        if any(high - low > 24 for low, high in prior):
            continue
        current = after.crop(box).getextrema()
        if any(a < low - 32 or b > high + 32 for (low, high), (a, b) in zip(prior, current)):
            return False
    return True


def native_view(before, after):
    """Use the source coordinates for comparison. Leave delivered bytes untouched."""
    a, b = white_rgb(before), white_rgb(after)
    # Cross products keep the inclusive 5% boundary exact even for integer canvases.
    old, new = a.width * b.height, b.width * a.height
    if 20 * abs(new - old) > old:
        raise ValueError("Native aspect ratio drift exceeds 5%")
    if any(all(low == high for low, high in image.getextrema()) for image in (a, b)):
        raise ValueError("Native canvas is blank")
    if b.size != a.size:
        b = b.resize(a.size, Image.Resampling.BILINEAR)
    return a, b


def canvas_views(image):
    """Show the whole composition and the four corners at source resolution."""
    overview = image.copy()
    overview.thumbnail((1200, 1200), Image.Resampling.BILINEAR)
    yield "overview", overview
    w, h = image.size
    dx, dy = min(384, (w + 2) // 3), min(384, (h + 2) // 3)
    for side, left in (("left", 0), ("right", w - dx)):
        for edge, top in (("top", 0), ("bottom", h - dy)):
            yield edge + "-" + side, image.crop((left, top, left + dx, top + dy))


def review_pair(before, after, rows, folder, *, native=False):
    """Reopen numbered evidence and compare it to native pixels without using target wording."""
    if Image is None:
        raise ValueError("Pillow unavailable for independent tile inspection")
    if native:
        before, after = native_view(before, after)
    checks = {}
    if native and any(row["zone"] is None for row in rows.values()):
        for label, image in (("prior", before), ("revised", after)):
            for key, expected in canvas_views(image):
                name = "canvas-" + key
                if name in rows:
                    raise ValueError("Reserved canvas review tag " + name)
                leaf = name + "-" + label + ".png"
                path = folder / leaf
                with Image.open(path) as view:
                    pixels = view.tobytes()
                    if (view.format != "PNG" or view.mode != expected.mode or
                            view.size != expected.size or pixels != expected.tobytes()):
                        raise ValueError("Changed canvas review view for " + key)
                    checks.setdefault(name, {})[label] = dict(
                        file=leaf, width=view.width, height=view.height,
                        pixels_sha256=_seal(pixels), png_sha256=_seal(path.read_bytes()))
    for index, (tag, entry) in enumerate(rows.items()):
        zone = entry["zone"]
        if zone is None:
            continue
        checks[tag] = {}
        for label, source in (("prior", before), ("revised", after)):
            leaf = "%02d-%s.png" % (index, label)
            file = folder / leaf
            crop = source.crop(zone)
            with Image.open(file) as view:
                if (view.format != "PNG" or view.mode != crop.mode or view.mode not in ("RGB", "RGBA") or
                        view.size != (crop.width * 3, crop.height * 3)):
                    raise ValueError("Unexpected zoom or tile format for " + tag)
                # Each source pixel must occupy the entire corresponding 3 × 3 block.
                # Expand the scanline manually, independent of the renderer used to enlarge it.
                basis = crop.tobytes()
                actual = view.tobytes()
                channels = len(crop.getbands())
                width = channels * crop.width
                for y in range(crop.height):
                    original = basis[y * width:(y + 1) * width]
                    expanded = b"".join(original[x:x + channels] * 3 for x in range(0, width, channels))
                    if actual[y * width * 9:(y + 1) * width * 9] != expanded * 3:
                        raise ValueError("Zoomed pixels differ from source for " + tag)
                checks[tag][label] = dict(file=leaf, width=view.width, height=view.height,
                                          pixels_sha256=_seal(actual), png_sha256=_seal(file.read_bytes()))
    return checks


def inspect_index(bench):
    index = json.loads((bench / "inspection.json").read_bytes())
    folder = (bench / index["session"]).resolve()
    if folder.parent != bench.resolve() or not index.get("tile_proof"):
        raise ValueError("Complete the figure edit before reviewing tiles")
    candidate = (folder / index["preview"]).resolve()
    if candidate.parent != folder or _seal(index["session"].encode() + candidate.read_bytes()) != index["fingerprint"]:
        raise ValueError("The reviewed candidate has changed")
    for tag, pair in index["tile_proof"].items():
        for key in ("prior", "revised"):
            evidence = pair[key]
            file = (folder / evidence["file"]).resolve()
            expected = evidence.get("svg_sha256") if evidence.get("format") == "svg" else evidence["png_sha256"]
            if file.parent != folder or _seal(file.read_bytes()) != expected:
                raise ValueError("The review tile has changed for " + tag)
            if evidence.get("format") == "svg":
                continue
            if Image is None:
                raise ValueError("Pillow unavailable for raster tile review")
            with Image.open(file) as img:
                if _seal(img.tobytes()) != evidence["pixels_sha256"]:
                    raise ValueError("The decoded tile has changed for " + tag)
    return dict(fingerprint=index["fingerprint"], tiles=index["tile_proof"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Check the paired canvas views and 3x label tiles before transcription.")
    parser.add_argument("--bench", "--work", type=Path, default=Path("/app/work"))
    args = parser.parse_args()
    try:
        print(json.dumps(inspect_index(args.bench), indent=2))
    except (ValueError, KeyError, TypeError, OSError) as error:
        parser.error(str(error))
