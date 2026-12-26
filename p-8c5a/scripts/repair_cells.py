import sys; sys.dont_write_bytecode = True

import argparse
from decimal import Decimal, InvalidOperation, Inexact, localcontext
import math
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
import csv
from pathlib import Path

try:
    from repair_workspace import ensure, parse
except ImportError as exc:
    raise ImportError("Keep the table modules together") from exc
import json
import re


_MISSING = {"ND": "ND", "<LOD": "<LOD", "<LOQ": "<LOQ", ">ULOQ": ">ULOQ",
            "<LLOQ": "<LLOQ", "NA": "NA", "N/A": "NA"}
_EXPONENT = re.compile(r"\s*×\s*10\s*(?:\^([+\-−]?[0-9]+)|([⁺⁻]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+))$")
_POWERS = str.maketrans("⁺⁻⁰¹²³⁴⁵⁶⁷⁸⁹", "+-0123456789")
_SEPARATOR = re.compile(r"±|\+/-")
_PATTERNS = {
    mark: re.compile(r"[+-]?(?:[0-9]+(?:" + re.escape(mark) + r"[0-9]+)?|"
                     + re.escape(mark) + r"[0-9]+)(?:[eE][+-]?[0-9]+)?")
    for mark in (".", ",")
}


def _quantity(token, mark):
    # Only translate the exponent on a numeric token. Unit powers are significant.
    token = _EXPONENT.sub(lambda m: "e" + (m[1] or m[2].translate(_POWERS)), token)
    token = token.replace("−", "-")
    if not _PATTERNS[mark].fullmatch(token):
        raise ValueError("Unrecognized measurement, punctuation or unit")
    try:
        number = Decimal(token.replace(mark, "."))
    except InvalidOperation as exc:
        raise ValueError("Invalid decimal measurement") from exc
    # Bound fixed-point expansion, including zero with an extreme negative exponent.
    if (not number.is_finite() or number.adjusted() > 10000 or
            number.as_tuple().exponent < -10000):
        raise ValueError("Measurement exceeds the supported fixed-point range")
    return number


def _fixed(number):
    return format(number.copy_abs() if number.is_zero() else number, "f")


def _without_unit(token, unit, mark):
    token = token.strip()
    if not unit or not token.endswith(unit) or re.sub(r"^([<>])\s+", r"\1", token).upper() in _MISSING:
        return token
    # A unit such as '1' must never consume the last digit of a measurement.
    if _PATTERNS[mark].fullmatch(token.lstrip("<>").strip().replace("−", "-")):
        return token
    bare = token[:-len(unit)].rstrip()
    if not bare or (unit[0].isdigit() and not token[-len(unit) - 1].isspace()):
        raise ValueError("Expected a reading before its unit")
    return bare


def _matches_code(token, codes, mark):
    for code in codes:
        if token.casefold() == str(code).strip().casefold():
            return True
        try:
            if _quantity(token, mark) == _quantity(str(code).strip(), "." if not isinstance(code, str) else mark):
                return True
        except ValueError:
            continue
    return False


