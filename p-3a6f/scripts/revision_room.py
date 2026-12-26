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
        ensure(not path.is_symlink(), "Use regular input files")
        if path.is_file():
            index[path.relative_to(base).as_posix()] = hashed(path)
    return index


def attachment(folder, leaf):
    ensure(isinstance(leaf, str) and leaf and not re.match(r"^[/\\]|^[a-zA-Z]:", leaf)
           and ".." not in re.split(r"[/\\]", leaf), "Use a relative input filename")
    folder = folder.resolve()
    path = (folder / leaf).resolve()
    ensure(folder in path.parents and path.is_file(), "Missing or out-of-scope attachment")
    return path


def read_text(path):
    raw = path.read_bytes()
    codec = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    return raw.decode(codec)


def parse(path):
    def distinct(fields):
        obj = dict(fields)
        ensure(len(obj) == len(fields), "Repeated field in case or plan")
        return obj
    return json.loads(read_text(path), object_pairs_hook=distinct)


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


def envelope(case, facts, issues, folder=None):
    return delivery_result(case, facts, issues, case.get("result_keys", {}) if facts else {}, folder)


def transact(options, worker, recheck=None):
    return delivery.run(options, "ferment-slide-patch",
                        lambda case, src, work: delivery.merge_plan(case, work, options.plan),
                        worker, recheck, snapshot=inventory)


def cli(summary, worker, recheck=None):
    command = argparse.ArgumentParser(description=summary)
    command.add_argument("--inbox", type=Path, default=Path("/input"))
    command.add_argument("--bench", type=Path, default=Path("/app/work"))
    command.add_argument("--release", type=Path, default=Path("/app/output"))
    command.add_argument("--finalize-values", help="JSON field values in the work directory")
    command.add_argument("--plan", help="Supplemental JSON file in the work directory")
    try:
        return transact(command.parse_args(), worker, recheck)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        command.error(str(exc))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="List case files and their original SHA-256 digests.")
    parser.add_argument("directory", type=Path)
    print(json.dumps(inventory(parser.parse_args().directory.resolve()), indent=2))
