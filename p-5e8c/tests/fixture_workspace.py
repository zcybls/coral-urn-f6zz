"""Manage test directories through setup failures, assertions and teardown."""
import sys
sys.dont_write_bytecode = True
from contextlib import contextmanager, ExitStack
from pathlib import Path
import secrets
import shutil
import tempfile


@contextmanager
def temporary_workspace():
    root = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
    root.mkdir(parents=True, exist_ok=True)
    try:
        yield root.resolve()
    finally:
        shutil.rmtree(root, ignore_errors=True)


def workspace(test):
    stack = ExitStack()
    test.addCleanup(stack.close)
    return stack.enter_context(temporary_workspace())
