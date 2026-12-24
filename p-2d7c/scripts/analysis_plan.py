import sys; sys.dont_write_bytecode = True

"""Read immutable observations and replay prespecified analyses without mutating inputs."""
import ast
import bisect
from collections import Counter, defaultdict
from contextlib import closing, contextmanager
import csv
from decimal import Decimal, InvalidOperation
import html
import io
from itertools import combinations
import json
import math
import operator
from pathlib import Path
import re
import shutil
import sqlite3
import statistics as st
import tempfile

from cohort_tests import binary, fit, _scipy

from study_files import attachment, publish as put, parse as read, inventory as snapshot, contract_parts, required_keys

MISSING = {"", "na", "n/a", "nan", "null", "none", "nd", "-999", ".", "<lod", "<loq"}
OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
             ast.Div: operator.truediv, ast.Pow: math.pow, ast.Mod: operator.mod}
FUNCTIONS = {"abs": abs, "log": math.log, "ln": math.log, "log10": math.log10,
             "sqrt": math.sqrt, "exp": math.exp, "log2": math.log2}
SAFE_SQL = set(("abs avg ceil ceiling char coalesce concat concat_ws count date datetime dense_rank "
                "exp first_value floor format glob group_concat hex ifnull iif instr julianday lag "
                "last_value lead length like ln log log10 log2 lower ltrim max min mod nth_value "
                "ntile nullif percent_rank pow power printf quote rank replace round row_number "
                "rtrim sign sqrt strftime substr substring sum time total trim typeof unicode "
                "unixepoch upper pi sin cos tan atan atan2 json json_array json_extract json_type "
                "json_array_length json_group_array json_group_object json_object cume_dist").split())


def require(ok, message):
    if not ok:
        raise ValueError(message)


def authorize(action, arg, function, database, trigger):
    if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_RECURSIVE):
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_FUNCTION and (function or "").lower() in SAFE_SQL:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def query(path, sql=None, table=None):
    for suffix in ("-wal", "-journal"):
        sidecar = path.with_name(path.name + suffix)
        require(not sidecar.exists() or not sidecar.stat().st_size, "SQLite has pending changes")
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            db.set_authorizer(authorize)
            if sql is None:
                require(isinstance(table, str) and table and not table.lower().startswith("sqlite_"),
                        "Select an ordinary SQLite table")
                entry = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
                require(entry and entry[0] and re.match(r"CREATE\s+TABLE\b", entry[0], re.I),
                        "Select an ordinary SQLite table")
                sql = 'SELECT * FROM "' + table.replace('"', '""') + '"'
            require(isinstance(sql, str) and re.match(r"\s*(?:SELECT|WITH)\b", sql, re.I),
                    "Only a read-only SELECT or WITH query is supported")
            cursor = db.execute(sql)
            yield [c[0] for c in cursor.description]
            yield from cursor
    except sqlite3.Error as exc:
        raise ValueError("Invalid or unauthorized SQLite query: " + str(exc)) from exc


def delimited(path):
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe\0\0", b"\0\0\xfe\xff")):
        text = raw.decode("utf-32")
    elif raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = raw.decode("utf-16")
    elif b"\0" in raw[:512]:
        text = raw.decode("utf-16-le" if raw[1:512:2].count(0) > raw[:512:2].count(0) else "utf-16-be")
    else:
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("gb18030")
    try:
        yield from csv.reader(io.StringIO(text, newline=""), strict=True,
                              delimiter="\t" if path.suffix.lower() == ".tsv" else ",")
    except csv.Error as exc:
        raise ValueError("Malformed delimited table") from exc


def source_rows(path, table=None, sql=None):
    if path.suffix.lower() in (".csv", ".tsv"):
        require(table is None and sql is None, "SQL needs a SQLite source")
        yield from delimited(path)
    else:
        require(path.suffix.lower() in (".sqlite", ".sqlite3", ".db"), "Unknown table format")
        yield from query(path, sql, table)


def records(path, table=None, sql=None):
    with closing(source_rows(path, table, sql)) as stream:
        names = next(stream, None)
        require(names and all(n and n.strip() == n for n in names) and len(set(names)) == len(names),
                "Use unique nonempty column names")
        rows = []
        for i, row in enumerate(stream, 1):
            require(len(row) == len(names), f"Unequal column count at observation {i}")
            require(not any(isinstance(v, bytes) for v in row), "Only scalar columns are supported")
            rows.append(dict(zip(names, row)))
    return names, rows


def missing(value):
    return value is None or str(value).strip().casefold() in MISSING


_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")


def strict_number(token):
    if not _NUMBER.fullmatch(token):
        return None
    try:
        precise = Decimal(token)
        converted = float(precise)
    except (OverflowError, InvalidOperation, ValueError):
        return None
    if not math.isfinite(converted) or (not converted and precise):
        return None
    if precise == precise.to_integral_value() and Decimal.from_float(converted) != precise:
        return None
    return converted


def numeric(value):
    if missing(value):
        raise ValueError("Missing measurement")
    x = float(value)
    if not math.isfinite(x):
        raise ValueError("Nonfinite measurement")
    return x


def expression(text, names):
    """Validate once, then interpret numeric nodes. Never evaluate source text."""
    require(isinstance(text, str) and len(text) <= 1000, "Supply a short numeric expression")
    try:
        tree = ast.parse(text, mode="eval").body
    except SyntaxError as exc:
        raise ValueError("Invalid expression") from exc
    require(sum(1 for _ in ast.walk(tree)) <= 100, "Expression too complex")

    def compile_node(node):
        if isinstance(node, ast.Name) and node.id in names:
            return lambda r: numeric(r[node.id])
        if isinstance(node, ast.Constant) and type(node.value) in (float, int):
            number = float(node.value)
            require(math.isfinite(number), "Constant must be finite")
            return lambda r: number
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            apply = compile_node(node.operand)
            sign = -1 if isinstance(node.op, ast.USub) else 1
            return lambda r: sign * apply(r)
        if isinstance(node, ast.BinOp) and type(node.op) in OPERATORS:
            left, right = compile_node(node.left), compile_node(node.right)
            return lambda r: OPERATORS[type(node.op)](left(r), right(r))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords and len(node.args) == 1:
            arg = node.args[0]
            if node.func.id == "col" and isinstance(arg, ast.Constant) and arg.value in names:
                return lambda r: numeric(r[arg.value])
            if node.func.id in FUNCTIONS:
                apply = compile_node(arg)
                return lambda r: FUNCTIONS[node.func.id](apply(r))
        raise ValueError("Unsupported expression or unknown column")

    return compile_node(tree)