def parse_reading(text, *, decimal_mark=".", unit="", missing_codes=(), allow_zero_as_missing=False):
    """Classify one repaired assay cell, keeping missingness distinct from zero."""
    if not isinstance(text, str):
        raise ValueError("Provide the original cell as text")
    if decimal_mark not in (".", ","):
        raise ValueError("Specify a period or comma as the decimal mark")
    if (not isinstance(unit, str) or unit != unit.strip() or not unit.isprintable()
            or _SEPARATOR.search(unit)):
        raise ValueError("The declared unit must be a single unpadded label")
    record = dict(state="blank", value=None, uncertainty=None, limit=None, unit=unit, raw=text)
    stripped = text.strip()
    if not stripped:
        return record
    pieces = _SEPARATOR.split(stripped)
    if len(pieces) > 2:
        raise ValueError("More than one uncertainty separator")
    token = _without_unit(pieces[0], unit, decimal_mark)
    marker = re.sub(r"^([<>])\s+", r"\1", token).upper()
    if marker in _MISSING:
        record["state"] = _MISSING[marker]
    elif token.startswith(("<", ">")):
        threshold = _quantity(token[1:].strip(), decimal_mark)
        if threshold == -999:
            raise ValueError("The missing-value code cannot define a censoring threshold")
        record.update(state="below_limit" if token[0] == "<" else "above_limit", limit=_fixed(threshold))
    elif _matches_code(token, missing_codes, decimal_mark):
        try:
            number = _quantity(token, decimal_mark)
        except ValueError:
            number = None
        if number == 0 and allow_zero_as_missing is not True:
            record.update(state="measured", value=_fixed(number), zero_policy="protected")
        elif number == -999:
            record["state"] = "-999"
        else:
            record.update(state="sentinel", sentinel=token)
            if number == 0:
                record["zero_policy"] = "explicitly marked missing"
    else:
        number = _quantity(token, decimal_mark)
        if number == -999:
            record["state"] = "-999"
        else:
            record.update(state="measured", value=_fixed(number))
    if len(pieces) == 2:
        if record["state"] != "measured":
            raise ValueError("Uncertainty requires a measured value")
        amount = _quantity(_without_unit(pieces[1], unit, decimal_mark), decimal_mark)
        if amount < 0:
            raise ValueError("Uncertainty cannot be negative")
        record["uncertainty"] = _fixed(amount)
    return record


def fingerprint(reading):
    """Match values at exact numeric equality while retaining each censoring class."""
    def decimal_or_empty(field):
        value = reading[field]
        return None if value is None else Decimal(value)
    return (reading["state"], reading["unit"], decimal_or_empty("value"),
            decimal_or_empty("uncertainty"), decimal_or_empty("limit"),
            Decimal(reading["lower"]) if reading.get("lower") is not None else None,
            Decimal(reading["upper"]) if reading.get("upper") is not None else None,
            reading.get("sentinel"))



_INTERVAL = re.compile(r"^\[\s*(.+?)\s*;\s*(.+?)\s*\]$")


def _interval_values(token, mark):
    match = _INTERVAL.fullmatch(token)
    if match:
        return match.groups()
    if mark == "." and token.startswith("[") and token.endswith("]") and token.count(",") == 1:
        return tuple(piece.strip() for piece in token[1:-1].split(","))
    values = re.split(r"\s+(?:to|-)\s+|\s*[–…~]\s*|\s*\.\.\s*", token)
    return values if len(values) == 2 else None

# Base values satisfy base = scale * raw + offset. Prefixes are case sensitive.
_FAMILIES = {
    "area": {"m²": "1", "cm²": "0.0001", "mm²": "0.000001"},
    "inverse_area": {"m⁻²": "1", "cm⁻²": "10000", "mm⁻²": "1000000"},
    "power": {"mW": "0.001", "W": "1", "kW": "1000", "MW": "1000000"},
    "titer": {"μg/L": "0.000001", "µg/L": "0.000001", "mg/L": "0.001", "g/L": "1", "kg/L": "1000"},
    "volume": {"μL": "0.000001", "µL": "0.000001", "mL": "0.001", "L": "1"},
    "concentration": {"μM": "0.000001", "µM": "0.000001", "mM": "0.001", "M": "1"},
    "temperature": {"°C": "1", "K": "1", "°F": "1"},
}
_FACTORS = {label: (family, Decimal(factor), Decimal("273.15") if label == "°C" else Decimal(0))
            for family, units in _FAMILIES.items() for label, factor in units.items()}


