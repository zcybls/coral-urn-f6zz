"""Describe declared credential references without resolving any environment variables."""
import sys
sys.dont_write_bytecode = True

import re


_SENSITIVE = re.compile(
    r"(?:^|_)(?:api_?keys?|access_?keys?|keys?|tokens?|bearer|authorization|auth|"
    r"secrets?|credentials?|password|passwd|passphrase|private_key)(?:_|$)")
_POINTER_FIELD = re.compile(r"(?:^|_)(?:env|var|name)$")
_VARIABLE = re.compile(r"\$(?:\{[A-Za-z_]\w*\}|[A-Za-z_]\w*)|[A-Z_][A-Z0-9_]*", re.ASCII)
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")


def _field(key):
    words = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(key))
    return re.sub(r"[^a-z0-9]+", "_", words.lower()).strip("_")


def is_resource_field(key):
    """Keep credential values and environment names out of the tool inventory."""
    field = _field(key)
    return bool(_SENSITIVE.search(field) or field.endswith(("_env", "_var")))


def sanitize_resources(tree):
    """Return a new tree and a short, deduplicated list of safe resource declarations."""
    details = {}

    def visit(value, key="", sensitive=False):
        field = _field(key)
        sensitive = sensitive or bool(_SENSITIVE.search(field))
        if isinstance(value, dict):
            return {name: visit(item, name, sensitive) for name, item in value.items()}
        if isinstance(value, list):
            return [visit(item, key, sensitive) for item in value]
        if value is None or isinstance(value, bool):
            return value
        text = str(value).strip()
        named = _POINTER_FIELD.search(field)
        reference = _VARIABLE.fullmatch(text) or (named and _IDENTIFIER.fullmatch(text))
        if sensitive and not reference and len(text) >= 8:
            value = text = "[REDACTED]"
        # Expose only references and redaction markers. Endpoints, prompts, short
        # literals and unrelated settings stay out of the human-readable digest.
        if (reference and (sensitive or named or text.startswith("$") or "_" in text)
                or text == "[REDACTED]"):
            details[f"{key}: {text}"] = None
        return value

    clean = visit(tree)
    return clean, list(details)
