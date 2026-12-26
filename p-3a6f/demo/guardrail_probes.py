import sys; sys.dont_write_bytecode = True

# Offline synthetic guardrail probes for slide preservation and linked chart data.

from pathlib import Path
import secrets
import shutil
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "tests")]
try:
    import revise_slides as editor
    from cache_pair import audit_point, revise_point
    # Reuse the small in-memory OPC fixtures without invoking the test runner.
    from test_cache_pair import PAGE, CHART, WORKBOOK, SHEET, pack, unpack
    from test_delivery_safeguards import package
finally:
    del sys.path[:2]


def probes(scratch):
    source = package()
    before = scratch / "original.pptx"
    after = scratch / "review.pptx"
    before.write_bytes(pack(source))
    op = dict(action="point", shape_id=3, series=1, point=2, old=3.125, new=4.25)
    updated = {**source, **revise_point(source, PAGE, op)}
    after.write_bytes(pack(updated))
    reopened = editor.read_archive(after)
    audit_point(reopened, PAGE, op)
    editor.verify_xml(before, after, set(), "surgical_edit")

    def review(part, payload, touched):
        after.write_bytes(pack({**source, part: payload}))
        editor.verify_xml(before, after, touched, "surgical_edit")

    def formula_edit():
        book = unpack(source[WORKBOOK])
        book[SHEET] = book[SHEET].replace(b"<v>3.125", b"<f>AVERAGE(A7:B7)</f><v>3.125", 1)
        revise_point({**source, WORKBOOK: pack(book)}, PAGE, op)

    master = "ppt/slideMasters/design.xml"
    altered = source[PAGE].replace(b"by strain", b"by group")
    active = altered.replace(b"<a:bodyPr/>", b"<a:bodyPr><a:spAutoFit/></a:bodyPr>", 1)
    return [
        ("Untouched slide text drift", "Unexpected slide XML", lambda: review(PAGE, altered, set())),
        ("Frozen master drift", "Master, layout or theme", lambda: review(master, b"<design changed='1'/>", {1})),
        ("Stale chart cache", "Chart cache does not match",
         lambda: audit_point({**reopened, CHART: source[CHART]}, PAGE, op)),
        ("Stale embedded worksheet", "Embedded reading disagrees",
         lambda: audit_point({**reopened, WORKBOOK: source[WORKBOOK]}, PAGE, op)),
        ("Formula overwritten by a scalar", "overwrite a formula", formula_edit),
        ("Active AutoFit on a revised page", "Active AutoFit", lambda: review(PAGE, active, {1})),
    ]


def main():
    scratch = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
    scratch.mkdir(parents=True, exist_ok=True)
    scratch = scratch.resolve()
    passed = 0
    try:
        for name, expected, inject in probes(scratch):
            try:
                inject()
            except ValueError as problem:
                if expected in str(problem):
                    passed += 1
                    print("PASS", name)
                    continue
                print("FAIL", name, problem)
            else:
                print("FAIL", name, "was accepted")
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    print(f"GUARDRAIL PROBES: {passed}/6 passed")
    return 0 if passed == 6 and not scratch.exists() else 1


if __name__ == "__main__":
    sys.exit(main())
