import sys; sys.dont_write_bytecode = True

import argparse
from contextlib import closing
import datetime
from decimal import Decimal, InvalidOperation
import sqlite3
import codecs
from collections import Counter
import csv
import io
import json
from pathlib import Path
import re
import stat
import xml.etree.ElementTree as ET
import zipfile


_SIGNATURES = (
    (codecs.BOM_UTF32_LE, "utf-32-le"), (codecs.BOM_UTF32_BE, "utf-32-be"),
    (codecs.BOM_UTF8, "utf-8"), (codecs.BOM_UTF16_LE, "utf-16-le"),
    (codecs.BOM_UTF16_BE, "utf-16-be"),
)
_FULLWIDTH = {i: i - 0xFEE0 for i in range(0xFF01, 0xFF5F)}
_FULLWIDTH[0x3000] = ord(" ")
_SEPARATORS = (",", "\t", ";", "|")
_CJK = re.compile(r"[\u3400-\u9fff]")
_EXTRA_INVISIBLE = re.compile(r"[\u200c\u200d\u2060]")
_DB_EXTS = {".db", ".sqlite", ".sqlite3"}
_TEXT_EXTS = {".csv", ".tsv", ".txt"}
_SURVEY_UNIT_HINTS = re.compile(
    r"(?<=\d)\s*(?:°C|℃|°F|℉|K|[numµμkMG]?W|[pnumµμk]?g/m?[Ll]|"
    r"[pnumµμ]?mol/[Ll]|[pnumµμ]?M|[numµμk]?g/kg|[numµμ]?g/g|ppm|ppb|ppt|%|‰|"
    r"[pnumµμk]?g|[numµμcd]?L|ms|min|nm|[uµμmck]?m(?:\^?[+\-−]?[23]|[⁻⁺]?[²³])?|"
    r"[hkM]?Pa|m?bar|atm|[mkM]?J)(?=\s*(?:$|[±~–—,\-\]]))"
)
_KNOWN_UNIT_WORDS = {
    "°C", "℃", "°F", "℉", "K", "nW", "uW", "µW", "μW", "mW", "W", "kW", "MW", "GW",
    "pg", "ng", "ug", "µg", "μg", "mg", "g", "kg",
    "nL", "uL", "µL", "μL", "mL", "cL", "dL", "L", "mm³", "cm³", "dm³", "m³",
    "ng/L", "ug/L", "µg/L", "μg/L", "mg/L", "g/L", "kg/L",
    "ng/mL", "ug/mL", "µg/mL", "μg/mL", "mg/mL", "g/mL",
    "pM", "nM", "uM", "µM", "μM", "mM", "M", "pmol/L", "nmol/L", "umol/L", "µmol/L", "μmol/L", "mmol/L", "mol/L",
    "ppt", "ppb", "ppm", "ng/kg", "ug/kg", "µg/kg", "μg/kg", "mg/kg", "g/kg", "ug/g", "mg/g", "%", "‰",
    "ms", "s", "min", "h", "d", "nm", "um", "µm", "μm", "mm", "cm", "m", "km",
    "mm²", "cm²", "m²", "km²", "mm⁻²", "cm⁻²", "m⁻²",
    "Pa", "hPa", "kPa", "MPa", "mbar", "bar", "atm", "mJ", "J", "kJ", "MJ",
}
_SUMMARY_CENTRAL = {"mean", "average", "median", "avg", "means", "medians"}
_SUMMARY_SPREAD = {"sd", "stdev", "std", "sem", "se", "iqr", "variance"}
_SUMMARY_COUNTS = {"n", "count", "counts", "replicates"}
_DIMENSIONLESS_NAMES = {"ph", "od600", "od", "n", "count", "counts", "replicates", "ratio", "index"}
_REFERENCE_FILE_RE = re.compile(
    r"(?:^|[_\-/])(?:dict|dictionary|codebook|glossary|schema|rules|workorder|metadata|readme|readme_notes)(?:$|[_\-./])",
    re.I,
)
_XLSX_DATE_FMT_IDS = {
    14, 15, 16, 17, 22, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36,
    45, 46, 47, 50, 51, 52, 53, 54, 55, 56, 57, 58,
}


def _text(raw, name):
    try:
        return raw.decode(name, errors="strict")
    except (LookupError, UnicodeError, TypeError) as exc:
        raise ValueError("The selected encoding cannot decode the complete file") from exc


def _choose_codec(raw, requested):
    signature, signed = next(((b, name) for b, name in _SIGNATURES if raw.startswith(b)), (b"", ""))
    payload = raw[len(signature):]
    warnings = []
    if requested is not None:
        try:
            name = codecs.lookup(requested).name
        except (LookupError, TypeError, ValueError) as exc:
            raise ValueError("Unknown table encoding") from exc
        if name == "utf-8-sig":
            name = "utf-8"
        if name not in {"ascii", "utf-8", "utf-16", "utf-32", "utf-16-le", "utf-16-be",
                        "utf-32-le", "utf-32-be", "gb18030", "gbk", "gb2312", "big5",
                        "shift_jis", "cp932", "cp1252", "iso8859-1"}:
            raise ValueError("Unsupported encoding. Choose a text encoding for the original data")
        if signed and name not in (signed, signed.removesuffix("-le").removesuffix("-be")):
            raise ValueError("Encoding override disagrees with the byte-order mark")
        name = signed or name
        if name in ("utf-16", "utf-32"):
            raise ValueError("Specify byte order for a table without a signature")
        return _text(payload, name), name, "explicit", bool(signed), warnings
    if signed:
        return _text(payload, signed), signed, "signature", True, warnings
    if b"\x00" in raw:
        # Structured tables normally have ASCII separators in a consistent byte lane.
        sample = raw[:8192]
        lanes = [sample[i::2] for i in range(2)]
        density = [part.count(0) / max(len(part), 1) for part in lanes]
        if max(density) >= 0.20 and min(density) <= 0.05 and sample.count(0) >= 2:
            name = "utf-16-le" if density[1] > density[0] else "utf-16-be"
            return _text(raw, name), name, "byte_lanes", False, warnings
        raise ValueError("Ambiguous null bytes. Supply the correct Unicode byte order")
    try:
        return raw.decode("utf-8"), "utf-8", "strict_utf8", False, warnings
    except UnicodeDecodeError:
        candidates = {}
        for name in ("gb18030", "cp1252"):
            try:
                candidates[name] = raw.decode(name)
            except UnicodeDecodeError:
                continue
    if not candidates:
        raise ValueError("No lossless encoding detected. Supply an explicit encoding")
    if len(candidates) == 1:
        name = next(iter(candidates))
    else:
        chinese = candidates["gb18030"]
        # Real GB18030 Chinese uses high-high byte pairs (>=0xA1 >=0xA1), whereas Windows-1252
        # scientific tables pair single bytes (°, ±, µ, ×) with ASCII letters/digits (e.g. °C, µg/L).
        gb2312_pairs = len(re.findall(rb"[\xa1-\xfe][\xa1-\xfe]", raw))
        western_sci = len(re.findall(rb"\xb0[CF]|\xb5[gLmMW]|\xb1(?:\s|\d)|\xd710", raw))
        name = "gb18030" if (gb2312_pairs >= 2 and gb2312_pairs > western_sci) or any(ord(c) > 65535 for c in chinese) else "cp1252"
        warnings.append("Both GB18030 and Windows-1252 decode strictly. Confirm the selected encoding")
    return candidates[name], name, "legacy_probe", False, warnings