def derive(rows, definitions, names=None):
    names = list(names if names is not None else rows[0])
    if isinstance(definitions, dict):
        definitions = [dict(name=k, **(v if isinstance(v, dict) else {"expression": v}))
                       for k, v in definitions.items()]
    for spec in definitions:
        name = spec["name"]
        require(isinstance(name, str) and name.strip() and name not in names, "Derived name must be new")
        source = spec.get("column", spec.get("source"))
        if source is not None:
            require(source in names, "Unknown binning column")
            compute = lambda row: numeric(row[source])
        else:
            compute = expression(spec.get("expression", spec.get("expr")), names)
        cuts = spec.get("bins", spec.get("breaks"))
        if cuts is not None:
            cuts = [float(c) for c in cuts]
            require(cuts and all(map(math.isfinite, cuts)) and sorted(set(cuts)) == cuts,
                    "Bin cut points must be finite and increasing")
            labels = spec.get("labels", list(range(len(cuts) + 1)))
            require(len(labels) == len(cuts) + 1, "Provide one label per interval")
        for row in rows:
            try:
                value = compute(row)
                if not math.isfinite(value):
                    raise ValueError("Nonfinite derived value")
                row[name] = labels[bisect.bisect_right(cuts, value)] if cuts is not None else value
            except (ArithmeticError, ValueError, TypeError):
                row[name] = None
        names.append(name)
    return names


def input_table(job, incoming):
    path = attachment(incoming, job.get("source") or job.get("csv") or job.get("database"))
    names, rows = records(path, job.get("table"), job.get("sql"))
    return derive(rows, job.get("derive", []), names), rows


def join(left, right, rule, exclusions):
    keys = rule["on"]
    keys = [keys] if isinstance(keys, str) else keys
    validation = {"1:1": "one_to_one", "1:m": "one_to_many", "m:1": "many_to_one"}.get(
        rule.get("validate"), rule.get("validate"))
    require(keys and validation in ("one_to_one", "one_to_many", "many_to_one"),
            "Declare join cardinality, many-to-many is unsafe")
    how = rule.get("how", "inner")
    require(how in ("inner", "left"), "Choose inner or left")
    require(left and right, "Empty join source")
    overlap = set(left[0]).intersection(right[0]).difference(keys)
    require(not overlap, "Alias overlapping non-key columns before joining")
    def key(row):
        require(all(k in row and not missing(row[k]) for k in keys), "Missing join key")
        return tuple(str(row[k]) for k in keys)
    index = defaultdict(list)
    for row in right:
        index[key(row)].append(row)
    left_keys = Counter(map(key, left))
    require(validation == "many_to_one" or max(left_keys.values()) == 1, "Left join keys repeat")
    require(validation == "one_to_many" or max(map(len, index.values())) == 1, "Right join keys repeat")
    joined = []
    for row in left:
        matches = index.get(key(row), [])
        if not matches:
            exclusions.append(dict(scope="join", key=list(key(row)), reason="no right match", retained=how == "left"))
            if how == "left":
                joined.append({**dict.fromkeys(right[0]), **row})
        for match in matches:
            joined.append({**match, **row})
    for k in sorted(index.keys() - left_keys.keys()):
        exclusions.append(dict(scope="join", key=list(k), reason="right only", retained=False))
    return joined


def reconcile_mirror(left, right, key, fields, exclusions, exact=()):
    def index(rows):
        by_id = defaultdict(list)
        for row in rows:
            require(key in row and not missing(row[key]), "Missing mirror key")
            by_id[str(row[key])].append(row)
        return by_id
    a, b = index(left), index(right)
    def matches(x, y, name):
        if missing(x) or missing(y):
            return False
        if str(x) == str(y):
            return True
        if name in exact:
            return False
        try:
            from decimal import Decimal, InvalidOperation
            return name in fields and Decimal(str(x)) == Decimal(str(y))
        except InvalidOperation:
            return False
    accepted = []
    for k in sorted(a.keys() | b.keys()):
        if len(a[k]) != 1 or len(b[k]) != 1:
            reason = "nonunique or one-sided mirror key"
        elif all(matches(a[k][0][f], b[k][0][f], f) for f in fields):
            accepted.append(a[k][0])
            continue
        else:
            reason = "mirror conflict"
        exclusions.append(dict(scope="reconciliation", key=k, reason=reason))
    return accepted


def load_rows(job, incoming):
    sources, exclusions = {}, []
    if job.get("csv"):
        sources["csv"] = records(attachment(incoming, job["csv"]))[1]
    if job.get("source"):
        sources["source"] = records(attachment(incoming, job["source"]), job.get("table"), job.get("sql"))[1]
    if job.get("database") and ("table" in job or "sql" in job):
        sources["database"] = records(attachment(incoming, job["database"]), job.get("table"), job.get("sql"))[1]
    queries = job.get("sql_queries", [])
    if isinstance(queries, dict):
        queries = [{"name": k, "sql": v} if isinstance(v, str) else dict(v, name=k) for k, v in queries.items()]
    for spec in queries:
        name = spec.get("name", spec.get("id"))
        require(name and name not in sources, "Name each SQL result once")
        db = attachment(incoming, spec.get("database", job.get("database", job.get("source"))))
        sources[name] = records(db, sql=spec["sql"])[1]
    require(sources, "No observation table")
    base = job.get("base", next(iter(sources)))
    rows = sources[base]
    flow = {k: len(v) for k, v in sources.items()}
    columns = job.get("columns", {})
    key = job.get("record_key", columns.get("id"))
    mirrors = job.get("reconcile", [])
    if isinstance(mirrors, dict):
        mirrors = [mirrors]
    if not mirrors and base == "csv" and "database" in sources and not job.get("joins"):
        fields = [v for k, v in columns.items() if k != "id"] or sorted(
            set(rows[0]).intersection(sources["database"][0]) - {key}) if rows and sources["database"] else []
        mirrors = [dict(right="database", on=key, fields=fields)]
    for mirror in mirrors:
        fields = mirror.get("fields", mirror.get("metrics", []))
        require(fields and mirror.get("on", key), "Specify mirror key and comparison fields")
        exact = set(mirror.get("exact", [])) | {columns.get("group"), columns.get("qc")}
        rows = reconcile_mirror(rows, sources[mirror["right"]], mirror.get("on", key), fields, exclusions, exact)
    for rule in job.get("joins", []):
        rows = join(rows, sources[rule["right"]], rule, exclusions)
    require(rows, "No eligible observations remain")
    derive(rows, job.get("derive", []))
    keys = job.get("member_key", key)
    keys = [keys] if isinstance(keys, str) else keys
    included = {}
    passing = {str(x).strip().casefold() for x in job.get("pass_values", ["pass"])}
    seen = set()
    for i, row in enumerate(rows, 1):
        if keys:
            require(all(k in row and not missing(row[k]) for k in keys), "Missing member key")
            member = str(row[keys[0]]) if len(keys) == 1 else json.dumps([row[k] for k in keys], ensure_ascii=False)
        else:
            member = str(i)
        require(member not in seen, "Nonunique member key. Declare a unique or composite member_key")
        seen.add(member)
        if "qc" in columns and str(row[columns["qc"]]).strip().casefold() not in passing:
            exclusions.append(dict(scope="qc", key=member, reason="QC did not pass"))
            continue
        included[member] = row
    require(included, "No observations passed QC")
    return included, exclusions, flow, {q.get("name", q.get("id")): sources[q.get("name", q.get("id"))] for q in queries}


METHODS = {"describe": "describe", "welch_t": "group_compare", "student_t": "group_compare",
           "mann_whitney": "group_compare", "anova": "group_compare", "welch_anova": "group_compare",
           "kruskal": "group_compare", "paired_t": "paired_compare", "wilcoxon": "paired_compare",
           "pearson": "correlation", "spearman": "correlation", "ols": "ols",
           "fisher": "categorical", "chi_square": "categorical"}


