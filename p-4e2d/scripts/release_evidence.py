import sys; sys.dont_write_bytecode = True

import csv
from io import StringIO
import json
from pathlib import Path


EVIDENCE_NAMES = {"report.md", "labels.csv", "reproduce.py"}


def allowed_files(contract):
    """An expected file is a requirement. Only an explicit allowlist is a ceiling."""
    if not isinstance(contract, dict) or contract.get("allowed_files") is None:
        return None
    names = contract["allowed_files"]
    if not isinstance(names, list):
        raise ValueError("Use a list of filenames for allowed_files")
    if not names or "*" in names:
        return None
    allowed = set()
    for entry in names:
        if isinstance(entry, dict):
            entry = entry.get("path", entry.get("filename", entry.get("file", entry.get("value"))))
        if not isinstance(entry, str):
            raise ValueError("Invalid allowed filename")
        name = entry.replace("\\", "/").removeprefix("/app/output/")
        if not name or "/" in name or ":" in name or name in (".", ".."):
            raise ValueError("Use flat artifact names in allowed_files")
        allowed.add(name)
    return allowed


def publish(artifacts, release, bench, allowed, writer):
    targets = []
    for name, content in artifacts.items():
        root = release if allowed is None or name in allowed else bench
        file = root / name
        if file.is_symlink() or file.resolve().parent != root:
            raise ValueError("Unsafe evidence destination")
        targets.append((file, content))
    for file, content in targets:
        writer(file, content)


def cell(value):
    return str(value).replace("\\", "\\\\").replace("|", "\\|").replace("\n", "<br>")


def replay_source(job, proof, leaf):
    """Bundle the small verification kernel so the package is unnecessary at replay."""
    scripts = Path(__file__).resolve().parent
    tiles = (scripts / "review_tiles.py").read_text(encoding="utf-8").split('if __name__ ==')[0]
    engine = (scripts / "proof_labels.py").read_text(encoding="utf-8")
    imports = engine.split("try:\n    from review_tiles")[0]
    kernel = engine[engine.index("try:\n    from PIL"):engine.index("def contract_parts(")]
    settings = json.dumps([job, proof, leaf], ensure_ascii=True)
    return (tiles + "\n" + imports + kernel + "\nSETTINGS = " + repr(settings) + "\n" + REPLAY).encode()


REPLAY = r'''
def replay():
    parser = argparse.ArgumentParser(description="Recheck the original input and the attested figure.")
    parser.add_argument("--inbox", "--input", type=Path, default=Path("/input"))
    parser.add_argument("--release", "--output", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--bench", "--work", type=Path, default=Path("/app/work"))
    args = parser.parse_args()
    job, proof, name = json.loads(SETTINGS)
    hashes = inventory(args.inbox)
    demand(hashes == proof["source_hashes"], "Input bytes changed")
    def locate(leaf):
        roots = (args.release.resolve(), args.bench.resolve())
        return next((contained(p, leaf) for p in roots if (p / leaf).is_file()), roots[0] / leaf)
    raw = locate(name).read_bytes()
    demand(load_record(locate(proof["labels_filename"])) == proof, "Review record changed")
    session = digest(json.dumps([hashes, job], sort_keys=True).encode())
    seal = digest(session.encode() + raw)
    demand(seal == proof["fingerprint"], "Published image changed")
    original = contained(args.inbox.resolve(), job["artwork"]).read_bytes()
    vector = name.lower().endswith(".svg")
    if vector and original.startswith((b"\xff\xfe", b"\xfe\xff", b"\0\0\xfe\xff")):
        original = re.sub(r"^\s*<\?xml[^?]*\?>", "", text_bytes(original)).encode("utf-8")
    policy = proof["pixel_guard"]["policy"]
    before = None if policy == "svg_source" else read_pixels(original, vector)
    _, rows, _ = plan_sheet(job, svg_size(original) if before is None else before.size, vector)
    demand(rows == proof["edits"], "Edit plan changed")
    if proof["visual_verified"]:
        examine(dict(fingerprint=proof["fingerprint"], readings=proof["readings"]), seal, rows)
    else:
        labels = proof["labels"]
        demand([entry["id"] for entry in labels] == list(rows), "Changed label coverage")
        for entry in labels:
            tag = entry["id"]
            source = entry["actual_text_source"]
            expected = "\n".join(rows[tag]["lines"])
            actual = entry["actual_text"]
            demand(entry["expected_text"] == expected, "Approved copy changed")
            if source == "ocr":
                demand(proof["readings"][tag]["observed_text"] == actual == entry["observed_text"],
                       "OCR transcript changed")
            else:
                demand(source in ("validated_plan", "rendered_lines", "svg_element") and
                       tag not in proof["readings"] and entry["observed_text"] is None and
                       reading_text(actual) == reading_text(expected),
                       "Invalid nonvisual evidence")
            passed = reading_text(actual) == reading_text(expected)
            demand(passed == entry["verified"] and entry["status"] == ("passed" if passed else "needs_review"),
                   "Changed label status")
        count = sum(entry["verified"] for entry in labels)
        demand(count == proof["verified_count"] and (count == len(rows)) == proof["all_verified"],
               "Changed label totals")
    if vector:
        demand(raw == revise_vector(original, rows), "Editable text changed")
    with scratch_folder() as scratch:
        if before is None:
            tiles = vector_tiles(original, raw, rows, scratch)
        else:
            after = read_pixels(raw, vector)
            native = policy == "native_canvas"
            stats = inspect_pixels(before, after, rows, scratch, native=native, scenario=proof["scenario"])
            demand(stats == proof["pixel_guard"], "Pixel audit changed")
            tiles = review_pair(before, after, rows, scratch, native=native)
        demand(tiles == proof["tile_proof"], "Review tiles do not reproduce")
    print("Verified source, image, review tiles and " +
          ("readings." if proof["visual_verified"] else "the recorded absence of visual verification."))


if __name__ == "__main__":
    try:
        replay()
    except (ValueError, OSError, KeyError, TypeError) as error:
        print(error, file=sys.stderr)
        sys.exit(2)
'''