def _convert(number, source, target, width=False):
    if source == target:
        return number
    if source not in _FACTORS or target not in _FACTORS or _FACTORS[source][0] != _FACTORS[target][0]:
        raise ValueError("Incompatible or unknown source and target units")
    _, scale, bias = _FACTORS[source]
    _, divisor, origin = _FACTORS[target]
    with localcontext() as ctx:
        ctx.prec = 64 + len(number.as_tuple().digits) + abs(number.as_tuple().exponent)
        ctx.traps[Inexact] = True
        if scale != divisor:
            return number.scaleb(scale.adjusted() - divisor.adjusted())
        if source == "°F":
            try:
                celsius = (number if width else number - 32) * 5 / 9
            except Inexact as exc:
                raise ValueError("Repeating unit conversion requires an explicit rounding policy") from exc
            return celsius if width or target == "°C" else celsius + Decimal("273.15")
        if target == "°F":
            degrees = number if width or source == "°C" else number - Decimal("273.15")
            return degrees * Decimal("1.8") if width else degrees * Decimal("1.8") + 32
        return number if width else number + (bias - origin)


def _input_unit(text, declared, target, explicit):
    if not target:
        return declared or ""
    wanted = declared or target
    if not isinstance(wanted, str) or not wanted.strip() or wanted != wanted.strip():
        raise ValueError("Invalid source unit")
    found = set()
    for segment in _SEPARATOR.split(text):
        segment = segment.strip()
        if re.sub(r"^([<>])\s+", r"\1", segment).upper() in _MISSING:
            continue
        for unit in sorted(set(_FACTORS) | {wanted}, key=len, reverse=True):
            if segment.endswith(unit) and segment[:-len(unit)].strip():
                found.add(unit)
                break
    if len(found) > 1 or (explicit and found and wanted not in found):
        raise ValueError("Cell suffix conflicts with the declared source unit")
    return next(iter(found), wanted)


def converted_reading(text, *, decimal_mark=".", unit="", source_unit=None, convert_units=False,
                      missing_codes=(), allow_zero_as_missing=False, limits=None):
    """Confirm exact source units and transform limits, intervals and uncertainty separately."""
    if not isinstance(text, str) or not isinstance(unit, str) or decimal_mark not in (".", ","):
        raise ValueError("Require the original text and a target unit label")
    if source_unit is not None and (not unit or not isinstance(source_unit, str) or not source_unit.strip()):
        raise ValueError("A source unit requires a target")
    token = text.strip()
    incoming = (_input_unit(token, source_unit, unit, source_unit is not None)
                if source_unit is not None or convert_units else unit)
    _convert(Decimal(0), incoming, unit, width=True)
    rest = _without_unit(token, incoming, decimal_mark)
    endpoints = _interval_values(rest, decimal_mark)
    if endpoints:
        low, high = (_quantity(t, decimal_mark) for t in endpoints)
        if low > high or -999 in (low, high):
            raise ValueError("Invalid interval endpoints")
        reading = dict(state="interval", value=None, uncertainty=None, limit=None, raw=text, unit=unit,
                       lower=_fixed(_convert(low, incoming, unit)), upper=_fixed(_convert(high, incoming, unit)))
    else:
        reading = parse_reading(text, decimal_mark=decimal_mark, unit=incoming,
                                missing_codes=missing_codes, allow_zero_as_missing=allow_zero_as_missing)
        state = reading["state"]
        if state.startswith(("<", ">")) and limits:
            threshold = limits.get(state, limits.get(state[1:]))
            if threshold is not None:
                number = _quantity(str(threshold).strip(), ".")
                if number == -999:
                    raise ValueError("Sentinel cannot define a threshold")
                reading["limit"] = _fixed(number)
        for field in ("value", "uncertainty", "limit"):
            if reading[field] is not None:
                original = Decimal(reading[field])
                reading[field] = _fixed(_convert(original, incoming, unit, width=field == "uncertainty"))
    reading.update(source_unit=incoming, unit=unit)
    reading.setdefault("lower", None)
    reading.setdefault("upper", None)
    state = reading["state"]
    direction = ("<" if state == "below_limit" or state.startswith("<") else
                 ">" if state == "above_limit" or state.startswith(">") else None)
    category = ("censored" if direction else "not_detected" if state == "ND" else
                "invalid_sentinel" if state in ("-999", "NA", "sentinel") else state)
    reading.update(quality_state=category, censor_direction=direction, value_bound=reading["limit"],
                   lower_bound=reading["limit"] if direction == ">" else reading["lower"],
                   upper_bound=reading["limit"] if direction == "<" else reading["upper"])
    return reading