def holm(rows):
    ordered = sorted(rows, key=lambda x: x["p"])
    previous = 0
    for i, row in enumerate(ordered):
        previous = min(1., max(previous, (len(rows) - i) * row["p"]))
        row["holm_p"] = previous


def summary(values):
    return dict(n=len(values), mean=st.fmean(values), median=st.median(values),
                sd=st.stdev(values) if len(values) > 1 else None, min=min(values), max=max(values))


def interval(mean, se, df, alpha, stats):
    radius = float(stats.t.isf(alpha / 2, df) * se)
    return {"ci": [mean - radius, mean + radius], "ci_half_width": radius,
            "se": se, "df": df}


def paired(rows, spec, excluded):
    subject = spec.get("subject", spec.get("subject_key"))
    require(subject, "Pair by an explicit subject column")
    observed = defaultdict(dict)
    wide = "before" in spec and "after" in spec
    levels = [spec["before"], spec["after"]] if wide else list(map(str, spec["levels"]))
    require(len(set(levels)) == len(levels) == 2, "Specify two distinct paired measurements")
    for key, row in rows.items():
        if missing(row[subject]):
            excluded.append(dict(key=key, reason="missing subject"))
            continue
        sid = str(row[subject])
        items = [(k, row[k]) for k in levels] if wide else [
            (str(row[spec.get("condition", spec.get("time", spec.get("group")))]), row[spec["outcome"]])]
        for level, value in items:
            if level not in levels:
                excluded.append(dict(key=key, reason="outside paired levels"))
                continue
            require(level not in observed[sid], "Duplicate subject and condition")
            try:
                observed[sid][level] = (numeric(value), key)
            except (ValueError, TypeError):
                observed[sid][level] = (None, key)
    points, margins = [], {level: [] for level in levels}
    for sid, cells in sorted(observed.items()):
        for level, (value, key) in cells.items():
            if value is not None:
                margins[level].append(value)
        if not all(level in cells and cells[level][0] is not None for level in levels):
            excluded.append(dict(key=sid, source_keys=sorted(set(v[1] for v in cells.values())),
                                 reason="incomplete pair"))
            continue
        x, y = (cells[level][0] for level in levels)
        points.append(dict(key=sid, x=x, y=y, difference=y-x,
                           source_keys=list(dict.fromkeys(cells[k][1] for k in levels))))
    return points, {k: dict(n=len(v), mean=st.fmean(v) if v else None) for k, v in margins.items()}


def members(rows, spec, kind, excluded):
    if kind == "paired_compare":
        return paired(rows, spec, excluded)
    if kind == "ols" and "predictors" in spec:
        predictors = spec["predictors"]
        require(isinstance(predictors, list) and predictors and len(predictors) == len(set(predictors)),
                "List each predictor once")
    outcome = spec.get("outcome", spec.get("y", spec.get("value")))
    points = []
    for key, row in rows.items():
        try:
            point = dict(key=key)
            if kind == "categorical":
                if missing(row[outcome]):
                    raise ValueError
                point["category"] = str(row[outcome])
                point["y"] = int(point["category"] == str(spec["event"]))
            else:
                point["y"] = numeric(row[outcome])
            if kind in ("group_compare", "categorical") or kind == "describe" and "group" in spec:
                if missing(row[spec["group"]]):
                    raise ValueError
                point["group"] = str(row[spec["group"]])
                if "levels" in spec and point["group"] not in list(map(str, spec["levels"])):
                    excluded.append(dict(key=key, reason="outside declared levels"))
                    continue
            if kind == "correlation":
                point["x"] = numeric(row[spec["x"]])
            if kind == "ols":
                predictors = spec.get("predictors") or [spec["x"]]
                point["predictors"] = {k: numeric(row[k]) for k in predictors}
                point["x"] = point["predictors"][predictors[0]]
            points.append(point)
        except (TypeError, ValueError, OverflowError):
            excluded.append(dict(key=key, reason="missing or invalid selected value"))
    return points, None


def paired_test(points, method, alpha, stats):
    diffs = [p["difference"] for p in points]
    n = len(diffs)
    require(n >= 2, "At least two complete pairs are required")
    mean, sd = st.fmean(diffs), st.stdev(diffs)
    test = dict(mean_difference=mean, median_difference=st.median(diffs),
                direction="second minus first", complete_pair_means=[st.fmean(p[k] for p in points) for k in ("x", "y")],
                difference_interval="two-sided t interval for the complete-pair mean")
    test.update(interval(mean, sd / math.sqrt(n), n-1, alpha, stats))
    if method == "paired_t":
        require(sd > 0, "No variation in paired differences")
        stat, prob = stats.ttest_1samp(diffs, 0.)
    elif not any(diffs):
        stat, prob = 0., 1.
    else:
        stat, prob = stats.wilcoxon(diffs, alternative="two-sided", zero_method="wilcox")
    return dict(test, statistic=float(stat), p=float(prob))


def correlation(points, method, alpha, stats):
    x, y = ([p[k] for p in points] for k in ("x", "y"))
    require(len(x) >= 3 and len(set(x)) > 1 and len(set(y)) > 1,
            "A correlation requires three or more varying complete observations")
    r, prob = (stats.pearsonr if method == "pearson" else stats.spearmanr)(x, y)
    r = float(r)
    bounds = None
    if len(x) > 3:
        if abs(r) >= 1.0:
            bounds = [r, r]
        else:
            radius = stats.norm.isf(alpha / 2) / math.sqrt(len(x)-3)
            bounds = [math.tanh(math.atanh(r) + sign * radius) for sign in (-1, 1)]
    return dict(r=r, p=float(prob), ci=bounds, interval_method="Approximate Fisher z" if bounds else "Requires n > 3")


def two_groups(a, b, method, alpha, stats):
    n, m = len(a), len(b)
    delta = st.fmean(a) - st.fmean(b)
    if method == "mann_whitney":
        u, p = stats.mannwhitneyu(a, b, alternative="two-sided")
        return dict(statistic=float(u), p=float(p), mean_difference=delta, rank_biserial=2*float(u)/(n*m)-1)
    va, vb = st.variance(a), st.variance(b)
    if method == "student_t":
        df = n+m-2
        variance = ((n-1)*va + (m-1)*vb) / df * (1/n + 1/m)
    else:
        variance = va/n + vb/m
        require(variance > 0, "No within-group variation")
        df = variance**2 / ((va/n)**2/(n-1) + (vb/m)**2/(m-1))
    require(variance > 0, "No within-group variation")
    se = math.sqrt(variance)
    return dict(statistic=delta/se, p=float(2*stats.t.sf(abs(delta/se), df)), mean_difference=delta,
                **interval(delta, se, df, alpha, stats))


