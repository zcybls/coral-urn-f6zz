import sys; sys.dont_write_bytecode = True

"""Rebuildable evidence for declared studies and exploratory screening."""

from collections import Counter, defaultdict
import csv
from decimal import Decimal
from itertools import combinations
import json
import math
from pathlib import Path
import re
import secrets
import shutil
import statistics as st
import tempfile

import analysis_plan as plan
from study_files import attachment, ensure, hashed, publish


FILES = dict(raw_snapshot="raw_snapshot.csv", cleaned_data="cleaned.csv", row_quality="row_quality.csv",
             descriptives="descriptives.csv", posthoc="posthoc.csv", assumptions_file="assumptions.json")
QUALITY = ("missing_cols", "invalid_numeric_cols", "exact_duplicate_group", "outlier_flags")
DESCRIPTIVE = ("dataset", "column", "group_column", "group", "n", "missing", "invalid_numeric",
               "mean", "sd", "median", "q1", "q3", "iqr", "min", "max", "skewness")
CONTRAST = ("analysis", "first", "second", "method", "p", "holm_p", "estimand", "difference",
            "mean_difference", "ci_low", "ci_high", "interval_method", "effect_name", "effect_size")


def _sources(settings):
    """Resolve the same named sources and SQL selections as the primary analysis."""
    refs = {}
    if settings.get("csv"):
        refs["csv"] = (settings["csv"], None, None)
    for key in ("source", "database"):
        if settings.get(key) and (key == "source" or "table" in settings or "sql" in settings):
            refs[key] = (settings[key], settings.get("table"), settings.get("sql"))
    queries = settings.get("sql_queries", [])
    if isinstance(queries, dict):
        queries = [dict(name=k, sql=q) if isinstance(q, str) else dict(q, name=k) for k, q in queries.items()]
    for query in queries:
        database = query.get("database", settings.get("database", settings.get("source")))
        refs[query.get("name", query.get("id"))] = (database, None, query["sql"])
    return refs


def _datasets(job, incoming, facts):
    if plan.exploratory(job):
        tables = facts.get("tables") or plan.profiles(job, incoming)
        configs = job.get("datasets", {})
        if isinstance(configs, list):
            configs = {d.get("id") or d.get("name") or d.get("dataset"): d for d in configs}
        for label, entry in tables.items():
            if "source" in entry:
                ref = (entry["source"], entry.get("table"), None)
                selection = {"source": entry["source"]}
                for name, config in configs.items():
                    dataset = {"source": config} if isinstance(config, str) else config
                    if any(dataset.get(k) == ref[0] for k in ("source", "file", "path", "csv", "database")) and (
                            "table" not in dataset or dataset["table"] == ref[1]):
                        selection["dataset"] = name
                        break
                settings = plan.dataset_job(dict(job, source=ref[0]), selection)
                yield label, settings, [], {"source": ref}
        return
    groups = {}
    for index, spec in enumerate(job.get("analyses") or [job["design"]], 1):
        settings = plan.dataset_job(job, spec)
        if "analyses" in job:
            spec, _, kind = plan.analysis_spec(spec, settings.get("column_roles", {}))
            spec["analysis_kind"] = kind
        refs = _sources(settings)
        base = settings.get("base", next(iter(refs)))
        source, table, _ = refs[base]
        name = spec.get("analysis_id", spec.get("id", f"analysis_{index}"))
        question = facts.get("analyses", {}).get(name, {})
        label = str(question.get("dataset") or spec.get("dataset") or spec.get("dataset_id")
                    or (source + ("/" + table if table else "")))
        key = (label, json.dumps({k: v for k, v in settings.items() if k not in ("column_roles", "semantics", "units")},
                                 sort_keys=True))
        if key not in groups:
            if any(label == old[0] for old in groups.values()):
                label += " #" + str(len(groups) + 1)
            groups[key] = (label, settings, [], refs)
        # Preserve question-local metadata even when the physical table is shared.
        spec = dict(spec, _roles=settings.get("column_roles", {}), _units=settings.get("units", {}))
        groups[key][2].append(spec)
    yield from groups.values()


