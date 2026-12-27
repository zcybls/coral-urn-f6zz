import sys; sys.dont_write_bytecode = True

import argparse
from decimal import Decimal, InvalidOperation, Inexact, localcontext
from fractions import Fraction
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
_EXTENDED_ND = {"N.D.": "ND", "NOT DETECTED": "ND", "UNDETECTED": "ND", "TRACE": "ND",
                "BDL": "<LOD", "BLQ": "<LOQ"}
_EXTENDED_SENTINELS = {"NR", "NOT REPORTED", "NULL", "NONE", "NAN", "-", "--", "—"}
_EXTENDED_LIMIT_LABELS = {"LOD", "LOQ", "LLOQ", "ULOQ", "DL", "MDL", "RL", "MQL", "ULOD"}
_EXPONENT = re.compile(r"\s*[×x·*]\s*10\s*(?:\^([+\-−]?[0-9]+)|([⁺⁻]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+))$")
_POWERS = str.maketrans("⁺⁻⁰¹²³⁴⁵⁶⁷⁸⁹", "+-0123456789")
_SEPARATOR = re.compile(r"±|\+/-")
_THOUSANDS = re.compile(r"^[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?(?:[eE][+-]?\d+)?$")
_PATTERNS = {
    mark: re.compile(r"[+-]?(?:[0-9]+(?:" + re.escape(mark) + r"[0-9]+)?|"
                     + re.escape(mark) + r"[0-9]+)(?:[eE][+-]?[0-9]+)?")
    for mark in (".", ",")
}
_DIMENSIONLESS_LABELS = {"", "1", "pH", "OD600", "count", "ratio", "unitless", "dimensionless", "index"}


class UnitConflictError(ValueError):
    """Raised when an inline unit disagrees with the unit column or mapping."""

    def __init__(self, message, *, inline_unit="", declared_unit="", raw=""):
        super().__init__(message)
        self.inline_unit = inline_unit
        self.declared_unit = declared_unit
        self.raw = raw


def _quantity(token, mark, *, allow_thousands_sep=False):
    # Only translate the exponent on a numeric token. Unit powers are significant.
    token = _EXPONENT.sub(lambda m: "e" + (m[1] or m[2].translate(_POWERS)), token)
    token = token.replace("−", "-")
    if allow_thousands_sep and mark == "." and _THOUSANDS.fullmatch(token):
        token = token.replace(",", "")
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


def _without_unit(token, unit, mark, *, allow_thousands_sep=False):
    token = token.strip()
    if not unit or not token.endswith(unit) or re.sub(r"^([<>]=?|[≤≥])\s+", r"\1", token).upper() in _MISSING:
        return token
    stripped_cmp = re.sub(r"^(?:<=|>=|[<>≤≥])\s*", "", token).replace("−", "-")
    if _PATTERNS[mark].fullmatch(stripped_cmp) or (allow_thousands_sep and mark == "." and _THOUSANDS.fullmatch(stripped_cmp)):
        return token
    bare = token[:-len(unit)].rstrip()
    if not bare or (unit[0].isdigit() and not token[-len(unit) - 1].isspace()):
        raise ValueError("Expected a reading before its unit")
    return bare


def _matches_code(token, codes, mark, *, allow_thousands_sep=False):
    for code in codes:
        if token.casefold() == str(code).strip().casefold():
            return True
        try:
            if _quantity(token, mark, allow_thousands_sep=allow_thousands_sep) == _quantity(
                    str(code).strip(), "." if not isinstance(code, str) else mark):
                return True
        except ValueError:
            continue
    return False


def _norm_operator(op):
    return {"<": "<", ">": ">", "<=": "≤", ">=": "≥", "≤": "≤", "≥": "≥"}[op]


def _flip_operator(op):
    return {"<": ">", ">": "<", "≤": "≥", "≥": "≤"}[op]


def parse_reading(text, *, decimal_mark=".", unit="", missing_codes=(), allow_zero_as_missing=False,
                  allow_extended_comparators=False, allow_thousands_sep=False, extended_missing=False):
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
    token = _without_unit(pieces[0], unit, decimal_mark, allow_thousands_sep=allow_thousands_sep)
    marker = re.sub(r"^([<>])\s+", r"\1", token).upper()

    if marker in _MISSING:
        record["state"] = _MISSING[marker]
    elif extended_missing and token.upper() in _EXTENDED_ND:
        record["state"] = _EXTENDED_ND[token.upper()]
    elif extended_missing and token.upper() in _EXTENDED_SENTINELS and not _matches_code(token, missing_codes, decimal_mark):
        record.update(state="sentinel", sentinel=token)
    elif allow_extended_comparators and re.match(r"^(?:<=|>=|[<>≤≥])\s*", token):
        m_cmp = re.match(r"^(<=|>=|[<>≤≥])\s*(.+)$", token)
        if not m_cmp:
            raise ValueError("Missing threshold after comparison operator")
        op_norm = _norm_operator(m_cmp[1])
        rest = m_cmp[2].strip()
        sym = re.fullmatch(r"([A-Za-z]+)(?:\s*[:=]\s*(.+))?", rest)
        if sym and sym[1].upper() in _EXTENDED_LIMIT_LABELS:
            lbl = sym[1].upper()
            dir_ch = "<" if op_norm in ("<", "≤") else ">"
            record["state"] = dir_ch + lbl
            record["censor_operator"] = op_norm
            if sym[2] is not None:
                threshold = _quantity(sym[2].strip(), decimal_mark, allow_thousands_sep=allow_thousands_sep)
                if threshold == -999:
                    raise ValueError("The missing-value code cannot define a censoring threshold")
                record["limit"] = _fixed(threshold)
        else:
            threshold = _quantity(rest, decimal_mark, allow_thousands_sep=allow_thousands_sep)
            if threshold == -999:
                raise ValueError("The missing-value code cannot define a censoring threshold")
            record.update(state="below_limit" if op_norm in ("<", "≤") else "above_limit",
                          limit=_fixed(threshold), censor_operator=op_norm)
    elif token.startswith(("<", ">")):
        threshold = _quantity(token[1:].strip(), decimal_mark, allow_thousands_sep=allow_thousands_sep)
        if threshold == -999:
            raise ValueError("The missing-value code cannot define a censoring threshold")
        record.update(state="below_limit" if token[0] == "<" else "above_limit", limit=_fixed(threshold))
    elif _matches_code(token, missing_codes, decimal_mark, allow_thousands_sep=allow_thousands_sep):
        try:
            number = _quantity(token, decimal_mark, allow_thousands_sep=allow_thousands_sep)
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
        number = _quantity(token, decimal_mark, allow_thousands_sep=allow_thousands_sep)
        if number == -999:
            record["state"] = "-999"
        else:
            record.update(state="measured", value=_fixed(number))

    if len(pieces) == 2:
        if record["state"] != "measured":
            raise ValueError("Uncertainty requires a measured value")
        amount = _quantity(_without_unit(pieces[1], unit, decimal_mark, allow_thousands_sep=allow_thousands_sep),
                           decimal_mark, allow_thousands_sep=allow_thousands_sep)
        if amount < 0:
            raise ValueError("Uncertainty cannot be negative")
        record["uncertainty"] = _fixed(amount)
    return record