def read_cell(spec, fields, name, column):
    binding = {}
    if "measurements" in spec:
        binding = spec["measurements"][column]
        unit = binding.get("unit", "")
        source = binding.get("source_unit")
    else:
        unit = spec.get("units", {}).get(name, "")
        source = spec.get("source_units", {}).get(name)
    if "unit_column" in spec:
        hint = fields.get(spec["unit_column"], "").strip()
        if hint:
            if source is not None and source != hint:
                raise ValueError("Row unit conflicts with the column mapping")
            source = hint
    limits = binding.get("limits", spec.get("limits", {}))
    if isinstance(limits.get(name), dict):
        limits = limits[name]
    reading = converted_reading(
        fields[column], decimal_mark=spec.get("decimal_mark", "."), unit=unit, source_unit=source,
        convert_units=binding.get("convert_units", spec.get("convert_units")) is True,
        missing_codes=binding.get("missing_codes", spec.get("missing_codes", ())),
        allow_zero_as_missing=binding.get("allow_zero_as_missing", spec.get("allow_zero_as_missing")) is True,
        limits=limits)
    bounds = binding.get("range", spec.get("ranges", {}).get(name))
    if bounds is not None and reading["value"] is not None:
        low, high = bounds
        value = Decimal(reading["value"])
        if ((low is not None and value < Decimal(str(low))) or
                (high is not None and value > Decimal(str(high)))):
            reading["range_flag"] = "out_of_bounds"
    return reading


INK = "#18374C"
TEAL = "#007865"
OCHRE = "#A85412"
NS = "{http://www.w3.org/2000/svg}"


def strips(counts, disposition):
    bands = [("Measured", counts.get("measured", 0), TEAL)]
    for label in ("ND", "<LOD", "<LOQ", "NA", "-999", "blank", "below_limit"):
        bands.append((label.replace("below_limit", "Below limit"), counts.get(label, 0), "#316C97"))
    if "interval" in counts:
        bands.append(("Interval", counts["interval"], "#316C97"))
    for label in EXTRA_STATES:
        if counts.get(label):
            bands.append((label.replace("above_limit", "Above limit"), counts[label], "#316C97"))
    bands += [("Quarantined", disposition["quarantine"], OCHRE),
              ("Duplicate copies", disposition["duplicates"], "#697888")]
    return bands


def build(bands, width):
    height = 158 + len(bands) * 38
    node = ET.Element("svg", xmlns=NS[1:-1], width=str(width), height=str(height),
                      viewBox=f"0 0 {width} {height}")
    ET.SubElement(node, "title").text = "Source measurements by disposition"
    ET.SubElement(node, "rect", x="0", y="0", width=str(width), height=str(height), fill="white")

    def text(x, y, value, size, weight="400", align="start"):
        style = {"x": str(x), "y": str(y), "font-family": "DejaVu Sans, sans-serif",
                 "font-size": str(size), "font-weight": weight, "text-anchor": align, "fill": INK}
        ET.SubElement(node, "text", style).text = str(value)

    text(28, 42, "Measurement disposition", 24, "700")
    text(28, 72, "Each mapped cell appears in exactly one row.", 14)
    text(28, 110, "Reading state", 14, "700")
    text(width - 30, 110, "Cells", 14, "700", "end")
    maximum = max(1, max(n for _, n, _ in bands))
    for index, (label, count, color) in enumerate(bands):
        y = 125 + index * 38
        if index == len(bands) - 2:
            ET.SubElement(node, "line", x1="28", x2=str(width - 30), y1=str(y - 6),
                          y2=str(y - 6), stroke="#BCCBD4")
        text(28, y + 19, label, 15)
        scale = width - (330 if width == 700 else 415)
        length = scale * count / maximum
        ET.SubElement(node, "rect", id=f"count-{index}", x="225", y=str(y + 4), height="18",
                      width=format(length, ".10g"), fill=color)
        text(width - 30, y + 19, count, 15, "700", "end")
    return ET.tostring(node, encoding="utf-8", xml_declaration=True)


