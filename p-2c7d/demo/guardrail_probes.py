import sys; sys.dont_write_bytecode = True

from pathlib import Path
import secrets
import shutil
import tempfile
import xml.etree.ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import master_map
import migration
import review


def reject(reason, check, *args):
    try:
        check(*args)
    except ValueError as error:
        if reason not in str(error):
            raise
        return
    raise AssertionError("The injected fault was accepted")


def migrate_control(root):
    """Use the production transfer and reopen checks without a slide renderer."""
    if migration.Presentation is None:
        raise RuntimeError("Install python-pptx for the offline slide probes")
    canvas, old, saved = (root / name for name in ("canvas.pptx", "prior.pptx", "saved.pptx"))
    source = migration.Presentation()
    first = source.slides.add_slide(source.slide_layouts[1])
    first.placeholders[1].text = "Archived titer 8.20 g/L"
    first.notes_slide.notes_text_frame.text = "Confirm the recorded units."
    second = source.slides.add_slide(source.slide_layouts[1])
    second.shapes.title.text = "Draft heading"
    source.save(str(old))
    deck = migration.Presentation()
    deck.save(str(canvas))
    profile = master_map.probe(canvas, 1)
    plan = [{"mode": "keep"}, {"mode": "edit", "updates": {"title": "Archive summary"}}]
    transfers, *_ = migration.migrate(deck, source, plan, [profile, profile], {}, "Arial")
    deck.save(str(saved))
    migration.transplant(saved, canvas, old, transfers)
    master_map.preserve(canvas, saved)
    migration.compare_prior(old, saved, plan)
    return canvas, old, saved, profile, plan


def probes(root):
    canvas, old, saved, profile, plan = migrate_control(root)
    original = migration.contents(saved)
    trial = root / "altered.pptx"

    def alter(part, data):
        if original[part] == data:
            raise AssertionError("Fault injection left the original bytes intact")
        with ZipFile(trial, "w", ZIP_DEFLATED) as archive:
            for name, payload in original.items():
                archive.writestr(name, data if name == part else payload)

    def unit_drift():
        quote = "The archived titer was 8.20 g/L."
        (root / "archive.txt").write_bytes(quote.encode())
        page = dict(form="briefing", headline="Results", points=["Archived readings"], notes=quote,
                    evidence=[dict(source="archive.txt", page=1, quote=quote)])
        review.citations(page, root, 1)
        page["notes"] = quote.replace("g/L", "mg/L")
        reject("Unsupported number, unit or figure ID", review.citations, page, root, 1)

    def stale_title():
        page = migration.Presentation(str(old)).slides[1]
        stale = dict(mode="edit", updates={"title": {"old": "Wrong draft", "text": "Archive summary"}})
        reject("stale placeholder text", migration._changes, page, stale)

    def changed_reading():
        part = "ppt/slides/slide1.xml"
        alter(part, original[part].replace(b"8.20", b"8.02"))
        reject("Scientific object or placeholder changed", migration.compare_prior, old, trial, plan)

    def inherited_bounds():
        part = "ppt/slides/slide2.xml"
        page = ET.fromstring(original[part])
        props = page.find(".//" + migration.P + "sp/" + migration.P + "spPr")
        props.remove(props.find(migration.A + "xfrm"))
        alter(part, ET.tostring(page))
        reject("Missing explicit placeholder bounds", migration.compare_prior, old, trial, plan)

    def edited_notes():
        part = next(name for name in original if name.endswith("/notesSlides/notesSlide1.xml"))
        alter(part, original[part].replace(b"Confirm", b"Ignore"))
        reject("Notes, media or chart payload changed", migration.compare_prior, old, trial, plan)

    def master_drift():
        part = profile["master_part"]
        alter(part, original[part] + b"\n")
        if master_map.probe(trial, 1)["hashes"] == profile["hashes"]:
            raise AssertionError("Master drift went undetected")
        master_map.preserve(canvas, trial)
        if master_map.probe(trial, 1)["hashes"] != profile["hashes"]:
            raise AssertionError("Master bytes were not restored")

    return [("changed spoken units", unit_drift), ("stale title edit", stale_title),
            ("altered reading on a kept slide", changed_reading), ("missing title transform", inherited_bounds),
            ("edited notes payload", edited_notes), ("master byte drift", master_drift)]


def main():
    root = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
    root.mkdir(parents=True, exist_ok=True)
    root = root.resolve()
    passed = 0
    try:
        for name, check in probes(root):
            try:
                check()
            except Exception as error:
                print("FAIL", name, "-", error)
            else:
                passed += 1
                print("PASS", name)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    print(f"GUARDRAIL PROBES: {passed}/6 passed")
    return 0 if passed == 6 and not root.exists() else 1


if __name__ == "__main__":
    raise SystemExit(main())