def _exact_fraction_or_none(value):
    if value is None or value == "":
        return None
    if isinstance(value, str) and "/" in value:
        num, den = value.split("/", 1)
        return Fraction(int(num), int(den))
    return Fraction(Decimal(str(value)))


def fingerprint(reading):
    """Match values at exact unrounded equality while retaining each censoring class and operator."""
    ev = reading.get("exact_value") if reading.get("exact_value") is not None else reading.get("value")
    eu = reading.get("exact_uncertainty") if reading.get("exact_uncertainty") is not None else reading.get("uncertainty")
    eb = reading.get("exact_bound") if reading.get("exact_bound") is not None else reading.get("limit")
    el = reading.get("exact_lower") if reading.get("exact_lower") is not None else reading.get("lower")
    eh = reading.get("exact_upper") if reading.get("exact_upper") is not None else reading.get("upper")
    op = reading.get("censor_operator")
    if op is None:
        st = reading.get("state", "")
        if st == "below_limit" or st.startswith("<"):
            op = "<"
        elif st == "above_limit" or st.startswith(">"):
            op = ">"
    return (
        reading["state"],
        _canonical_unit(reading["unit"]) if reading.get("unit") else reading.get("unit", ""),
        op,
        _exact_fraction_or_none(ev),
        _exact_fraction_or_none(eu),
        _exact_fraction_or_none(eb),
        _exact_fraction_or_none(el),
        _exact_fraction_or_none(eh),
        reading.get("sentinel"),
    )


_INTERVAL = re.compile(r"^\[\s*(.+?)\s*;\s*(.+?)\s*\]$")


_BRACKET_THOUSANDS = re.compile(
    r"^\[\s*([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*,\s*"
    r"([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*\]$"
)


_NO_SPACE_HYPHEN_DOT = re.compile(
    r"^([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?)"
    r"-(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)$"
)
_NO_SPACE_HYPHEN_COMMA = re.compile(
    r"^([+-]?\d+(?:,\d+)?(?:[eE][+-]?\d+)?)"
    r"-(\d+(?:,\d+)?(?:[eE][+-]?\d+)?)$"
)


def _interval_values(token, mark):
    match = _INTERVAL.fullmatch(token)
    if match:
        return match.groups()
    if mark == "." and token.startswith("[") and token.endswith("]"):
        if token.count(",") == 1:
            return tuple(piece.strip() for piece in token[1:-1].split(","))
        m_th = _BRACKET_THOUSANDS.fullmatch(token)
        if m_th:
            return m_th.groups()
    values = re.split(r"\s+(?:to|-)\s+|\s*[–—…~～至]\s*|\s*\.\.\s*", token)
    if len(values) == 2:
        return values
    # No-space numeric hyphen range (e.g. "10-20", "0.5-1.2", "1,000-2,000"); never ISO dates or negatives.
    if not token.startswith("[") and "±" not in token and "+/-" not in token:
        pat = _NO_SPACE_HYPHEN_DOT if mark == "." else _NO_SPACE_HYPHEN_COMMA
        m_ns = pat.fullmatch(token)
        if m_ns and not re.search(r"[eE]$", m_ns.group(1)):
            return (m_ns.group(1), m_ns.group(2))
    return None


# Canonical linear unit registry: canonical_symbol -> (dimension_family, Fraction scale in family base).
# Case-sensitive prefixes: mW != MW, mw is rejected.
_LINEAR_FAMILIES = {
    "power": {
        "nW": Fraction(1, 10**9), "uW": Fraction(1, 10**6), "mW": Fraction(1, 1000),
        "W": Fraction(1), "kW": Fraction(1000), "MW": Fraction(10**6), "GW": Fraction(10**9),
    },
    "mass": {
        "pg": Fraction(1, 10**12), "ng": Fraction(1, 10**9), "ug": Fraction(1, 10**6),
        "mg": Fraction(1, 1000), "g": Fraction(1), "kg": Fraction(1000),
    },
    "volume": {
        "nL": Fraction(1, 10**9), "uL": Fraction(1, 10**6), "mm³": Fraction(1, 10**6),
        "mL": Fraction(1, 1000), "cm³": Fraction(1, 1000), "cL": Fraction(1, 100),
        "dL": Fraction(1, 10), "L": Fraction(1), "dm³": Fraction(1), "m³": Fraction(1000),
    },
    "titer": {
        "ng/L": Fraction(1, 10**9), "ug/L": Fraction(1, 10**6), "ng/mL": Fraction(1, 10**6),
        "mg/L": Fraction(1, 1000), "ug/mL": Fraction(1, 1000),
        "g/L": Fraction(1), "mg/mL": Fraction(1),
        "kg/L": Fraction(1000), "g/mL": Fraction(1000),
    },
    "concentration": {
        "pmol/L": Fraction(1, 10**12), "nmol/L": Fraction(1, 10**9), "umol/L": Fraction(1, 10**6),
        "mmol/L": Fraction(1, 1000), "mol/L": Fraction(1),
    },
    "mass_fraction": {
        "ppt": Fraction(1, 10**12), "ng/kg": Fraction(1, 10**12), "pg/g": Fraction(1, 10**12),
        "ppb": Fraction(1, 10**9), "ug/kg": Fraction(1, 10**9), "ng/g": Fraction(1, 10**9),
        "ppm": Fraction(1, 10**6), "mg/kg": Fraction(1, 10**6), "ug/g": Fraction(1, 10**6),
        "‰": Fraction(1, 1000), "g/kg": Fraction(1, 1000), "mg/g": Fraction(1, 1000),
        "%": Fraction(1, 100),
    },
    "time": {
        "ms": Fraction(1, 1000), "s": Fraction(1), "min": Fraction(60),
        "h": Fraction(3600), "d": Fraction(86400),
    },
    "length": {
        "nm": Fraction(1, 10**9), "um": Fraction(1, 10**6), "mm": Fraction(1, 1000),
        "cm": Fraction(1, 100), "m": Fraction(1), "km": Fraction(1000),
    },
    "area": {
        "mm²": Fraction(1, 10**6), "cm²": Fraction(1, 10**4), "m²": Fraction(1), "km²": Fraction(10**6),
    },
    "inverse_area": {
        "mm⁻²": Fraction(10**6), "cm⁻²": Fraction(10**4), "m⁻²": Fraction(1),
    },
    "mass_area": {
        "ng/m²": Fraction(1, 10**9), "ug/m²": Fraction(1, 10**6), "mg/m²": Fraction(1, 1000),
        "g/m²": Fraction(1), "kg/m²": Fraction(1000),
        "ug/cm²": Fraction(1, 100), "mg/cm²": Fraction(10), "g/cm²": Fraction(10**4),
    },
    "pressure": {
        "Pa": Fraction(1), "hPa": Fraction(100), "mbar": Fraction(100),
        "kPa": Fraction(1000), "bar": Fraction(100000), "MPa": Fraction(10**6), "atm": Fraction(101325),
    },
    "energy": {
        "mJ": Fraction(1, 1000), "J": Fraction(1), "kJ": Fraction(1000), "MJ": Fraction(10**6),
    },
}
_LINEAR_UNITS = {unit: (fam, scale) for fam, mapping in _LINEAR_FAMILIES.items() for unit, scale in mapping.items()}
_TEMP_KELVIN = {
    "K": (Fraction(1), Fraction(0)),
    "°C": (Fraction(1), Fraction(27315, 100)),
    "°F": (Fraction(5, 9), Fraction(45967, 180)),
}
_MOLAR_SHORT = {"pM": "pmol/L", "nM": "nmol/L", "uM": "umol/L", "mM": "mmol/L", "M": "mol/L"}
_LITRE_DENOM_ALIASES = {
    "ng/l": "ng/L", "ug/l": "ug/L", "mg/l": "mg/L", "g/l": "g/L", "kg/l": "kg/L",
    "ng/ml": "ng/mL", "ug/ml": "ug/mL", "mg/ml": "mg/mL", "g/ml": "g/mL",
    "pmol/l": "pmol/L", "nmol/l": "nmol/L", "umol/l": "umol/L", "mmol/l": "mmol/L", "mol/l": "mol/L",
}
_KNOWN_BUILTIN_TOKENS = (
    set(_LINEAR_UNITS)
    | set(_TEMP_KELVIN)
    | set(_MOLAR_SHORT)
    | {"℃", "℉"}
    | {u.replace("u", m) for u in set(_LINEAR_UNITS) | set(_MOLAR_SHORT) for m in ("μ", "µ") if "u" in u}
    | {u.replace("²", "^2").replace("⁻²", "^-2").replace("³", "^3") for u in _LINEAR_UNITS
       if any(c in u for c in "²³")}
    | set(_LITRE_DENOM_ALIASES)
    | {u.replace("u", m) for u in _LITRE_DENOM_ALIASES for m in ("μ", "µ") if "u" in u}
)