def proof_pixels(svg, width):
    """Check saved-vector ink when the optional rasterizer and Pillow are available."""
    try:
        import resvg_py
        from PIL import Image, ImageChops
    except ImportError:
        return {"method": "geometry", "reason": "Optional SVG rasterizer or Pillow unavailable"}
    import io
    try:
        picture = resvg_py.svg_to_bytes(svg_string=svg.decode("utf-8"), width=width * 2, dpi=144)
        with Image.open(io.BytesIO(picture)) as image:
            rgb = image.convert("RGB")
            delta = ImageChops.difference(rgb, Image.new("RGB", rgb.size, "white"))
            extent = delta.getbbox()
            safe = bool(extent and min(extent[0], extent[1], rgb.width - extent[2], rgb.height - extent[3]) > 2)
            return dict(method="raster", size=list(rgb.size), ink_box=list(extent) if extent else None, safe=safe)
    except (ValueError, OSError, RuntimeError, TypeError):
        return {"method": "geometry", "reason": "Cannot rasterize this SVG in the current runtime"}


def inspect(svg, bands):
    root = ET.fromstring(svg)
    width, height = int(root.get("width")), int(root.get("height"))
    issues, bounds = [], []
    labels = list(root.iter(NS + "text"))
    if len(labels) != 4 + 2 * len(bands):
        raise ValueError("Disposition figure lost labels")
    for label in labels:
        x, y = int(label.get("x")), int(label.get("y"))
        size = int(label.get("font-size"))
        span = math.ceil(len(label.text) * size * 0.76)
        left = x - span if label.get("text-anchor") == "end" else x
        right = left + span
        top, bottom = y - size, y + size * 0.25
        if min(left, top, width - right, height - bottom) < 6:
            issues.append("Label outside frame: " + label.text)
        for l, t, r, b in bounds:
            if left < r and right > l and top < b and bottom > t:
                issues.append("Label collision: " + label.text)
        bounds.append((left, top, right, bottom))
    maximum = max(1, max(value for _, value, _ in bands))
    lengths = []
    for i, (name, value, color) in enumerate(bands):
        rect = root.find(f".//{NS}rect[@id='count-{i}']")
        if rect is None or labels[4 + 2 * i].text != name or labels[5 + 2 * i].text != str(value):
            raise ValueError("Disposition chart and ledger disagree")
        x, y, length = (float(rect.get(k)) for k in ("x", "y", "width"))
        scale = width - (330 if width == 700 else 415)
        if (x != 225 or y != 129 + 38 * i or rect.get("fill") != color or
                not math.isclose(length, scale * value / maximum, rel_tol=1e-8)):
            raise ValueError("Disposition bar geometry differs from the counts")
        if bounds[4 + 2 * i][2] > x - 4 or x + length > bounds[5 + 2 * i][0] - 4:
            issues.append("Bar touches a label: " + name)
        lengths.append(length)
    raster = proof_pixels(svg, width)
    if raster.get("safe") is False:
        issues.append("Rendered ink is missing or meets the canvas edge")
    return dict(width=width, height=height, labels=len(bounds), lengths=lengths, issues=issues, raster=raster,
                method="Saved SVG coordinates and conservative text-width estimates")


def render(path, bands):
    attempts, chosen, selected = [], 0, None
    for width in (700, 920):
        raw = build(bands, width)
        attempt = inspect(raw, bands)
        if not attempts or len(attempt["issues"]) < len(attempts[chosen]["issues"]):
            selected, chosen = raw, len(attempts)
        attempts.append(attempt)
        if not attempt["issues"]:
            break
    path.write_bytes(selected)
    if inspect(path.read_bytes(), bands) != attempts[chosen]:
        raise ValueError("Published chart bounds changed")
    return dict(attempts=attempts, chosen=chosen, issues=attempts[chosen]["issues"])


