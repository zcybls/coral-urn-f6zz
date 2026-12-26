import sys; sys.dont_write_bytecode = True

import argparse
import delivery
from delivery import allowed_files, contract_parts, delivery_result
import hashlib
import json
from pathlib import Path
import re
import tempfile


def ensure(fact, why):
    if not fact:
        raise ValueError(why)


def hashed(item):
    sha = hashlib.sha256()
    with item.open("rb") as handle:
        for block in iter(lambda: handle.read(1048576), b""):
            sha.update(block)
    return sha.hexdigest()


def inventory(base):
    index = {}
    for path in sorted(base.rglob("*")):
        ensure(not path.is_symlink() and base.resolve() in path.resolve().parents, "Use regular input files")
        if path.is_file():
            index[path.relative_to(base).as_posix()] = hashed(path)
    return index


def attachment(folder, leaf):
    ensure(isinstance(leaf, str) and leaf and not re.match(r"^[/\\]|^[a-zA-Z]:", leaf)
           and ".." not in re.split(r"[/\\]", leaf), "Use a relative input filename")
    ensure(":" not in leaf, "Invalid input filename")
    path = (folder / leaf).resolve()
    ensure(folder.resolve() in path.parents and path.is_file(), "Missing or out-of-scope attachment")
    return path


def parse(path):
    def distinct(fields):
        obj = dict(fields)
        ensure(len(obj) == len(fields), "Duplicate field in the table specification")
        return obj
    return json.loads(path.read_bytes(), object_pairs_hook=distinct)


def publish(path, value):
    raw = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2,
                                                         allow_nan=False)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        temp.write((raw.rstrip("\n") + "\n").encode("utf-8"))
    pending = Path(temp.name)
    try:
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def replay_script(job, signatures):
    """Bundle the exact implementation and merged plan without embedding source data."""
    names = ("delivery.py", "audit_tables.py", "repair_cells.py", "repair_records.py", "repair_workspace.py", "table_probe.py")
    sources = {name: Path(__file__).with_name(name).read_text(encoding="utf-8") for name in names}
    return ("import sys; sys.dont_write_bytecode = True\n\n"
            "import json\nfrom pathlib import Path\nimport secrets\nimport shutil\nimport tempfile\n\n"
            f"SOURCES = {sources!r}\n"
            f"PLAN = json.loads({json.dumps(job, ensure_ascii=True, allow_nan=False)!r})\n"
            f"HASHES = {signatures!r}\n" + '''

def replay():
    name = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
    name.mkdir(parents=True, exist_ok=True)
    try:
        for filename, source in SOURCES.items():
            (Path(name) / filename).write_bytes(source.encode("utf-8"))
        sys.path.insert(0, str(name))
        try:
            from repair_records import clean, confirm
            from repair_workspace import ensure, inventory, run_command
        except ImportError as exc:
            raise ImportError("Incomplete replay bundle") from exc
        finally:
            sys.path.pop(0)

        def worker(job, inbox, work, stage):
            ensure(inventory(inbox) == HASHES, "Original input bytes changed")
            ensure(all(PLAN.get(k) == v for k, v in job.items()), "Replay settings changed")
            job.update(PLAN)
            return clean(job, inbox, work, stage)

        return run_command("Replay the frozen table mapping on the original inputs.", worker, confirm)
    finally:
        shutil.rmtree(name, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(replay())
''')


def envelope(case, facts, issues, folder=None):
    return delivery_result(case, facts, issues, case.get("result_keys", {}) if facts else {}, folder)


def process_case(options, worker, recheck=None):
    return delivery.run(options, "culture-table-repair",
                        lambda case, src, work: delivery.merge_plan(case, work, options.plan),
                        worker, recheck, snapshot=inventory)


def run_command(summary, worker, recheck=None):
    command = argparse.ArgumentParser(description=summary)
    command.add_argument("--inbox", type=Path, default=Path("/input"))
    command.add_argument("--bench", type=Path, default=Path("/app/work"))
    command.add_argument("--release", type=Path, default=Path("/app/output"))
    command.add_argument("--finalize-values", help="JSON field values in the work directory")
    command.add_argument("--plan", help="Supplemental JSON file in the work directory")
    try:
        return process_case(command.parse_args(), worker, recheck)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        command.error(str(exc))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Inspect the byte inventory of a raw table collection.")
    parser.add_argument("directory", type=Path)
    print(json.dumps(inventory(parser.parse_args().directory.resolve()), indent=2))
