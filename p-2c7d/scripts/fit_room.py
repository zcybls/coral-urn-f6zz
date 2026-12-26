import sys; sys.dont_write_bytecode = True

import argparse
import delivery
from delivery import contract_parts, delivery_result
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile


def insist(test, explanation):
    if not test:
        raise ValueError(explanation)


def local_path(root, name):
    insist(isinstance(name, str) and name and not re.match(r"^[/\\]|^[A-Za-z]:", name)
           and ".." not in re.split(r"[\\/]", name), "Use a relative attachment name")
    target = (root / name).resolve()
    insist(root in target.parents, "Attachment outside the case")
    return target


def fingerprint(file):
    hashed = hashlib.sha256()
    with file.open("rb") as handle:
        for piece in iter(lambda: handle.read(1024 * 1024), b""):
            hashed.update(piece)
    return hashed.hexdigest()


def inventory(root):
    ledger = {}
    for entry in sorted(root.rglob("*")):
        insist(not entry.is_symlink(), "Symlink in the case directory")
        if entry.is_file():
            ledger[entry.relative_to(root).as_posix()] = fingerprint(entry)
    return ledger


def distinct(pairs):
    values = dict(pairs)
    insist(len(pairs) == len(values), "Repeated JSON member")
    return values


def read_text(path):
    raw = path.read_bytes()
    codec = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    return raw.decode(codec)


def read(path):
    return json.loads(read_text(path), object_pairs_hook=distinct)


def store(path, payload):
    if not isinstance(payload, bytes):
        payload = (json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode()
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(payload)
    try:
        os.replace(f.name, path)
    finally:
        Path(f.name).unlink(missing_ok=True)



def summarize(case, values, problems, links, folder=None):
    return delivery_result(case, values, problems, links, folder)


def permitted(job):
    return delivery.allowed_files(job.get("output_contract"))


def case_matches(case, job, inputs):
    """Check the saved plan against the same normalized filenames used at inspection."""
    from master_map import discover_template, prior_name

    expected = dict(case)
    for key in ("canvas", "prior_deck", "leaves"):
        if not expected.get(key):
            expected.pop(key, None)
    if "canvas" in expected or expected.get("template"):
        expected["canvas"] = discover_template(inputs, case)
    prior = prior_name(case)
    if prior:
        expected["prior_deck"] = prior
    return all(job.get(key) == value for key, value in expected.items())


def resolve_job(options):
    from master_map import discover_inputs, prior_name

    inputs, scratch = options.inbox.resolve(), options.bench.resolve()
    case = read(local_path(inputs, "case.json"))
    job = dict(case)
    if options.worksheet:
        supplement = read(local_path(scratch, options.worksheet))
        for key, val in supplement.items():
            insist(key not in ("case_id", "output_contract") and
                   (key not in job or job[key] == val or
                    (key in ("canvas", "prior_deck", "leaves") and not job[key])), "Worksheet conflicts with case")
            job[key] = val
    found = discover_inputs(inputs, job)
    job["canvas"] = found["canvas"]
    if found["prior_deck"] and (prior_name(job) or not job.get("leaves")):
        job["prior_deck"] = found["prior_deck"]
    insist(case_matches(case, job, inputs), "Worksheet conflicts with case")
    return job


def execute(options, build):
    def produce(job, inputs, scratch, stage):
        mapping = job.get("bindings", {})
        insist(isinstance(mapping, dict) and all(isinstance(k, str) for k in mapping.values()),
               "Use field names in bindings")
        values, issues = build(job, inputs, stage, scratch)
        values["input_unchanged"] = True
        return values, issues

    return delivery.run(options, "reactor-slide-fit", lambda case, src, work: resolve_job(options),
                        produce, snapshot=inventory, aliases="bindings")


def launch(build, description, inspect=None, verify=None):
    parser = argparse.ArgumentParser(description=description)
    for flag, value in (("inbox", "/input"), ("bench", "/app/work"), ("release", "/app/output")):
        parser.add_argument("--" + flag, type=Path, default=Path(value), help=flag + " directory")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--inspect", action="store_true", help="Index designs, prior slides and papers in the work directory")
    action.add_argument("--verify", "--review", action="store_true", help="Reopen the delivery and check saved evidence")
    action.add_argument("--finalize-values", help="JSON field values in the work directory")
    parser.add_argument("--worksheet", help="Additional specification in scratch")
    try:
        args = parser.parse_args()
        if args.inspect:
            print(json.dumps(inspect(args), indent=2))
            return 0
        if args.verify:
            print(json.dumps(verify(args), indent=2))
            return 0
        return execute(args, build)
    except (OSError, TypeError, ValueError, KeyError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Print SHA-256 digests of the supplied case files.")
    parser.add_argument("folder", type=Path)
    print(json.dumps(inventory(parser.parse_args().folder.resolve()), indent=2))