def _canonical_unit(label):
    if not isinstance(label, str):
        return ""
    u = label.strip().replace("μ", "u").replace("µ", "u").replace("℃", "°C").replace("℉", "°F").replace("−", "-")
    u = u.replace("^+2", "²").replace("^2", "²").replace("^-2", "⁻²")
    u = u.replace("^+3", "³").replace("^3", "³").replace("^-3", "⁻³")
    if u in _LITRE_DENOM_ALIASES:
        u = _LITRE_DENOM_ALIASES[u]
    return _MOLAR_SHORT.get(u, u)


def _affine_map(source, target, *, molar_mass=None, unit_map=None, dimensionless=False):
    """Return exact rational (slope, offset) such that target = slope * source + offset."""
    src = _canonical_unit(source)
    dst = _canonical_unit(target)
    if dimensionless and (not src or src in _DIMENSIONLESS_LABELS or src == dst):
        return Fraction(1), Fraction(0)
    if src == dst:
        return Fraction(1), Fraction(0)
    if src in _TEMP_KELVIN and dst in _TEMP_KELVIN:
        s_a, o_a = _TEMP_KELVIN[src]
        s_b, o_b = _TEMP_KELVIN[dst]
        # K = s_a * src + o_a = s_b * dst + o_b  =>  dst = (s_a/s_b)*src + (o_a - o_b)/s_b
        return s_a / s_b, (o_a - o_b) / s_b
    if src in _LINEAR_UNITS and dst in _LINEAR_UNITS:
        fam_a, scale_a = _LINEAR_UNITS[src]
        fam_b, scale_b = _LINEAR_UNITS[dst]
        if fam_a == fam_b:
            return scale_a / scale_b, Fraction(0)
        if {fam_a, fam_b} == {"titer", "concentration"}:
            if molar_mass is None:
                raise ValueError("Molar-to-mass concentration conversion requires molar_mass in g/mol")
            mm = Fraction(Decimal(str(molar_mass)))
            if mm <= 0:
                raise ValueError("molar_mass must be positive")
            if fam_a == "concentration":
                return scale_a * mm / scale_b, Fraction(0)
            return scale_a / (scale_b * mm), Fraction(0)
        raise ValueError("Incompatible or unknown source and target units")
    if unit_map:
        for sym, rule in unit_map.items():
            if _canonical_unit(sym) == src or sym == source:
                params = rule if isinstance(rule, dict) else {"factor": rule, "offset": "0"}
                slope = Fraction(Decimal(str(params["factor"])))
                offset = Fraction(Decimal(str(params.get("offset", "0"))))
                if slope == 0:
                    raise ValueError("Custom conversion factor cannot be zero")
                return slope, offset
    raise ValueError("Incompatible or unknown source and target units")


def _terminating_places(frac):
    """Return minimal decimal places if reduced denominator is 2^a * 5^b, else None."""
    d = frac.denominator
    twos = (d & -d).bit_length() - 1
    d >>= twos
    fives = 0
    while d % 5 == 0:
        d //= 5
        fives += 1
    return max(twos, fives) if d == 1 else None


def _power_of_ten_exponent(frac):
    """If abs(frac) == 10^k for integer k, return (sign, k); else None."""
    if frac == 0:
        return None
    sign = 1 if frac > 0 else -1
    a = abs(frac)
    if a.denominator == 1:
        n = a.numerator
        k = 0
        while n > 1 and n % 10 == 0:
            n //= 10
            k += 1
        return (sign, k) if n == 1 else None
    if a.numerator == 1:
        d = a.denominator
        k = 0
        while d > 1 and d % 10 == 0:
            d //= 10
            k -= 1
        return (sign, k) if d == 1 else None
    return None


def _format_scaled_int(integer, places):
    digits = str(abs(integer))
    if places > 0:
        digits = digits.zfill(places + 1)
        digits = digits[:-places] + "." + digits[-places:]
    elif integer:
        digits = digits + ("0" * (-places))
    return ("-" if integer < 0 else "") + digits


