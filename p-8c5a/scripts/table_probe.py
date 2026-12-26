import sys; sys.dont_write_bytecode = True

import argparse
from contextlib import closing
import sqlite3
import codecs
from collections import Counter
import csv
import io
import json
from pathlib import Path
import re


_SIGNATURES = (
    (codecs.BOM_UTF32_LE, "utf-32-le"), (codecs.BOM_UTF32_BE, "utf-32-be"),
    (codecs.BOM_UTF8, "utf-8"), (codecs.BOM_UTF16_LE, "utf-16-le"),
    (codecs.BOM_UTF16_BE, "utf-16-be"),
)
_FULLWIDTH = {i: i - 0xFEE0 for i in range(0xFF01, 0xFF5F)}
_FULLWIDTH[0x3000] = ord(" ")
_SEPARATORS = (",", "\t", ";", "|")
_CJK = re.compile(r"[\u3400-\u9fff]")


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
        # A single Windows degree sign followed by C can also form a GB character.
        count = len(_CJK.findall(chinese))
        name = "gb18030" if count >= 2 or any(ord(c) > 65535 for c in chinese) else "cp1252"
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
    change("fullwidth_ascii", value.translate(_FULLWIDTH))
    if row == 0:
        change("header_padding", value.strip())
    return value


def decode_table(path, encoding=None, delimiter=None):
    """Return strings and a review trail. Data ordinals count CSV records, not physical lines."""
    text, name, route, bom, warnings = _choose_codec(Path(path).read_bytes(), encoding)
    if not text or "\x00" in text or "\ufffd" in text:
        raise ValueError("Empty input, null bytes or irreversible replacement characters")
    # Remove the prefix before parsing so the first quoted field remains quoted.
    prefix = "\ufeff" if bom else ""
    for marker in ("\ufeff", "ï»¿"):
        if text.startswith(marker):
            prefix += marker
            text = text[len(marker):]
    separator, selection = _separator(text, delimiter)
    rows, repairs, malformed = [], [], []
    headers = []
    for ordinal, values in enumerate(_records(text, separator)):
        if ordinal == 0 and values:
            values[0] = prefix + values[0]
        normalized = [_normalize(field, ordinal, j, repairs) for j, field in enumerate(values, 1)]
        if ordinal == 0:
            headers = normalized
            if len(headers) < 2 or any(not x or not x.isprintable() for x in headers):
                raise ValueError("Expected at least two printable, nonempty headers")
            if len(set(headers)) != len(headers):
                raise ValueError("Duplicate header after text repair")
        else:
            if len(normalized) != len(headers):
                malformed.append(ordinal)
            rows.append(normalized)
    if not headers:
        raise ValueError("Table has no header")
    profile = dict(encoding=name, encoding_route=route, bom=bom, delimiter=separator,
                   delimiter_route=selection, header_width=len(headers), row_count=len(rows),
                   malformed_rows=malformed, warnings=warnings,
                   repair_counts=dict(sorted(Counter(r["reason"] for r in repairs).items())))
    return dict(headers=headers, rows=rows, repairs=repairs, profile=profile)


def decode_snapshot(path, table):
    """Read a single ordinary SQLite table, with no journal writes or implicit row conversion."""
    file = Path(path).resolve()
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
            repairs, rows = [], []
            headers = [_normalize(column[0], 0, i, repairs) for i, column in enumerate(cursor.description, 1)]
            if len(set(headers)) != len(headers) or not all(s and s.isprintable() for s in headers):
                raise ValueError("Duplicate or invalid SQLite column after repair")
            for row, raw in enumerate(cursor, 1):
                fields = []
                for col, cell in enumerate(raw, 1):
                    if isinstance(cell, bytes):
                        raise ValueError("Map text or numeric SQLite fields, excluding BLOB columns")
                    if cell is None:
                        repairs.append(dict(row=row, column=col, reason="sql_null", before=None, after=""))
                    fields.append(_normalize("" if cell is None else str(cell), row, col, repairs))
                rows.append(fields)
    except sqlite3.Error as exc:
        raise ValueError("Unreadable assay database") from exc
    profile = dict(encoding="sqlite", encoding_route="snapshot", delimiter=None, delimiter_route=None,
                   table=table, header_width=len(headers), row_count=len(rows), malformed_rows=[],
                   warnings=[], repair_counts=dict(Counter(r["reason"] for r in repairs)))
    return dict(headers=headers, rows=rows, repairs=repairs, profile=profile)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Inspect table encoding, delimiter, field widths and text repairs.")
    parser.add_argument("table", type=Path)
    parser.add_argument("--encoding", help="Explicit source text encoding")
    parser.add_argument("--delimiter", help="Single character separating fields")
    parser.add_argument("--sqlite-table")
    opts = parser.parse_args()
    try:
        inspected = (decode_snapshot(opts.table, opts.sqlite_table) if opts.sqlite_table
                     else decode_table(opts.table, opts.encoding, opts.delimiter))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps({key: inspected[key] for key in ("profile", "headers", "repairs")}, indent=2))
    sys.exit(0)