def group_test(samples, method, alpha, stats):
    groups = list(samples.values())
    k = len(groups)
    require(k >= 2 and all(len(g) >= 2 for g in groups), "Each group needs at least two observations")
    if method in ("welch_t", "student_t", "mann_whitney"):
        require(k == 2, "Select exactly two groups")
        return two_groups(*groups, method, alpha, stats)
    if method == "welch_anova":
        require(all(st.variance(g) > 0 for g in groups), "Welch ANOVA requires positive variances")
        weights = [len(g)/st.variance(g) for g in groups]
        total = sum(weights)
        center = sum(w*st.fmean(g) for w, g in zip(weights, groups))/total
        between = sum(w*(st.fmean(g)-center)**2 for w, g in zip(weights, groups))/(k-1)
        adjust = sum((1-w/total)**2/(len(g)-1) for w, g in zip(weights, groups))/(k*k-1)
        stat = between / (1+2*(k-2)*adjust)
        prob = stats.f.sf(stat, k-1, 1/(3*adjust))
    else:
        stat, prob = (stats.f_oneway if method == "anova" else stats.kruskal)(*groups)
    pair_method = {"anova": "student_t", "welch_anova": "welch_t", "kruskal": "mann_whitney"}[method]
    pairs = [dict(first=a, second=b, method=pair_method,
                  **two_groups(samples[a], samples[b], pair_method, alpha, stats))
             for a, b in combinations(samples, 2)]
    holm(pairs)
    return dict(statistic=float(stat), p=float(prob), pairs=pairs)


def evaluate(points, spec, method, alpha):
    kind = METHODS[method]
    require(points, "No complete observations for " + method)
    result = dict(method=method, n=len(points), alpha=alpha, included_keys=[p["key"] for p in points])
    samples = defaultdict(list)
    if "group" in points[0]:
        for p in points:
            samples[p["group"]].append(p["y"])
        order = list(map(str, spec.get("levels", sorted(samples))))
        require(len(set(order)) == len(order) and set(order) == set(samples), "A declared group is absent")
        samples = {k: samples[k] for k in order}
        result.update(levels=order, summaries={k: summary(v) for k, v in samples.items()})
    if kind == "describe":
        return dict(result, **{k:v for k,v in summary([p["y"] for p in points]).items() if k != "n"})
    stats, _ = _scipy()
    if kind == "paired_compare":
        result.update(paired_test(points, method, alpha, stats))
    elif kind == "correlation":
        result.update(correlation(points, method, alpha, stats))
    elif kind == "group_compare":
        result.update(group_test(samples, method, alpha, stats))
    elif kind == "categorical":
        require(len(samples) == 2 and len({p["category"] for p in points}) == 2,
                "Categorical contrasts need a 2 by 2 table")
        table = [[sum(v), len(v)-sum(v)] for v in samples.values()]
        require(0 < sum(r[0] for r in table) < len(points), "Unobserved event")
        result.update(binary(table, alpha))
        chi, prob, _, expected = stats.chi2_contingency(table, correction=False)
        sparse = bool((expected < 5).any())
        result.update(expected=expected.tolist(), sparse=sparse, requested_method=method, event=str(spec["event"]))
        if method == "chi_square" and not sparse:
            result.update(statistic=float(chi), p=float(prob))
        else:
            result.update(method="fisher", p=result["fisher_p"])
    else:
        predictors = {k: [p["predictors"][k] for p in points] for k in points[0]["predictors"]}
        result.update(fit(predictors, [p["y"] for p in points], alpha))
        for row in result["coefficients"]:
            row["ci_half_width"] = (row["ci"][1] - row["ci"][0])/2
    require(math.isfinite(result.get("p", 0)), "Undefined test statistic")
    return result


def sensitivity_keys(points, primary, kind):
    if kind == "ols":
        return {p["key"] for p, d in zip(points, primary["cooks_d"]) if d > 4/len(points)}
    if kind == "categorical":
        return set()
    groups = defaultdict(list)
    for point in points:
        groups[point.get("group")].append(point)
    flags = set()
    for subset in groups.values():
        if len(subset) < 4:
            continue
        for k in (["difference"] if kind == "paired_compare" else ["x", "y"] if kind == "correlation" else ["y"]):
            q1, _, q3 = st.quantiles([p[k] for p in subset], method="inclusive")
            spread = 1.5*(q3-q1)
            flags.update(p["key"] for p in subset if not q1-spread <= p[k] <= q3+spread)
    return flags


def calculate(job, incoming):
    rows, exclusions, flow, queries = load_rows(job, incoming)
    results, plots, warnings, families = {}, {}, [], defaultdict(list)
    first_seen, copies = {}, set()
    for key, row in rows.items():
        identity = tuple(row.items())
        if identity in first_seen:
            copies.add(key)
        else:
            first_seen[identity] = key
    specs = job["analyses"]
    require(isinstance(specs, list) and specs, "Declare at least one analysis")
    for i, spec in enumerate(specs, 1):
        name = spec.get("analysis_id", spec.get("id", f"analysis_{i}"))
        require(isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", name) and name not in results,
                "Use distinct simple analysis IDs")
        method = spec.get("method", spec.get("type", spec.get("mode")))
        kind = METHODS.get(method)
        require(kind and spec.get("type", kind) == kind, "Choose a matching analysis type and method")
        alpha = spec.get("alpha", job.get("alpha", 0.05))
        require(type(alpha) in (float, int) and 0 < alpha < 1, "Invalid alpha")
        omitted = []
        points, margins = members(rows, spec, kind, omitted)
        primary = evaluate(points, spec, method, alpha)
        if margins:
            primary["marginal_means"] = margins
        if primary.get("sparse") and method == "chi_square":
            warnings.append(name + " uses Fisher's exact test because an expected count is below five.")
        if kind == "correlation":
            families[spec.get("family", "correlations")].append(primary)
            if primary["ci"] is None:
                warnings.append(name + " has too few members for a Fisher z interval.")
        excluded = sensitivity_keys(points, primary, kind)
        subset = [p for p in points if p["key"] not in excluded]
        try:
            sensitivity = evaluate(subset, spec, method, alpha)
        except (ValueError, ArithmeticError) as exc:
            sensitivity = dict(n=len(subset), included_keys=[p["key"] for p in subset], reason=str(exc))
            warnings.append(name + " sensitivity unavailable. " + str(exc))
        reason = "Cook's D > 4/n" if kind == "ols" else "1.5 IQR" if kind != "categorical" else "No continuous screen"
        exclusions.extend(dict(r, analysis_id=name, scope="primary") for r in omitted)
        exclusions.extend(dict(analysis_id=name, key=k, scope="sensitivity", reason=reason) for k in sorted(excluded))
        results[name] = dict(analysis_id=name, type=kind, primary=primary, sensitivity=sensitivity,
                             sensitivity_rule=reason, excluded_count=len(omitted))
        if copies:
            reduced = [p for p in points if p["key"] not in copies]
            try:
                refit = evaluate(reduced, spec, method, alpha)
                if kind == "correlation":
                    families[("deduplicated", spec.get("family", "correlations"))].append(refit)
            except (ValueError, ArithmeticError) as exc:
                refit = dict(n=len(reduced), reason=str(exc))
                warnings.append(name + " duplicate refit unavailable. " + str(exc))
            results[name]["duplicate_sensitivity"] = dict(omitted_keys=sorted(copies), refit=refit)
        plots[name] = dict(scope="Full eligible descriptive population" if kind == "describe" else "Primary analysis members",
                           analysis_id=name, included_keys=primary["included_keys"], points=points)
    for family in families.values():
        holm(family)
    return dict(analyses=results, flow=flow, n=len(rows), exclusions=exclusions, plot_data=plots,
                warnings=warnings, sql_results=queries, observations=rows)