def _column_roles(fields, rows, settings, specs):
    """Explicit roles and model variables take precedence over screening heuristics."""
    roles = {}
    for name in fields:
        raw = [str(r[name]) for r in rows if not plan.missing(r[name])]
        valid = [x for s in raw if (x := plan.strict_number(s)) is not None]
        coded = (len(valid) == len(raw) and all(x.is_integer() for x in valid)
                 and 2 <= len(set(valid)) <= min(10, len(valid) // 2))
        if re.search(r"(^|[ _.-])(id|identifier|key)$", name, re.I):
            roles[name] = "identifier"
        elif coded or not valid or 2 * len(valid) < len(raw):
            roles[name] = "categorical_coded"
        else:
            roles[name] = "numeric"
    for spec in specs:
        binary = spec.get("mode") == "binary" or spec.get("analysis_kind") == "categorical"
        for key in ("x", "y", "before", "after", "value", "outcome"):
            if spec.get(key) in fields:
                roles[spec[key]] = "categorical_coded" if binary else "numeric"
        for name in spec.get("predictors", []):
            roles[name] = "numeric"
        for key in ("group", "condition"):
            if spec.get(key) in fields:
                roles[spec[key]] = "categorical_coded"
        for key in ("subject", "subject_key"):
            if spec.get(key) in fields:
                roles[spec[key]] = "identifier"
    key = settings.get("record_key", settings.get("columns", {}).get("id"))
    if key in fields:
        roles[key] = "identifier"
    for name, entry in (settings.get("semantics") or {}).items():
        role = entry.get("role") if isinstance(entry, dict) else None
        if role:
            roles[name] = {"quantitative": "numeric", "category": "categorical_coded",
                           "binary": "categorical_coded"}.get(role, role)
    roles.update(plan.role_names(settings.get("column_roles") or {}))
    for spec in specs:
        roles.update(plan.role_names(spec.get("_roles", {})))
    return roles


def _canonical(value, units=()):
    value, _ = plan.measurement_token(value, units)
    if plan.strict_number(str(value)) is None:
        return ""
    number = Decimal(str(value))
    if not number:
        return "0"
    s = format(number, "f")
    return s.rstrip("0").rstrip(".") if "." in s else s


def _quartiles(values):
    return st.quantiles(values, n=4, method="inclusive") if len(values) > 1 else [values[0]] * 3


def _measure(values):
    if not values:
        return {}
    n = len(values)
    q1, median, q3 = _quartiles(values)
    mean = st.fmean(values)
    sd = st.stdev(values) if n > 1 else None
    skew = (n / ((n - 1) * (n - 2)) * math.fsum(((x - mean) / sd) ** 3 for x in values)
            if n > 2 and sd else None)
    return dict(mean=mean, sd=sd, median=median, q1=q1, q3=q3, iqr=q3-q1,
                min=min(values), max=max(values), skewness=skew)


def _audit_roles(fields, raw, settings, specs, warnings):
    roles = _column_roles(fields, raw, settings, specs)
    known = defaultdict(set)
    for col in fields:
        if roles[col] != "numeric":
            continue
        contexts = []
        for spec in specs:
            endpoint = col in (spec.get("outcome"), spec.get("y"), spec.get("value"),
                               spec.get("before"), spec.get("after"))
            if endpoint or col == spec.get("x") or col in spec.get("predictors", []):
                local = dict(settings, column_roles=spec["_roles"], units=spec["_units"])
                contexts.append((local, spec if endpoint else None))
        for local, spec in contexts or [(settings, None if specs else {})]:
            # Joins may supply a companion column only in the assembled view.
            role = local.get("column_roles", {}).get(col)
            linked = role.get("unit_column") if isinstance(role, dict) else None
            if (spec or {}).get("unit_column", linked) not in (None, *fields):
                continue
            known[col].update(plan.column_units(raw, fields, local, col, spec))
        known[col] = plan.distinct_units(sorted(known[col]))
        if len(known[col]) > 1:
            roles[col] = "mixed_units"
            warnings.append(f"Mixed units in {col} [{', '.join(sorted(known[col]))}]. "
                            "No pooled descriptive statistics. Harmonize units according to the data dictionary before analysis.")
    return roles, known


def _audit(label, fields, raw, roles, drop, quality, counts, known):
    signatures = [tuple(row[f] for f in fields) for row in raw]
    duplicates = {s: i for i, (s, n) in enumerate(Counter(signatures).items(), 1) if n > 1}
    counts["duplicate_groups"] += len(duplicates)
    seen, cleaned, audits, all_rows = set(), [], [], []
    for i, (row, signature) in enumerate(zip(raw, signatures), 1):
        missing, invalid, view = [], [], {}
        for name in fields:
            value = row[name]
            if plan.missing(value):
                missing.append(name)
                view[name] = ""
            elif roles[name] in ("numeric", "mixed_units"):
                view[name] = _canonical(value, known[name])
                if view[name] == "":
                    invalid.append(name)
                elif roles[name] == "mixed_units":
                    view[name] = str(value)
            else:
                view[name] = str(value)
        retained = not (drop and signature in seen)
        seen.add(signature)
        entry = dict(dataset=label, source_row=i, retained=retained, missing_cols=missing,
                     invalid_numeric_cols=invalid, outlier_flags=[],
                     exact_duplicate_group=f"{label}:{duplicates[signature]}" if signature in duplicates else "")
        quality.append(entry)
        all_rows.append((view, entry))
        counts["missing_cells"] += len(missing)
        counts["invalid_numeric_cells"] += len(invalid)
        counts["dropped_exact"] += int(not retained)
        if retained:
            cleaned.append(view)
            audits.append(entry)
    for name in fields:
        if roles[name] != "numeric":
            continue
        observed = [(float(row[name]), audit) for row, audit in all_rows if row[name] != ""]
        values = [x for x, audit in observed if audit["retained"]]
        if not values:
            continue
        q1, median, q3 = _quartiles(values)
        spread = 1.5 * (q3 - q1)
        mad = st.median(abs(x - median) for x in values)
        for x, audit in observed:
            if not q1 - spread <= x <= q3 + spread:
                audit["outlier_flags"].append(name + ":Tukey")
                counts["tukey"] += 1
            if mad and 0.6744897501960817 * abs(x - median) / mad > 3.5:
                audit["outlier_flags"].append(name + ":Modified-Z")
                counts["modified_z"] += 1
    return cleaned, audits


def _describe(label, fields, roles, cleaned, audits, groups):
    def describe(name, subset, by="", level=""):
        missing = sum(name in audits[i]["missing_cols"] for i in subset)
        invalid = sum(name in audits[i]["invalid_numeric_cols"] for i in subset)
        values = ([float(cleaned[i][name]) for i in subset if cleaned[i][name] != ""]
                  if roles[name] == "numeric" else [])
        return dict(dataset=label, column=name, group_column=by, group=level,
                    n=len(subset)-missing-invalid, missing=missing, invalid_numeric=invalid, **_measure(values))

    for name in fields:
        yield describe(name, range(len(cleaned)))
    for group in groups:
        levels = defaultdict(list)
        for i, row in enumerate(cleaned):
            if row[group] != "":
                levels[row[group]].append(i)
        for level, subset in levels.items():
            for name in fields:
                if roles[name] == "numeric":
                    yield describe(name, subset, group, level)


def _screen(label, cleaned, numeric, groups, screen, alpha):
    def add(spec, points, method):
        try:
            result = plan.evaluate(points, spec, method, alpha)
            ensure(math.isfinite(result["p"]), "No finite p-value")
        except (ValueError, ArithmeticError, ImportError, RuntimeError) as exc:
            screen["issues"].append(dict(dataset=label, **spec, reason=str(exc)))
            return
        result.pop("included_keys", None)
        name = "screen_" + str(len(screen["tests"]) + 1)
        screen["tests"].append(dict(result, id=name, dataset=label, **spec))

    for group in groups:
        for y in numeric:
            points = [dict(key=str(i), group=r[group], y=float(r[y])) for i, r in enumerate(cleaned, 1)
                      if r[group] != "" and r[y] != ""]
            add(dict(type="group_comparison", group=group, outcome=y), points, "auto")
    for x, y in combinations(numeric, 2):
        points = [dict(key=str(i), x=float(r[x]), y=float(r[y])) for i, r in enumerate(cleaned, 1)
                  if r[x] != "" and r[y] != ""]
        add(dict(type="correlation", x=x, y=y), points, "spearman")


def _diagnostics(row):
    detail = dict(row.get("assumptions") or {})
    if "shapiro" in detail:
        detail["shapiro_wilk"] = detail.pop("shapiro")
    if "normality" in detail and "shapiro_wilk" not in detail:
        detail["shapiro_wilk"] = {"residuals": detail["normality"]}
    if detail.get("normality", {}).get("method") == "D'Agostino-Pearson":
        detail["shapiro_wilk"] = {"residuals": {"p": None, "reason": "Over 5000 residuals"}}
    if "heteroskedasticity" in detail:
        detail.setdefault("breusch_pagan", detail["heteroskedasticity"])
    if "cooks_d" in row and "cooks_d" not in detail:
        distance = row["cooks_d"]
        limit = 4 / len(distance)
        detail["cooks_d"] = dict(threshold=limit, distances=distance,
                                 flagged_rows=[i for i, d in enumerate(distance, 1) if d > limit])
    if "reset2" in row:
        detail.setdefault("reset2", row["reset2"])
    if "table" in row and "expected_counts" not in detail:
        table = row["table"]
        total = sum(map(sum, table))
        expected = [[sum(r)*sum(col)/total for col in zip(*table)] for r in table]
        detail.update(expected_counts=expected, expected_below_five=sum(x < 5 for r in expected for x in r))
    return detail


def _pairs(name, row):
    for pair in row.get("pairs", []):
        rank = pair.get("hodges_lehmann") is not None
        low, high = pair.get("ci") or (None, None)
        mean = pair.get("mean_difference", pair.get("difference"))
        effect = pair.get("effect_name") or ("rank_biserial" if rank else "hedges_g")
        yield dict(analysis=name, first=pair.get("first", pair.get("a")), second=pair.get("second", pair.get("b")),
                   method=pair.get("method", "welch_t"), p=pair["p"], holm_p=pair["holm_p"],
                   estimand="hodges_lehmann" if rank else "mean_difference",
                   difference=pair.get("estimate", mean), mean_difference=mean,
                   interval_method=pair.get("interval_method", row.get("intervals", {}).get("ci")),
                   ci_low=low, ci_high=high, effect_name=effect, effect_size=pair.get("effect_size", pair.get(effect)))


def _write_csv(path, fields, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)

def _table_csv(path, tables):
    fields = list(dict.fromkeys(k for _, names, _ in tables for k in names))
    if len(tables) == 1:
        _write_csv(path, fields, tables[0][2])
    else:
        provenance = "_source"
        while provenance in fields:
            provenance = "_" + provenance
        _write_csv(path, [provenance] + fields,
                   ({provenance: label, **row} for label, _, rows in tables for row in rows))
    return fields


def _snapshot(path, tables, source):
    # A single UTF-8 CSV can be snapshotted byte for byte, including its original quoting and line endings.
    if len(tables) == 1 and source.suffix.lower() == ".csv":
        raw = source.read_bytes()
        try:
            raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            pass
        else:
            if b"\0" not in raw:
                path.write_bytes(raw)
                return
    _table_csv(path, tables)


def _plot(path, panels, counts, digest, warnings):
    try:
        import matplotlib as mpl
        from matplotlib.figure import Figure
        from matplotlib.backends.backend_svg import FigureCanvasSVG
    except ImportError:
        warnings.append("Matplotlib unavailable. Descriptive plots were omitted.")
        return
    try:
        with mpl.rc_context({"svg.hashsalt": digest, "svg.fonttype": "none", "text.usetex": False}):
            n = len(panels) or 1
            figure = Figure(figsize=(8, 1.8 + 2.1 * n))
            canvas = FigureCanvasSVG(figure)
            figure.subplots_adjust(top=1-.95/(1.8+2.1*n), bottom=.55/(1.8+2.1*n), hspace=.75, left=.14, right=.96)
            figure.suptitle("Observed measurements" if panels else "Source row quality", x=.07, ha="left",
                            y=.98, color="#123649", fontsize=15, fontweight="bold")
            if panels:
                figure.text(.07, 1-.61/(1.8+2.1*n), "Dots follow row order. Orange marks flagged values. "
                            "The dashed line shows the median.", fontsize=9, color="#35576a")
            for i in range(n):
                ax = figure.add_subplot(n, 1, i + 1)
                for side in ("top", "right", "left"):
                    ax.spines[side].set_visible(False)
                ax.tick_params(labelsize=8, length=0)
                ax.set_axisbelow(True)
                ax.grid(axis="y", linewidth=.5, color="#d7e1e3")
                if panels:
                    label, name, points = panels[i]
                    caption = f"{label[:38]}  /  {name[:38]}     n = {len(points)}"
                    ax.set_title(caption.replace("$", r"\$"), loc="left", fontsize=10, color="#153b52")
                    ax.axhline(st.median(y for _, y, _ in points), color="#597784", ls="--", lw=1)
                    ax.scatter([x for x, _, _ in points], [y for _, y, _ in points], s=17, alpha=.8,
                               color=["#c14a17" if flag else "#007875" for _, _, flag in points])
                    ax.set_xlabel("Row number", fontsize=9)
                else:
                    ax.bar(["Missing", "Invalid numeric", "Exact copies", "Outliers"],
                           [counts[key] for key in QUALITY], color="#007875")
                    ax.set_ylabel("Rows")
            canvas.print_svg(str(path), metadata={"Date": None, "Creator": "Study evidence",
                                                  "Description": "data_hash=" + digest})
    except Exception as exc:
        path.unlink(missing_ok=True)
        warnings.append("Descriptive plot unavailable (" + type(exc).__name__ + ").")


def _build(job, incoming, stage, target, facts):
    if plan.extended(job):
        job = plan.normalize(job)
    exploratory = plan.exploratory(job)
    screen = dict(caveat="Exploratory associations only. Confirm variable roles and independence before a new "
                  "prespecified study. Exploratory results cannot establish confirmatory or causal claims.",
                  adjustment="Holm", family="All estimable group and correlation screens across tables",
                  tests=[], issues=[])
    counts = Counter({k: 0 for k in (*QUALITY, "missing_cells", "invalid_numeric_cells", "duplicate_groups",
                                      "dropped_exact", "tukey", "modified_z")})
    snapshots, cleaned_tables, quality, descriptives, panels = [], [], [], [], []
    warnings = list(facts.get("warnings", []))
    original = None
    for label, settings, specs, refs in _datasets(job, incoming, facts):
        base = settings.get("base", next(iter(refs)))
        drop = plan.duplicate_policy(settings) == "drop_exact"
        for key, (source, table, sql) in refs.items():
            original = attachment(incoming, source)
            fields, raw = plan.records(original, table, sql)
            title = label if len(refs) == 1 else f"{label}/{key}"
            snapshots.append((title, fields, raw))
            roles, known = _audit_roles(fields, raw, settings, specs, warnings)
            clean, audit = _audit(title, fields, raw, roles, drop and key == base, quality, counts, known)
            if key == base:
                names, cleaned, audits, mapping = fields, clean, audit, roles
        # When a plan builds a primary view, preserve the original source rows in the raw audit.
        if not exploratory and (len(refs) > 1 or settings.get("derive") or "qc" in settings.get("columns", {})):
            if plan.extended(job):
                rows = list(plan.load_rows(settings, incoming)[0].values())
                names = list(rows[0])
            else:
                names, rows = plan.input_table(settings, incoming)
            mapping, known = _audit_roles(names, rows, settings, specs, warnings)
            cleaned, audits = _audit(label, names, rows, mapping, False, [], Counter(), known)
        cleaned_tables.append((label, names, cleaned))
        numeric = [k for k in names if mapping[k] == "numeric"]
        declared = {spec.get("group") for spec in specs}
        groups = [k for k in names if mapping[k] in ("categorical_coded", "categorical") and
                  (k in declared or 2 <= len({r[k] for r in cleaned if r[k] != ""}) <= min(20, len(cleaned)//2))]
        descriptives.extend(_describe(label, names, mapping, cleaned, audits, groups))
        if exploratory:
            _screen(label, cleaned, numeric, groups, screen, job.get("alpha", .05))
        for name in numeric:
            if len(panels) == 4:
                break
            points = [(a["source_row"], float(r[name]), any(f.startswith(name + ":") for f in a["outlier_flags"]))
                      for a, r in zip(audits, cleaned) if r[name] != ""]
            if points:
                panels.append((label, name, points))

    counts["total_rows"] = len(quality)
    counts["retained_rows"] = sum(len(rows) for _, _, rows in cleaned_tables)
    for entry in quality:
        for key in QUALITY:
            counts[key] += int(bool(entry[key]))
            if isinstance(entry[key], list):
                entry[key] = " | ".join(entry[key])
    ensure(snapshots, "No source tables available for evidence")
    _snapshot(target / FILES["raw_snapshot"], snapshots, original)
    variables = _table_csv(target / FILES["cleaned_data"], cleaned_tables)
    _write_csv(target / FILES["row_quality"], ("dataset", "source_row", "retained", *QUALITY), quality)
    _write_csv(target / FILES["descriptives"], DESCRIPTIVE, descriptives)

    if exploratory:
        plan.holm(screen["tests"])
        screen["family_size"] = len(screen["tests"])
        analyses = {row["id"]: row for row in screen["tests"]}
    elif "analyses" in facts:
        analyses = {k: v["primary"] for k, v in facts["analyses"].items()}
    else:
        analyses = {"design": facts.get("findings", {})}
    assumptions = dict(row_independence="unverified_from_table_alone",
                       analyses={name: _diagnostics(row) for name, row in analyses.items()})
    publish(target / FILES["assumptions_file"], assumptions)
    _write_csv(target / FILES["posthoc"], CONTRAST,
               (pair for name, row in analyses.items() for pair in _pairs(name, row)))
    legacy_plot = not exploratory and not plan.extended(job)
    path = target / "diagnostics.svg"
    if not legacy_plot and not path.exists():
        _plot(path, panels, counts, hashed(target / FILES["cleaned_data"]), warnings)
    hashes = {p.relative_to(stage).as_posix(): hashed(p) for p in sorted(stage.rglob("*.svg"))
              if p.is_file() and (legacy_plot or p.name != "diagnostics.svg")}
    if path.exists():
        hashes["diagnostics.svg"] = hashed(path)
    updates = dict(FILES, analysis_mode="exploratory" if exploratory else "prespecified",
                   quality_summary=dict(counts), variables=variables, assumptions=assumptions,
                   figure_hashes=hashes, warnings=list(dict.fromkeys(warnings)))
    if exploratory:
        updates["exploratory_screen"] = screen
    return updates


def emit(job, incoming, stage, facts):
    """Materialize ledgers beside the staged results without changing the inputs or raw findings."""
    return _build(job, incoming, stage, stage, facts)


def verify(job, incoming, stage, facts):
    """Recreate each derived ledger from source tables and independently recalculated findings."""
    scratch = Path(tempfile.gettempdir()) / ("study-evidence-" + secrets.token_hex(6))
    scratch.mkdir()
    try:
        updates = _build(job, incoming, stage, scratch, facts)
        if "exploratory_screen" in updates:
            tests = updates["exploratory_screen"]["tests"]
            plan.independent_holm(tests)
            for test in tests:
                plan.independent_holm(test.get("pairs", []))
        for file in scratch.iterdir():
            actual = stage / file.name
            ensure(actual.is_file() and hashed(actual) == hashed(file), "Evidence changed: " + file.name)
        return updates
    finally:
        shutil.rmtree(scratch, ignore_errors=True)

