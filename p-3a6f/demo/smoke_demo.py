import sys; sys.dont_write_bytecode = True

import secrets
import shutil
"""Build a local teaching example, apply two edits and replay the release from v0."""
import json
from pathlib import Path
import subprocess
import tempfile
from zipfile import ZipFile

try:
    from pptx import Presentation
    from pptx.util import Pt
except ImportError:
    Presentation = None


def create_example(path):
    if Presentation is None:
        # A minimal OPC fixture exercises the surgical reader without a presentation library.
        slide = ('<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                 '<p:cSld><p:spTree><p:sp><p:nvSpPr><p:cNvPr id="2" name="Heading"/></p:nvSpPr>'
                 '<p:txBody><a:bodyPr/><a:p><a:r><a:rPr b="1"/><a:t>Titer</a:t></a:r>'
                 '<a:r><a:t> by strain</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>')
        with ZipFile(path, "w") as deck:
            deck.writestr("ppt/presentation.xml",
                          '<presentation xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                          '<sldIdLst><sldId id="256" r:id="rId1"/></sldIdLst></presentation>')
            deck.writestr("ppt/_rels/presentation.xml.rels",
                          '<Relationships><Relationship Id="rId1" Type="internal/slide" '
                          'Target="slides/slide1.xml"/></Relationships>')
            deck.writestr("ppt/slides/slide1.xml", slide)
        return
    book = Presentation()
    for name in ("Heading", "Control"):
        page = book.slides.add_slide(book.slide_layouts[6])
        shape = page.shapes.add_textbox(Pt(60), Pt(110), Pt(590), Pt(80))
        shape.name = name
        p = shape.text_frame.paragraphs[0]
        for bold, text in ((True, "Titer"), (False, " by strain" if name == "Heading" else " reference")):
            run = p.add_run()
            run.text = text
            run.font.size = Pt(28)
            run.font.bold = bold
    book.save(str(path))


def main():
    script = Path(__file__).resolve().parents[1] / "scripts" / "revise_slides.py"
    temp = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
    temp.mkdir(parents=True, exist_ok=True)
    try:
        root = Path(temp)
        raw, work, final = [root / name for name in ("original", "work", "output")]
        raw.mkdir()
        create_example(raw / "assays.pptx")
        changes = [dict(page=1, action="replace", shape="Heading", old="Titer by strain",
                        new="Final titer by strain"),
                   dict(page=1, action="paragraph", shape="Heading", paragraph=1,
                        new="Final titer by strain")]
        case = dict(case_id="demo-F07", starting="assays.pptx", edits=changes)
        (raw / "case.json").write_bytes(json.dumps(case).encode())
        (raw / "task.md").write_bytes(b"Review a synthetic academic slide.")
        interpreter = [sys.executable, "-B"]
        if Presentation is None:
            interpreter.append("-S")
        subprocess.run([*interpreter, str(script), "--inbox", str(raw), "--bench", str(work),
                        "--release", str(final)], check=True, timeout=160)
        receipt = json.loads((final / "result.json").read_bytes())
        assert receipt["status"] == "completed" and receipt["unchanged_verified"]
        assert (raw / "assays.pptx").read_bytes() == (final / "versions/v0/slides.pptx").read_bytes()
        assert (final / "versions/v1/slides.pptx").read_bytes() == (final / "versions/v2/slides.pptx").read_bytes()
        replay = root / "replayed"
        subprocess.run([*interpreter, str(final / "reproduce.py"), "--release", str(replay)],
                       check=True, timeout=160)
        assert (replay / "revised.pptx").read_bytes() == (final / "revised.pptx").read_bytes()
        print("Verified a styled edit, a no-op, the source snapshot and a byte-identical standalone replay.")
    finally:
        shutil.rmtree(temp, ignore_errors=True)


if __name__ == "__main__":
    main()
