import sys; sys.dont_write_bytecode = True

import argparse
import colorsys
import math
from decimal import Decimal, InvalidOperation
from fractions import Fraction
import json
import re


# CSS named colours, including the official aliases, as sRGB triplets.
KEYWORDS = """
aliceblue f0f8ff antiquewhite faebd7 aqua 00ffff aquamarine 7fffd4 azure f0ffff
beige f5f5dc bisque ffe4c4 black 000000 blanchedalmond ffebcd blue 0000ff blueviolet 8a2be2
brown a52a2a burlywood deb887 cadetblue 5f9ea0 chartreuse 7fff00 chocolate d2691e
coral ff7f50 cornflowerblue 6495ed cornsilk fff8dc crimson dc143c cyan 00ffff
darkblue 00008b darkcyan 008b8b darkgoldenrod b8860b darkgray a9a9a9 darkgreen 006400
darkgrey a9a9a9 darkkhaki bdb76b darkmagenta 8b008b darkolivegreen 556b2f darkorange ff8c00
darkorchid 9932cc darkred 8b0000 darksalmon e9967a darkseagreen 8fbc8f darkslateblue 483d8b
darkslategray 2f4f4f darkslategrey 2f4f4f darkturquoise 00ced1 darkviolet 9400d3
deeppink ff1493 deepskyblue 00bfff dimgray 696969 dimgrey 696969 dodgerblue 1e90ff
firebrick b22222 floralwhite fffaf0 forestgreen 228b22 fuchsia ff00ff gainsboro dcdcdc
ghostwhite f8f8ff gold ffd700 goldenrod daa520 gray 808080 green 008000 greenyellow adff2f
grey 808080 honeydew f0fff0 hotpink ff69b4 indianred cd5c5c indigo 4b0082 ivory fffff0
khaki f0e68c lavender e6e6fa lavenderblush fff0f5 lawngreen 7cfc00 lemonchiffon fffacd
lightblue add8e6 lightcoral f08080 lightcyan e0ffff lightgoldenrodyellow fafad2
lightgray d3d3d3 lightgreen 90ee90 lightgrey d3d3d3 lightpink ffb6c1 lightsalmon ffa07a
lightseagreen 20b2aa lightskyblue 87cefa lightslategray 778899 lightslategrey 778899
lightsteelblue b0c4de lightyellow ffffe0 lime 00ff00 limegreen 32cd32 linen faf0e6
magenta ff00ff maroon 800000 mediumaquamarine 66cdaa mediumblue 0000cd mediumorchid ba55d3
mediumpurple 9370db mediumseagreen 3cb371 mediumslateblue 7b68ee mediumspringgreen 00fa9a
mediumturquoise 48d1cc mediumvioletred c71585 midnightblue 191970 mintcream f5fffa
mistyrose ffe4e1 moccasin ffe4b5 navajowhite ffdead navy 000080 oldlace fdf5e6
olive 808000 olivedrab 6b8e23 orange ffa500 orangered ff4500 orchid da70d6 palegoldenrod eee8aa
palegreen 98fb98 paleturquoise afeeee palevioletred db7093 papayawhip ffefd5 peachpuff ffdab9
peru cd853f pink ffc0cb plum dda0dd powderblue b0e0e6 purple 800080 rebeccapurple 663399
red ff0000 rosybrown bc8f8f royalblue 4169e1 saddlebrown 8b4513 salmon fa8072 sandybrown f4a460
seagreen 2e8b57 seashell fff5ee sienna a0522d silver c0c0c0 skyblue 87ceeb slateblue 6a5acd
slategray 708090 slategrey 708090 snow fffafa springgreen 00ff7f steelblue 4682b4
tan d2b48c teal 008080 thistle d8bfd8 tomato ff6347 turquoise 40e0d0 violet ee82ee
wheat f5deb3 white ffffff whitesmoke f5f5f5 yellow ffff00 yellowgreen 9acd32
""".split()
CSS = dict(zip(KEYWORDS[::2], KEYWORDS[1::2]))