def _round_fraction_half_up(frac, *, decimal_places=None, significant_digits=None):
    if decimal_places is None and significant_digits is None:
        raise ValueError("Rounding requires decimal_places or significant_digits")
    if significant_digits is not None:
        if frac == 0:
            places = significant_digits - 1
        else:
            a = abs(frac)
            order = len(str(a.numerator)) - len(str(a.denominator))
            if a < Fraction(10) ** order:
                order -= 1
            elif a >= Fraction(10) ** (order + 1):
                order += 1
            places = significant_digits - 1 - order
    else:
        places = decimal_places
    scaled = abs(frac) * (Fraction(10) ** places)
    units = (scaled + Fraction(1, 2)) // 1
    if significant_digits is not None and units >= 10 ** significant_digits:
        units //= 10
        places -= 1
    return _format_scaled_int(-int(units) if frac < 0 and units else int(units), places)


def _transform_decimal(number, slope, offset, *, width=False, decimal_places=None,
                       significant_digits=None, allow_rounded_repeating=False):
    eff_slope = abs(slope) if width else slope
    eff_offset = Fraction(0) if width else offset
    result_frac = Fraction(number) * eff_slope + eff_offset
    places = _terminating_places(result_frac)
    if places is not None:
        p10 = _power_of_ten_exponent(eff_slope)
        off_places = _terminating_places(eff_offset)
        if p10 is not None and off_places is not None:
            sign, exp = p10
            with localcontext() as ctx:
                ctx.prec = 64 + len(number.as_tuple().digits) + abs(number.as_tuple().exponent) + abs(exp) + off_places
                scaled = number.scaleb(exp)
                if sign < 0:
                    scaled = -scaled
                if eff_offset != 0:
                    off_int = eff_offset.numerator * (10 ** off_places) // eff_offset.denominator
                    off_dec = Decimal(off_int).scaleb(-off_places)
                    scaled = scaled + off_dec
            exact_str = _fixed(scaled)
        else:
            num_int = result_frac.numerator * (10 ** places) // result_frac.denominator
            exact_str = _format_scaled_int(num_int, places)
        math_exact = True
    else:
        if not (allow_rounded_repeating and (decimal_places is not None or significant_digits is not None)):
            raise ValueError("Repeating unit conversion requires an explicit rounding policy")
        exact_str = f"{result_frac.numerator}/{result_frac.denominator}"
        math_exact = False

    if decimal_places is None and significant_digits is None:
        display_str = exact_str
        rounded = False
    else:
        display_str = _round_fraction_half_up(result_frac, decimal_places=decimal_places,
                                              significant_digits=significant_digits)
        rounded = (Fraction(Decimal(display_str)) != result_frac)
    recoverable = math_exact and (not rounded)
    return display_str, exact_str, result_frac, math_exact, rounded, recoverable


def _strip_embedded_unit_segments(token, candidate_units):
    """Detect and strip inline unit suffixes from scalar, uncertainty or interval strings."""
    ordered = sorted({u for u in candidate_units if u}, key=lambda s: (-len(s), s))
    found = []

    def strip_one(part):
        s = part.strip()
        if not s:
            return s
        if re.sub(r"^(?:<=|>=|[<>≤≥])\s+", lambda m: m.group(0).strip(), s).upper() in _MISSING:
            return s
        for u in ordered:
            if not s.endswith(u):
                continue
            head = s[:-len(u)]
            if not head.strip():
                continue
            # Avoid consuming trailing digit when unit starts with a digit (e.g. '1') or letter inside word (e.g. 'ND', 'NA').
            if u[0].isdigit() and not head[-1].isspace():
                continue
            if u.isalpha() and head[-1].isalpha():
                continue
            # Ensure the text immediately before the unit ends with a digit, dot, bracket or known limit label.
            hstrip = head.rstrip()
            if not (hstrip[-1].isdigit() or hstrip[-1] in ".]"
                    or re.search(r"(?:LOD|LOQ|LLOQ|ULOQ|DL|MDL|RL|MQL|ULOD)$", hstrip, re.I)):
                continue
            found.append(u)
            return hstrip
        return s

    # Case 1: bracketed interval with trailing unit e.g. "[20, 30] °C" or "[20 °C ; 30 °C]"
    outer = strip_one(token)
    if outer.startswith("[") and outer.endswith("]"):
        sep = ";" if ";" in outer else "," if outer.count(",") == 1 else None
        if sep:
            inner = outer[1:-1].split(sep, 1)
            cleaned_parts = [strip_one(p) for p in inner]
            return f"[{cleaned_parts[0]} {sep} {cleaned_parts[1]}]", found
        return outer, found

    # Case 2: uncertainty expression e.g. "25 °C ± 2 °C" or "25 ± 2 °C"
    if _SEPARATOR.search(outer):
        m_sep = _SEPARATOR.search(outer)
        left, right = outer[:m_sep.start()], outer[m_sep.end():]
        sep_txt = m_sep.group(0)
        return f"{strip_one(left)} {sep_txt} {strip_one(right)}", found

    # Case 3: dash/tilde/to interval e.g. "20 °C – 30 °C" or "20 °C-30 °C"
    m_int = re.split(r"(\s+(?:to|-)\s+|\s*[–—…~～至]\s*|\s*\.\.\s*)", outer)
    if len(m_int) == 3:
        return f"{strip_one(m_int[0])}{m_int[1]}{strip_one(m_int[2])}", found

    if "-" in outer and not outer.startswith("-") and outer.count("-") == 1:
        left_p, right_p = outer.split("-", 1)
        if left_p.strip() and right_p.strip() and not re.search(r"[eE]$", left_p.strip()):
            l_clean = strip_one(left_p)
            r_clean = strip_one(right_p)
            if l_clean != left_p.strip() or r_clean != right_p.strip():
                return f"{l_clean}-{r_clean}", found

    return outer, found


