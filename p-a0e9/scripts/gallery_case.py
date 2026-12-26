import sys; sys.dont_write_bytecode = True

import argparse
import delivery
from delivery import allowed_files, contract_parts, delivery_result
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import tempfile


@contextmanager
def scratch_directory():
    root = Path(tempfile.gettempdir()) / f"ferm_{secrets.token_hex(6)}"
    root.mkdir(parents=True, exist_ok=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def require(condition, note):
    if not condition:
        raise ValueError(note)


def digest(file):
    engine = hashlib.sha256()
    with file.open("rb") as stream:
        for data in iter(lambda: stream.read(1024 * 512), b""):
            engine.update(data)
    return engine.hexdigest()


def manifest(root):
    result = {}
    for entry in sorted(root.rglob("*")):
        require(not entry.is_symlink() and root in entry.resolve().parents, "Unsafe input link")
        if entry.is_file():
            result[entry.relative_to(root).as_posix()] = digest(entry)
    return result


def attachment(folder, leaf):
    require(isinstance(leaf, str) and leaf and not re.search(r"^[/\\]|:", leaf)
            and ".." not in re.split(r"[/\\]", leaf), "Expected a relative filename")
    base = folder.resolve()
    target = (base / leaf).resolve()
    require(base in target.parents and target.is_file(), "Missing file or invalid attachment path")
    return target


def load_json(file):
    def fields(pairs):
        record = dict(pairs)
        require(len(pairs) == len(record), "Duplicate JSON key")
        return record
    return json.loads(file.read_bytes(), object_pairs_hook=fields)


def save(file, content):
    if not isinstance(content, str):
        content = json.dumps(content, ensure_ascii=False, allow_nan=False, indent=2)
    with tempfile.NamedTemporaryFile(dir=file.parent, delete=False) as stage:
        stage.write((content.rstrip("\n") + "\n").encode("utf-8"))
    pending = Path(stage.name)
    try:
        pending.replace(file)
    finally:
        pending.unlink(missing_ok=True)


def format_result(job, facts, notes, folder=None):
    return delivery_result(job, facts, notes, job.get("result_keys", {}) if facts else {}, folder)


def resolve_view(case, supplement):
    job = case.copy()
    for key, value in supplement.items():
        if key == "chart" and isinstance(case.get(key), dict) and isinstance(value, dict):
            require(all(value.get(k, v) == v for k, v in case[key].items()), "Plan conflicts with case chart")
            value = {**case[key], **value}
        else:
            require(key not in ("case_id", "output_contract") and case.get(key, value) == value,
                    "Conflicting or protected plan field " + key)
        job[key] = value
    return job


def read_plan(case, bench, plan):
    return resolve_view(case, load_json(delivery.work_file(bench, plan))) if plan else case.copy()


def select_table(options, job, source):
    from titer_plot_advisor import locate
    for key in ("dictionary", "table"):
        value = getattr(options, key, None)
        if value:
            if key == "dictionary" and Path(value).is_absolute():
                value = delivery.safe(value).relative_to(source).as_posix()
            require(job.get(key, value) == value, "Conflicting " + key + " selector")
            job[key] = value
    return locate(job, source)


def prepare_view(options, case, source, work, auto_view):
    from titer_plot_advisor import recommend
    job = read_plan(case, work, options.plan)
    if not getattr(options, "auto", False):
        return job
    job = select_table(options, job, source)
    advice = recommend(job, source)
    job = auto_view(job, source, advice)
    plan = {k: v for k, v in job.items() if k not in ("case_id", "output_contract")}
    delivery.replace(work / "advisor.json", delivery.encoded(advice))
    if not options.plan or delivery.safe(work / options.plan) != work / "view.json":
        delivery.replace(work / "view.json", delivery.encoded(plan))
    return job


def advise(options):
    from titer_plot_advisor import recommend
    target = options.advise
    source = options.inbox.resolve()
    if target and Path(target).is_dir():
        source = Path(target).resolve()
        target = None
    if target and Path(target).is_file():
        file = Path(target).resolve()
        source, target = file.parent, file.name
    case = load_json(attachment(source, "case.json")) if (source/"case.json").exists() else {}
    job = read_plan(case, options.bench.resolve(), options.plan)
    if target:
        job["source"] = target
    bench = delivery.safe(options.bench)
    require(bench != source and source not in bench.parents and bench not in source.parents,
            "Keep advisor output separate from input")
    before = manifest(source)
    job = select_table(options, job, source)
    result = recommend(job, source)
    require(manifest(source) == before, "An input changed during inspection")
    if options.bench != Path("/app/work") or not target:
        bench.mkdir(parents=True, exist_ok=True)
        delivery.replace(bench / "advisor.json", delivery.encoded(result))
    print(json.dumps(result, allow_nan=False, indent=2))
    return 0


def review(options, verify):
    source, bench, out = (delivery.safe(p) for p in (options.inbox, options.bench, options.release))
    case = load_json(attachment(source, "case.json"))
    permitted = allowed_files(case.get("output_contract"))
    before = manifest(source)
    with scratch_directory() as bundle:
        registry = manifest(out)
        require(permitted is None or set(registry) <= permitted, "Unexpected output files")
        payload = load_json(attachment(out, "result.json"))
        check = payload["output_contract_check"]
        for key, base in (("artifact_sha256", out), ("evidence_sha256", bench / "evidence")):
            for name in check[key]:
                require("/" not in delivery.relative(name), "Unexpected nested chart output")
                shutil.copyfile(delivery.safe(base / name), bundle / name)
        shutil.copyfile(out / "result.json", bundle / "result.json")
        saved = load_json(bundle / "inspection.json").get("view", {})
        job = read_plan(case, bench, options.plan) if options.plan else resolve_view(case, saved)
        state = payload.get("output_contract_check", {})
        require(payload["status"] == "completed" or
                (state.get("needs_agent_mapping") and not state.get("blocking_issues")), "The release needs review")
        required, expected = contract_parts(case.get("output_contract", {}))
        require(set(expected) <= set(registry), "A contracted artifact is missing")
        verify(job, source, bundle, rerender=True)
        delivery.verify_receipt(payload, "titer-chart-studio", case, before, out, bench / "evidence")
        require(manifest(source) == before, "Input changed during review")
    print(json.dumps({"verified": True, "files": sorted(registry)}))
    return 0


def execute(options, build, verify, auto_view=None):
    def produce(job, source, scratch, stage):
        os.environ["MPLCONFIGDIR"] = str(scratch / "fonts")
        return build(job, source, scratch, stage)

    original = os.environ.get("MPLCONFIGDIR")
    try:
        return delivery.run(options, "titer-chart-studio",
                            lambda case, src, work: prepare_view(options, case, src, work, auto_view),
                            produce, verify, snapshot=manifest)
    finally:
        if original is None:
            os.environ.pop("MPLCONFIGDIR", None)
        else:
            os.environ["MPLCONFIGDIR"] = original


def launch(description, build, verify, auto_view):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--inbox", "--input", dest="inbox", type=Path, default=Path("/input"), help="Read-only case directory")
    parser.add_argument("--bench", "--work", dest="bench", type=Path, default=Path("/app/work"), help="Scratch directory")
    parser.add_argument("--release", "--output", dest="release", type=Path, default=Path("/app/output"), help="Publication directory")
    parser.add_argument("--finalize-values", help="JSON field values in the work directory")
    parser.add_argument("--plan", help="Supplemental JSON filename relative to the scratch directory")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--auto", action="store_true",
                        help="Infer a dictionary-aware view, save view.json and publish verified figures")
    action.add_argument("--advise", "--inspect", nargs="?", const="", metavar="TABLE_OR_INBOX",
                        help="Profile the actual table and explain the chart choices")
    action.add_argument("--review", "--verify", action="store_true", help="Rebuild and check the saved publication")
    parser.add_argument("--dictionary", help="Input-relative field dictionary for --advise or --auto")
    parser.add_argument("--table", help="SQLite table for --advise or --auto")
    try:
        options = parser.parse_args()
        if options.advise is not None:
            return advise(options)
        if options.review:
            return review(options, verify)
        return execute(options, build, verify, auto_view)
    except (OSError, ValueError, KeyError, TypeError, ImportError, IndexError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Compute the input file inventory for a chart case.")
    parser.add_argument("directory", type=Path)
    print(json.dumps(manifest(parser.parse_args().directory.resolve()), indent=2))