def evidence_bundle(job, proof, leaf, raw):
    rows, readings, stats = proof["edits"], proof["readings"], proof["pixel_guard"]
    review = (f"The reviewer confirmed {len(rows)} label changes." if proof["visual_verified"] else
              "The image passed structural checks. No independent bitmap reading was available.")
    report = [
        "# Scientific label review", "",
        f"{review} The figure is {cell(leaf)} for case {cell(job['case_id'])}. "
        f"The language order was {proof['edition']}. "
        f"The final file contains {len(raw):,} bytes.", "",
        "## Transcription and placement", "",
        "| Label | Source | Approved lines | Observed reading | Source rectangle |",
        "| --- | --- | --- | --- | --- |",
    ]
    table = StringIO(newline="")
    writer = csv.writer(table, lineterminator="\n")
    writer.writerow(["tag", "was", "approved", "observed_text", "erased", "left", "top",
                     "right", "bottom", "changed_pixels"])
    for tag, row in rows.items():
        approved = "\n".join(row["lines"])
        observed = readings.get(tag, {}).get("observed_text", "")
        box = row["zone"] or [""] * 4
        reading = (observed or "No text read") if tag in readings else "Unverified visually"
        fields = (tag, row["was"], approved or "Erase", reading,
                  ", ".join(map(str, box)) if row["zone"] else "Full canvas")
        report.append("| " + " | ".join(map(cell, fields)) + " |")
        erased = (not observed) if tag in readings else ""
        writer.writerow([tag, row["was"], approved, observed, erased, *box,
                         stats.get("inside_changed", {}).get(tag, "")])
    report.extend(["", "## Figure integrity", ""])
    if stats["policy"] == "native_canvas":
        report.extend([
            "The native edit was compared on a white background after alignment to source coordinates. "
            + ("The 64 by 64 grid covers the full canvas." if stats["scope"] == "full_canvas" else
               "The 64 by 64 grid excludes padded label regions wherever background is available."), "",
            "| Measurement | Observed | Minimum |", "| --- | ---: | ---: |",
            f"| Structural correlation | {stats['grid_corr']:.5f} | {stats['min_grid_corr']:.2f} |",
            f"| Color cosine | {stats['color_cos']:.5f} | {stats['min_color_cos']:.2f} |",
            "", "A uniform background uses the absolute grid difference when correlation is unstable."
        ])
    elif stats["policy"] == "svg_source":
        report.append("The SVG was regenerated from the source and checked with paired vector viewports. "
                      "No raster comparison was performed.")
    else:
        report.append(f"All {stats['outside_count']:,} pixels outside the edit rectangles matched exactly.")
    report.extend(["", "## Review notes", ""])
    report.extend("- " + cell(w) for w in proof["warnings"] or ["No advisories were recorded."])
    report.extend(["", "The pixel audit cannot recognize text or "
                   "guarantee that every thin line is intact. Inspect the full figure at publication size.",
                   "", "## Reproduction", "",
                   "Run reproduce.py with the original input directory and the released files. "
                   "Use the same rendering libraries to reproduce the recorded tile bytes.",
                   "", "Figure and source fingerprint — " + proof["fingerprint"], ""])
    return {"report.md": "\n".join(report).encode(), "labels.csv": table.getvalue().encode(),
            "reproduce.py": replay_source(job, proof, leaf)}