def converted_reading(text, *, decimal_mark=".", unit="", source_unit=None, convert_units=False,
                      strict_source_unit=True,
                      missing_codes=(), allow_zero_as_missing=False, limits=None,
                      scale_only=False, dimensionless=False, unit_map=None, molar_mass=None,
                      decimal_places=None, significant_digits=None, allow_rounded_repeating=False,
                      allow_thousands_sep=True, allow_extended_comparators=True, extended_missing=True):
    """Confirm exact source units and transform limits, intervals and uncertainty separately."""
    if not isinstance(text, str) or not isinstance(unit, str) or decimal_mark not in (".", ","):
        raise ValueError("Require the original text and a target unit label")
    if source_unit is not None and (not unit and not dimensionless or not isinstance(source_unit, str) or not source_unit.strip()):
        raise ValueError("A source unit requires a target")
    if decimal_places is not None and significant_digits is not None:
        raise ValueError("Specify at most one of decimal_places or significant_digits")

    token = text.strip()
    is_dimless = bool(dimensionless) or (_canonical_unit(unit) in _DIMENSIONLESS_LABELS and not source_unit and not unit_map)
    extra_units = set(unit_map or ()) | ({source_unit} if source_unit else set()) | ({unit} if unit else set())
    candidate_units = (_KNOWN_BUILTIN_TOKENS | extra_units) if (source_unit is not None or convert_units or unit_map or unit) else set()

    stripped_body, found_inline = _strip_embedded_unit_segments(token, candidate_units) if candidate_units else (token, [])
    canon_inline = list(dict.fromkeys(_canonical_unit(u) for u in found_inline))
    if len(canon_inline) > 1:
        raise UnitConflictError(
            f"Conflicting inline units '{found_inline[0]}' and '{found_inline[1]}' conflicts with the declared source unit",
            inline_unit=found_inline[0], declared_unit=found_inline[1], raw=text,
        )
    inline_unit = found_inline[0] if found_inline else ""
    explicit_declared = source_unit if source_unit is not None else ""
    if explicit_declared and inline_unit and _canonical_unit(inline_unit) != _canonical_unit(explicit_declared):
        if strict_source_unit:
            raise UnitConflictError(
                f"Cell suffix '{inline_unit}' conflicts with the declared source unit '{explicit_declared}'",
                inline_unit=inline_unit, declared_unit=explicit_declared, raw=text,
            )
        # Non-strict column default: verify inline unit is dimensionally compatible with target; if not, report unit_conflict.
        try:
            _affine_map(inline_unit, unit, molar_mass=molar_mass, unit_map=unit_map, dimensionless=is_dimless)
        except ValueError:
            raise UnitConflictError(
                f"Cell suffix '{inline_unit}' is incompatible with target unit '{unit}'",
                inline_unit=inline_unit, declared_unit=explicit_declared, raw=text,
            )
    if not explicit_declared and not convert_units and not unit_map and inline_unit and unit and _canonical_unit(inline_unit) != _canonical_unit(unit):
        raise UnitConflictError(
            f"Cell suffix '{inline_unit}' conflicts with the declared source unit '{unit}'",
            inline_unit=inline_unit, declared_unit=unit, raw=text,
        )

    incoming = inline_unit or explicit_declared or unit
    try:
        slope, offset = _affine_map(incoming, unit, molar_mass=molar_mass, unit_map=unit_map, dimensionless=is_dimless)
    except ValueError as exc:
        if inline_unit and unit and _canonical_unit(inline_unit) != _canonical_unit(unit):
            raise UnitConflictError(
                f"Cell suffix '{inline_unit}' is incompatible with target unit '{unit}'",
                inline_unit=inline_unit, declared_unit=explicit_declared or unit, raw=text,
            ) from exc
        raise

    parse_target = stripped_body if inline_unit else token
    endpoints = _interval_values(parse_target, decimal_mark)
    math_exact_all = True
    display_rounded_any = False
    has_converted_number = False

    if endpoints:
        low = _quantity(endpoints[0].strip(), decimal_mark, allow_thousands_sep=allow_thousands_sep)
        high = _quantity(endpoints[1].strip(), decimal_mark, allow_thousands_sep=allow_thousands_sep)
        if low > high or -999 in (low, high):
            raise ValueError("Invalid interval endpoints")
        lo_d, lo_e, lo_f, lo_me, lo_rd, _ = _transform_decimal(
            low, slope, offset, width=scale_only,
            decimal_places=decimal_places, significant_digits=significant_digits,
            allow_rounded_repeating=allow_rounded_repeating,
        )
        hi_d, hi_e, hi_f, hi_me, hi_rd, _ = _transform_decimal(
            high, slope, offset, width=scale_only,
            decimal_places=decimal_places, significant_digits=significant_digits,
            allow_rounded_repeating=allow_rounded_repeating,
        )
        if slope < 0 and not scale_only:
            lo_d, hi_d = hi_d, lo_d
            lo_e, hi_e = hi_e, lo_e
        math_exact_all = lo_me and hi_me
        display_rounded_any = lo_rd or hi_rd
        has_converted_number = True
        reading = dict(
            state="interval", value=None, uncertainty=None, limit=None, raw=text, unit=unit,
            lower=lo_d, upper=hi_d, exact_value=None, exact_uncertainty=None, exact_bound=None,
            exact_lower=lo_e, exact_upper=hi_e,
        )
    else:
        parse_unit = "" if inline_unit else incoming
        reading = parse_reading(
            parse_target, decimal_mark=decimal_mark, unit=parse_unit,
            missing_codes=missing_codes, allow_zero_as_missing=allow_zero_as_missing,
            allow_extended_comparators=allow_extended_comparators,
            allow_thousands_sep=allow_thousands_sep,
            extended_missing=extended_missing,
        )
        reading["raw"] = text
        state = reading["state"]
        if state.startswith(("<", ">")) and limits and reading["limit"] is None:
            threshold = limits.get(state, limits.get(state[1:]))
            if threshold is not None:
                number = _quantity(str(threshold).strip(), ".")
                if number == -999:
                    raise ValueError("Sentinel cannot define a threshold")
                reading["limit"] = _fixed(number)

        exact_map = {"value": None, "uncertainty": None, "limit": None}
        for field in ("value", "uncertainty", "limit"):
            if reading[field] is not None:
                original = Decimal(reading[field])
                is_width = (field == "uncertainty") or scale_only
                disp, ex_str, _, m_ex, d_rd, _ = _transform_decimal(
                    original, slope, offset, width=is_width,
                    decimal_places=decimal_places, significant_digits=significant_digits,
                    allow_rounded_repeating=allow_rounded_repeating,
                )
                reading[field] = disp
                exact_map[field] = ex_str
                math_exact_all = math_exact_all and m_ex
                display_rounded_any = display_rounded_any or d_rd
                has_converted_number = True

        # Negative affine slope flips censoring direction when a limit was converted.
        if slope < 0 and not scale_only and reading["limit"] is not None:
            cur_op = reading.get("censor_operator") or ("<" if state == "below_limit" or state.startswith("<") else ">")
            flipped = _flip_operator(cur_op)
            reading["censor_operator"] = flipped
            if state == "below_limit":
                reading["state"] = "above_limit"
            elif state == "above_limit":
                reading["state"] = "below_limit"
            elif state.startswith("<"):
                reading["state"] = ">" + state[1:]
            elif state.startswith(">"):
                reading["state"] = "<" + state[1:]

        reading.update(
            exact_value=exact_map["value"],
            exact_uncertainty=exact_map["uncertainty"],
            exact_bound=exact_map["limit"],
            exact_lower=None,
            exact_upper=None,
        )

    reading.update(source_unit=incoming, unit=unit, inline_unit=inline_unit)
    reading.setdefault("lower", None)
    reading.setdefault("upper", None)
    state = reading["state"]
    direction = ("<" if state == "below_limit" or state.startswith("<") else
                 ">" if state == "above_limit" or state.startswith(">") else None)
    if direction and "censor_operator" not in reading:
        reading["censor_operator"] = direction
    else:
        reading.setdefault("censor_operator", None)
    category = ("censored" if direction else "not_detected" if state == "ND" else
                "invalid_sentinel" if state in ("-999", "NA", "sentinel") else state)
    reading.update(
        quality_state=category,
        censor_direction=direction,
        value_bound=reading["limit"],
        lower_bound=reading["limit"] if direction == ">" else reading["lower"],
        upper_bound=reading["limit"] if direction == "<" else reading["upper"],
        conversion_exact=math_exact_all if has_converted_number else None,
        display_rounded=display_rounded_any if has_converted_number else None,
        recoverable_from_display=(math_exact_all and not display_rounded_any) if has_converted_number else None,
    )
    return reading