def allowed(job):
    contract = job.get("output_contract", {})
    if not isinstance(contract, dict) or contract.get("allowed_files") is None:
        return None
    files = contract["allowed_files"]
    require(isinstance(files, list) and all(isinstance(p, str) for p in files), "Invalid allowed_files list")
    if not files or "*" in files:
        return None
    names = {p.replace("\\", "/").removeprefix("/app/output/") for p in files}
    require("result.json" in names and all(not Path(n).is_absolute() and ".." not in n.split("/") and ":" not in n
                                            for n in names), "The contract must permit result.json and safe paths")
    required = contract_parts(contract)[1]
    require(set(required) <= names, "Required files conflict with allowed_files")
    return names


def manifest(job, facts, work):
    """Keep receipt paths accurate when only selected evidence can be released."""
    names = allowed(job)
    files = facts["files"]
    if names is not None:
        diverted = {name: (work / "evidence" / name).as_posix() for name in files if name not in names}
        facts["files"] = [n for n in files if n in names]
        facts["work_files"] = diverted
        for field, value in list(facts.items()):
            if isinstance(value, str) and value in diverted:
                facts[field] = diverted[value]
            elif field in ("plots", "checkpoints"):
                facts[field] = [diverted.get(name, name) for name in value]
    return files


def destination(job, work, release, name):
    names = allowed(job)
    if names is not None and name not in names:
        root = work / "evidence"
        require(not root.is_symlink(), "Evidence directory cannot be a link")
    else:
        root = release
    target = root / name
    require(root.resolve() in target.resolve().parents and not target.is_symlink(), "Unsafe release path")
    target.parent.mkdir(exist_ok=True, parents=True)
    return target


@contextmanager
def evidence(job, work, release):
    names = allowed(job)
    if names is None:
        yield release
        return
    require(set(snapshot(release)) <= names, "Nonlisted delivery file")
    with tempfile.TemporaryDirectory() as folder:
        stage = Path(folder).resolve()
        for root in (release, work / "evidence"):
            if root.is_dir():
                require(not root.is_symlink(), "Unsafe evidence directory")
                for name in snapshot(root.resolve()):
                    if (name in names) == (root == release):
                        (stage / name).parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(root / name, stage / name)
        yield stage


def replay(stage, entry, job):
    """Embed this installed implementation and the resolved plan, without raw observations."""
    files = {p.name: p.read_text(encoding="utf-8") for p in sorted(Path(__file__).parent.glob("*.py"))}
    plan = {k: v for k, v in job.items() if k not in ("case_id", "output_contract")}
    script = '''import sys; sys.dont_write_bytecode = True
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

parser = argparse.ArgumentParser(description="Replay the original analysis in a fresh output folder.")
parser.add_argument("--inbox", type=Path, default=Path("/input"))
parser.add_argument("--release", type=Path, required=True)
args = parser.parse_args()
with tempfile.TemporaryDirectory() as folder:
    root = Path(folder)
    for name, source in SOURCES.items():
        (root / name).write_bytes(source.encode("utf-8"))
    bench = root / "work"
    bench.mkdir()
    (bench / "plan.json").write_bytes(json.dumps(PLAN, ensure_ascii=False).encode("utf-8"))
    sys.exit(subprocess.call([sys.executable, "-B", str(root / ENTRY), "--inbox", str(args.inbox.resolve()),
                              "--release", str(args.release.resolve()), "--bench", str(bench), "--plan", "plan.json"]))
'''
    head, rest = script.split("\n", 1)
    put(stage / "reproduce.py", head + "\nSOURCES = " + repr(files) + "\nENTRY = " + repr(entry)
        + "\nPLAN = " + repr(plan) + "\n" + rest)


def clean(text):
    return html.escape(str(text)).replace("|", "&#124;").replace("\n", " ")


def fmt(x):
    return "unavailable" if x is None else f"{x:.6g}"


def finding(row):
    if "reason" in row:
        return "Refit unavailable. " + clean(row["reason"])
    if "coefficients" in row:
        slope = row["coefficients"][1]
        return f'{clean(slope["term"])} slope {fmt(slope["estimate"])} with HC3 SE {fmt(slope["hc3_se"])}'
    if "mean_difference" in row:
        return "Mean difference " + fmt(row["mean_difference"])
    if "r" in row:
        return "Correlation " + fmt(row["r"])
    if "risk_difference" in row:
        return f'Risk difference {fmt(row["risk_difference"])}, odds ratio {fmt(row["odds_ratio"])}'
    if "mean" in row:
        return "Mean " + fmt(row["mean"])
    return "Omnibus statistic " + fmt(row["statistic"])


def report_links(job, text):
    permitted = allowed(job)
    if permitted is None:
        return text

    def link(match):
        original, label, name = match.group(0), match.group(1), match.group(2)
        if name in permitted:
            return original
        return label + " (see " + name + " in the work directory)"

    return re.sub(r"!?\[([^\]\n]+)\]\(([a-zA-Z0-9_.-]+)\)", link, text)