def _records(text, delimiter):
    try:
        with io.StringIO(text, newline="") as source:
            yield from csv.reader(source, delimiter=delimiter, strict=True)
    except csv.Error as exc:
        raise ValueError("Invalid quoting or field size in the delimited table") from exc


def _separator(text, requested):
    if requested is not None:
        if not isinstance(requested, str) or len(requested) != 1 or requested in '"\r\n\x00':
            raise ValueError("Choose one delimiter other than a quote or line break")
        return requested, "explicit"
    candidates = []
    for char in (*_SEPARATORS, "，", "；", "｜"):
        if char not in _SEPARATORS and any(item[1] in _SEPARATORS for item in candidates):
            break
        reader = _records(text, char)
        try:
            width = len(next(reader, []))
            if width < 2:
                continue
            matches, checked = 0, 0
            for row in reader:
                checked += 1
                matches += len(row) == width
                if checked >= 100:
                    break
            candidates.append((matches / max(1, checked), char))
        except ValueError:
            continue
        finally:
            reader.close()
    if not candidates:
        raise ValueError("No multi-column dialect detected. Check the header, delimiter and quoting")
    best = max(score for score, _ in candidates)
    selected = [char for score, char in candidates if score == best]
    if len(selected) != 1:
        raise ValueError("Ambiguous delimiter. Specify it explicitly")
    return selected[0], "record_widths" if selected[0] in _SEPARATORS else "fullwidth_separator"


def _unwind(text):
    """Recover only complete UTF-8 code points misread as legacy single-byte text."""
    pieces = []
    index = 0
    while index < len(text):
        first = ord(text[index])
        size = 2 if 0xC2 <= first <= 0xDF else 3 if 0xE0 <= first <= 0xEF else 4 if 0xF0 <= first <= 0xF4 else 0
        restored = None
        if size and index + size <= len(text):
            part = text[index:index + size]
            for codec in ("cp1252", "latin-1"):
                try:
                    token = part.encode(codec).decode("utf-8")
                except UnicodeError:
                    continue
                if (len(token) == 1 and token != "\ufffd" and
                        (token.isprintable() or token in "\ufeff\u200b\u3000\xa0") and
                        token.encode("utf-8").decode(codec) == part):
                    restored = token
                    break
        pieces.append(restored or text[index])
        index += size if restored else 1
    return "".join(pieces)


def _normalize(original, row, column, repairs):
    value = original

    def change(reason, after):
        nonlocal value
        if after != value:
            repairs.append(dict(row=row, column=column, reason=reason, before=value, after=after))
            value = after

    for _ in range(2):
        restored = _unwind(value)
        if restored == value:
            break
        change("mojibake", restored)
    change("bom", value.replace("\ufeff", ""))
    change("zero_width_space", value.replace("\u200b", ""))
    change("invisible_format", _EXTRA_INVISIBLE.sub("", value))
    change("fullwidth_ascii", value.translate(_FULLWIDTH))
    if row == 0:
        change("header_padding", value.strip())
    return value