FIELDS = ("source", "source_row", "row", "column", "batch", "id", "analyte", "state",
          "value", "unit", "uncertainty", "limit", "raw", "lower", "upper", "source_unit",
          "quality_state", "censor_direction", "value_bound", "lower_bound", "upper_bound",
          "date", "range_flag", "zero_policy")
STATES = ("measured", "ND", "<LOD", "<LOQ", "NA", "-999", "blank", "below_limit")
EXTRA_STATES = ("above_limit", ">ULOQ", "<LLOQ", "sentinel")


def decimal_totals(records):
    """Align the exact coefficients before adding, without ambient Decimal rounding."""
    totals = {}
    for record in records:
        if record["state"] != "measured":
            continue
        key = record["batch"], record["analyte"], record["unit"]
        original = Decimal(record["value"])
        sign, digits, exponent = original.as_tuple()
        coefficient = 0
        for digit in digits:
            coefficient = coefficient * 10 + digit
        if sign:
            coefficient = -coefficient
        count, previous, old_power = totals.get(key, (0, 0, exponent))
        power = min(exponent, old_power)
        total = previous * 10 ** (old_power - power) + coefficient * 10 ** (exponent - power)
        totals[key] = count + 1, total, power
    result = []
    for (batch, analyte, unit), (count, value, power) in sorted(totals.items()):
        digits = Decimal(value).as_tuple()
        exact = Decimal((digits.sign, digits.digits, power))
        result.append(dict(batch=batch, analyte=analyte, unit=unit, count=count, checksum=format(exact, "f")))
    return result


def _coordinates(sheet, spec, layout):
    channels = [spec["value"]] if layout == "long" else list(spec["measurements"])
    return {(i, column) for i in range(1, len(sheet["rows"]) + 1) for column in channels}


def reconcile(sheet, spec, partition):
    layout = partition["layout"]
    if layout == "aggregate":
        ensure(not any(partition[k] for k in ("accepted", "duplicates", "quarantine", "observations")),
               "Aggregate records cannot become individual measurements")
        return {"layout": layout, "source_rows": len(sheet["rows"]), "expanded": False}
    available = _coordinates(sheet, spec, layout)
    observed = set()
    retained = {}
    conflicts = defaultdict(list)
    for bucket in ("accepted", "duplicates", "quarantine"):
        for record in partition[bucket]:
            ordinal, column = point = record["row"], record["column"]
            ensure(point in available and point not in observed, "Repeated or unexpected source position")
            observed.add(point)
            fields = dict(zip(sheet["headers"], sheet["rows"][ordinal - 1]))
            ensure(fields.get(column) == record["raw"], "Source cell does not match the ledger")
            key = (record["batch"], record["id"], record["analyte"])
            if layout == "long":
                name = fields.get(spec["analyte"], "").strip()
                unit = spec.get("units", {}).get(name, "")
            else:
                name = spec["measurements"][column]["name"]
                unit = spec["measurements"][column].get("unit", "")
            expected_key = (fields.get(spec["batch"], "").strip(), fields.get(spec["id"], "").strip(), name)
            ensure(key == expected_key, "A batch, identifier or analyte changed")
            if bucket == "quarantine":
                ensure(record.get("reason"), "Unexplained quarantine")
                if record["reason"] == "key_conflict":
                    conflicts[key].append(point)
                continue
            reading = read_cell(spec, fields, name, column)
            ensure(all(record[field] == value for field, value in reading.items()),
                   "Value, precision, uncertainty or missingness changed")
            if bucket == "accepted":
                ensure(key not in retained, "Repeated composite key in clean data")
                retained[key] = record
            else:
                peer = retained.get(key)
                ensure(peer is not None and record["kept_row"] == peer["row"]
                       and record["kept_column"] == peer["column"]
                       and (fingerprint(peer) == fingerprint(record) or
                            (spec.get("duplicate_strategy") in ("richest", "priority")
                             and record["reason"] == spec["duplicate_strategy"])), "Unverified duplicate")
    ensure(available == observed and partition["observations"] == len(available),
           "Source and output cell counts do not balance")
    ensure(all(key not in retained and len(points) >= 2 for key, points in conflicts.items()),
           "A conflicting key leaked into the accepted table")
    kept = partition["accepted"]
    counts = Counter(record["state"] for record in kept)
    ensure(not set(counts) - set(STATES) - set(EXTRA_STATES) - {"interval"}, "Unrecognized missingness class")
    values = [r["value"] for r in kept if r["state"] == "measured"]
    return dict(layout=layout, source_rows=len(sheet["rows"]), source_cells=len(available),
                disposition={key: len(partition[key]) for key in ("accepted", "quarantine", "duplicates")},
                conflict_keys=len(conflicts), states={key: counts[key] for key in (*STATES, "interval", *EXTRA_STATES)
                                                      if key in STATES or counts[key]},
                quality_states=dict(Counter(r["quality_state"] for r in kept)),
                measured_zeros=sum(Decimal(v) == 0 for v in values),
                split_uncertainties=sum(r.get("uncertainty") is not None for r in kept),
                decimal_checksums=decimal_totals(kept))