def report(job, data):
    results = data["analyses"]
    first = next(iter(results.values()))
    p = first["primary"]
    question = clean(job.get("question", job.get("research_question", "What do the recorded measurements show?")))
    lead = f'{finding(p)} for {clean(first["analysis_id"])} across {p["n"]} eligible members'
    if "p" in p:
        lead += f' (two-sided p = {fmt(p["p"])})' if "pairs" not in p else f' (p = {fmt(p["p"])})'
    lines = ["# Analysis of recorded measurements", "", question, "", lead + ".", "",
             "## Observation flow", "", "| Source | Rows |", "|---|---:|"]
    lines.extend(f"| {clean(k)} | {n} |" for k, n in data["flow"].items())
    lines += [f'| Eligible after reconciliation and QC | {data["n"]} |', "",
              "## Primary and sensitivity results", "",
              "| Analysis | Method | Primary N | Primary estimate | p | Sensitivity N | Refit | Refit p |",
              "|---|---|---:|---|---:|---:|---|---:|"]
    for name, item in results.items():
        a, b = item["primary"], item["sensitivity"]
        lines.append(f'| {clean(name)} | {a["method"]} | {a["n"]} | {finding(a)} | {fmt(a.get("p"))} | '
                     f'{b["n"]} | {finding(b)} | {fmt(b.get("p"))} |')
    for name, item in results.items():
        a = item["primary"]
        lines += ["", "### " + clean(name), "",
                  f'The primary estimate retains outliers. Sensitivity rule is {item["sensitivity_rule"]}. '
                  f'Exclusions before estimation totaled {item["excluded_count"]}.']
        if item.get("duplicate_sensitivity"):
            refit = item["duplicate_sensitivity"]["refit"]
            lines.append(f'After removing later exact copies, n = {refit["n"]}. {finding(refit)}.')
        if a.get("ci"):
            lines.append(f'At {100*(1-a["alpha"]):g}% confidence, the interval runs from {fmt(a["ci"][0])} '
                         f'to {fmt(a["ci"][1])}.')
            detail = a.get("interval_method", a.get("difference_interval"))
            if detail:
                lines.append(detail.capitalize().replace("fisher", "Fisher") + ".")
        if "holm_p" in a:
            lines.append(f'The Holm-adjusted p-value is {fmt(a["holm_p"])}.')
        if "marginal_means" in a:
            lines += ["", "Differences use the second measurement minus the first. Marginal means include unpaired values.",
                      "", "| Measurement | Marginal N | Marginal mean | Complete-pair mean |", "|---|---:|---:|---:|"]
            for (label, m), mean in zip(a["marginal_means"].items(), a["complete_pair_means"]):
                lines.append(f'| {clean(label)} | {m["n"]} | {fmt(m["mean"])} | {fmt(mean)} |')
        if "summaries" in a:
            lines += ["", "| Group | N | Mean | SD |", "|---|---:|---:|---:|"]
            for key, g in a["summaries"].items():
                lines.append(f'| {clean(key)} | {g["n"]} | {fmt(g["mean"])} | {fmt(g["sd"])} |')
        if "pairs" in a:
            lines += ["", "| Contrast | Difference | Raw p | Holm p |", "|---|---:|---:|---:|"]
            for pair in a["pairs"]:
                lines.append(f'| {clean(pair["first"])} minus {clean(pair["second"])} | {fmt(pair["mean_difference"])} '
                             f'| {fmt(pair["p"])} | {fmt(pair["holm_p"])} |')
        if "coefficients" in a:
            lines += ["", "| Term | Estimate | HC3 SE | Lower | Upper | p |", "|---|---:|---:|---:|---:|---:|"]
            for c in a["coefficients"]:
                lines.append(f'| {clean(c["term"])} | {fmt(c["estimate"])} | {fmt(c["hc3_se"])} | '
                             f'{fmt(c["ci"][0])} | {fmt(c["ci"][1])} | {fmt(c["p"])} |')
            lines += ["", f'R² = {fmt(a["r_squared"])}. Residual normality p = {fmt(a["assumptions"]["normality"]["p"])}. '
                      f'RESET-2 p = {fmt(a["reset2"]["p"])}.']
        lines.extend(["", f"![Observations for {clean(name)}](plot_{name}.svg)"])
    lines += ["", "## Limits", "", "Associations alone do not establish causality. Missing values are excluded per analysis. "
              "A sensitivity estimate uses the recorded subset and cannot replace the primary estimate. "
              "Rank tests concern distributions. Fisher z limits for rank correlations are approximate."]
    lines.extend("- " + clean(w) for w in data["warnings"])
    return report_links(job, "\n".join(lines) + "\n")


def chart(name, plot, spec):
    points = plot["points"]
    groups = sorted({p["group"] for p in points if "group" in p})
    xs = [groups.index(p["group"]) if groups else p.get("x", i+1) for i, p in enumerate(points)]
    ys = [p["y"] for p in points]
    xname = spec.get("group") if groups else spec.get("x", (spec.get("predictors") or [None])[0])
    yname = spec.get("outcome", spec.get("value", spec.get("y")))
    if "difference" in points[0]:
        xname, yname = (spec["before"], spec["after"]) if "before" in spec else spec["levels"]
    def scale(x, values, start, length):
        lo, hi = min(values), max(values)
        return start + length*((x-lo)/(hi-lo) if hi > lo else .5)
    def label(x, y, content, anchor="middle", size=13):
        return (f'<text x="{x:.3f}" y="{y}" font-size="{size}" text-anchor="{anchor}">'
                + html.escape(str(content)) + '</text>')
    width = max(760, 160*len(groups)+170)
    length = width-170
    lines = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} 430" width="{width}" height="430">',
             '<rect width="100%" height="100%" fill="#fff"/>',
             '<g font-family="sans-serif" fill="#123447">',
             label(36, 35, name, "start", 20),
             label(36, 60, f'{plot["scope"]}   ·   n = {len(points)}', "start", 14),
             label(36, 87, yname, "start", 14)]
    for i in range(5):
        if max(ys) == min(ys) and i != 2:
            continue
        y = 342-i*56
        lines.append(f'<path d="M105 {y} H{width-45}" stroke="#d1dfe3"/>')
        lines.append(label(93, y+4, fmt(min(ys)+(max(ys)-min(ys))*i/4), "end"))
    ticks = list(enumerate(groups)) if groups else [(x, fmt(x)) for x in sorted({min(xs), max(xs)})]
    lines += [label(scale(x, xs, 120, length), 372, text) for x, text in ticks]
    lines.append(label(width/2, 406, xname or "Eligible observation order", size=15))
    for i, (p, x, y) in enumerate(zip(points, xs, ys)):
        cx = scale(x, xs, 120, length) + (8*math.sin(i*2.4) if groups else 0)
        cy = scale(y, ys, 342, -224)
        key = html.escape(p["key"], quote=True)
        lines.append(f'<circle data-member="{key}" cx="{cx:.4f}" cy="{cy:.4f}" r="4" '
                     f'fill="#007b83" fill-opacity=".67"><title>{key} · {fmt(y)}</title></circle>')
    return "\n".join(lines + ["</g></svg>", ""])


def extended(job):
    design = job.get("design") or {}
    return "analyses" in job or design.get("mode") in ("paired", "paired_compare", "correlation", "paired_t",
                                                       "wilcoxon", "pearson", "spearman")


def normalize(job):
    if "analyses" in job:
        return job
    design = job["design"]
    spec = dict(design)
    spec.setdefault("method", {"paired": "paired_t", "paired_compare": "paired_t",
                               "correlation": "pearson"}.get(design["mode"], design["mode"]))
    return dict(job, analyses=[spec])


def estimates(job, incoming, stage, entry):
    job = normalize(job)
    data = calculate(job, incoming)
    for key in ("analyses", "exclusions", "plot_data", "sql_results", "observations", "flow"):
        put(stage / (key + ".json"), data[key])
    if any("duplicate_sensitivity" in v for v in data["analyses"].values()):
        put(stage / "duplicate_sensitivity.json", {k:v["duplicate_sensitivity"] for k,v in data["analyses"].items()})
    put(stage / "analysis_plan.json", job)
    put(stage / "report.md", report(job, data))
    for (name, plot), spec in zip(data["plot_data"].items(), job["analyses"]):
        put(stage / f"plot_{name}.svg", chart(name, plot, spec))
    put(stage / "members.json", {name: item["primary"]["included_keys"] for name, item in data["analyses"].items()})
    replay(stage, entry, job)
    return analysis_facts(data)


def analysis_facts(data):
    first = next(iter(data["analyses"].values()))["primary"]
    facts = dict(n=data["n"], analyses=data["analyses"], statistics=data["analyses"], flow=data["flow"],
                 report="report.md", warnings=data["warnings"], exclusions="exclusions.json",
                 members="members.json", plots=[f"plot_{k}.svg" for k in data["analyses"]],
                 reproduce="reproduce.py", analysis="analyses.json", findings=data["analyses"],
                 sample_size=first["n"], method=first["method"], sql_results=data["sql_results"])
    facts.update({key: first[key] for key in ("p", "r", "ci", "mean_difference", "mean", "holm_p") if key in first})
    if "p" in first:
        facts["p_value"] = first["p"]
    if first.get("ci"):
        facts["confidence_interval"] = first["ci"]
    facts.update(results=data["analyses"], row_count=data["n"], summary=data["analyses"],
                 included_keys=first["included_keys"], figure=facts["plots"][0])
    return facts


