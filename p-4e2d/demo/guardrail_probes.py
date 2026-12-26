import sys; sys.dont_write_bytecode = True

# Offline synthetic guardrail probes for figure edits and their review evidence.

from pathlib import Path
import secrets
import shutil
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
try:
    import proof_labels as proof
finally:
    sys.path.pop(0)


def probes(scratch):
    original = (b'<svg xmlns="http://www.w3.org/2000/svg" width="480" height="240">'
                b'<text id="axis" x="30" y="60">Predicted yeld 4 mg/L</text></svg>')
    approved = "Predicted yield 4 mg/L"
    patch = dict(tag="axis", zone=[25, 36, 235, 66], was="Predicted yeld 4 mg/L",
                 copy={"en": approved})
    size = proof.svg_size(original)

    def plan(text=approved, avoid=None):
        job = dict(edition="en", patches=[dict(patch, copy={"en": text})], avoid=avoid or [])
        return proof.plan_sheet(job, size, True)[1]

    # Confirm that the clean correction, review tiles and transcription all agree.
    rows = plan()
    candidate = proof.revise_vector(original, rows)
    tiles = proof.vector_tiles(original, candidate, rows, scratch)
    proof.vector_tiles(original, candidate, rows, scratch, verify=True)
    seal = proof.digest(candidate)
    reading = dict(fingerprint=seal, readings={"axis": {"observed_text": approved}})
    proof.examine(reading, seal, rows)

    def swapped_tile():
        pair = tiles["axis"]
        shutil.copyfile(scratch / pair["prior"]["file"], scratch / pair["revised"]["file"])
        proof.vector_tiles(original, candidate, rows, scratch, verify=True)

    return [
        ("Mixed-language English label", "Language lock", lambda: plan(approved + " \u91cf")),
        ("Dropped prediction qualifier", "Scientific qualifier", lambda: plan("Yield 4 mg/L")),
        ("Changed concentration unit", "Scientific qualifier", lambda: plan("Predicted yield 4 g/L")),
        ("Label covers a protected marker", "Overlapping edit", lambda: plan(avoid=[[225, 50, 240, 70]])),
        ("Stale reviewer transcription", "Read-back is stale",
         lambda: proof.examine(reading, proof.digest(original), rows)),
        ("Original tile substituted for the correction", "review tile changed", swapped_tile),
    ]


def main():
    scratch = Path(tempfile.gettempdir()).resolve() / ("glyph-probes-" + secrets.token_hex(6))
    scratch.mkdir()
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
