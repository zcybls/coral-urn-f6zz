import sys; sys.dont_write_bytecode = True

"""Inject faults into an offline synthetic SVG series and its worksheet."""

from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
try:
    import series_plan as plan
    import unify_svg_series as engine
except ImportError as exc:
    raise ImportError("Keep the SVG series scripts together") from exc
finally:
    sys.path.pop(0)


ART = (b'<svg xmlns="http://www.w3.org/2000/svg" width="360" height="120">'
       b'<defs><symbol id="sensor" viewBox="0 0 20 20"><circle cx="10" cy="10" r="8"/></symbol></defs>'
       b'<use href="#sensor" x="16" y="30" width="40" height="40"/>'
       b'<line x1="65" y1="50" x2="150" y2="50" stroke="black"/>'
       b'<text x="170" y="55">OD600, 4 h</text></svg>')
STYLE = {"palette": ["#0072b2"], "text_color": "#172638"}


def audit_fault(expected, old=None, new=None, required=1):
    paint = engine.validate_style(plan.style_fields(STYLE))
    source, raw, _ = engine.unify(ART, paint, {}, (None, {}))
    engine.audit_markup(source, raw, paint, {}, {"sensor": 1})
    if old is not None:
        if old not in raw:
            raise AssertionError("Fault target missing from the valid panel")
        raw = raw.replace(old, new)
    try:
        engine.audit_markup(source, raw, paint, {}, {"sensor": required})
    except ValueError as exc:
        if expected not in str(exc):
            raise
    else:
        raise AssertionError("The altered panel passed its audit")


def worksheet_precedence(root):
    inbox, work, out = (root / name for name in ("input", "work", "output"))
    inbox.mkdir()
    work.mkdir()
    engine.save(inbox / "case.json", {"case_id": "worksheet-probe"})
    engine.save(inbox / "style.json", {"palette": ["#ee4400"]})
    engine.save(inbox / "assets_map.json", {"old": "unavailable.svg"})
    engine.save(inbox / "style_lock.json", STYLE)
    engine.save(inbox / "symbol_registry.json", {"format": "svg-symbols-v1", "symbols": {}})
    (inbox / "chosen.svg").write_bytes(ART)
    (inbox / "draft.svg").write_bytes(ART)
    engine.save(work / "series.json", {"inherit": True, "panels": [
        {"slug": "approved", "source": "chosen.svg", "required_counts": {"sensor": 1}}]})
    proc = subprocess.run([sys.executable, "-B", "-S", engine.__file__, "--inbox", str(inbox),
                           "--bench", str(work), "--release", str(out), "--worksheet", "series.json"],
                          capture_output=True, timeout=30)
    if proc.returncode:
        raise AssertionError(proc.stderr.decode(errors="replace").strip())
    result = engine.read_json(out / "result.json")
    if (result["style_lock"]["primary_palette"] != STYLE["palette"] or result["asset_catalog"] or
            [x["slug"] for x in result["channel_log"]] != ["approved"] or
            not (out / "approved.svg").is_file()):
        raise AssertionError("Loose input files displaced the selected locks or panel")


def main():
    root = Path(tempfile.gettempdir()) / ("svg-probes-" + secrets.token_hex(6))
    root.mkdir()
    probes = [
        ("Off-palette ink", lambda: audit_fault("Off-palette", b"#172638", b"#ff0000")),
        ("Changed time point", lambda: audit_fault("Scientific label", b"4 h", b"8 h")),
        ("Displaced connector endpoint", lambda: audit_fault("geometry", b'x2="150"', b'x2="220"')),
        ("Broken symbol reference", lambda: audit_fault("Broken SVG", b'href="#sensor"', b'href="#lost"')),
        ("Missing second sensor", lambda: audit_fault("Wrong number of instances", required=2)),
        ("Worksheet takes priority over stale defaults", lambda: worksheet_precedence(root)),
    ]
    passed = 0
    try:
        for name, probe in probes:
            try:
                probe()
            except Exception as exc:
                print(f"FAIL  {name} ({exc})", file=sys.stderr)
            else:
                passed += 1
                print(f"PASS  {name}")
    finally:
        shutil.rmtree(root, ignore_errors=True)
    print(f"GUARDRAIL PROBES: {passed}/{len(probes)} passed")
    return 0 if passed == len(probes) == 6 and not root.exists() else 1


if __name__ == "__main__":
    sys.exit(main())