def read_csv(path):
    with path.open("r", encoding="utf-8", newline="") as stream:
        return list(csv.reader(stream, strict=True))


def check_release(folder, sheet, spec, partition):
    ledger = reconcile(sheet, spec, partition)
    ensure(parse(folder / "balance.json") == ledger, "The saved balance changed")
    if partition["layout"] == "aggregate":
        ensure(read_csv(folder / "summary.csv") == [sheet["headers"]] + sheet["rows"],
               "Summary rows differ from the source")
        ensure(not (folder / "cleaned.csv").exists(), "Unexpected population expansion")
        return ledger
    expected = [list(FIELDS)] + [
        [str(r[k]) if r.get(k) is not None else "" for k in FIELDS] for r in partition["accepted"]]
    ensure(read_csv(folder / "cleaned.csv") == expected, "Saved CSV changed a reading or identifier")
    for bucket in ("accepted", "duplicates", "quarantine"):
        ensure(parse(folder / (bucket + ".json")) == partition[bucket], "Changed " + bucket + " ledger")
    geometry = parse(folder / "geometry.json")
    saved = inspect((folder / "disposition.svg").read_bytes(),
                    strips(ledger["states"], ledger["disposition"]))
    ensure(saved == geometry["attempts"][geometry["chosen"]] and geometry["issues"] == saved["issues"],
           "Visual QA no longer matches the saved chart")
    return ledger


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Audit saved checksums, inspect SVG counts or classify a reading.")
    parser.add_argument("accepted", type=Path, nargs="?")
    parser.add_argument("--cell")
    parser.add_argument("--unit", default="")
    parser.add_argument("--source-unit")
    parser.add_argument("--decimal-mark", choices=(".", ","), default=".")
    parser.add_argument("--chart", type=Path)
    args = parser.parse_args()
    try:
        if sum(k is not None for k in (args.accepted, args.cell, args.chart)) != 1:
            raise ValueError("Specify one accepted file, one cell or one chart directory")
        if args.chart:
            directory = args.chart
            ledger = parse(directory / "balance.json")
            result = inspect((directory / "disposition.svg").read_bytes(),
                             strips(ledger["states"], ledger["disposition"]))
        elif args.cell is not None:
            result = converted_reading(args.cell, decimal_mark=args.decimal_mark, unit=args.unit,
                                       source_unit=args.source_unit)
        else:
            result = decimal_totals(parse(args.accepted))
    except (ValueError, OSError, KeyError, TypeError, ET.ParseError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))
    sys.exit(0)