def check_outputs(job, incoming, stage):
    """Reopen inputs, regenerate membership, then compare numeric fields and each visible mark."""
    job = normalize(job)
    data = calculate(job, incoming)
    require(read(stage / "analysis_plan.json") == job, "The saved plan differs")
    for key in ("analyses", "exclusions", "plot_data", "sql_results", "observations", "flow"):
        require(read(stage / (key + ".json")) == data[key], "Raw recomputation differs in " + key)
    if any("duplicate_sensitivity" in v for v in data["analyses"].values()):
        expected = {k:v["duplicate_sensitivity"] for k,v in data["analyses"].items()}
        require(read(stage / "duplicate_sensitivity.json") == expected, "Duplicate refit changed")
    keys = read(stage / "members.json")
    require(keys == {k: item["primary"]["included_keys"] for k, item in data["analyses"].items()},
            "Included keys differ")
    for (name, plot), spec in zip(data["plot_data"].items(), job["analyses"]):
        require(keys[name] == [p["key"] for p in plot["points"]], "Plot and test members differ")
        require((stage / f"plot_{name}.svg").read_bytes() == chart(name, plot, spec).encode(),
                "Plot changed for " + name)
        independent_check(data["analyses"][name]["primary"], plot["points"])
    require((stage / "report.md").read_bytes() == report(job, data).encode(), "Report changed")
    result = read(stage / "result.json")
    facts = analysis_facts(data)
    facts["source_hashes"] = snapshot(incoming.resolve())
    verify_fields(job, facts, result, stage)
    return dict(complete=True, verified=list(data["analyses"]), n=data["n"],
                method="Rebuilt observations, estimates, intervals and plotted members from raw inputs")


def verify_fields(job, facts, result, stage=None):
    require(result.get("case_id") == job["case_id"], "Case identifier changed")
    contract = job.get("output_contract", {})
    closed = isinstance(contract, dict) and contract.get("additionalProperties") is False
    permitted = allowed(job)
    if stage is not None and permitted is None:
        files = sorted(p.relative_to(stage).as_posix() for p in stage.rglob("*")
                       if p.is_file() and p != stage / "result.json")
        facts = dict(facts, files=files)
    required = required_keys(contract)
    if result.get("status") == "completed":
        for name in required:
            require(name in result and result[name] is not None, "Missing required result field " + name)
    expected = required if closed else required.union(facts)
    aliases = job.get("result_keys", {})
    for key in expected.union(result):
        origin = aliases.get(key, key)
        if origin in facts:
            value = facts[origin]
            if permitted is not None and origin in ("report", "reproduce", "figure", "analysis", "members",
                                                       "exclusions", "verification", "plots"):
                actual = result.get(key)
                paths = actual if isinstance(actual, list) else [actual]
                originals = value if isinstance(value, list) else [value]
                require(len(paths) == len(originals) and all(
                    isinstance(path, str) and (path == name if name in permitted else
                                               path.endswith("/evidence/" + name))
                    for path, name in zip(paths, originals)), "Path differs in " + key)
            else:
                require(key in result and result[key] == value, "Result differs in " + key)


def independent_check(row, points):
    """Use direct identities separate from the estimator to check denominators, contrasts and uncertainty."""
    method, n = row["method"], len(points)
    require(n == row["n"] and row["included_keys"] == [p["key"] for p in points], "Incorrect sample")
    def agree(x, y):
        require(math.isclose(x, y, rel_tol=1e-7, abs_tol=1e-9), "Independent numeric check disagrees")
    if method == "describe":
        agree(row["mean"], math.fsum(p["y"] for p in points)/n)
        return
    stats, _ = _scipy()
    if "ci_half_width" in row:
        radius = float(stats.t.ppf(1-row["alpha"]/2, row["df"]) * row["se"])
        agree(radius, row["ci_half_width"])
        for sign, bound in zip((-1, 1), row["ci"]):
            agree(row["mean_difference"] + sign*radius, bound)
    if method in ("paired_t", "wilcoxon", "pearson", "spearman"):
        x, y = ([p[k] for p in points] for k in ("x", "y"))
        if method in ("pearson", "spearman"):
            if method == "spearman":
                x, y = stats.rankdata(x).tolist(), stats.rankdata(y).tolist()
            mx, my = st.fmean(x), st.fmean(y)
            r = math.fsum((a-mx)*(b-my) for a,b in zip(x,y))/((n-1)*st.stdev(x)*st.stdev(y))
            agree(row["r"], r)
            agree(row["p"], 2*stats.beta.cdf((1-min(1., abs(r)))/2, (n-2)/2, (n-2)/2))
        else:
            agree(row["mean_difference"], math.fsum(b-a for a,b in zip(x,y))/n)
            if method == "paired_t":
                agree(row["p"], stats.ttest_rel(y, x).pvalue)
            elif y != x:
                agree(row["p"], stats.wilcoxon(y, x).pvalue)
    elif method in ("student_t", "welch_t", "mann_whitney"):
        a, b = [[p["y"] for p in points if p["group"] == level] for level in row["levels"]]
        agree(row["mean_difference"], st.mean(a)-st.mean(b))
        if method != "mann_whitney":
            agree(row["p"], stats.ttest_ind(a, b, equal_var=method=="student_t").pvalue)
    elif method in ("chi_square", "fisher"):
        require(sum(map(sum, row["table"])) == n, "Wrong event denominator")
        agree(row["risk_difference"], row["risks"][0]-row["risks"][1])
    elif method == "ols":
        for c in row["coefficients"]:
            radius = stats.t.ppf(1-row["alpha"]/2, row["residual_df"])*c["hc3_se"]
            agree(radius, c["ci_half_width"])
            agree(2*stats.t.sf(abs(c["estimate"]/c["hc3_se"]), row["residual_df"]), c["p"])


def exploratory(job):
    return not extended(job) and not job.get("design")


def table_profile(fields, rows, semantics):
    """Count missing values separately from malformed entries in numerical columns."""
    columns = {}
    for field in fields:
        raw = [str(row[field]) for row in rows if not missing(row[field])]
        distinct = len(set(raw))
        numbers = [v for token in raw if (v := strict_number(token)) is not None]
        spec = semantics.get(field) if isinstance(semantics, dict) else None
        role = spec.get("role") if isinstance(spec, dict) else None
        numerical = role == "quantitative" or (role is None and numbers and len(numbers) * 2 >= len(raw))
        invalid = (len(raw) - len(numbers) if numerical else
                   sum(not s.isprintable() or s.strip() != s for s in raw))
        complete = bool(numbers) and len(numbers) == len(raw)
        integer = complete and all(x.is_integer() for x in numbers)
        candidate = integer and distinct <= 10
        kind = ("empty" if not raw else "integer" if integer else "numeric" if complete else
                "mixed" if numbers else "text")
        hint = "categorical candidate" if candidate else "numeric" if complete else "text or mixed"
        column = dict(type=kind, distinct=distinct, missing=len(rows)-len(raw), invalid=invalid, role=hint,
                      integer_valued=integer, categorical_candidate=candidate,
                      examples=list(dict.fromkeys(raw))[:4])
        if complete and not candidate:
            column["summary"] = summary(numbers)
        columns[field] = column
    return dict(n=len(rows), columns=columns)