def _pick_first(mapping, *keys, default=None):
    for k in keys:
        if k in mapping:
            return mapping[k]
    return default


def read_cell(spec, fields, name, column, *, layout=None):
    binding = {}
    if "measurements" in spec:
        binding = spec["measurements"][column]
        unit = binding.get("unit", binding.get("target_unit", ""))
        source = binding.get("source_unit")
        if binding.get("dimensionless") and not unit:
            unit = source or "1"
    else:
        unit = spec.get("units", {}).get(name, "")
        source = spec.get("source_units", {}).get(name)

    unit_col = binding.get("unit_column", spec.get("unit_column"))
    row_unit_present = False
    if unit_col:
        hint = fields.get(unit_col, "").strip()
        if hint:
            row_unit_present = True
            if source is not None and _canonical_unit(source) != _canonical_unit(hint):
                raise UnitConflictError(
                    f"Row unit '{hint}' conflicts with the declared source unit '{source}'",
                    inline_unit=hint, declared_unit=source, raw=fields.get(column, ""),
                )
            source = hint

    limits = binding.get("limits", spec.get("limits", {}))
    if isinstance(limits.get(name), dict):
        limits = limits[name]

    scale_only = bool(binding.get("scale_only") or binding.get("role") == "dispersion")
    if not scale_only and spec.get("dispersion_column"):
        disp_vals = {str(v).strip().casefold() for v in spec.get("dispersion_values", ("SD", "SE", "SEM", "IQR"))}
        if fields.get(spec["dispersion_column"], "").strip().casefold() in disp_vals:
            scale_only = True

    unit_map = binding.get("unit_map", binding.get("conversions", spec.get("unit_map", spec.get("conversions"))))
    molar_mass = binding.get("molar_mass", binding.get("mass"))
    dec_places = _pick_first(binding, "decimal_places", "decimals")
    sig_digits = binding.get("significant_digits")
    allow_rep = bool(_pick_first(binding, "allow_rounded_repeating", "allow_rounded_nonterminating", default=False))
    dimless = bool(binding.get("dimensionless", False))

    eff_layout = layout or spec.get("layout")
    is_summary = eff_layout in ("summary_table", "summary_clean", "wide_summary", "wide_preserved") or spec.get("clean_summary") is True
    if "convert_units" in binding:
        allow_conv = binding["convert_units"] is True
    elif "convert_units" in spec:
        allow_conv = spec["convert_units"] is True
    else:
        # In published summary tables, compatible inline units (e.g. '25 ± 2 °C' or '500 ug/L'
        # without a conflicting unit_column) convert automatically rather than blanking data.
        allow_conv = is_summary
    strict_src = row_unit_present or (not is_summary)

    reading = converted_reading(
        fields[column],
        decimal_mark=spec.get("decimal_mark", "."),
        unit=unit,
        source_unit=source,
        convert_units=allow_conv,
        strict_source_unit=strict_src,
        missing_codes=binding.get("missing_codes", spec.get("missing_codes", ())),
        allow_zero_as_missing=binding.get("allow_zero_as_missing", spec.get("allow_zero_as_missing")) is True,
        limits=limits,
        scale_only=scale_only,
        dimensionless=dimless,
        unit_map=unit_map,
        molar_mass=molar_mass,
        decimal_places=dec_places,
        significant_digits=sig_digits,
        allow_rounded_repeating=allow_rep,
    )

    # Physical/QC bounds ALWAYS check unrounded exact values!
    bounds = binding.get("range", spec.get("ranges", {}).get(name))
    if bounds is None and ("floor" in binding or "ceiling" in binding or "physical_min" in binding or "physical_max" in binding):
        bounds = [_pick_first(binding, "floor", "physical_min"), _pick_first(binding, "ceiling", "physical_max")]
    if bounds is not None:
        low, high = bounds
        check_vals = []
        if reading.get("exact_value") is not None:
            check_vals.append(_exact_fraction_or_none(reading["exact_value"]))
        elif reading.get("exact_lower") is not None and reading.get("exact_upper") is not None:
            check_vals.extend([_exact_fraction_or_none(reading["exact_lower"]),
                               _exact_fraction_or_none(reading["exact_upper"])])
        if check_vals:
            lo_f = Fraction(Decimal(str(low))) if low is not None else None
            hi_f = Fraction(Decimal(str(high))) if high is not None else None
            if (lo_f is not None and min(check_vals) < lo_f) or (hi_f is not None and max(check_vals) > hi_f):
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
EXTRA_STATES = ("above_limit", ">ULOQ", "<LLOQ", "<DL", "<MDL", "<RL", "<MQL", ">ULOD", "sentinel")


def decimal_totals(records):
    """Align exact coefficients before adding, using unrounded finite values."""
    totals = {}
    for record in records:
        if record["state"] != "measured":
            continue
        raw_num = record.get("exact_value") if record.get("exact_value") is not None else record["value"]
        if raw_num is None or "/" in str(raw_num):
            continue
        key = record["batch"], record["analyte"], record["unit"]
        original = Decimal(raw_num)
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


def _norm_key_piece(text, *, normalize_keys=False, case_insensitive=False):
    val = text.strip()
    if normalize_keys:
        val = val.replace("\u00a0", " ").replace("\u2009", " ")
        val = re.sub(r"\s+", " ", val)
        if case_insensitive:
            val = val.casefold()
    return val


def _expected_record_key(spec, fields, name, layout):
    norm_keys = bool(spec.get("normalize_keys", False))
    ci_keys = bool(spec.get("case_insensitive_keys", False))
    if "key_columns" in spec:
        raw_parts = tuple(fields.get(col, "").strip() for col in spec["key_columns"])
        norm_parts = tuple(_norm_key_piece(p, normalize_keys=norm_keys, case_insensitive=ci_keys) for p in raw_parts)
        disp_extra = (fields.get(spec["dispersion_column"], "").strip(),) if spec.get("dispersion_column") else ()
        return raw_parts, norm_parts + disp_extra + (name,)
    raw_b = fields.get(spec["batch"], "").strip()
    raw_i = fields.get(spec["id"], "").strip()
    nb = _norm_key_piece(raw_b, normalize_keys=norm_keys, case_insensitive=ci_keys)
    ni = _norm_key_piece(raw_i, normalize_keys=norm_keys, case_insensitive=ci_keys)
    disp_extra = (fields.get(spec["dispersion_column"], "").strip(),) if spec.get("dispersion_column") else ()
    return (raw_b, raw_i), (nb, ni) + disp_extra + (name,)