def _detect_preamble_count(text, requested_delimiter=None):
    """Locate the first line that starts a consistent multi-column table."""
    lines = text.splitlines(keepends=True)
    if not lines:
        return 0
    delims = (requested_delimiter,) if requested_delimiter else (*_SEPARATORS, "，", "；", "｜")
    limit = min(len(lines), 15)
    for idx in range(limit):
        snippet = "".join(lines[idx:min(len(lines), idx + 25)])
        for char in delims:
            try:
                parsed = list(_records(snippet, char))
            except ValueError:
                continue
            if not parsed or len(parsed[0]) < 2:
                continue
            header = [c.strip() for c in parsed[0]]
            if any(not h for h in header) or len(set(header)) != len(header):
                continue
            nonempty_after = [r for r in parsed[1:] if any(c.strip() for c in r)]
            if nonempty_after and sum(len(r) == len(header) for r in nonempty_after) >= max(1, len(nonempty_after) // 2):
                return idx
    return 0


def _matches_footer(values, prefixes):
    if not prefixes:
        return False
    first = next((c.strip() for c in values if c.strip()), "")
    if not first:
        return False
    folded = first.casefold()
    return any(folded.startswith(str(p).strip().casefold()) for p in prefixes if str(p).strip())


def _apply_row_filters(raw_records, *, skip_preamble_rows=0, skip_blank_rows=False,
                       skip_repeated_headers=False, skip_footer_prefixes=(),
                       allow_replacement_char=False, ragged_rows="retain",
                       header_prefix="", initial_skipped=(), line_offset=0):
    """Unified header/row repair, structural filtering and corrupt-cell tracking."""
    if ragged_rows not in ("retain", "quarantine", "pad"):
        raise ValueError("ragged_rows must be retain, quarantine or pad")
    skipped = list(initial_skipped)
    repairs, rows, malformed, corrupt_cells, extra_warnings = [], [], [], [], []
    headers = []
    header_found = False
    physical_index = line_offset
    data_ordinal = 0

    for values in raw_records:
        physical_index += 1
        if not header_found:
            if isinstance(skip_preamble_rows, int) and skip_preamble_rows > 0 and (physical_index - line_offset) <= skip_preamble_rows:
                skipped.append(dict(raw_line=physical_index, reason="preamble", raw_content=" | ".join(values)))
                continue
            if skip_blank_rows and (not values or all(not c.strip() for c in values)):
                skipped.append(dict(raw_line=physical_index, reason="blank_row", raw_content=""))
                continue
            work = list(values)
            if work and header_prefix:
                work[0] = header_prefix + work[0]
            headers = [_normalize(field, 0, j, repairs) for j, field in enumerate(work, 1)]
            if len(headers) < 2 or any(not x or not x.isprintable() for x in headers):
                raise ValueError("Expected at least two printable, nonempty headers")
            if len(set(headers)) != len(headers):
                raise ValueError("Duplicate header after text repair")
            header_found = True
            continue

        if skip_blank_rows and (not values or all(not c.strip() for c in values)):
            skipped.append(dict(raw_line=physical_index, reason="blank_row", raw_content=""))
            continue
        if _matches_footer(values, skip_footer_prefixes):
            skipped.append(dict(raw_line=physical_index, reason="footer_note", raw_content=" | ".join(values)))
            continue

        tentative_repairs = []
        candidate_ordinal = data_ordinal + 1
        normalized = [_normalize(field, candidate_ordinal, j, tentative_repairs) for j, field in enumerate(values, 1)]

        if skip_repeated_headers and [c.strip() for c in normalized] == headers:
            skipped.append(dict(raw_line=physical_index, reason="repeated_header", raw_content=" | ".join(values)))
            continue

        if len(normalized) != len(headers):
            if ragged_rows == "quarantine":
                skipped.append(dict(raw_line=physical_index, reason="ragged_row", raw_content=" | ".join(values)))
                continue
            if ragged_rows == "pad":
                if len(normalized) < len(headers):
                    start_col = len(normalized) + 1
                    for col in range(start_col, len(headers) + 1):
                        tentative_repairs.append(dict(row=candidate_ordinal, column=col,
                                                      reason="padded_short_row", before=None, after=""))
                        normalized.append("")
                    extra_warnings.append(f"Record {candidate_ordinal} (line {physical_index}) padded to match header width")
                else:
                    skipped.append(dict(raw_line=physical_index, reason="ragged_row", raw_content=" | ".join(values)))
                    continue
            else:
                malformed.append(candidate_ordinal)

        data_ordinal = candidate_ordinal
        repairs.extend(tentative_repairs)
        for j, cell in enumerate(normalized, 1):
            if "\ufffd" in cell:
                if not allow_replacement_char:
                    raise ValueError("Empty input, null bytes or irreversible replacement characters")
                corrupt_cells.append([data_ordinal, j])
                extra_warnings.append(f"Record {data_ordinal}, column {j} contains U+FFFD replacement character")
        rows.append(normalized)

    if not headers:
        raise ValueError("Table has no header")
    return headers, rows, repairs, malformed, skipped, corrupt_cells, extra_warnings, physical_index


def decode_table(path, encoding=None, delimiter=None, *, skip_preamble_rows=0,
                 skip_blank_rows=False, skip_repeated_headers=False,
                 skip_footer_prefixes=(), allow_replacement_char=False,
                 ragged_rows="retain"):
    """Return strings and a review trail. Data ordinals count CSV records, not physical lines."""
    if skip_preamble_rows != "auto" and (not isinstance(skip_preamble_rows, int) or isinstance(skip_preamble_rows, bool) or skip_preamble_rows < 0):
        raise ValueError("skip_preamble_rows must be a non-negative integer or 'auto'")
    text, name, route, bom, warnings = _choose_codec(Path(path).read_bytes(), encoding)
    if not text or "\x00" in text or (not allow_replacement_char and "\ufffd" in text):
        raise ValueError("Empty input, null bytes or irreversible replacement characters")
    prefix = "\ufeff" if bom else ""
    for marker in ("\ufeff", "ï»¿"):
        if text.startswith(marker):
            prefix += marker
            text = text[len(marker):]

    initial_skipped = []
    line_offset = 0
    preamble_count = _detect_preamble_count(text, delimiter) if skip_preamble_rows == "auto" else skip_preamble_rows
    if preamble_count > 0:
        phys_lines = text.splitlines(keepends=True)
        for idx, raw_line in enumerate(phys_lines[:preamble_count], 1):
            initial_skipped.append(dict(raw_line=idx, reason="preamble", raw_content=raw_line.rstrip("\r\n")))
        text = "".join(phys_lines[preamble_count:])
        line_offset = preamble_count
        prefix = ""

    separator, selection = _separator(text, delimiter)
    (headers, rows, repairs, malformed, skipped,
     corrupt_cells, extra_warnings, total_records) = _apply_row_filters(
        _records(text, separator),
        skip_preamble_rows=0,
        skip_blank_rows=skip_blank_rows,
        skip_repeated_headers=skip_repeated_headers,
        skip_footer_prefixes=skip_footer_prefixes,
        allow_replacement_char=allow_replacement_char,
        ragged_rows=ragged_rows,
        header_prefix=prefix,
        initial_skipped=initial_skipped,
        line_offset=line_offset,
    )
    all_warnings = list(warnings) + extra_warnings
    profile = dict(encoding=name, encoding_route=route, bom=bom, delimiter=separator,
                   delimiter_route=selection, header_width=len(headers), row_count=len(rows),
                   malformed_rows=malformed, warnings=all_warnings,
                   repair_counts=dict(sorted(Counter(r["reason"] for r in repairs).items())))
    if skipped:
        profile["skipped_count"] = len(skipped)
        profile["physical_records"] = total_records
    if corrupt_cells:
        profile["corrupt_cells"] = corrupt_cells
    out = dict(headers=headers, rows=rows, repairs=repairs, profile=profile)
    if skipped:
        out["skipped_records"] = skipped
    if corrupt_cells:
        out["corrupt_cells"] = corrupt_cells
    return out


def list_sqlite_tables(path):
    """Return ordinary user table names from a closed immutable SQLite snapshot."""
    file = Path(path).resolve()
    for suffix in ("-wal", "-journal"):
        sidecar = file.with_name(file.name + suffix)
        if sidecar.exists() and sidecar.stat().st_size:
            raise ValueError("Supply a checkpointed SQLite snapshot")
    try:
        with closing(sqlite3.connect(file.as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
            conn.execute("PRAGMA query_only=ON")
            conn.execute("PRAGMA trusted_schema=OFF")
            rows = conn.execute("SELECT name, sql FROM sqlite_master WHERE type='table'").fetchall()
            return sorted(name for name, sql in rows
                          if not name.casefold().startswith("sqlite_") and sql and re.match(r"CREATE\s+TABLE\b", sql, re.I))
    except sqlite3.Error as exc:
        raise ValueError("Unreadable assay database") from exc


def decode_snapshot(path, table=None, *, skip_blank_rows=False, skip_repeated_headers=False,
                    skip_footer_prefixes=(), allow_replacement_char=False):
    """Read a single ordinary SQLite table, with no journal writes or implicit row conversion."""
    file = Path(path).resolve()
    if table is None:
        tables = list_sqlite_tables(file)
        if len(tables) != 1:
            raise ValueError("Specify an ordinary SQLite table")
        table = tables[0]
    if not isinstance(table, str) or not table.strip() or table.casefold().startswith("sqlite_"):
        raise ValueError("Specify an ordinary SQLite table")
    for suffix in ("-wal", "-journal"):
        sidecar = file.with_name(file.name + suffix)
        if sidecar.exists() and sidecar.stat().st_size:
            raise ValueError("Supply a checkpointed SQLite snapshot")
    try:
        with closing(sqlite3.connect(file.as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
            conn.execute("PRAGMA query_only=ON")
            conn.execute("PRAGMA trusted_schema=OFF")
            schema = conn.execute("SELECT sql FROM sqlite_master WHERE name=? AND type='table'",
                                  (table,)).fetchone()
            if not schema or not schema[0] or not re.match(r"CREATE\s+TABLE\b", schema[0], re.I):
                raise ValueError("Provide an ordinary SQLite table")
            cursor = conn.execute('SELECT * FROM "' + table.replace('"', '""') + '"')
            repairs, rows, skipped, corrupt_cells, warnings = [], [], [], [], []
            headers = [_normalize(column[0], 0, i, repairs) for i, column in enumerate(cursor.description, 1)]
            if len(set(headers)) != len(headers) or not all(s and s.isprintable() for s in headers):
                raise ValueError("Duplicate or invalid SQLite column after repair")
            physical_row = 0
            data_row = 0
            for raw in cursor:
                physical_row += 1
                raw_strs = []
                tentative = []
                for col, cell in enumerate(raw, 1):
                    if isinstance(cell, bytes):
                        raise ValueError("Map text or numeric SQLite fields, excluding BLOB columns")
                    if cell is None:
                        tentative.append(dict(row=data_row + 1, column=col, reason="sql_null", before=None, after=""))
                        raw_strs.append("")
                    else:
                        raw_strs.append(str(cell))
                if skip_blank_rows and all(not s.strip() for s in raw_strs):
                    skipped.append(dict(raw_line=physical_row, reason="blank_row", raw_content=""))
                    continue
                if _matches_footer(raw_strs, skip_footer_prefixes):
                    skipped.append(dict(raw_line=physical_row, reason="footer_note", raw_content=" | ".join(raw_strs)))
                    continue
                normalized = [_normalize(s, data_row + 1, col, tentative) for col, s in enumerate(raw_strs, 1)]
                if skip_repeated_headers and [c.strip() for c in normalized] == headers:
                    skipped.append(dict(raw_line=physical_row, reason="repeated_header", raw_content=" | ".join(raw_strs)))
                    continue
                data_row += 1
                repairs.extend(tentative)
                for col, text_val in enumerate(normalized, 1):
                    if "\x00" in text_val or (not allow_replacement_char and "\ufffd" in text_val):
                        raise ValueError("Null byte or irreversible replacement character in SQLite cell")
                    if "\ufffd" in text_val:
                        corrupt_cells.append([data_row, col])
                        warnings.append(f"Record {data_row}, column {col} contains U+FFFD replacement character")
                rows.append(normalized)
    except sqlite3.Error as exc:
        raise ValueError("Unreadable assay database") from exc
    profile = dict(encoding="sqlite", encoding_route="snapshot", delimiter=None, delimiter_route=None,
                   table=table, header_width=len(headers), row_count=len(rows), malformed_rows=[],
                   warnings=warnings, repair_counts=dict(Counter(r["reason"] for r in repairs)))
    if skipped:
        profile["skipped_count"] = len(skipped)
        profile["physical_records"] = physical_row + 1
    if corrupt_cells:
        profile["corrupt_cells"] = corrupt_cells
    out = dict(headers=headers, rows=rows, repairs=repairs, profile=profile)
    if skipped:
        out["skipped_records"] = skipped
    if corrupt_cells:
        out["corrupt_cells"] = corrupt_cells
    return out


# ---- Zero-dependency OOXML (.xlsx) read-only decoder ----

_XML_UNSAFE = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.I)
_PCT_TRAVERSAL = re.compile(r"%(?:2e|2f|5c|00)", re.I)
_CELL_REF = re.compile(r"^([A-Z]{1,3})([1-9][0-9]*)$")


def _col_index(letters):
    num = 0
    for ch in letters:
        num = num * 26 + (ord(ch) - ord("A") + 1)
    return num


def _read_ooxml_part(archive, member):
    if member not in archive.namelist():
        raise ValueError("Missing workbook part " + member)
    raw = archive.read(member)
    enc = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    xml_text = raw.decode(enc)
    if "\x00" in xml_text or _XML_UNSAFE.search(xml_text):
        raise ValueError("Unsafe XML declaration inside workbook")
    return ET.fromstring(xml_text)


def _inspect_ooxml(archive):
    entries = archive.infolist()
    if len(entries) > 8000 or sum(item.file_size for item in entries) > 200 * 1024 * 1024:
        raise ValueError("Workbook archive exceeds safe inspection size")
    seen = set()
    for item in entries:
        name = item.filename
        if (item.orig_filename != name or name in seen or "\\" in name or ":" in name
                or any(part in ("", ".", "..") for part in name.rstrip("/").split("/"))
                or _PCT_TRAVERSAL.search(name)
                or stat.S_ISLNK(item.external_attr >> 16)
                or (item.flag_bits & 1)):
            raise ValueError("Unsafe or duplicate member in workbook archive")
        seen.add(name)
    wb = _read_ooxml_part(archive, "xl/workbook.xml")
    rels = _read_ooxml_part(archive, "xl/_rels/workbook.xml.rels")
    rel_map = {}
    shared_path = "xl/sharedStrings.xml" if "xl/sharedStrings.xml" in seen else None
    styles_path = "xl/styles.xml" if "xl/styles.xml" in seen else None
    for rel in rels.findall("{*}Relationship"):
        rid = rel.get("Id")
        target = rel.get("Target", "")
        mode = rel.get("TargetMode", "Internal")
        if not rid or rid in rel_map or mode != "Internal":
            raise ValueError("External or invalid workbook relationship")
        part = target.lstrip("/") if target.startswith("/") else "xl/" + target
        if not part.startswith("xl/") or ".." in part.split("/") or part not in seen:
            raise ValueError("Workbook relationship points outside archive or to missing part")
        kind = rel.get("Type", "").rsplit("/", 1)[-1]
        rel_map[rid] = (kind, part)
        if kind == "sharedStrings":
            shared_path = part
        elif kind == "styles":
            styles_path = part
    wb_pr = wb.find("./{*}workbookPr")
    date1904 = bool(wb_pr is not None and (wb_pr.get("date1904") or "").strip().lower() in ("1", "true"))
    sheets = {}
    for elem in wb.findall("./{*}sheets/{*}sheet"):
        name = elem.get("name")
        rids = [v for k, v in elem.attrib.items() if k == "id" or k.endswith("}id")]
        if not name or name in sheets or len(rids) != 1 or rids[0] not in rel_map:
            raise ValueError("Missing or duplicate worksheet entry")
        kind, part = rel_map[rids[0]]
        if kind in ("", "worksheet"):
            sheets[name] = part
    if not sheets or len(set(sheets.values())) != len(sheets):
        raise ValueError("Expected distinct worksheet parts")
    return sheets, shared_path, styles_path, date1904


def _is_xlsx_date_fmt(fmt_id, custom_fmts):
    if fmt_id in _XLSX_DATE_FMT_IDS:
        return True
    code = custom_fmts.get(fmt_id)
    if not code:
        return False
    cleaned = re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", code).split(";", 1)[0].lower()
    if any(ch in cleaned for ch in ("#", "0")) and not any(ch in cleaned for ch in ("y", "d", "h")):
        return False
    return bool(re.search(r"[yd]", cleaned) or ("h" in cleaned and "m" in cleaned))


def _xlsx_date_styles(archive, styles_path):
    if not styles_path:
        return set()
    root = _read_ooxml_part(archive, styles_path)
    custom = {}
    for nf in root.findall("./{*}numFmts/{*}numFmt"):
        fid = nf.get("numFmtId")
        if fid and fid.isdigit():
            custom[int(fid)] = nf.get("formatCode", "")
    date_xfs = set()
    for idx, xf in enumerate(root.findall("./{*}cellXfs/{*}xf")):
        fid = xf.get("numFmtId", "0")
        if fid.isdigit() and _is_xlsx_date_fmt(int(fid), custom):
            date_xfs.add(idx)
    return date_xfs


def _serial_to_iso(raw_val, date1904=False):
    try:
        val = Decimal(raw_val)
    except InvalidOperation:
        return raw_val
    if val < 0 or val > Decimal("2958465"):
        return raw_val
    days = int(val)
    frac = val - days
    if date1904:
        dt = datetime.date(1904, 1, 1) + datetime.timedelta(days=days)
    else:
        if days == 0:
            return raw_val
        base = datetime.date(1899, 12, 30) if days >= 60 else datetime.date(1899, 12, 31)
        dt = base + datetime.timedelta(days=days)
    if frac == 0:
        return dt.strftime("%Y-%m-%d")
    secs = int((frac * Decimal(86400)).to_integral_value())
    if secs >= 86400:
        dt += datetime.timedelta(days=1)
        secs -= 86400
    hh, rem = divmod(secs, 3600)
    mm, ss = divmod(rem, 60)
    return f"{dt:%Y-%m-%d}T{hh:02d}:{mm:02d}:{ss:02d}"


def _extract_rich_text(node):
    return "".join(t.text or "" for t in node.findall("./{*}t") + node.findall("./{*}r/{*}t"))


def list_workbook_sheets(path):
    file = Path(path)
    if file.is_symlink() or file.resolve() != file.absolute():
        raise ValueError("Workbook path must not redirect")
    with zipfile.ZipFile(file, "r") as archive:
        sheets, _, _, _ = _inspect_ooxml(archive)
        return list(sheets)


def decode_workbook(path, sheet=None, *, allow_cached_formulas=False,
                    skip_preamble_rows=0, skip_blank_rows=False,
                    skip_repeated_headers=False, skip_footer_prefixes=(),
                    allow_replacement_char=False, ragged_rows="retain"):
    """Read stored worksheet values directly from an .xlsx archive without Excel."""
    if skip_preamble_rows != "auto" and (not isinstance(skip_preamble_rows, int) or isinstance(skip_preamble_rows, bool) or skip_preamble_rows < 0):
        raise ValueError("skip_preamble_rows must be a non-negative integer or 'auto'")
    file = Path(path)
    if file.is_symlink() or file.resolve() != file.absolute():
        raise ValueError("Workbook path must not redirect")
    formula_warnings = []
    sparse_skipped = []
    with zipfile.ZipFile(file, "r") as archive:
        sheets, shared_path, styles_path, date1904 = _inspect_ooxml(archive)
        date_xfs = _xlsx_date_styles(archive, styles_path)
        if sheet is None:
            if len(sheets) != 1:
                raise ValueError("Select one worksheet with sheet")
            sheet = next(iter(sheets))
        if not isinstance(sheet, str) or sheet not in sheets:
            raise ValueError("Worksheet not found in workbook: " + str(sheet))
        shared = []
        if shared_path is not None:
            sst = _read_ooxml_part(archive, shared_path)
            shared = [_extract_rich_text(si) for si in sst.findall("{*}si")]
        sheet_xml = _read_ooxml_part(archive, sheets[sheet])
        sheet_data = sheet_xml.find("{*}sheetData")
        if sheet_data is None:
            raise ValueError("Workbook sheet is missing sheetData")
        raw_grid = []
        expected_row = 1
        max_width = 0
        for row_el in sheet_data.findall("{*}row"):
            r_attr = row_el.get("r")
            row_num = int(r_attr) if r_attr and r_attr.isdigit() else expected_row
            if row_num < expected_row or row_num > 1048576:
                raise ValueError("Duplicate or misordered worksheet row number")
            if row_num > expected_row:
                if not skip_blank_rows:
                    raise ValueError(f"Empty skipped worksheet row {expected_row} before row {row_num}")
                for missing_r in range(expected_row, row_num):
                    sparse_skipped.append(dict(raw_line=missing_r, reason="blank_row", raw_content=""))
                expected_row = row_num
            values = []
            for cell in row_el.findall("{*}c"):
                ref = cell.get("r")
                if ref is not None:
                    m = _CELL_REF.fullmatch(ref)
                    if not m or int(m[2]) != row_num:
                        raise ValueError("Invalid worksheet cell coordinate " + str(ref))
                    pos = _col_index(m[1])
                else:
                    pos = len(values) + 1
                if pos <= len(values) or pos > 16384:
                    raise ValueError("Misordered or oversized worksheet column index")
                values.extend([""] * (pos - len(values) - 1))
                formula_el = cell.find("{*}f")
                if formula_el is not None:
                    if not allow_cached_formulas:
                        raise ValueError(f"Formula cell at {sheet}!{ref or row_num}; supply stored values or enable allow_cached_formulas")
                    coord = ref or f"R{row_num}C{pos}"
                    v_text = cell.findtext("{*}v")
                    if v_text is None:
                        formula_warnings.append(f"Formula cell {sheet}!{coord} has no cached value; left empty")
                        values.append("")
                    else:
                        formula_warnings.append(f"Cached formula value read at {sheet}!{coord}")
                        values.append(v_text)
                    continue
                kind = cell.get("t", "n")
                if kind == "inlineStr":
                    inline = cell.find("{*}is")
                    val = "" if inline is None else _extract_rich_text(inline)
                else:
                    raw_val = cell.findtext("{*}v") or ""
                    if kind == "s":
                        if not raw_val.isdigit() or int(raw_val) >= len(shared):
                            raise ValueError("Invalid shared string index in worksheet")
                        val = shared[int(raw_val)]
                    elif kind == "n":
                        s_attr = cell.get("s")
                        if raw_val and s_attr and s_attr.isdigit() and int(s_attr) in date_xfs:
                            val = _serial_to_iso(raw_val, date1904=date1904)
                        else:
                            val = raw_val
                    elif kind in ("str", "d", "b", "e"):
                        val = raw_val
                    else:
                        raise ValueError("Unsupported worksheet cell type " + str(kind))
                values.append(val)
            if not any(c.strip() for c in values):
                if skip_blank_rows:
                    sparse_skipped.append(dict(raw_line=row_num, reason="blank_row", raw_content=""))
                    expected_row = row_num + 1
                    continue
                raise ValueError(f"Empty worksheet row {row_num}")
            max_width = max(max_width, len(values))
            if len(raw_grid) * max_width > 5_000_000:
                raise ValueError("Worksheet exceeds safe dense cell budget")
            raw_grid.append((row_num, values))
            expected_row = row_num + 1

    if not raw_grid:
        raise ValueError("Worksheet contains no usable rows")

    # Detect auto preamble on raw_grid if requested.
    preamble_rows = 0
    if skip_preamble_rows == "auto":
        for idx, (_, vals) in enumerate(raw_grid[:15]):
            nonempty = [v.strip() for v in vals if v.strip()]
            if len(nonempty) >= 2 and len(set(nonempty)) == len(nonempty):
                # Verify subsequent row has matching or overlapping width
                if idx + 1 < len(raw_grid) and len([v for v in raw_grid[idx + 1][1] if v != ""]) >= 1:
                    preamble_rows = idx
                    break
    else:
        preamble_rows = skip_preamble_rows

    initial_skipped = list(sparse_skipped)
    for row_num, vals in raw_grid[:preamble_rows]:
        initial_skipped.append(dict(raw_line=row_num, reason="preamble", raw_content=" | ".join(vals)))
    trimmed_grid = raw_grid[preamble_rows:]
    if not trimmed_grid:
        raise ValueError("Worksheet has no header after skipping preamble")
    header_width = len(trimmed_grid[0][1])
    padded_records = []
    for idx, (_, vals) in enumerate(trimmed_grid):
        if idx > 0 and len(vals) < header_width:
            # In OOXML, trailing empty cells in a row are legitimately omitted.
            padded_records.append(vals + [""] * (header_width - len(vals)))
        else:
            padded_records.append(vals)

    (headers, rows, repairs, malformed, skipped,
     corrupt_cells, extra_warnings, total_seen) = _apply_row_filters(
        padded_records,
        skip_preamble_rows=0,
        skip_blank_rows=skip_blank_rows,
        skip_repeated_headers=skip_repeated_headers,
        skip_footer_prefixes=skip_footer_prefixes,
        allow_replacement_char=allow_replacement_char,
        ragged_rows=ragged_rows,
        initial_skipped=initial_skipped,
        line_offset=preamble_rows,
    )
    all_warnings = formula_warnings + extra_warnings
    profile = dict(encoding="xlsx", encoding_route="ooxml", bom=False, delimiter=None,
                   delimiter_route=None, sheet=sheet, header_width=len(headers),
                   row_count=len(rows), malformed_rows=malformed, warnings=all_warnings,
                   repair_counts=dict(sorted(Counter(r["reason"] for r in repairs).items())))
    if skipped:
        profile["skipped_count"] = len(skipped)
        profile["physical_records"] = len(raw_grid) + len(sparse_skipped)
    if corrupt_cells:
        profile["corrupt_cells"] = corrupt_cells
    out = dict(headers=headers, rows=rows, repairs=repairs, profile=profile)
    if skipped:
        out["skipped_records"] = skipped
    if corrupt_cells:
        out["corrupt_cells"] = corrupt_cells
    return out


# ---- Read-only multi-format survey & starter plan generator ----

def _classify_cell_shape(text):
    t = text.strip()
    if not t:
        return "blank"
    up = t.upper()
    if up in ("NA", "N/A", "NULL", "NONE", "NAN", "NR", "-", "--", "—"):
        return "missing"
    if up in ("ND", "N.D.", "BDL", "BLQ", "NOT DETECTED"):
        return "ND"
    if re.fullmatch(r"-9{2,4}(?:\.0+)?", t):
        return "sentinel"
    if re.match(r"^[<>≤≥]", t):
        return "censored"
    if "±" in t or "+/-" in t:
        return "uncertainty"
    if (t.startswith("[") and t.endswith("]")) or re.search(r"\d\s*(?:–|—|~|to)\s*[+-]?\d", t):
        return "interval"
    if re.fullmatch(r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?", t):
        return "number"
    return "text"


def _is_summary_headers(headers):
    words = set()
    for h in headers:
        words.update(re.findall(r"[a-z]+", h.casefold()))
    joined = " ".join(headers)
    return bool(words & _SUMMARY_CENTRAL
                or (words & _SUMMARY_COUNTS and words & _SUMMARY_SPREAD)
                or re.search(r"均值|平均值?|中位数", joined)
                or ("样本量" in joined and re.search(r"标准差|标准误|四分位", joined)))


def _probe_one_source(path, rel_name, *, sheet=None, table=None):
    """Try strict decoding first, then resilient decoding so faults are reported explicitly."""
    suffix = path.suffix.lower()
    flags = {}
    strict_error = None
    try:
        if suffix == ".xlsx":
            decoded = decode_workbook(path, sheet=sheet)
        elif suffix in _DB_EXTS:
            decoded = decode_snapshot(path, table=table)
        else:
            decoded = decode_table(path)
    except ValueError as exc:
        strict_error = str(exc)
        flags = dict(skip_preamble_rows="auto", skip_blank_rows=True,
                     skip_repeated_headers=True,
                     skip_footer_prefixes=["Note:", "Notes:", "Source:", "注：", "备注："],
                     allow_replacement_char=True)
        if suffix == ".xlsx":
            flags["allow_cached_formulas"] = True
            decoded = decode_workbook(path, sheet=sheet, **flags)
        elif suffix in _DB_EXTS:
            decoded = decode_snapshot(path, table=table, skip_blank_rows=True,
                                      skip_repeated_headers=True,
                                      skip_footer_prefixes=flags["skip_footer_prefixes"],
                                      allow_replacement_char=True)
        else:
            decoded = decode_table(path, **flags)

    # Check if strict decode passed but repeated headers / blank / footer rows are still present inside rows.
    if strict_error is None and decoded["rows"]:
        has_blank = any(all(not c.strip() for c in r) for r in decoded["rows"])
        has_rep_hdr = any([c.strip() for c in r] == decoded["headers"] for r in decoded["rows"])
        has_footer = any(_matches_footer(r, ("Note:", "Notes:", "Source:", "注：", "备注：")) for r in decoded["rows"])
        if has_blank or has_rep_hdr or has_footer:
            flags = dict(skip_blank_rows=has_blank, skip_repeated_headers=has_rep_hdr,
                         skip_footer_prefixes=["Note:", "Notes:", "Source:", "注：", "备注："] if has_footer else [])
            if suffix == ".xlsx":
                decoded = decode_workbook(path, sheet=sheet, **flags)
            elif suffix in _DB_EXTS:
                decoded = decode_snapshot(path, table=table, **flags)
            else:
                decoded = decode_table(path, **flags)

    # Trim flags down to only those actually triggered.
    active_flags = {}
    reasons = {r["reason"] for r in decoded.get("skipped_records", [])}
    if "preamble" in reasons:
        active_flags["skip_preamble_rows"] = "auto"
    if "blank_row" in reasons:
        active_flags["skip_blank_rows"] = True
    if "repeated_header" in reasons:
        active_flags["skip_repeated_headers"] = True
    if "footer_note" in reasons:
        active_flags["skip_footer_prefixes"] = ["Note:", "Notes:", "Source:", "注：", "备注："]
    if decoded.get("corrupt_cells"):
        active_flags["allow_replacement_char"] = True
    if any("Cached formula" in w or "Formula cell" in w for w in decoded["profile"].get("warnings", [])):
        active_flags["allow_cached_formulas"] = True
    if decoded["profile"].get("malformed_rows"):
        active_flags["ragged_rows"] = "quarantine"
    return decoded, active_flags, strict_error


def _analyze_columns(headers, rows):
    n = len(rows)
    info = []
    for idx, name in enumerate(headers):
        col_vals = [r[idx] if idx < len(r) else "" for r in rows]
        nonempty = [v.strip() for v in col_vals if v.strip()]
        distinct = len(set(nonempty))
        shapes = Counter(_classify_cell_shape(v) for v in col_vals)
        units_found = set()
        for v in nonempty:
            if v in _KNOWN_UNIT_WORDS:
                units_found.add(v)
            for m in _SURVEY_UNIT_HINTS.finditer(v):
                units_found.add(m.group(0).strip())
        # Check header for embedded unit like "Temp (°C)"
        for token in re.findall(r"[^\s()\[\]（）]+", name):
            if token in _KNOWN_UNIT_WORDS:
                units_found.add(token)
        date_like = sum(1 for v in nonempty if re.fullmatch(
            r"\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}[-/.]\d{1,2}[-/.]\d{4}|\d{1,2}-[A-Za-z]{3}-\d{4}", v))
        words = set(re.findall(r"[a-z0-9]+", name.casefold()))
        is_unit_col = (bool(nonempty) and len(units_found) > 0 and all(v in _KNOWN_UNIT_WORDS for v in nonempty)) or bool(words & {"unit", "units"}) or "单位" in name
        is_disp = bool(words & _SUMMARY_SPREAD) or bool(re.search(r"标准差|标准误|四分位", name))
        is_dimless = bool(words & _DIMENSIONLESS_NAMES) or name.casefold() in _DIMENSIONLESS_NAMES or "样本量" in name
        info.append(dict(
            column=name, non_empty=len(nonempty), distinct=distinct,
            unique_ratio=round(distinct / max(1, n), 3),
            shapes=dict(shapes), units=sorted(units_found),
            is_unit_col=is_unit_col, is_dispersion=is_disp,
            is_dimensionless=is_dimless, is_date=date_like >= max(1, len(nonempty) // 2) and date_like > 0,
        ))
    return info


def _build_table_starter(rel_name, decoded, active_flags, *, sheet=None, table=None, table_id=None):
    headers = decoded["headers"]
    rows = decoded["rows"]
    cols = _analyze_columns(headers, rows)
    unit_cols = [c["column"] for c in cols if c["is_unit_col"]]
    date_cols = [c["column"] for c in cols if c["is_date"]]
    numeric_cols = [c for c in cols if not c["is_unit_col"] and not c["is_date"]
                    and (c["shapes"].get("number", 0) + c["shapes"].get("uncertainty", 0)
                         + c["shapes"].get("interval", 0) + c["shapes"].get("censored", 0)) > 0]
    text_key_cols = [c["column"] for c in cols if not c["is_unit_col"] and not c["is_date"]
                     and c not in numeric_cols]
    key_columns = text_key_cols[:2] or [headers[0]]
    summary_mode = _is_summary_headers(headers)

    def _pair_unit_col(col_name):
        if len(unit_cols) == 1:
            return unit_cols[0]
        if not unit_cols:
            return None
        col_idx = headers.index(col_name)
        col_tokens = set(re.findall(r"[a-z0-9]+", col_name.casefold())) - {"mean", "sd", "se", "sem", "avg", "std", "min", "max", "median"}
        for uc in unit_cols:
            uc_tokens = set(re.findall(r"[a-z0-9]+", uc.casefold())) - {"unit", "units", "uom"}
            if col_tokens and uc_tokens and (col_tokens & uc_tokens):
                return uc
        # Fall back to immediately adjacent unit column to the right
        if col_idx + 1 < len(headers) and headers[col_idx + 1] in unit_cols:
            return headers[col_idx + 1]
        return None

    measurements = {}
    for c in numeric_cols:
        if c["column"] in key_columns:
            continue
        binding = {"name": c["column"]}
        if c["is_dimensionless"]:
            binding["dimensionless"] = True
            binding["unit"] = "pH" if c["column"].casefold() == "ph" else "1"
            if c["column"].casefold() == "ph":
                binding["range"] = [0, 14]
        else:
            paired_uc = _pair_unit_col(c["column"])
            if paired_uc:
                binding["unit_column"] = paired_uc
            if len(c["units"]) == 1:
                binding["unit"] = c["units"][0]
            elif paired_uc:
                uc_info = next((x for x in cols if x["column"] == paired_uc), None)
                binding["unit"] = uc_info["units"][0] if (uc_info and uc_info["units"]) else "REVIEW_UNIT"
            elif c["units"]:
                binding["unit"] = c["units"][0]
            else:
                binding["unit"] = "REVIEW_UNIT"
        if c["is_dispersion"]:
            binding["scale_only"] = True
        measurements[c["column"]] = binding

    mapping = {
        "layout": "summary_table" if summary_mode else "wide",
        "key_columns": key_columns,
        "duplicate_strategy": "exact",
        "missing_codes": ["NA", "-999"],
        "measurements": measurements,
    }
    if summary_mode:
        mapping["column_annotations"] = "compact"
    if date_cols:
        mapping["date_columns"] = date_cols
    source_entry = {"file": rel_name, **active_flags}
    if sheet is not None:
        source_entry["sheet"] = sheet
    if table is not None:
        source_entry["table"] = table
    src_val = rel_name if (len(source_entry) == 1) else source_entry
    entry = {"source": src_val, "mapping": mapping}
    if table_id is not None:
        entry = {"id": table_id, **entry, "output_filename": f"cleaned/{table_id}.csv"}
    return entry, cols


def survey_inputs(target, *, redact=False, starter_out=None):
    """Inspect a file or input directory read-only and optionally emit a starter plan."""
    root = Path(target).resolve()
    files_to_scan = []
    if root.is_file():
        files_to_scan = [(root, root.name)]
    elif root.is_dir():
        for p in sorted(root.rglob("*")):
            if not p.is_file() or p.is_symlink():
                continue
            rel = p.relative_to(root).as_posix()
            if rel in ("task.md", "case.json") or rel.startswith("environment/"):
                continue
            if p.suffix.lower() in _TEXT_EXTS | _DB_EXTS | {".xlsx"}:
                files_to_scan.append((p, rel))
    else:
        raise ValueError("Survey target does not exist: " + str(target))

    lines = ["# culture-table-repair intake survey", ""]
    if not files_to_scan:
        lines.append("No delimited, SQLite or XLSX tables found.")
        return "\n".join(lines) + "\n", {}

    table_entries = []
    reference_entries = []
    for path, rel in files_to_scan:
        is_ref_doc = bool(_REFERENCE_FILE_RE.search(rel))
        suffix = path.suffix.lower()
        subtargets = []
        if suffix == ".xlsx":
            try:
                for sh in list_workbook_sheets(path):
                    subtargets.append((sh, None))
            except Exception as exc:
                lines += [f"## {rel}", "", f"- Unreadable workbook ({type(exc).__name__}): {exc}", ""]
                continue
        elif suffix in _DB_EXTS:
            try:
                for tbl in list_sqlite_tables(path):
                    subtargets.append((None, tbl))
            except Exception as exc:
                lines += [f"## {rel}", "", f"- Unreadable SQLite snapshot ({type(exc).__name__}): {exc}", ""]
                continue
        else:
            subtargets.append((None, None))

        for sh, tbl in subtargets:
            label = f"{rel}" + (f" [sheet={sh}]" if sh else f" [table={tbl}]" if tbl else "")
            lines.append(f"## {label}")
            lines.append("")
            try:
                decoded, active_flags, strict_err = _probe_one_source(path, rel, sheet=sh, table=tbl)
            except Exception as exc:
                lines += [f"- Probe failed ({type(exc).__name__}): {exc}", ""]
                continue
            prof = decoded["profile"]
            summary_flag = _is_summary_headers(decoded["headers"])
            lines.append(
                f"- Encoding: `{prof['encoding']}` ({prof['encoding_route']}), "
                f"delimiter: `{prof['delimiter']}`, rows: **{prof['row_count']}**, "
                f"columns: **{prof['header_width']}**, summary-like: `{summary_flag}`"
            )
            if strict_err:
                lines.append(f"- Structural faults detected (strict decode failed: `{strict_err}`)")
            if active_flags:
                lines.append(f"- Recommended intake options: `{json.dumps(active_flags, ensure_ascii=False)}`")
            if decoded.get("skipped_records"):
                rc = Counter(s["reason"] for s in decoded["skipped_records"])
                lines.append(f"- Skipped structural records: `{dict(rc)}`")
            if prof.get("warnings"):
                lines.append(f"- Warnings: {len(prof['warnings'])} (first: `{prof['warnings'][0]}`)")
            lines.append("")

            tid = re.sub(r"[^a-zA-Z0-9_]+", "_", Path(rel).stem + (f"_{sh}" if sh else f"_{tbl}" if tbl else "")).strip("_").lower() or "table"
            starter_entry, col_info = _build_table_starter(rel, decoded, active_flags, sheet=sh, table=tbl, table_id=tid)
            if is_ref_doc:
                lines.append("- Note: filename looks like a reference/dictionary table (excluded from starter data tables unless no other data tables exist).")
                lines.append("")
                reference_entries.append(starter_entry)
            else:
                table_entries.append(starter_entry)

            # Sample rows (first 5 real rows unless --redact is set)
            preview_limit = 3 if redact else 5
            lines.append("### Sample rows" + (" (redacted shapes)" if redact else " (first 5 rows)"))
            lines.append("")
            lines.append("| # | " + " | ".join(h.replace("|", "\\|") for h in decoded["headers"]) + " |")
            lines.append("|---:|" + "---|" * len(decoded["headers"]))
            for idx, r in enumerate(decoded["rows"][:preview_limit], 1):
                cells = []
                for c_idx in range(len(decoded["headers"])):
                    raw_c = r[c_idx] if c_idx < len(r) else ""
                    shown = _classify_cell_shape(raw_c) if redact else (raw_c[:45] + "…" if len(raw_c) > 48 else raw_c)
                    cells.append(shown.replace("|", "\\|").replace("\r", " ").replace("\n", " "))
                lines.append(f"| {idx} | " + " | ".join(cells) + " |")
            lines.append("")

            lines.append("### Column profile")
            lines.append("")
            lines.append("| Column | Non-empty | Distinct | Units observed | Dominant shapes | Hints |")
            lines.append("|---|---:|---:|---|---|---|")
            for c in col_info:
                hints = []
                if c["is_unit_col"]:
                    hints.append("unit_column")
                if c["is_dispersion"]:
                    hints.append("dispersion(scale_only)")
                if c["is_dimensionless"]:
                    hints.append("dimensionless")
                if c["is_date"]:
                    hints.append("date")
                if c["unique_ratio"] == 1.0 and c["non_empty"] > 0:
                    hints.append("unique_key_candidate")
                shapes_str = ", ".join(f"{k}:{v}" for k, v in sorted(c["shapes"].items()))
                units_str = ", ".join(c["units"]) or "—"
                lines.append(
                    f"| {c['column'].replace('|', '\\|')} | {c['non_empty']} | {c['distinct']} | "
                    f"{units_str} | {shapes_str} | {', '.join(hints) or '—'} |"
                )
            lines.append("")

    active_entries = table_entries or reference_entries
    if len(active_entries) == 1:
        starter = {k: v for k, v in active_entries[0].items() if k not in ("id", "output_filename")}
    else:
        seen_ids = {}
        for item in active_entries:
            base = item["id"]
            count = seen_ids.get(base, 0) + 1
            seen_ids[base] = count
            if count > 1:
                item["id"] = f"{base}_{count}"
                item["output_filename"] = f"cleaned/{item['id']}.csv"
        starter = {"tables": active_entries}

    if starter_out is not None:
        out_path = Path(starter_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(starter, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return "\n".join(lines) + "\n", starter


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Inspect table encoding, delimiter, field widths and text repairs.")
    parser.add_argument("table", type=Path, help="Table file or input directory (with --survey)")
    parser.add_argument("--encoding", help="Explicit source text encoding")
    parser.add_argument("--delimiter", help="Single character separating fields")
    parser.add_argument("--sqlite-table", help="SQLite table name")
    parser.add_argument("--sheet", help="XLSX worksheet name")
    parser.add_argument("--survey", action="store_true", help="Print a Markdown survey across a file or directory")
    parser.add_argument("--starter-out", type=Path, help="Write a draft columns.starter.json plan")
    parser.add_argument("--redact", action="store_true", help="Mask sample cell text in --survey output")
    opts = parser.parse_args()
    try:
        if opts.survey or opts.starter_out:
            report_md, _ = survey_inputs(opts.table, redact=opts.redact, starter_out=opts.starter_out)
            print(report_md, end="")
        elif opts.sqlite_table or opts.table.suffix.lower() in _DB_EXTS:
            inspected = decode_snapshot(opts.table, opts.sqlite_table)
            print(json.dumps({key: inspected[key] for key in ("profile", "headers", "repairs")}, indent=2))
        elif opts.sheet or opts.table.suffix.lower() == ".xlsx":
            inspected = decode_workbook(opts.table, opts.sheet)
            print(json.dumps({key: inspected[key] for key in ("profile", "headers", "repairs")}, indent=2))
        else:
            inspected = decode_table(opts.table, opts.encoding, opts.delimiter)
            print(json.dumps({key: inspected[key] for key in ("profile", "headers", "repairs")}, indent=2))
    except (OSError, ValueError, zipfile.BadZipFile, ET.ParseError) as exc:
        parser.error(str(exc))
    sys.exit(0)
