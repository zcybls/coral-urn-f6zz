import sys; sys.dont_write_bytecode = True

from copy import deepcopy
from pathlib import Path
import secrets
import shutil
import tempfile

from smoke_demo import example

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from assemble_briefing import plan_talk


def faults(plan):
    """Change one field of the accepted plan per probe, leaving its paper intact."""
    section = ("sections", 0)
    yield ("quotation assigned to the wrong physical page", section + ("support", "page"),
           1, "Quote is not present on the cited physical page")
    yield ("correct readings assigned to the opposite strains", section + ("plot", "categories"),
           ["F08", "F07"], "Plot value does not match category")
    yield ("incorrect difference despite valid operands", section + ("computed", "value"),
           2.1, "Computed claim disagrees with formula")
    yield ("prior result credited to an absent source", section + ("support", "kind"),
           "prior", "Prior evidence attribution is absent from quote")
    yield ("speaker reads the cover verbatim", ("opening", "speech", "explain"),
           plan["opening"]["subject"], "Speaker notes repeat the slide")
    yield ("slide budget omits the cover", ("constraints", "slide_count"),
           1, "Wrong requested page count")


def main():
    root = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
    root.mkdir(parents=True, exist_ok=True)
    root = root.resolve()
    passed = 0
    try:
        plan = example()
        quote = plan["sections"][0]["support"]["quote"]
        (root / "paper.txt").write_bytes(("Archive summary.\f" + quote).encode())
        proofs, routes, _, seconds = plan_talk(plan, root, root)
        if len(proofs) != 1 or routes != ["cover", "plot"] or sum(seconds) != 60:
            raise RuntimeError("The unmodified two-slide control failed")
        for name, path, value, reason in faults(plan):
            trial = deepcopy(plan)
            target = trial
            for key in path[:-1]:
                target = target[key]
            target[path[-1]] = value
            try:
                plan_talk(trial, root, root)
            except ValueError as error:
                if reason in str(error):
                    passed += 1
                    print("PASS", name)
                else:
                    print("FAIL", name, "-", error)
            else:
                print("FAIL", name, "- altered plan was accepted")
    finally:
        shutil.rmtree(root, ignore_errors=True)
    print(f"GUARDRAIL PROBES: {passed}/6 passed")
    return 0 if passed == 6 and not root.exists() else 1


if __name__ == "__main__":
    raise SystemExit(main())