def _verify_reversibility_flags(record, expected_reading, loc):
    for flag in ("conversion_exact", "display_rounded", "recoverable_from_display"):
        if flag in record:
            ensure(record[flag] == expected_reading[flag], f"Audit flag {flag} disagrees at {loc}")
    if record.get("display_rounded") is True:
        ensure(record.get("recoverable_from_display") is False, f"Rounded value cannot claim recoverability at {loc}")


def _reconcile_summary_table(sheet, spec, partition):
    """Independently verify published summary table cleaning, whole-row merges and conservation."""
    rows = sheet["rows"]
    headers = sheet["headers"]
    available = _coordinates(sheet, spec, "summary_table")
    observed = set()
    summary_rows = partition.get("summary_rows", [])
    ensure(len(summary_rows) == len(rows), "Summary row ledger count does not match source rows")

    by_row_cells = defaultdict(dict)
    for bucket in ("accepted", "duplicates", "quarantine"):
        for record in partition[bucket]:
            pt = (record["row"], record["column"])
            ensure(pt in available and pt not in observed, "Repeated or unexpected summary cell position")
            observed.add(pt)
            by_row_cells[record["row"]][record["column"]] = (bucket, record)
    ensure(available == observed and partition["observations"] == len(available),
           "Summary cell counts do not balance")

    # Recompute every cell independently from raw decoded source.
    row_sigs = {}
    row_status = {}
    key_cols = (list(spec["key_columns"]) if "key_columns" in spec
                else [] if ("batch" not in spec and "id" not in spec)
                else [spec["batch"], spec["id"]])
    norm_keys = bool(spec.get("normalize_keys", False))
    ci_keys = bool(spec.get("case_insensitive_keys", False))
    mapped_cols = set(spec["measurements"])
    paired_unit_cols = {b["unit_column"] for b in spec["measurements"].values() if b.get("unit_column")}
    key_col_set = set(key_cols)
    context_cols = [h for h in headers if h not in mapped_cols and h not in paired_unit_cols and h not in key_col_set]

    from audit_tables import date_fields, normalize_date
    dcols = set(date_fields(spec))
    for row_entry in summary_rows:
        ordinal = row_entry["row"]
        raw_vals = rows[ordinal - 1]
        fields = dict(zip(headers, raw_vals))
        for dcol in dcols:
            if dcol in fields:
                fields[dcol] = normalize_date(fields[dcol])[0]
        disp = row_entry["row_disposition"]
        row_status[ordinal] = disp
        ensure(disp in ("kept", "conflict", "duplicate", "quarantined"), "Unknown summary row disposition")
        if disp == "quarantined":
            continue
        cell_sigs = []
        for col in sorted(mapped_cols, key=headers.index):
            bucket, rec = by_row_cells[ordinal][col]
            ensure(fields.get(col) == rec["raw"], f"Summary source cell mismatch at row {ordinal}, {col}")
            name = spec["measurements"][col]["name"]
            err_reason = rec.get("cell_issue") or rec.get("reason")
            if err_reason in ("unit_conflict", "invalid_reading", "encoding_corrupt"):
                cell_sigs.append(("cell_error", col, err_reason, rec["raw"], fields.get(spec["measurements"][col].get("unit_column", ""), "")))
            else:
                expected = read_cell(spec, fields, name, col, layout="summary_table")
                for fkey, fval in expected.items():
                    ensure(rec.get(fkey) == fval, f"Summary value, bound or audit flag changed at row {ordinal}, {col} ({fkey})")
                _verify_reversibility_flags(rec, expected, f"row {ordinal}, {col}")
                cell_sigs.append(("ok", col, fingerprint(expected)))
        ctx_vals = tuple((c, fields.get(c, "")) for c in context_cols)
        if key_cols:
            group_key = tuple(_norm_key_piece(fields.get(k, ""), normalize_keys=norm_keys, case_insensitive=ci_keys) for k in key_cols)
        else:
            group_key = ("__row__", str(ordinal))
        row_sigs[ordinal] = (group_key, tuple(cell_sigs), ctx_vals)

    # Independent merge proof: every duplicate row must match its kept representative on ALL unrounded columns & context.
    for row_entry in summary_rows:
        ordinal = row_entry["row"]
        if row_entry["row_disposition"] == "duplicate":
            kept_r = row_entry.get("kept_row")
            ensure(kept_r in row_sigs and row_status.get(kept_r) == "kept",
                   "Illegal summary merge target")
            ensure(row_sigs[ordinal] == row_sigs[kept_r],
                   "Illegal summary merge of differing exact values, bounds, uncertainties or context")
        else:
            ensure(row_entry.get("kept_row") is None, "Unexpected kept_row on unmerged summary row")

    counts_disp = Counter(r["row_disposition"] for r in summary_rows)
    cleaned_rows = counts_disp["kept"] + counts_disp["conflict"]
    dup_rows = counts_disp["duplicate"]
    quar_rows = counts_disp["quarantined"]
    ensure(len(rows) == cleaned_rows + dup_rows + quar_rows, "Summary row conservation equation failed")

    all_cells = [r for b in ("accepted", "duplicates", "quarantine") for r in partition[b]]
    kept_cells = partition["accepted"]
    state_counts = Counter(r["state"] for r in kept_cells if "state" in r)
    values = [r.get("exact_value") if r.get("exact_value") is not None else r.get("value")
              for r in kept_cells if r.get("state") == "measured"]
    return dict(
        layout="summary_table",
        expanded=False,
        granularity="published_summary",
        source_rows=len(rows),
        source_cells=len(available),
        row_accounting=dict(raw_rows=len(rows), cleaned_rows=cleaned_rows,
                            duplicate_rows=dup_rows, quarantined_rows=quar_rows,
                            conflict_rows=counts_disp["conflict"]),
        disposition={key: len(partition[key]) for key in ("accepted", "quarantine", "duplicates")},
        conflict_keys=len({row_sigs[r["row"]][0] for r in summary_rows if r["row_disposition"] == "conflict"}),
        states={key: state_counts[key] for key in (*STATES, "interval", *EXTRA_STATES)
                if key in STATES or state_counts[key]},
        quality_states=dict(Counter(r["quality_state"] for r in kept_cells if "quality_state" in r)),
        measured_zeros=sum(Decimal(v) == 0 for v in values if v is not None and "/" not in str(v)),
        split_uncertainties=sum(r.get("uncertainty") is not None for r in kept_cells),
        decimal_checksums=decimal_totals([r for r in kept_cells if "state" in r]),
        audited_merges=dup_rows,
    )