def profiles(job, incoming, issues=None):
    """Inspection records per-table issues. A published exploratory run still requires valid sources."""
    tables = {}

    def problem(key, message):
        if issues is None:
            raise ValueError(f"{key}: {message}")
        issues.append(f"{key}: {message}")

    def inspect(key, read_table, source=None, table=None):
        try:
            fields, rows = read_table()
            meanings = job.get("semantics") if source == job.get("source") else None
            entry = table_profile(fields, rows, meanings)
            if source is not None:
                entry["source"] = source
            if table is not None:
                entry["table"] = table
            tables[key] = entry
        except (OSError, ValueError, KeyError, TypeError, ArithmeticError) as exc:
            problem(key, exc)

    for path in sorted(incoming.rglob("*")):
        key = path.relative_to(incoming).as_posix()
        if path.is_symlink():
            problem(key, "Use regular input files")
            continue
        if not path.is_file():
            continue
        suffix = path.suffix.lower()
        if suffix in (".csv", ".tsv"):
            inspect(key, lambda: records(path), key)
        elif suffix in (".sqlite", ".sqlite3", ".db"):
            tables_sql = ("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
                          "AND lower(sql) LIKE 'create table%' ORDER BY name")
            try:
                names = list(query(path, tables_sql))[1:]
            except (OSError, ValueError) as exc:
                problem(key, exc)
                continue
            if not names and issues is not None:
                problem(key, "No ordinary SQLite tables")
            for name, in names:
                inspect(key + "/" + name, lambda: records(path, table=name), key, name)
    if job.get("sql") or (job.get("source") and job.get("derive")):
        inspect("selected_query" if job.get("sql") else "derived", lambda: input_table(job, incoming))
    if not any(t["n"] for t in tables.values()):
        problem("Inventory", "No readable observations to profile")
    return tables


def profile_facts(job, incoming, issues=None):
    tables = profiles(job, incoming, issues)
    n = sum(t["n"] for name, t in tables.items() if name not in ("selected_query", "derived"))
    return dict(mode="exploratory", exploratory=True, tables=tables, profile=tables, table_count=len(tables),
                n=n, row_count=n, sample_size=n, summary=tables, findings=tables, report="report.md",
                analysis="column_review.json", verification="recalculation.json", reproduce="reproduce.py",
                warnings=["Exploratory screening only. Table row counts may include mirrored records."])


def profile_report(tables):
    lines = ["# Exploratory screening", "",
             "No prespecified design was supplied. These profiles describe the available tables. "
             "Counts refer to rows in each source. They cannot be pooled as independent observations.",
             "", "Review the meaning of integer codes before assigning quantitative predictors."]
    for name, table in tables.items():
        lines += ["", "## " + clean(name), "", f'Rows in this table total {table["n"]}.', "",
                  "| Column | Suggested role | Distinct | Missing | Mean | SD |", "|---|---|---:|---:|---:|---:|"]
        for field, c in table["columns"].items():
            values = c.get("summary", {})
            lines.append(f'| {clean(field)} | {c["role"]} | {c["distinct"]} | {c["missing"]} | '
                         f' {fmt(values.get("mean"))} | {fmt(values.get("sd"))} |')
    return "\n".join(lines) + "\n"


def screen_all(job, incoming, stage):
    facts = profile_facts(job, incoming)
    put(stage / "column_review.json", facts["tables"])
    put(stage / "report.md", profile_report(facts["tables"]))
    put(stage / "recalculation.json", {"verified": list(facts["tables"])})
    replay(stage, "test_contrasts.py", job)
    return facts


def check_profile(job, incoming, stage):
    facts = profile_facts(job, incoming)
    require(read(stage / "column_review.json") == facts["tables"], "Source profile changed")
    require((stage / "report.md").read_bytes() == profile_report(facts["tables"]).encode(), "Profile report changed")
    require(read(stage / "recalculation.json") == {"verified": list(facts["tables"])}, "Profile coverage changed")
    verify_fields(job, facts, read(stage / "result.json"), stage)
    return list(facts["tables"])


def duplicate_refit(job, incoming, profile):
    """Repeat the declared model once after omitting later exact copies only."""
    from cohort_tests import compare
    later = {d["row"] for d in profile["audits"]["duplicates"] if d["reason"] == "same_raw_fields"}
    if not later:
        return None
    design = job["design"]
    _, rows = input_table(job, incoming)
    retained = [row for i, row in enumerate(rows, 1) if i not in later]
    out = dict(omitted_rows=sorted(later), n=len(retained), primary_n=len(rows))
    mode, alpha, outcome = design["mode"], design["alpha"], design["outcome"]
    try:
        if mode == "regression":
            xs = {k: [numeric(r[k]) for r in retained] for k in design["predictors"]}
            estimate = fit(xs, [numeric(r[outcome]) for r in retained], alpha)
        else:
            groups = {g: [r[outcome] for r in retained if str(r[design["group"]]) == g] for g in design["levels"]}
            if mode == "groups":
                estimate = compare({g: list(map(numeric, v)) for g, v in groups.items()}, alpha)
            else:
                events = [sum(str(x) == design["event"] for x in v) for v in groups.values()]
                estimate = binary([[count, len(v)-count] for count, v in zip(events, groups.values())], alpha)
        out["findings"] = estimate
    except (ValueError, ArithmeticError) as exc:
        out["reason"] = str(exc)
    return out


def legacy_fields(result, mode):
    facts = dict(summary=result, statistics=result, results=result, method=mode)
    if mode == "groups":
        facts.update(p_value=result["parametric"]["p"], group_statistics=result["summaries"],
                     effect_size=result["eta_squared"], comparisons=result["pairs"])
    elif mode == "binary":
        facts.update(p_value=result["fisher_p"], odds_ratio=result["odds_ratio"],
                     risk_difference=result["risk_difference"], confidence_interval=result["risk_difference_ci"])
    else:
        facts.update(r_squared=result["r_squared"], coefficients=result["coefficients"],
                     p_value=result["coefficients"][1]["p"], confidence_interval=result["coefficients"][1]["ci"])
    return facts


def study_report(design, result, n, text, sensitivity):
    lines = [text.rstrip(), "", "## Analysis summary", "", "| Design | Observations | Primary p |",
             "|---|---:|---:|", f'| {design["mode"]} | {n} | {fmt(legacy_fields(result, design["mode"])["p_value"])} |']
    if sensitivity:
        lines += ["", "## Exact duplicate sensitivity", "",
                  f'The primary analysis retains all {n} rows. Removing later exact copies leaves {sensitivity["n"]} rows.']
        if "findings" in sensitivity:
            fields = legacy_fields(sensitivity["findings"], design["mode"])
            lines.append("The refitted primary p-value is " + fmt(fields["p_value"]) + ".")
        else:
            lines.append("The reduced sample could not be fitted. " + clean(sensitivity["reason"]))
    return "\n".join(lines) + "\n"
