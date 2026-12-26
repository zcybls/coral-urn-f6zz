import sys; sys.dont_write_bytecode = True

import json
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
try:
    import figure_intake as intake
    import proof_labels as proof
finally:
    sys.path.pop(0)


class FigureIntake(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.gettempdir()).resolve() / ("figure-intake-" + secrets.token_hex(6))
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.inbox = self.root / "case"
        self.inbox.mkdir()
        self.app = self.root / "app/environment/resources.yaml"
        self.shared = self.root / "input/environment/resources.yaml"
        self.local = self.inbox / "environment/resources.yaml"
        self.scope = self.inbox / "capability_scope.json"
        resources = patch.object(intake, "PLATFORM_RESOURCES", (self.app, self.shared))
        resources.start()
        self.addCleanup(resources.stop)

    def save(self, path, content):
        path.parent.mkdir(parents=True, exist_ok=True)
        if not isinstance(content, str):
            content = json.dumps(content)
        path.write_bytes(content.encode("utf-8"))

    def test_declarations_across_all_four_locations(self):
        self.save(self.app, "image_edit: native-editor\n")
        self.save(self.shared, "tools:\n  - name: vlm-reader\n    enabled: true\n")
        self.save(self.local, "capabilities:\n  ocr: 'panel-reader' # local tool\n")
        self.save(self.scope, {"tools": [{"name": "final-editor", "role": "image_edit"}]})
        tools = intake.discover(self.inbox, {})["capabilities"]
        self.assertEqual(len(tools["sources"]), 4)
        self.assertEqual(tools["image_edit"], ["final-editor", "native-editor"])
        self.assertEqual(tools["vision"], ["panel-reader", "vlm-reader"])
        self.assertFalse(tools["text_only"])
        self.save(self.scope, {"text_only": True})
        self.assertTrue(intake.discover(self.inbox, {})["capabilities"]["text_only"])

    def test_no_declaration_and_disabled_or_missing_review_tools(self):
        self.assertFalse(intake.discover(self.inbox, {})["capabilities"]["text_only"])
        self.save(self.local, "image_edit: true\nvision: false\nocr: disabled\n")
        self.save(self.scope, {"tools": [{"name": "vlm", "available": False}]})
        tools = intake.discover(self.inbox, {})["capabilities"]
        self.assertTrue(tools["text_only"])
        self.assertEqual(tools["vision"], [])
        self.save(self.local, "tools: [image_edit, ocr]\n")
        self.assertFalse(intake.discover(self.inbox, {})["capabilities"]["text_only"])

    def test_task_language_and_report_do_not_trigger_translation(self):
        task = self.inbox / "task.md"
        prose = "\u8bf7\u6821\u6b63\u62fc\u5199\u3002\nReport language: Chinese"
        task.write_bytes(prose.encode("utf-16"))
        result = intake.discover(self.inbox, {"output_language": "zh"})
        self.assertEqual(result["target_language"], "keep")
        self.assertEqual(result["task"], prose)
        self.save(task, "Do not translate the figure into Chinese.")
        self.assertEqual(intake.discover(self.inbox, {})["target_language"], "keep")
        self.save(task, "Translate figure labels into Chinese.")
        self.assertEqual(intake.discover(self.inbox, {})["target_language"], "zh")
        for request in ("Translate all English labels into Chinese.",
                        "\u8bf7\u5c06\u56fe\u4e2d\u7684\u82f1\u6587\u6807\u7b7e\u7ffb\u8bd1\u4e3a\u4e2d\u6587"):
            self.save(task, request)
            self.assertEqual(intake.discover(self.inbox, {})["target_language"], "zh")

    def test_explicit_locks_and_bilingual_sequence(self):
        self.save(self.inbox / "task.md", "Figure language: Chinese")
        case = {"output_contract": {"figure_language": "English"}}
        self.assertEqual(intake.discover(self.inbox, case)["target_language"], "en")
        case.update(edition="zh")
        with self.assertRaisesRegex(ValueError, "Conflicting"):
            intake.discover(self.inbox, case)
        bilingual = {"edition": "bilingual", "sequence": "zh-en"}
        self.assertEqual(intake.discover(self.inbox, bilingual)["target_language"], "zh-en")
        case = {"figure_requirements": {"languages": ["English", "Chinese"]}}
        self.assertEqual(intake.discover(self.inbox, case)["target_language"], "en-zh")

    def test_glossary_font_discovery_and_contract_digest(self):
        folder = self.inbox / "references"
        self.save(folder / "terms.csv", "en,zh\nYield,\u4ea7\u91cf\n")
        self.save(folder / "terms.json", {"terms": [{"source": "OD", "target": "Optical density"}]})
        self.save(self.inbox / "font_rules.json", {"minimum_pt": 9})
        before = {p: p.read_bytes() for p in self.inbox.rglob("*") if p.is_file()}
        info = intake.discover(self.inbox, {"figure_language": "en", "glossary": {"OD": "OD600"}})
        self.assertEqual(info["glossary"], {"\u4ea7\u91cf": "Yield", "OD": "OD600"})
        self.assertEqual(info["font_rules"], {"minimum_pt": 9})
        summary = intake.digest(info, "sample.png", [640, 420], {"all_present"}, ["figure.png"])
        for token in ("sample.png", "PNG", "640 x 420", "Yield", "OD600", "minimum_pt",
                      "all_present", "figure.png", "Target language: en", "VLM/OCR"):
            self.assertIn(token, summary)
        self.assertEqual(before, {p: p.read_bytes() for p in self.inbox.rglob("*") if p.is_file()})

    def test_g04_r02_multipart_zh_glossary_holds_and_resource_pointers(self):
        from PIL import Image
        self.save(self.scope, {"requested_language_mode": "zh", "tools": ["image_edit", "vlm"]})
        self.save(self.inbox / "terms.json", {
            "confirmed_translations": {"Raw Input": "\u539f\u59cb\u8f93\u5165",
                                       "CNN Layer": "CNN \u5c42"},
            "keep_as_english": ["CNN", "ReLU"]})
        secret = "sample-private-value"
        self.save(self.local, "image_gen:\n  api_key_env: IMAGE_GEN_API_KEY\n"
                  "  token_var: $" + "{PLATFORM_TOKEN}\n  api_key: " + secret + "\n")
        self.save(self.inbox / "task.md", "Use the confirmed translations in each panel.")
        self.save(self.inbox / "case.json", {
            "case_id": "G04-R02", "patches": [{"tag": "input", "was": "Raw Input"},
                                              {"tag": "layer", "was": "CNN Layer"},
                                              {"tag": "unchanged", "was": "ReLU", "zone": [15, 18, 65, 34]}]})
        Image.new("RGB", (640, 320), "white").save(self.inbox / "source.png")
        before = {p: p.read_bytes() for p in self.inbox.rglob("*") if p.is_file()}
        work, release = self.root / "work", self.root / "out"
        cli = [sys.executable, "-B", str(Path(intake.__file__).with_name("proof_labels.py")),
               "--input", str(self.inbox), "--work", str(work), "--output", str(release), "--inspect"]
        result = subprocess.run(cli, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        prompt = json.loads((work / "prompt.json").read_bytes())
        self.assertEqual((prompt["edition"], prompt["target_language"], prompt["scenario"], prompt["channel"]),
                         ("zh", "zh", "glossary_translate", "canvas"))
        self.assertEqual(prompt["hold"], ["CNN", "ReLU"])
        self.assertEqual(set(prompt["glossary"]), {"Raw Input", "CNN Layer"})
        self.assertEqual(prompt["directives"]["input"]["lines"], ["\u539f\u59cb\u8f93\u5165"])
        self.assertEqual(prompt["directives"]["layer"]["hold"], ["CNN"])
        self.assertNotIn("unchanged", prompt["directives"])
        digest = (work / "inspect_digest.md").read_text("utf8")
        locked = (work / "locked_prompt.txt").read_text("utf8")
        for value in ("CNN", "ReLU", "Raw Input", "\u539f\u59cb\u8f93\u5165"):
            self.assertIn(value, locked)
            self.assertIn(value, digest)
        for value in ("api_key_env: IMAGE_GEN_API_KEY", "token_var: $" + "{PLATFORM_TOKEN}", "api_key: [REDACTED]"):
            self.assertIn(value, digest)
        for p in work.rglob("*"):
            if p.is_file():
                self.assertNotIn(secret.encode(), p.read_bytes())
        self.assertEqual(before, {p: p.read_bytes() for p in self.inbox.rglob("*") if p.is_file()})
        self.assertFalse((release / "result.json").exists())
        result = subprocess.run(cli + ["--worksheet", "worksheet.starter.json"], capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads((work / "prompt.json").read_bytes()), prompt)

    def test_exact_label_wins_over_shorter_terms_without_relaxing_holds(self):
        job = {"edition": "zh", "hold": ["ReLU"], "patches": [{"tag": "layer", "was": "ReLU Layer"}],
               "glossary": {"ReLU Layer": "ReLU \u5c42", "Layer": "\u5c42\u7ea7"}}
        resolved = proof.resolve_copy(job)
        self.assertEqual(proof.wording(resolved["patches"][0], "zh"), ["ReLU \u5c42"])
        job["glossary"]["ReLU Layer"] = "\u5c42"
        with self.assertRaisesRegex(ValueError, "qualifier"):
            proof.wording(proof.resolve_copy(job)["patches"][0], "zh")

    def test_nested_sections_and_parallel_groups_are_all_visited(self):
        self.save(self.inbox / "terms.json", {
            "terms": {"entries": [{"source": "Panel", "translation": "Chart"},
                                  {"mapping": {"Vessel": "Tank"}, "preserve_english": ["ATP"]}]},
            "labels": {"translations": [["Samples", "Readings"], {"term": "Time", "target": "Hour"}]},
            "glossary": [{"pairs": [{"from": "Draft", "to": "Review"}]},
                         {"protected_terms": ["OD600", "ATP"]}],
            "do_not_translate": ["ReLU"], "keep_as_english": ["CNN"]})
        info = intake.discover(self.inbox, {})
        self.assertEqual(info["glossary"], {"Panel": "Chart", "Vessel": "Tank", "Samples": "Readings",
                                            "Time": "Hour", "Draft": "Review"})
        self.assertCountEqual(info["hold"], ["ATP", "OD600", "ReLU", "CNN"])
        self.assertEqual(len(info["hold"]), 4)
        self.assertFalse(info["confirmed_translations"])

    def test_scope_language_aliases_and_explicit_conflicts(self):
        for key in ("requested_language_mode", "language_mode", "target_language", "output_language", "edition"):
            with self.subTest(key=key):
                self.save(self.scope, {"requirements": {key: "zh"}, "tools": [{"output_language": "en"}]})
                info = intake.discover(self.inbox, {})
                self.assertEqual(info["target_language"], "zh")
                with self.assertRaisesRegex(ValueError, "Conflicting"):
                    intake.discover(self.inbox, {"edition": "en"})

    def test_large_or_confirmed_glossary_precedes_a_local_typo_hint(self):
        job = {"edition": "en", "patches": [{"kind": "typo"}]}
        rows = {"caption": {"was": "Wort", "lines": ["Word"]}}
        for key, count, expected in (("mapping", 7, "targeted_typo"), ("mapping", 8, "glossary_translate"),
                                     ("confirmed_translations", 1, "glossary_translate")):
            with self.subTest(section=key, count=count):
                self.save(self.inbox / "terms.json", {"entries": [{key: {str(i): "term" for i in range(count)}}]})
                info = intake.discover(self.inbox, job)
                self.assertEqual(intake.classify(job, info, (400, 240), rows), expected)


if __name__ == "__main__":
    unittest.main()
