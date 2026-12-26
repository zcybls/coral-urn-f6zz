import sys; sys.dont_write_bytecode = True

import json
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
try:
    import figure_intake as intake
finally:
    sys.path.pop(0)


class ScenarioPrompts(unittest.TestCase):
    def render(self, source, approved, *, lang="en", kind=None, size=(700, 500), **info):
        patch = {"tag": "main", "was": source}
        if kind:
            patch["kind"] = kind
        job = {"edition": lang, "patches": [patch]}
        rows = {"main": {"was": source, "lines": approved, "zone": [20, 30, 340, 70]}}
        scenario = intake.classify(job, info, size, rows)
        return scenario, intake.compile_prompt(job, info, size, rows, scenario)

    def test_typo_uses_only_approved_english_even_with_foreign_metadata(self):
        prose = "\u4e2d\u6587\u8bf4\u660e"
        scenario, prompt = self.render("Batch yeild", ["Batch yield"], kind="typo",
                                       task=prose, glossary={"Unrelated": prose},
                                       font_rules={"family": prose, "minimum_pt": 11}, size=(900, 500))
        self.assertEqual(scenario, "targeted_typo")
        self.assertNotRegex(prompt, r"[\u3400-\u9fff]|\\u[0-9a-fA-F]{4}")
        self.assertIn("Language lock: English.", prompt)
        self.assertIn("Scan all occurrences", prompt)
        self.assertIn("untouched regions locked", prompt)
        self.assertIn("Batch yield", prompt)
        self.assertIn("11", prompt)
        self.assertNotIn("Unrelated", prompt)

    def test_chinese_typo_has_localized_instructions(self):
        scenario, prompt = self.render("\u6279\u6b21\u4ea7\u91cf\u91cf", ["\u6279\u6b21\u4ea7\u91cf"],
                                       kind="typo", lang="zh", task="Do not render this sentence.")
        self.assertEqual(scenario, "targeted_typo")
        self.assertNotRegex(prompt, "[a-zA-Z]")
        self.assertIn("\u6279\u6b21\u4ea7\u91cf", prompt)

    def test_complete_glossary_checklist_and_source_identifiers(self):
        pairs = {"Batch": "\u6279\u6b21", "Yield": "\u4ea7\u91cf",
                 "Lag phase": {"en": "Lag phase", "zh": "\u8fdf\u6ede\u671f"}}
        scenario, prompt = self.render("Yield OD600", ["\u4ea7\u91cf OD600"], lang="zh",
                                       glossary=pairs, size=(1200, 400))
        self.assertEqual(scenario, "glossary_translate")
        for i, (source, copy) in enumerate(pairs.items(), 1):
            self.assertIn(f'{i}. "{source}" -> ' + json.dumps(copy, ensure_ascii=False, sort_keys=True), prompt)
        self.assertIn("Preserved acronyms and variables: OD600", prompt)
        for phrase in ("crisp CJK strokes", "zero untranslated terms", "inside each original box"):
            self.assertIn(phrase, prompt)

    def test_banner_threshold_and_exact_character_breakdown(self):
        self.assertFalse(intake.wide_banner((899, 500)))
        self.assertTrue(intake.wide_banner((900, 500)))
        self.assertEqual(self.render("Dial", ["Dial"], size=(900, 500))[0], "formula_fix")
        scenario, prompt = self.render("CO2", ["CO₂ ≤ 2 μm ± 1 °C ≥ 10⁻³"])
        self.assertEqual(scenario, "formula_fix")
        for glyph in ("₂", "≤", "μ", "±", "°", "≥", "⁻", "³"):
            self.assertIn(f"{glyph} (U+{ord(glyph):04X}", prompt)
        self.assertIn("subscript two", prompt)
        self.assertIn("superscript minus", prompt)
        self.assertIn("superscript three", prompt)
        self.assertLess(prompt.index("⁻ (U+207B"), prompt.index("³ (U+00B3"))

    def test_discovered_glossary_preserves_explicit_acronyms_and_variables(self):
        root = Path(tempfile.gettempdir()) / ("terms-" + secrets.token_hex(6))
        root.mkdir()
        try:
            data = {"preserve": ["ATP", "NADH"], "variables": ["r_max"],
                    "terms": [{"source": "Batch yield", "target": "\u6279\u6b21\u4ea7\u91cf"}]}
            (root / "terms.json").write_bytes(json.dumps(data).encode())
            (root / "terms.csv").write_bytes("source,target\nTank,\u7f50\n".encode())
            job = {"edition": "zh"}
            info = intake.discover(root, job)
            scenario = intake.classify(job, info, (500, 300), {})
            self.assertEqual(scenario, "glossary_translate")
            prompt = intake.compile_prompt(job, info, (500, 300), {}, scenario)
            self.assertIn("ATP, NADH, r_max", prompt)
            self.assertIn('1. "Tank" -> "\u7f50"', prompt)
            self.assertIn('2. "Batch yield" -> "\u6279\u6b21\u4ea7\u91cf"', prompt)
            self.assertEqual(len(info["glossary"]), 2)
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_erase_and_wrap_keep_explicit_lines_and_protected_marks(self):
        job = {"edition": "en", "patches": [{"tag": "caption", "kind": "title"},
                                             {"tag": "limit", "drop": True}]}
        rows = {"caption": {"was": "Yield", "lines": ["Estimated batch yield", "at 24 h (n = 6)"]},
                "limit": {"was": "Threshold", "lines": []}}
        scenario = intake.classify(job, {}, (900, 500), rows)
        self.assertEqual(scenario, "long_title_and_delete")
        prompt = intake.compile_prompt(job, {}, (900, 500), rows, scenario)
        for phrase in ("two balanced lines", "semantic boundary", "top-margin clearance", "qualifier",
                       "Erase this annotation cleanly", "zero faint gray ghosting", "frames or arrows",
                       '["Estimated batch yield", "at 24 h (n = 6)"]'):
            self.assertIn(phrase, prompt)

    def test_cli_inspection_records_scenario_and_width_without_task_leakage(self):
        root = Path(tempfile.gettempdir()) / ("scenario-" + secrets.token_hex(6))
        root.mkdir()
        try:
            source, work, release = (root / n for n in ("input", "work", "release"))
            source.mkdir()
            case = {"case_id": "S07", "edition": "en", "patches": [
                {"tag": "label", "kind": "typo", "was": "Batch yeild", "copy": {"en": "Batch yield"}}]}
            (source / "case.json").write_bytes(json.dumps(case).encode())
            (source / "task.md").write_bytes("\u4ec5\u4fee\u6b63\u82f1\u6587\u62fc\u5199".encode())
            (source / "input.svg").write_bytes(
                b'<svg xmlns="http://www.w3.org/2000/svg" width="900" height="500">'
                b'<text x="20" y="42" id="label">Batch yeild</text></svg>')
            run = subprocess.run([sys.executable, "-B", "-S", str(ROOT / "scripts/proof_labels.py"),
                                  "--inspect", "--inbox", str(source), "--bench", str(work),
                                  "--release", str(release)], capture_output=True, timeout=20)
            self.assertEqual(run.returncode, 0, run.stderr)
            info = json.loads((work / "prompt.json").read_bytes())
            self.assertEqual(info["scenario"], "targeted_typo")
            self.assertTrue(info["wide_banner_alert"])
            self.assertNotRegex(info["prompt"], r"[\u3400-\u9fff]")
            self.assertEqual(info["prompt"], (work / "locked_prompt.txt").read_text(encoding="utf-8"))
            digest = (work / "inspect_digest.md").read_text(encoding="utf-8")
            self.assertIn("scenario: targeted_typo", digest)
            self.assertIn("wide_banner_alert: true", digest)
            self.assertFalse((release / "result.json").exists())
        finally:
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