def scalar(value):
    text = str(value).strip()
    if not re.fullmatch(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?%?", text):
        raise ValueError("Invalid opacity or RGB channel")
    try:
        number = Decimal(text.rstrip("%"))
    except InvalidOperation as exc:
        raise ValueError("Invalid numeric channel") from exc
    if not number.is_finite() or abs(number.as_tuple().exponent) > 100 or len(text) > 128:
        raise ValueError("Unsupported numeric range")
    return Fraction(number) / (100 if text.endswith("%") else 1)


def opacity(value):
    return min(Fraction(1), max(Fraction(0), scalar(value)))


def channel(text):
    number = scalar(text) * (255 if text.endswith("%") else 1)
    return max(0, min(255, int(number + Fraction(1, 2))))


def parse_color(value):
    if not isinstance(value, str):
        raise ValueError("A colour must be a CSS string")
    token = value.strip().lower()
    if token == "transparent":
        return "#000000", Fraction(0)
    if token in CSS:
        return "#" + CSS[token], Fraction(1)
    if re.fullmatch(r"#[0-9a-f]{3,4}|#[0-9a-f]{6}(?:[0-9a-f]{2})?", token):
        digits = token[1:]
        if len(digits) < 5:
            digits = "".join(ch * 2 for ch in digits)
        return "#" + digits[:6], Fraction(int(digits[6:] or "ff", 16), 255)
    hsl = re.fullmatch(r"hsla?\(([^()]+)\)", token)
    if hsl:
        values = re.split(r"[\s,/]+", hsl[1].strip())
        if len(values) not in (3, 4) or not all(x.endswith("%") for x in values[1:3]):
            raise ValueError("Use a hue and percentage saturation and lightness")
        hue = re.fullmatch(r"([+\-.\de]+)(deg|turn|grad|rad)?", values[0])
        if not hue:
            raise ValueError("Invalid hue")
        unit = {"turn": 1, "grad": 400, "rad": 2 * math.pi}.get(hue[2], 360)
        rgb = colorsys.hls_to_rgb(float(scalar(hue[1])) / unit % 1,
                                   float(opacity(values[2])), float(opacity(values[1])))
        # Guard half-channel ties against floating-point hue conversion noise.
        return "#" + "".join(f"{int(c*255 + 0.5 + 1e-12):02x}" for c in rgb), opacity(values[3] if len(values) == 4 else 1)
    rgb = re.fullmatch(r"rgba?\(([^()]+)\)", token)
    if not rgb:
        raise ValueError("Unsupported CSS colour " + value)
    if "," in rgb[1]:
        parts = [x.strip() for x in rgb[1].split(",")]
    else:
        channels, slash, alpha = rgb[1].partition("/")
        parts = channels.split()
        if len(parts) != 3:
            raise ValueError("Use exactly three RGB components")
        if slash:
            parts.append(alpha.strip())
    if len(parts) not in (3, 4):
        raise ValueError("Expected RGB and optional opacity")
    return "#" + "".join(f"{channel(c):02x}" for c in parts[:3]), opacity(parts[3] if len(parts) == 4 else 1)


def swatch(value):
    color, alpha = parse_color(value)
    if alpha != 1:
        raise ValueError("Use opaque palette colours and preserve transparency on the artwork")
    return color


def css_number(fraction):
    return format(Decimal(fraction.numerator) / Decimal(fraction.denominator), "f")


def composite(foreground, background, alpha):
    """Return sRGB over an opaque background, rounding once after opacity composition."""
    first = bytes.fromhex(swatch(foreground)[1:])
    second = bytes.fromhex(swatch(background)[1:])
    return "#" + "".join(f"{int(x * alpha + y * (1 - alpha) + Fraction(1, 2)):02x}"
                         for x, y in zip(first, second))


if __name__ == "__main__":
    command = argparse.ArgumentParser(description="Resolve a CSS colour and its alpha over a solid background.")
    command.add_argument("ink")
    command.add_argument("--paper", default="white")
    command.add_argument("--opacity", action="append", default=[])
    args = command.parse_args()
    try:
        paint, alpha = parse_color(args.ink)
        for factor in args.opacity:
            alpha *= opacity(factor)
        print(json.dumps({"ink": paint, "alpha": css_number(alpha),
                          "over_paper": composite(paint, args.paper, alpha)}))
    except ValueError as exc:
        command.error(str(exc))