def reconcile(sheet, spec, partition):
    layout = partition["layout"]
    if layout == "aggregate":
        ensure(not any(partition[k] for k in ("accepted", "duplicates", "quarantine", "observations")),
               "Aggregate records cannot become individual measurements")
        return {"layout": layout, "source_rows": len(sheet["rows"]), "expanded": False}
    if layout == "summary_table":
        return _reconcile_summary_table(sheet, spec, partition)

    available = _coordinates(sheet, spec, layout)
    observed = set()
    retained = {}
    conflicts = defaultdict(list)
    recomputed_readings = {}

    for bucket in ("accepted", "duplicates", "quarantine"):
        for record in partition[bucket]:
            ordinal, column = point = record["row"], record["column"]
            ensure(point in available and point not in observed, "Repeated or unexpected source position")
            observed.add(point)
            fields = dict(zip(sheet["headers"], sheet["rows"][ordinal - 1]))
            ensure(fields.get(column) == record["raw"], "Source cell does not match the ledger")
            if layout == "long":
                name = fields.get(spec["analyte"], "").strip()
            else:
                name = spec["measurements"][column]["name"]
            raw_key_parts, group_key = _expected_record_key(spec, fields, name, layout)
            if "key_columns" in spec:
                ensure(tuple(record.get("composite_key", ())) == raw_key_parts and record["analyte"] == name,
                       "A composite identifier or analyte changed")
            else:
                ensure((record["batch"], record["id"], record["analyte"]) == (raw_key_parts[0], raw_key_parts[1], name),
                       "A batch, identifier or analyte changed")
            if bucket == "quarantine":
                ensure(record.get("reason"), "Unexplained quarantine")
                if record["reason"] == "key_conflict":
                    conflicts[group_key].append(point)
                continue
            reading = read_cell(spec, fields, name, column)
            ensure(all(record.get(field) == value for field, value in reading.items()),
                   "Value, precision, uncertainty or missingness changed")
            _verify_reversibility_flags(record, reading, f"row {ordinal}, {column}")
            recomputed_readings[point] = reading
            if bucket == "accepted":
                ensure(group_key not in retained, "Repeated composite key in clean data")
                retained[group_key] = record
            else:
                peer = retained.get(group_key)
                ensure(peer is not None and record["kept_row"] == peer["row"]
                       and record["kept_column"] == peer["column"],
                       "Unverified duplicate")
                peer_reading = recomputed_readings.get((peer["row"], peer["column"]), peer)
                ensure(
                    fingerprint(peer_reading) == fingerprint(reading)
                    or (spec.get("duplicate_strategy") in ("richest", "priority")
                        and record["reason"] == spec["duplicate_strategy"]),
                    "Illegal merge of differing exact values, bounds or uncertainties",
                )
    ensure(available == observed and partition["observations"] == len(available),
           "Source and output cell counts do not balance")
    ensure(all(key not in retained and len(points) >= 2 for key, points in conflicts.items()),
           "A conflicting key leaked into the accepted table")
    kept = partition["accepted"]
    counts = Counter(record["state"] for record in kept)
    ensure(not set(counts) - set(STATES) - set(EXTRA_STATES) - {"interval"}, "Unrecognized missingness class")
    values = [r.get("exact_value") if r.get("exact_value") is not None else r["value"]
              for r in kept if r["state"] == "measured"]
    return dict(layout=layout, source_rows=len(sheet["rows"]), source_cells=len(available),
                disposition={key: len(partition[key]) for key in ("accepted", "quarantine", "duplicates")},
                conflict_keys=len(conflicts), states={key: counts[key] for key in (*STATES, "interval", *EXTRA_STATES)
                                                      if key in STATES or counts[key]},
                quality_states=dict(Counter(r["quality_state"] for r in kept)),
                measured_zeros=sum(Decimal(v) == 0 for v in values if v is not None and "/" not in str(v)),
                split_uncertainties=sum(r.get("uncertainty") is not None for r in kept),
                decimal_checksums=decimal_totals(kept))


def read_csv(path):
    with path.open("r", encoding="utf-8", newline="") as stream:
        return list(csv.reader(stream, strict=True))


def check_release(folder, sheet, spec, partition, *, cleaned_rel=None, summary_rel=None,
                  extra_balance_keys=()):
    ledger = reconcile(sheet, spec, partition)
    saved_balance = parse(folder / "balance.json")
    for k, v in ledger.items():
        ensure(saved_balance.get(k) == v, "The saved balance changed for " + k)
    allowed_extra = set(extra_balance_keys)
    ensure(set(saved_balance) - set(ledger) <= allowed_extra, "The saved balance changed")
    if partition["layout"] == "aggregate":
        rel = summary_rel or "summary.csv"
        ensure(read_csv(folder / rel) == [sheet["headers"]] + sheet["rows"],
               "Summary rows differ from the source")
        ensure(not (folder / "cleaned.csv").exists(), "Unexpected population expansion")
        return saved_balance
    if partition["layout"] == "summary_table":
        rel = cleaned_rel or "cleaned.csv"
        ensure((folder / rel).is_file(), "Missing cleaned summary CSV")
        for bucket in ("accepted", "duplicates", "quarantine"):
            ensure(parse(folder / (bucket + ".json")) == partition[bucket], "Changed " + bucket + " ledger")
        geometry = parse(folder / "geometry.json")
        saved = inspect((folder / "disposition.svg").read_bytes(),
                        strips(ledger["states"], ledger["disposition"]))
        ensure(saved == geometry["attempts"][geometry["chosen"]] and geometry["issues"] == saved["issues"],
               "Visual QA no longer matches the saved chart")
        return saved_balance
    rel = cleaned_rel or "cleaned.csv"
    expected = [list(FIELDS)] + [
        [str(r[k]) if r.get(k) is not None else "" for k in FIELDS] for r in partition["accepted"]]
    ensure(read_csv(folder / rel) == expected, "Saved CSV changed a reading or identifier")
    for bucket in ("accepted", "duplicates", "quarantine"):
        ensure(parse(folder / (bucket + ".json")) == partition[bucket], "Changed " + bucket + " ledger")
    geometry = parse(folder / "geometry.json")
    saved = inspect((folder / "disposition.svg").read_bytes(),
                    strips(ledger["states"], ledger["disposition"]))
    ensure(saved == geometry["attempts"][geometry["chosen"]] and geometry["issues"] == saved["issues"],
           "Visual QA no longer matches the saved chart")
    return saved_balance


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
