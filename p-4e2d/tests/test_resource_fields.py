"""Check literal secret redaction and inert environment variable pointers."""
import sys
sys.dont_write_bytecode = True

import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
try:
    from resource_fields import is_resource_field, sanitize_resources
finally:
    sys.path.pop(0)


class ResourceFields(unittest.TestCase):
    def test_references_survive_without_environment_expansion(self):
        values = {"api_key_env": "IMAGE_GEN_API_KEY", "token_var": "${PLATFORM_TOKEN}",
                  "credential_name": "readerKey", "api_key": "APP_IMAGE_TOKEN",
                  "vision_env": "OCR_PROVIDER", "token": "$READER_TOKEN"}
        with patch.dict(os.environ, {"IMAGE_GEN_API_KEY": "never-in-the-report",
                                     "PLATFORM_TOKEN": "never-in-the-report"}):
            clean, fields = sanitize_resources({"tools": [values, values]})
        self.assertEqual(clean["tools"], [values, values])
        self.assertEqual(fields, [f"{name}: {value}" for name, value in values.items()])
        self.assertNotIn("never-in-the-report", json.dumps((clean, fields)))
        self.assertTrue(is_resource_field("image_gen_api_key"))
        self.assertTrue(is_resource_field("vision_env"))
        self.assertFalse(is_resource_field("image_editor"))

    def test_nested_secret_threshold_and_unrelated_fields(self):
        tree = {"resources": [{"apiKey": "12345678", "bearer-token": "private-key-value",
                               "AccessKey": "1234567", "name": "figure-ocr",
                               "authorization": {"value": "Bearer 123456789", "env": "AUTH_VALUE"},
                               "url": "https://example.invalid/private", "description": "INTERNAL"}]}
        clean, fields = sanitize_resources(tree)
        row = clean["resources"][0]
        self.assertEqual(tree["resources"][0]["apiKey"], "12345678")
        for name in ("apiKey", "bearer-token"):
            self.assertEqual(row[name], "[REDACTED]")
            self.assertIn(f"{name}: [REDACTED]", fields)
        self.assertEqual(row["AccessKey"], "1234567")
        self.assertEqual(row["authorization"], {"value": "[REDACTED]", "env": "AUTH_VALUE"})
        self.assertEqual(row["name"], "figure-ocr")
        for value in ("private", "1234567", "INTERNAL"):
            self.assertNotIn(value, str(fields))

    def test_mixed_lists_keep_pointers_and_redact_each_literal(self):
        data = {"api_keys": ["API_READER", "a-long-literal", 12345678], "enabled": True}
        clean, fields = sanitize_resources(data)
        self.assertEqual(clean["api_keys"], ["API_READER", "[REDACTED]", "[REDACTED]"])
        self.assertIs(clean["enabled"], True)
        self.assertEqual(fields, ["api_keys: API_READER", "api_keys: [REDACTED]"])


if __name__ == "__main__":
    unittest.main()
