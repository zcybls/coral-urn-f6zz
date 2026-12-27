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
import secrets
import shutil
import sqlite3
import statistics as st
import tempfile

from cohort_tests import binary, fit, _scipy
from study_charts import chart as draw_chart, chart_metadata

from study_files import attachment, publish as put, parse as read, inventory as snapshot, contract_parts, required_keys

MISSING = {"?", "#n/a", "missing", "", "na", "n/a", "nan", "null", "none", "nd", "-999", ".", "<lod", "<loq"}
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


SCHEMA_READS = {"table_info", "table_list", "index_list", "foreign_key_list", "database_list"}
_SCHEMA_QUERY = re.compile(
    r"""\s*PRAGMA\s+(?:main\s*\.\s*)?(?P<name>[a-z_]+)\s*"""
    r"""(?P<arg>\(\s*(?:[a-z_]\w*|'(?:[^']|'')*'|"(?:[^"]|"")*"|\[[^\]]+\])\s*\))?\s*;?\s*""", re.I)


def read_query(sql):
    if not isinstance(sql, str):
        return False
    if re.match(r"\s*(?:SELECT|WITH)\b", sql, re.I):
        return True
    match = _SCHEMA_QUERY.fullmatch(sql)
    if not match or match["name"].lower() not in SCHEMA_READS:
        return False
    name = match["name"].lower()
    return name == "table_list" or (bool(match["arg"]) == (name != "database_list"))


def authorize(action, arg, function, database, trigger):
    if action == sqlite3.SQLITE_PRAGMA and (arg or "").lower() in SCHEMA_READS:
        return sqlite3.SQLITE_OK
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
            require(read_query(sql), "Only a read-only SELECT, WITH or listed schema PRAGMA is supported")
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
    x = strict_number(str(value))
    if x is None:
        raise ValueError("Invalid or nonfinite measurement")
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


def duplicate_policy(job):
    cleaning = job.get("cleaning", {})
    require(isinstance(cleaning, dict), "Cleaning must be an object")
    policy = cleaning.get("duplicate_policy", job.get("duplicate_policy", "retain"))
    require(policy in ("retain", "drop_exact"), "Use retain or drop_exact for duplicate_policy")
    if policy == "drop_exact":
        reason = next((cleaning.get(key, job.get(key)) for key in
                       ("duplicate_justification", "justification", "duplicate_reason", "reason")
                       if cleaning.get(key, job.get(key))), None)
        require(isinstance(reason, str) and reason.strip(), "Dropping exact copies requires a justification")
    return policy


def dataset_job(job, spec):
    """Resolve one dataset without mutating the shared plan or another question."""
    datasets = job.get("datasets", {})
    if isinstance(datasets, list):
        entries = {v.get("id") or v.get("name") or v.get("dataset"): v for v in datasets if isinstance(v, dict)}
        require(len(entries) == len(datasets) and all(entries), "Name each dataset once")
        datasets = entries
    require(isinstance(datasets, dict), "Use named datasets")
    key = spec.get("dataset", spec.get("dataset_id", job.get("dataset")))
    if not key and len(datasets) == 1 and not any(job.get(k) for k in ("source", "csv", "database")):
        key = next(iter(datasets))
    require(not key or key in datasets, "Unknown dataset " + str(key))
    config = datasets.get(key, {})
    if isinstance(config, str):
        config = {"source": config}
    require(isinstance(config, dict), "Each dataset needs a source or a settings object")
    result = dict(job)
    for layer in (config, spec):
        source = layer.get("source") or layer.get("file") or layer.get("path")
        if source or layer.get("csv") or layer.get("database"):
            for name in ("source", "csv", "database", "table", "sql", "base", "sql_queries", "joins", "reconcile"):
                result.pop(name, None)
        if source:
            result["source"] = source
        if "table" in layer or "sql" in layer:
            result.pop("sql", None)
            result.pop("table", None)
        for name in ("csv", "database", "table", "sql", "base", "sql_queries", "joins", "reconcile", "record_key",
                     "member_key", "columns", "pass_values", "derive", "semantics"):
            if name in layer:
                result[name] = layer[name]
        for name in ("column_roles", "cleaning", "units"):
            if name in layer:
                require(isinstance(layer[name], dict) and isinstance(result.get(name, {}), dict),
                        name + " must be an object")
                result[name] = {**result.get(name, {}), **layer[name]}
    duplicate_policy(result)
    return result


def primary_rows(job, rows, excluded):
    if duplicate_policy(job) == "retain":
        return rows
    seen, kept = set(), []
    for i, row in enumerate(rows, 1):
        signature = tuple(row.items())
        if signature in seen:
            excluded.append(dict(scope="cleaning", key=str(i), reason="later exact copy", retained=False))
        else:
            seen.add(signature)
            kept.append(row)
    return kept


def input_table(job, incoming):
    if isinstance(job.get("design"), dict) and not extended(job):
        job = dataset_job(job, job["design"])
    path = attachment(incoming, job.get("source") or job.get("csv") or job.get("database"))
    names, rows = records(path, job.get("table"), job.get("sql"))
    rows = primary_rows(job, rows, [])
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
    positions = {id(row): i for i, row in enumerate(rows, 1)}
    rows = primary_rows(job, rows, exclusions)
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
            member = str(positions.get(id(row), i))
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
           "fisher": "categorical", "chi_square": "categorical", "auto": "auto"}
KINDS = {"group_comparison": "group_compare", "groups": "group_compare", "group": "group_compare",
         "paired_comparison": "paired_compare", "paired": "paired_compare", "regression": "ols",
         "linear_regression": "ols", "contingency": "categorical", "association": "categorical"}


ALIASES = {alias: method for method, labels in {
    "welch_t": "t_test ttest ttest_ind welch welch_t_test", "student_t": "student_t_test pooled_t",
    "mann_whitney": "mann_whitney_u mwu rank_sum", "anova": "oneway_anova one_way_anova f_test",
    "kruskal": "kruskal_wallis kw", "paired_t": "paired_t_test ttest_rel",
    "wilcoxon": "wilcoxon_signed_rank signed_rank", "pearson": "pearson_r pearsonr",
    "spearman": "spearman_r spearmanr", "chi_square": "chi2 chisq chi_squared",
    "fisher": "fisher_exact", "ols": "linear_regression lm hc3", "describe": "summary descriptives",
}.items() for alias in labels.split()}


def role_names(roles):
    require(isinstance(roles, dict), "Column roles must be an object")
    result = {k: v.get("role") if isinstance(v, dict) else v for k, v in roles.items()}
    require(all(r in ("numeric", "categorical_coded", "identifier") for r in result.values()),
            "Unsupported column role")
    return result


def analysis_kind(spec, method):
    """Resolve the prespecified design. Never infer a test from observed p-values."""
    label = spec.get("type", spec.get("kind", spec.get("mode")))
    label = ALIASES.get(label, label)
    kind = KINDS.get(label, METHODS.get(label, label))
    if method == "auto":
        if kind in (None, "auto"):
            if "before" in spec or "subject" in spec or "subject_key" in spec:
                kind = "paired_compare"
            elif "event" in spec or "category" in spec:
                kind = "categorical"
            elif "group" in spec:
                kind = "group_compare"
            elif "x" in spec and "y" in spec:
                kind = "correlation"
        require(kind in ("group_compare", "paired_compare", "correlation", "categorical"),
                "Specify the design for automatic selection")
    else:
        expected = METHODS.get(method)
        require(expected and kind in (None, expected), "Choose a matching analysis type and method")
        kind = expected
    return kind


def analysis_spec(original, roles):
    spec = dict(original)
    label = spec.get("type", spec.get("kind", spec.get("mode")))
    label = ALIASES.get(label, label)
    method = spec.get("method", label if label in METHODS else "ols" if KINDS.get(label) == "ols" else "auto")
    method = ALIASES.get(method, method)
    kind = analysis_kind(spec, method)
    if kind in ("group_compare", "categorical") and "group" not in spec:
        spec["group"] = spec.get("x", spec.get("row"))
    if kind == "categorical":
        spec.setdefault("outcome", spec.get("y", spec.get("category", spec.get("column"))))
    if kind == "ols" and "predictors" not in spec:
        spec["predictors"] = spec["x"] if isinstance(spec.get("x"), list) else [spec.get("x")]
    roles = role_names(roles)
    quantitative = []
    if kind == "paired_compare" and "before" in spec:
        quantitative.extend((spec["before"], spec.get("after")))
    elif kind != "categorical":
        quantitative.append(spec.get("outcome", spec.get("y", spec.get("value"))))
    if kind == "correlation":
        quantitative.append(spec.get("x"))
    if kind == "ols":
        require(isinstance(spec["predictors"], list) and spec["predictors"], "List the regression predictors")
        require(all(isinstance(k, str) and k.strip() and k.isprintable() and k.strip().lower() != "intercept"
                    for k in spec["predictors"]), "Use unambiguous predictor names other than Intercept")
        quantitative.extend(spec["predictors"])
    require(all(isinstance(k, str) and k and roles.get(k, "numeric") == "numeric" for k in quantitative),
            "Select numeric columns for quantitative measurements")
    labels = [spec["group"]] if "group" in spec else []
    if kind == "categorical":
        labels.append(spec["outcome"])
    require(all(isinstance(k, str) and k and roles.get(k) != "identifier" for k in labels),
            "Select category columns, excluding identifiers")
    if "levels" in spec:
        levels = spec["levels"]
        require(isinstance(levels, list) and levels and len(set(map(str, levels))) == len(levels),
                "Specify distinct ordered levels")
        if method in ("welch_t", "student_t", "mann_whitney", "fisher"):
            require(len(levels) == 2, "Specify exactly two levels")
    require(type(spec.get("primary", False)) is bool, "Use a boolean primary flag")
    return spec, method, kind


class Unavailable(ValueError):
    """A valid question whose observations cannot support the requested estimate."""


def estimable(ok, message):
    if not ok:
        raise Unavailable(message)


def select_rows(rows, where):
    """Compile an AND of typed comparisons. Text labels preserve leading zeroes."""
    if where is None:
        return rows
    if isinstance(where, dict):
        where = [dict(column=k, op="in" if isinstance(v, list) else "==", value=v)
                 for k, v in where.items()]
    require(isinstance(where, list), "where must be a mapping or a list of conditions")
    fields = next(iter(rows.values()))
    checks = []
    compare = {">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le}

    def equal(raw, value):
        if type(value) in (int, float):
            return strict_number(str(raw)) == value
        return str(raw) == value

    for condition in where:
        require(isinstance(condition, dict) and set(condition) == {"column", "op", "value"},
                "Each where condition needs column, op and value")
        key, op, target = (condition[k] for k in ("column", "op", "value"))
        require(isinstance(key, str) and key in fields, "Unknown where column " + str(key))
        require(op in ("==", "!=", "in", "not_in", *compare), "Unsupported where operator " + str(op))
        multiple = op in ("in", "not_in")
        require(isinstance(target, list) == multiple, "Use a list only for in or not_in")
        choices = target if multiple else [target]
        require(all(isinstance(v, str) or type(v) in (int, float) and math.isfinite(v) for v in choices),
                "where values must be finite numbers or strings")
        if op in compare:
            bound = strict_number(str(target))
            require(bound is not None, "Ordered comparisons need a finite numeric bound")
            def match(raw, cmp=compare[op], limit=bound):
                number = strict_number(str(raw))
                return number is not None and cmp(number, limit)
        else:
            def match(raw, values=choices, negate=op in ("!=", "not_in")):
                return any(equal(raw, v) for v in values) != negate
        checks.append((key, match))
    return {key: r for key, r in rows.items() if all(not missing(r[k]) and match(r[k]) for k, match in checks)}


def unit_text(value):
    require(isinstance(value, str) and value.strip(), "Supply a nonempty physical unit")
    return re.sub(r"\s+", "", value).replace("µ", "μ")


# Compare spellings only. Keep the original display label and case-sensitive SI prefixes.
_UNIT_ALIASES = {
    "day": "d", "days": "d", "hr": "h", "hour": "h", "hours": "h",
    "mins": "min", "minute": "min", "minutes": "min",
    "sec": "s", "second": "s", "seconds": "s", "degC": "°C",
    "percent": "%", "megapascals": "MPa",
}
_UNIT_POWERS = str.maketrans("⁻⁺⁰¹²³⁴⁵⁶⁷⁸⁹", "-+0123456789")
_UNIT_FACTOR = re.compile(
    r"((?:da|[qryzafpnuμmcdhkMGTPEZYRQ])?(?:m|s|g|A|K|mol|cd|rad|sr|Hz|N|Pa|J|W|C|V|F|Ω|S|Wb|T|H|"
    r"lm|lx|Bq|Gy|Sv|kat|L|l|bar|cal|M|U|eq|eV|Da|Ah)|%|‰|°[CF]?|min|h|d|wk|week|yr|"
    r"ppm|ppb|ppt|rpm|bpm|mmHg|atm|psi|lb|oz|ft|in|yd|mi|gal|kWh|dB|AU|a\.u\.|CFU|IU|"
    r"秒|分钟|小时|天|克|千克|毫克|微克|升|毫升|米|厘米|毫米|摄氏度|"
    + "|".join(map(re.escape, _UNIT_ALIASES)) + r")(?:\^?([+-]?\d+))?")


def _unit_key(value):
    parts = re.split(r"([/·*])", value.translate(_UNIT_POWERS))
    for i in range(0, len(parts), 2):
        factor = _UNIT_FACTOR.fullmatch(parts[i])
        if not factor:
            return None
        symbol, exponent = factor.groups()
        parts[i] = _UNIT_ALIASES.get(symbol, symbol) + (exponent or "")
    return "".join(parts)


def unit_symbol(value):
    return _unit_key(value) is not None


def distinct_units(values):
    """Keep the first label for each recognized unit. Custom labels must match exactly."""
    labels = {}
    for value in dict.fromkeys(values):
        labels.setdefault(_unit_key(value) or value, value)
    return set(labels.values())


def _generic_unit_column(rows, key, roles):
    role = roles.get(key)
    if isinstance(role, dict):
        role = role.get("role")
    if role in ("identifier", "categorical_coded"):
        return False
    values = {row[key] for row in rows if not missing(row[key])}
    for value in values:
        if not isinstance(value, str):
            return False
        label = unit_text(value)
        # U1 and U2 are common sampling IDs, even though U can also carry a power.
        if re.fullmatch(r"[A-Z][0-9]+", label) or not unit_symbol(label):
            return False
    return bool(values)


def measurement_token(value, known=()):
    """Keep strict parsing for bare numbers. Split a valid number and a recognized unit only."""
    token = str(value)
    number = _NUMBER.match(token)
    if number and number.end() < len(token) and token[number.end():].strip():
        suffix = unit_text(token[number.end():])
        if (suffix in known or unit_symbol(suffix)) and strict_number(number[0]) is not None:
            return number[0], suffix
    return token, None


def column_units(rows, fields, config, column, spec=None):
    """Read units only from declarations, the header and measurement fields."""
    declarations = config.get("units", {})
    require(isinstance(declarations, dict), "units must map columns to units")
    role = config.get("column_roles", {}).get(column, {})
    role = role if isinstance(role, dict) else {}
    question = spec or {}
    units = [unit_text(source[key]) for source, key in
             ((declarations, column), (role, "unit"), (question, "unit")) if key in source]
    header = re.search(r"[(（]([^()（）]+)[)）]\s*$", column)
    if not units and header and header[1].strip():
        label = unit_text(header[1])
        if not re.fullmatch(r"[A-Za-z]", label) and unit_symbol(label):
            units.append(label)
    linked = question.get("unit_column", role.get("unit_column"))
    if linked is not None:
        require(isinstance(linked, str) and linked in fields, "Unknown unit_column " + str(linked))
        companions = [linked]
    else:
        companions = [k for k in fields if k.casefold() == (column + "_unit").casefold()]
        if not companions and spec is not None:
            owned = {v.get("unit_column") for k, v in config.get("column_roles", {}).items()
                     if k != column and isinstance(v, dict)}
            for other in config.get("analyses", []):
                if not isinstance(other, dict) or other.get("dataset") != question.get("dataset"):
                    continue
                if column not in (other.get("outcome"), other.get("y"), other.get("value"),
                                  other.get("before"), other.get("after")):
                    owned.add(other.get("unit_column"))
                    for key, declaration in other.get("column_roles", {}).items():
                        if key != column and isinstance(declaration, dict):
                            owned.add(declaration.get("unit_column"))
            companions = [k for k in fields if k.lower() in ("unit", "units") and k not in owned and k != column
                          and _generic_unit_column(rows, k, config.get("column_roles", {}))]
    for row in rows:
        if missing(row[column]):
            continue
        for key in companions:
            if not missing(row[key]):
                units.append(unit_text(row[key]))
        _, suffix = measurement_token(row[column])
        if suffix:
            units.append(suffix)
    return distinct_units(units)


def unit_view(rows, fields, config, spec, kind):
    """Check each input separately. Wide paired endpoints must share a measurement scale."""
    outcome = spec.get("outcome", spec.get("y", spec.get("value")))
    endpoints = [spec["before"], spec["after"]] if "before" in spec else [outcome]
    predictors = [spec["x"]] if kind == "correlation" else spec.get("predictors", [])
    names = endpoints + predictors
    needed = names + [spec[k] for k in ("group", "subject", "subject_key", "condition", "time") if k in spec]
    for key in needed:
        require(key in fields, "Missing field " + str(key))
    if kind == "categorical":
        return rows, spec.get("unit", "unit unspecified"), []
    if kind == "paired_compare" and "before" not in spec:
        require(spec.get("condition", spec.get("time", spec.get("group"))) in fields,
                "Supply a paired condition column")
    selected = list(rows.values())
    if "levels" in spec:
        group = spec.get("condition", spec.get("time", spec.get("group")))
        if group:
            levels = set(map(str, spec["levels"]))
            selected = [r for r in selected if str(r[group]) in levels]
    by_column = {key: column_units(selected, fields, config, key, spec) for key in endpoints}
    units = distinct_units(unit for labels in by_column.values() for unit in labels)
    conflicts = []
    if len(units) > 1:
        conflicts.append(" / ".join(endpoints) + " [" + ", ".join(sorted(units)) + "]")
    for key in predictors:
        seen = by_column[key] = column_units(selected, fields, config, key)
        if len(seen) > 1:
            conflicts.append(key + " [" + ", ".join(sorted(seen)) + "]")
    # Retain original tokens in observations and raw_snapshot. Never convert between scales.
    view = {}
    for key, raw in rows.items():
        cleaned = {}
        for col in names:
            token, suffix = measurement_token(raw[col], by_column[col])
            if suffix:
                cleaned[col] = token
        view[key] = {**raw, **cleaned} if cleaned else raw
    return view, ", ".join(sorted(units)) or "unit unspecified", conflicts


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


def paired(rows, spec, excluded, *, counts_only=False):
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
        point = dict(key=sid, x=x, y=y, source_keys=list(dict.fromkeys(cells[k][1] for k in levels)))
        if not counts_only:
            point["difference"] = y-x
        points.append(point)
    return points, {k: dict(n=len(v), mean=st.fmean(v) if v and not counts_only else None)
                    for k, v in margins.items()}


def members(rows, spec, kind, excluded, *, counts_only=False):
    if kind == "paired_compare":
        return paired(rows, spec, excluded, counts_only=counts_only)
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
                # The category itself is the estimand input. Choose the plot encoding below.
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
    if kind == "categorical":
        categories = sorted({p["category"] for p in points})
        if "event" in spec:
            event = str(spec["event"])
            categories = [event] + [c for c in categories if c != event]
        codes = {c: (1 - i if len(categories) == 2 else i) for i, c in enumerate(categories)}
        for p in points:
            p["y"] = codes[p["category"]]
    return points, None


def paired_test(points, method, alpha, stats):
    diffs = [p["difference"] for p in points]
    n = len(diffs)
    estimable(n >= 2, "At least two complete pairs are required")
    mean, sd = st.fmean(diffs), st.stdev(diffs)
    test = dict(mean_difference=mean, median_difference=st.median(diffs),
                direction="second minus first", complete_pair_means=[st.fmean(p[k] for p in points) for k in ("x", "y")],
                difference_interval="two-sided t interval for the complete-pair mean")
    test.update(interval(mean, sd / math.sqrt(n), n-1, alpha, stats))
    if method == "paired_t":
        estimable(sd > 0, "No variation in paired differences")
        stat, prob = stats.ttest_1samp(diffs, 0.)
    elif not any(diffs):
        stat, prob = 0., 1.
    else:
        stat, prob = stats.wilcoxon(diffs, alternative="two-sided", zero_method="wilcox")
    if method == "paired_t":
        test.update(cohens_dz=mean / sd, effect_name="cohens_dz", effect_size=mean / sd)
    else:
        nonzero = [x for x in diffs if x]
        ranks = stats.rankdata([abs(x) for x in nonzero])
        signed = sum(math.copysign(r, x) for x, r in zip(nonzero, ranks))
        effect = signed / float(sum(ranks)) if nonzero else 0.
        test.update(matched_rank_biserial=effect, effect_name="matched_rank_biserial", effect_size=effect)
    return dict(test, estimate=mean, statistic=float(stat), p=float(prob))


def correlation(points, method, alpha, stats):
    x, y = ([p[k] for p in points] for k in ("x", "y"))
    estimable(len(x) >= 3 and len(set(x)) > 1 and len(set(y)) > 1,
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
    return dict(r=r, statistic=r, df=len(x)-2, effect_name=method + "_r", effect_size=r,
                direction="positive" if r > 0 else "negative" if r < 0 else "zero",
                p=float(prob), ci=bounds, interval_method="Approximate Fisher z" if bounds else "Requires n > 3")


def shift_quantile(a, b, index):
    """Select a pairwise difference without allocating the entire Cartesian product."""
    if len(a) > len(b):
        return -shift_quantile(b, a, len(a)*len(b)-1-index)
    if len(a) * len(b) <= 100000:
        return sorted(x-y for x in a for y in b)[index]
    # Each row x + (-b) is sorted. A weighted median of row midpoints
    # discards at least one quarter of the remaining cells per iteration.
    ys = sorted(-y for y in b)
    ranges = [(x, 0, len(ys)) for x in a]
    while ranges:
        pivots = sorted((x + ys[(lo+hi)//2], hi-lo) for x, lo, hi in ranges)
        half = sum(w for _, w in pivots) // 2
        for pivot, weight in pivots:
            half -= weight
            if half < 0:
                break
        left, right, smaller, through = [], [], 0, 0
        for x, lo, hi in ranges:
            i = bisect.bisect_left(ys, pivot, lo, hi, key=lambda y: x+y)
            j = bisect.bisect_right(ys, pivot, i, hi, key=lambda y: x+y)
            smaller += i-lo
            through += j-lo
            if lo < i:
                left.append((x, lo, i))
            if j < hi:
                right.append((x, j, hi))
        if index < smaller:
            ranges = left
        elif index >= through:
            index -= through
            ranges = right
        else:
            return pivot
    raise ValueError("Invalid pairwise difference rank")


def shift_bounds(a, b, alpha, stats):
    n, m = len(a), len(b)
    size = n*m
    # Large-sample inversion of the two-sided rank-sum statistic. The
    # uncorrected variance avoids an anti-conservative tie adjustment.
    cut = max(0, math.floor(size/2 - stats.norm.isf(alpha/2) * math.sqrt(size*(n+m+1)/12)))
    indices = [(size-1)//2, size//2, cut, size-1-cut]
    if size <= 100000:
        ordered = sorted(x-y for x in a for y in b)
        lo, hi, lower, upper = [ordered[i] for i in indices]
    else:
        lo, hi, lower, upper = [shift_quantile(a, b, i) for i in indices]
    return (lo+hi)/2, [lower, upper]


def two_groups(a, b, method, alpha, stats):
    n, m = len(a), len(b)
    delta = st.fmean(a) - st.fmean(b)
    result = dict(mean_difference=delta, direction="first minus second")
    if method == "mann_whitney":
        u, p = stats.mannwhitneyu(a, b, alternative="two-sided")
        shift, bounds = shift_bounds(a, b, alpha, stats)
        r = 2*float(u)/(n*m)-1
        return dict(result, statistic=float(u), p=float(p), rank_biserial=r, effect_size=r,
                    effect_name="rank_biserial", estimate=shift, hodges_lehmann=shift, ci=bounds,
                    interval_method="Approximate rank-sum inversion for a common shift, bounded by observed differences")
    va, vb = st.variance(a), st.variance(b)
    pooled_df = n+m-2
    pooled = ((n-1)*va + (m-1)*vb) / pooled_df
    estimable(pooled > 0, "No within-group variation")
    if method == "welch_t":
        estimable(va > 0 and vb > 0, "Welch t requires positive within-group variance in both groups")
    if method == "student_t":
        df = pooled_df
        variance = pooled * (1/n + 1/m)
    else:
        variance = va/n + vb/m
        df = variance**2 / ((va/n)**2/(n-1) + (vb/m)**2/(m-1))
    se = math.sqrt(variance)
    correction = math.exp(math.lgamma(pooled_df/2) - math.log(pooled_df/2)/2 - math.lgamma((pooled_df-1)/2))
    g = correction * delta / math.sqrt(pooled)
    return dict(result, statistic=delta/se, p=float(2*stats.t.sf(abs(delta/se), df)), estimate=delta,
                hedges_g=g, effect_size=g, effect_name="hedges_g",
                interval_method="Two-sided t interval for the mean difference", **interval(delta, se, df, alpha, stats))


def group_test(samples, method, alpha, stats):
    groups = list(samples.values())
    k, n = len(groups), sum(map(len, groups))
    estimable(k >= 2 and all(len(g) >= 2 for g in groups), "Each group needs at least two observations")
    if method in ("welch_t", "student_t", "mann_whitney"):
        require(k == 2, "Select exactly two groups")
        return two_groups(*groups, method, alpha, stats)
    if method == "welch_anova":
        estimable(all(st.variance(g) > 0 for g in groups), "Welch ANOVA requires positive variances")
        weights = [len(g)/st.variance(g) for g in groups]
        total = sum(weights)
        center = sum(w*st.fmean(g) for w, g in zip(weights, groups))/total
        between = sum(w*(st.fmean(g)-center)**2 for w, g in zip(weights, groups))/(k-1)
        adjust = sum((1-w/total)**2/(len(g)-1) for w, g in zip(weights, groups))/(k*k-1)
        stat = between / (1+2*(k-2)*adjust)
        df = [k-1, 1/(3*adjust)]
        prob = stats.f.sf(stat, *df)
    elif method == "anova":
        estimable(any(st.variance(g) > 0 for g in groups), "No within-group variation")
        stat, prob = stats.f_oneway(*groups)
        df = [k-1, n-k]
    else:
        estimable(len({x for g in groups for x in g}) > 1, "All observations are identical")
        stat, prob = stats.kruskal(*groups)
        df = k-1
    pair_method = {"anova": "student_t", "welch_anova": "welch_t", "kruskal": "mann_whitney"}[method]
    pairs = [dict(first=a, second=b, method=pair_method,
                  **two_groups(samples[a], samples[b], pair_method, alpha, stats))
             for a, b in combinations(samples, 2)]
    holm(pairs)
    result = dict(statistic=float(stat), df=df, p=float(prob), pairs=pairs,
                  direction="Omnibus test, pairwise estimates use first minus second",
                  interval_method="Pointwise pairwise intervals, Holm adjustment applies to p-values")
    if k == 2:
        pair = pairs[0]
        for key in ("effect_size", "effect_name", pair["effect_name"], "mean_difference",
                    "direction", "estimate", "ci", "hodges_lehmann"):
            if key in pair:
                result[key] = pair[key]
    elif method == "kruskal":
        effect = float(stat)/(n-1)
        result.update(epsilon_squared=effect, effect_name="epsilon_squared", effect_size=effect,
                      effect_definition="Rank epsilon squared = H / (n - 1)")
    else:
        all_y = [y for g in groups for y in g]
        mean = st.fmean(all_y)
        effect = sum(len(g)*(st.fmean(g)-mean)**2 for g in groups) / sum((y-mean)**2 for y in all_y)
        result.update(eta_squared=effect, effect_name="eta_squared", effect_size=effect,
                      effect_definition="Descriptive between-group sum of squares divided by total sum of squares")
    return result


def diagnostics(samples, stats):
    from cohort_tests import _assumptions
    checks = _assumptions(samples, stats)
    return dict(shapiro_wilk=checks["shapiro"], brown_forsythe=checks["brown_forsythe"])


def normality(samples, stats):
    if len(samples) > 1:
        return diagnostics(samples, stats)["shapiro_wilk"]
    label, values = next(iter(samples.items()))
    if 3 <= len(values) <= 5000 and min(values) != max(values):
        w, p = stats.shapiro(values)
        return {label: dict(method="Shapiro-Wilk", statistic=float(w), p=float(p))}
    return {label: dict(method="Shapiro-Wilk", statistic=None, p=None,
                        reason="Requires 3 to 5000 nonconstant observations")}


def choose_method(kind, checks, alpha, samples, table):
    """Choose by design and diagnostics before computing any substantive test."""
    if kind == "categorical":
        if len(table) == len(table[0]) == 2:
            if checks["expected_below_five"]:
                return "fisher", "chi_square", "A 2 by 2 table has an expected count below five"
            return "chi_square", "fisher", "All expected counts in the 2 by 2 table are at least five"
        return "chi_square", "likelihood_ratio", "General contingency table with more than two rows or columns"
    p_values = [d["p"] for d in checks["shapiro_wilk"].values()]
    reject = any(p is not None and p < alpha for p in p_values)
    unknown = any(p is None for p in p_values)
    reason = ("Shapiro-Wilk p below alpha" if reject else "Shapiro-Wilk unavailable for at least one sample"
              if unknown else "No Shapiro-Wilk p below alpha")
    if kind == "paired_compare":
        return (("wilcoxon", "paired_t") if reject or unknown else ("paired_t", "wilcoxon")) + (reason + " for differences",)
    if kind == "correlation":
        return (("spearman", "pearson") if reject or unknown else ("pearson", "spearman")) + (reason + " for marginals",)
    k = len(samples)
    rank = "mann_whitney" if k == 2 else "kruskal"
    welch = "welch_t" if k == 2 else "welch_anova"
    if reject or any(len(set(g)) == 1 for g in samples.values()):
        return rank, welch, reason + ". Rank method for nonnormal or constant groups"
    bf = checks["brown_forsythe"]["p"]
    if unknown or bf is None or bf < alpha:
        return welch, rank, reason + ". Welch allows unequal variances or incomplete diagnostics"
    if k == 2:
        return welch, rank, reason + ". Welch avoids imposing equal variances for two independent groups"
    return "anova", rank, reason + ". Brown-Forsythe p at least alpha"


def contingency(points, spec, levels, stats):
    categories = sorted({p["category"] for p in points})
    if "event" in spec:
        event = str(spec["event"])
        estimable(event in categories, "Unobserved event")
        categories = [event] + [x for x in categories if x != event]
    estimable(len(levels) >= 2 and len(categories) >= 2, "Categorical analysis requires at least two rows and columns")
    counts = Counter((p["group"], p["category"]) for p in points)
    table = [[counts[level, category] for category in categories] for level in levels]
    expected = stats.contingency.expected_freq(table)
    return table, categories, expected


def evaluate(points, spec, method, alpha):
    kind = "categorical" if method == "likelihood_ratio" else analysis_kind(spec, method)
    estimable(points, "No complete observations for " + method)
    checks = dict(row_independence="unverified_from_table_alone")
    result = dict(method=method, requested_method=method, n=len(points), alpha=alpha,
                  included_keys=[p["key"] for p in points], assumptions=checks)
    samples = defaultdict(list)
    if "group" in points[0]:
        for p in points:
            samples[p["group"]].append(p["y"])
        order = list(map(str, spec.get("levels", sorted(samples))))
        estimable(len(set(order)) == len(order) and set(order) == set(samples), "A declared group is absent")
        samples = {k: samples[k] for k in order}
        result["levels"] = order
        if kind != "categorical":
            result["summaries"] = {k: summary(v) for k, v in samples.items()}
    if kind == "describe":
        return dict(result, **{k:v for k,v in summary([p["y"] for p in points]).items() if k != "n"})
    stats, _ = _scipy()
    table = None
    if kind == "group_compare":
        estimable(len(samples) >= 2 and all(len(s) >= 2 for s in samples.values()),
                "Each group needs at least two observations")
        checks.update(diagnostics(samples, stats))
    elif kind == "paired_compare":
        checks["shapiro_wilk"] = normality({"differences": [p["difference"] for p in points]}, stats)
    elif kind == "correlation":
        checks["shapiro_wilk"] = normality({k: [p[k] for p in points] for k in ("x", "y")}, stats)
    elif kind == "categorical":
        table, categories, expected = contingency(points, spec, order, stats)
        checks.update(expected_counts=expected.tolist(), expected_below_five=int((expected < 5).sum()))
    if method == "auto":
        method, alternative, reason = choose_method(kind, checks, alpha, samples, table)
        result.update(method=method, selection_reason=reason, alternative_method=alternative)
    if kind == "paired_compare":
        result.update(paired_test(points, method, alpha, stats))
    elif kind == "correlation":
        result.update(correlation(points, method, alpha, stats))
    elif kind == "group_compare":
        result.update(group_test(samples, method, alpha, stats))
    elif kind == "categorical":
        square = len(table) == len(categories) == 2
        require(method != "fisher" or square, "Fisher's exact test requires a 2 by 2 table")
        chi, prob, df, _ = stats.chi2_contingency(table, correction=False)
        v = math.sqrt(float(chi) / (len(points)*(min(len(table), len(categories))-1)))
        result.update(table=table, categories=categories, expected=expected.tolist(),
                      sparse=bool(checks["expected_below_five"]), chi_square=float(chi), chi_square_p=float(prob),
                      df=int(df), cramers_v=v, effect_name="cramers_v", effect_size=v,
                      direction="Unsigned association", statistic=float(chi), p=float(prob))
        if square:
            result.update(binary(table, alpha), event=categories[0],
                          direction="Risk difference for the first event, first row minus second row")
            if method == "fisher":
                result.update(statistic=result["odds_ratio"], statistic_name="sample odds ratio",
                              p=result["fisher_p"], ci=result["risk_difference_ci"], estimate=result["risk_difference"])
        elif method == "likelihood_ratio":
            g, p, _, _ = stats.chi2_contingency(table, correction=False, lambda_="log-likelihood")
            result.update(statistic=float(g), p=float(p), statistic_name="Likelihood ratio G")
    else:
        predictors = {k: [p["predictors"][k] for p in points] for k in points[0]["predictors"]}
        from cohort_tests import _runtime
        np, _ = _runtime()
        try:
            result.update(fit(predictors, [p["y"] for p in points], alpha, classical=True))
        except (ValueError, np.linalg.LinAlgError) as exc:
            raise Unavailable(str(exc)) from exc
        if len(predictors) > 1:
            # Overall classical F is separate from the HC3 tests of individual slopes.
            df = [len(predictors), result["residual_df"]]
            rss = math.fsum(e*e for e in result["residuals"])
            statistic = st.variance(result["fitted"]) * (len(points)-1) / df[0] / (rss/df[1])
            result.update(statistic=statistic, statistic_name="Overall OLS F", df=df,
                          p=float(stats.f.sf(statistic, *df)))
        else:
            slope = result["coefficients"][1]
            result.update(statistic=slope["hc3_t"], statistic_name="HC3 slope t",
                          p=slope["p"], ci=slope["ci"], estimate=slope["estimate"])
        for row in result["coefficients"]:
            row["ci_half_width"] = (row["ci"][1] - row["ci"][0])/2
        checks = result["assumptions"]
        shapiro = ({"residuals": checks["normality"]} if checks["normality"]["method"] == "Shapiro-Wilk"
                   else normality({"residuals": result["residuals"]}, stats))
        checks.update(row_independence="unverified_from_table_alone", shapiro_wilk=shapiro,
                      breusch_pagan=checks["heteroskedasticity"], reset2=result["reset2"],
                      cooks_d=dict(threshold=4/len(points), flagged_keys=[
                          p["key"] for p, d in zip(points, result["cooks_d"]) if d > 4/len(points)]))
        result.update(effect_name="r_squared", effect_size=result["r_squared"])
    estimable(math.isfinite(result.get("p", 0)), "Undefined test statistic")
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


def refit(points, spec, method, alpha, warnings, label):
    try:
        return evaluate(points, spec, method, alpha)
    except (ValueError, ArithmeticError) as exc:
        warnings.append(label + " unavailable. " + str(exc))
        return dict(method=method, n=len(points), included_keys=[p["key"] for p in points], reason=str(exc))


def correlation_families(analyses):
    families = defaultdict(list)
    for item in analyses.values():
        if item["type"] != "correlation":
            continue
        for key in ("primary", "sensitivity", "outlier_sensitivity", "duplicate_sensitivity"):
            row = item.get(key, {})
            if key == "duplicate_sensitivity":
                row = row.get("refit", {})
            if "p" in row:
                purpose = "outlier" if key == "outlier_sensitivity" or (
                    key == "sensitivity" and item["primary"]["requested_method"] != "auto") else key
                families[(purpose, item["family"])].append(row)
    return families.values()


def unavailable_result(method, alpha, points, spec, kind, reason, conflict):
    keys = [p["key"] for p in points]
    row = dict(status="unavailable", reason=reason, n=len(points), method=method, requested_method=method,
               alpha=alpha, included_keys=keys)
    if kind in ("group_compare", "categorical") or (kind == "describe" and "group" in spec):
        groups = {str(k): [] for k in spec.get("levels", [])}
        for p in points:
            groups.setdefault(p["group"], []).append(p["y"])
        row["sizes"] = {k: len(values) for k, values in groups.items()}
        # Counts remain interpretable across scales. Never summarize mixed measurements.
        row["summaries"] = {k: summary(v) if v and not conflict and kind != "categorical" else {"n": len(v)}
                            for k, v in groups.items()}
    return row


def select_primary(job, results):
    selected = [job[k] for k in ("primary_analysis", "primary_question") if k in job]
    selected += [k for k, spec in zip(results, job["analyses"]) if spec.get("primary")]
    require(all(isinstance(k, str) and k in results for k in selected), "Unknown primary analysis")
    require(len(set(selected)) <= 1, "Conflicting primary analyses")
    available = [k for k, item in results.items() if item["status"] != "unavailable"]
    if not available:
        raise Unavailable("No estimable questions. " + " | ".join(k + " — " + v["reason"]
                                                                   for k, v in results.items()))
    return selected[0] if selected else available[0]


def calculate(job, incoming):
    specs = job["analyses"]
    require(isinstance(specs, list) and specs, "Declare at least one analysis")
    results, plots, cache = {}, {}, {}
    observations, flows, queries, exclusions, warnings = {}, {}, {}, [], []
    for i, original in enumerate(specs, 1):
        require(isinstance(original, dict), "Each analysis must be an object")
        config = dataset_job(job, original)
        spec, method, kind = analysis_spec(original, config.get("column_roles", {}))
        name = spec.get("analysis_id", spec.get("id", f"analysis_{i}"))
        require(isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", name) and name not in results,
                "Use distinct simple analysis IDs")
        alpha = spec.get("alpha", job.get("alpha", 0.05))
        require(type(alpha) in (float, int) and 0 < alpha < 1, "Invalid alpha")
        # A plan may mix independent sources. Cache identical table views, even
        # if several questions assign different roles to the same columns.
        signature = json.dumps({k: v for k, v in config.items() if k not in ("column_roles", "semantics", "units")},
                               sort_keys=True, ensure_ascii=False)
        if signature not in cache:
            label = spec.get("dataset", spec.get("dataset_id", config.get("source") or config.get("csv")
                                                or config.get("database") or "source"))
            if label in observations:
                label = name + "/" + str(label)
            rows, omitted, flows[label], queries[label] = load_rows(config, incoming)
            observations[label] = rows
            exclusions.extend(dict(r, dataset=label) for r in omitted)
            seen, copies = set(), set()
            for key, row in rows.items():
                identity = tuple(row.items())
                if identity in seen:
                    copies.add(key)
                seen.add(identity)
            cache[signature] = (label, rows, copies)
        label, rows, copies = cache[signature]
        filtered = select_rows(rows, spec.get("where"))
        selected, unit, conflicts = unit_view(filtered, next(iter(rows.values())), config, spec, kind)
        omitted = []
        points, margins = members(selected, spec, kind, omitted, counts_only=bool(conflicts))
        exclusions.extend(dict(analysis_id=name, key=k, scope="filter", reason="outside where criteria")
                          for k in rows if k not in filtered)
        exclusions.extend(dict(r, analysis_id=name, scope="primary") for r in omitted)
        item = dict(analysis_id=name, type=kind, dataset=label, status="completed", unit=unit,
                    filter=spec.get("where"), filter_excluded_count=len(rows)-len(filtered),
                    excluded_count=len(omitted))
        if kind == "correlation":
            item["family"] = spec.get("family", "correlations")
            require(isinstance(item["family"], str) and item["family"].strip(), "Name the correlation family")
        if method in ("welch_t", "student_t", "mann_whitney", "fisher"):
            require(len({p["group"] for p in points}) <= 2,
                    "Fisher requires a 2 by 2 table" if method == "fisher" else "Select exactly two groups")
        if method == "fisher":
            require(len({p["category"] for p in points}) <= 2, "Fisher's exact test requires a 2 by 2 table")
        try:
            if conflicts:
                raise Unavailable("Mixed units in " + ", ".join(conflicts) +
                                  ". Harmonize units according to the data dictionary before analysis.")
            primary = evaluate(points, spec, method, alpha)
        except (Unavailable, ArithmeticError) as exc:
            if len(specs) == 1:
                raise
            reason = str(exc)
            primary = unavailable_result(method, alpha, points, spec, kind, reason, bool(conflicts))
            item.update(status="unavailable", reason=reason, n=len(points))
            item.update({k: primary[k] for k in ("sizes", "summaries") if k in primary})
            warnings.append(name + " unavailable. " + reason + " No inference for this question.")
        item.update(primary=primary, **chart_metadata(kind, item["status"] == "unavailable"))
        results[name] = item
        plots[name] = dict(scope="Full eligible descriptive population" if kind == "describe" else "Primary analysis members",
                           analysis_id=name, included_keys=primary["included_keys"], points=points)
        if item["status"] == "unavailable":
            continue
        if margins:
            primary["marginal_means"] = margins
        if primary.get("sparse") and method != "fisher":
            warnings.append(name + " has expected counts below five. Interpret asymptotic contingency tests cautiously.")
        if kind == "correlation" and primary["ci"] is None:
            warnings.append(name + " has too few members for a Fisher z interval.")
        excluded = sensitivity_keys(points, primary, kind)
        subset = [p for p in points if p["key"] not in excluded]
        outlier = refit(subset, spec, primary["method"], alpha, warnings, name + " sensitivity")
        rule = "Cook's D > 4/n" if kind == "ols" else "1.5 IQR" if kind != "categorical" else "No continuous screen"
        exclusions.extend(dict(analysis_id=name, key=k, scope="sensitivity", reason=rule) for k in sorted(excluded))
        item.update(sensitivity=outlier, sensitivity_rule=rule)
        if method == "auto":
            alternative = refit(points, spec, primary["alternative_method"], alpha, warnings, name + " alternative")
            item.update(sensitivity=alternative, sensitivity_rule="Alternative method on the same members")
            if kind != "categorical":
                item.update(outlier_sensitivity=outlier, outlier_rule=rule)
        copies = copies.intersection(filtered)
        if copies:
            reduced = [p for p in points if not copies.intersection(p.get("source_keys", [p["key"]]))]
            check = refit(reduced, spec, primary["method"], alpha, warnings, name + " duplicate refit")
            item["duplicate_sensitivity"] = dict(omitted_keys=sorted(copies), refit=check)
    selected = select_primary(job, results)
    for family in correlation_families(results):
        holm(family)
    n = sum(map(len, observations.values()))
    if len(observations) == 1:
        observations, flows, queries = (next(iter(d.values())) for d in (observations, flows, queries))
    return dict(analyses=results, primary_analysis=selected, flow=flows, n=n, exclusions=exclusions, plot_data=plots,
                warnings=warnings, sql_results=queries, observations=observations)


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
def scratch_directory():
    root = Path(tempfile.gettempdir()) / ("study-" + secrets.token_hex(6))
    root.mkdir()
    try:
        yield root.resolve()
    finally:
        shutil.rmtree(root, ignore_errors=True)


@contextmanager
def evidence(job, work, release):
    names = allowed(job)
    if names is None:
        yield release
        return
    require(set(snapshot(release)) <= names, "Nonlisted delivery file")
    with scratch_directory() as stage:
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
import secrets
import shutil
import subprocess
import tempfile

parser = argparse.ArgumentParser(description="Replay the original analysis in a fresh output folder.")
parser.add_argument("--inbox", type=Path, default=Path("/input"))
parser.add_argument("--release", type=Path, required=True)
args = parser.parse_args()
root = Path(tempfile.gettempdir()) / ("replay-" + secrets.token_hex(6))
root.mkdir()
try:
    for name, source in SOURCES.items():
        (root / name).write_bytes(source.encode("utf-8"))
    bench = root / "work"
    bench.mkdir()
    (bench / "plan.json").write_bytes(json.dumps(PLAN, ensure_ascii=False).encode("utf-8"))
    sys.exit(subprocess.call([sys.executable, "-B", str(root / ENTRY), "--inbox", str(args.inbox.resolve()),
                              "--release", str(args.release.resolve()), "--bench", str(bench), "--plan", "plan.json"]))
finally:
    shutil.rmtree(root, ignore_errors=True)
'''
    head, rest = script.split("\n", 1)
    put(stage / "reproduce.py", head + "\nSOURCES = " + repr(files) + "\nENTRY = " + repr(entry)
        + "\nPLAN = " + repr(plan) + "\n" + rest)


def clean(text):
    if isinstance(text, dict):
        return ", ".join(clean(k) + " = " + clean(v) for k, v in text.items())
    if isinstance(text, (tuple, list)):
        return ", ".join(map(clean, text))
    return html.escape(str(text)).replace("|", "&#124;").replace("\n", " ")


def fmt(x):
    return "unavailable" if x is None else f"{x:.6g}" if isinstance(x, (float, int)) else clean(x)


def finding(row):
    if "reason" in row:
        return "Unavailable. " + clean(row["reason"])
    if "coefficients" in row:
        if len(row["coefficients"]) > 2:
            return "Model R² " + fmt(row["r_squared"]) + ", overall OLS F " + fmt(row["statistic"])
        slope = row["coefficients"][1]
        return f'{clean(slope["term"])} slope {fmt(slope["estimate"])} with HC3 SE {fmt(slope["hc3_se"])}'
    if "hodges_lehmann" in row:
        return "Hodges-Lehmann shift " + fmt(row["hodges_lehmann"])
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
    first = results[data["primary_analysis"]]
    p = first["primary"]
    question = clean(job.get("question", job.get("research_question", "What do the recorded measurements show?")))
    lead = f'{finding(p)} for {clean(first["analysis_id"])} across {p["n"]} eligible members'
    if "p" in p:
        lead += f' (p = {fmt(p["p"])})'
    if first["status"] == "unavailable":
        lead = "Primary question " + clean(first["analysis_id"]) + " unavailable. " + clean(first["reason"])
    lines = ["# " + clean(job.get("title", "Analysis of recorded measurements")), ""]
    if job.get("study_context"):
        lines += [clean(job["study_context"]), ""]
    if "practical_threshold" in job:
        lines += ["Study practical threshold " + clean(job["practical_threshold"]) + ".", ""]
    lines += [question, "", lead + ".", "",
             "## Observation flow", "", "| Source | Rows |", "|---|---:|"]
    for source, counts in data["flow"].items():
        if isinstance(counts, dict):
            lines.extend(f"| {clean(source)} / {clean(k)} | {v} |" for k, v in counts.items())
        else:
            lines.append(f"| {clean(source)} | {counts} |")
    lines += [f'| Eligible after reconciliation and QC across analyzed views | {data["n"]} |', "",
              "## Prespecified questions", "",
              "| ID | Dataset | Variables | Method | N | Outcome unit | Main result | Holm family |",
              "|---|---|---|---|---:|---|---|---|"]
    for (name, item), spec in zip(results.items(), job["analyses"]):
        a = item["primary"]
        selected = [spec[k] for k in ("group", "outcome", "value", "x", "y", "row", "column", "before",
                                      "after", "condition", "predictors") if k in spec]
        variables = ", ".join(clean(n) for v in selected for n in (v if isinstance(v, list) else [v]))
        lines.append(f'| {clean(name)} | {clean(item.get("dataset", "source"))} | {variables} | {a["method"]} | '
                     f'{a["n"]} | {clean(item["unit"])} | {finding(a)} | {clean(item.get("family", "—"))} |')
    from study_report import question_notes
    for (name, item), spec in zip(results.items(), job["analyses"]):
        a = item["primary"]
        lines += ["", "### " + clean(name), ""]
        lines.extend(question_notes(job, spec, item))
        if item["status"] == "unavailable":
            lines += ["", "**Unavailable — 受限原因与需人工确认范围**", "", clean(item["reason"]),
                      "", f'Check the source values, units and eligibility for {clean(name)} before inference. '
                      f'Eligible n = {a["n"]}. Excluded before estimation = {item["excluded_count"]}.']
        else:
            lines += ["", f'The primary estimate retains outliers. Sensitivity rule is {item["sensitivity_rule"]}. '
                      f'Exclusions before estimation totaled {item["excluded_count"]}.']
        if "marginal_means" in a:
            lines += ["", "Differences use the second measurement minus the first. Marginal means include unpaired values.",
                      "", "| Measurement | Marginal N | Marginal mean | Complete-pair mean |", "|---|---:|---:|---:|"]
            for (label, m), mean in zip(a["marginal_means"].items(), a["complete_pair_means"]):
                lines.append(f'| {clean(label)} | {m["n"]} | {fmt(m["mean"])} | {fmt(mean)} |')
        if "summaries" in a:
            lines += ["", "| Group | N | Mean | SD |", "|---|---:|---:|---:|"]
            for key, g in a["summaries"].items():
                lines.append(f'| {clean(key)} | {g["n"]} | {fmt(g.get("mean"))} | {fmt(g.get("sd"))} |')
        lines.extend(["", f"![Observations for {clean(name)}](plot_{name}.svg)"])
    if job.get("conclusions"):
        lines += ["", "## Conclusions supplied with the study", "", clean(job["conclusions"])]
    return report_links(job, "\n".join(lines) + "\n")


def chart(name, plot, spec, item=None):
    """Draw supplied results. The original three-argument call can still render a standalone sample."""
    if item is None:
        normalized, method, kind = analysis_spec(spec, spec.get("column_roles", {}))
        row = evaluate(plot["points"], normalized, method, spec.get("alpha", .05))
        item = dict(type=kind, primary=row, unit=spec.get("unit", "unit unspecified"))
    return draw_chart(name, plot, spec, item)


def extended(job):
    design = job.get("design") or {}
    nested = job.get("plan")
    return ("analyses" in job or "analysis_plan" in job or
            (isinstance(nested, dict) and "questions" in nested) or
            (isinstance(design, dict) and design.get("mode") in
             ("paired", "paired_compare", "paired_comparison", "correlation", "group_comparison",
              "group_compare", "categorical", "contingency", *METHODS, *ALIASES)))


def normalize(job):
    if "analyses" in job:
        return job
    if "analysis_plan" in job or (isinstance(job.get("plan"), dict) and "questions" in job["plan"]):
        nested = job.get("analysis_plan", job.get("plan"))
        if isinstance(nested, list):
            return dict(job, analyses=nested)
        require(isinstance(nested, dict), "Use an analysis_plan list or an object with questions")
        questions = nested.get("analyses", nested.get("questions"))
        require(isinstance(questions, list) and questions, "Supply one or more analysis questions")
        options = {k: v for k, v in nested.items() if k not in
                   ("case_id", "output_contract", "result_keys", "questions", "analyses")}
        return {**options, **job, "analyses": questions}
    spec = dict(job["design"])
    mode = ALIASES.get(spec["mode"], spec["mode"])
    spec.setdefault("type", "paired_compare" if mode == "paired" else METHODS.get(mode, mode))
    spec.setdefault("method", {"paired": "paired_t", "paired_compare": "paired_t",
                               "correlation": "pearson"}.get(mode, mode if mode in METHODS else "auto"))
    return dict(job, analyses=[spec])


def estimates(job, incoming, stage, entry):
    job = normalize(job)
    data = calculate(job, incoming)
    for key in ("analyses", "exclusions", "plot_data", "sql_results", "observations", "flow"):
        put(stage / (key + ".json"), data[key])
    if any("duplicate_sensitivity" in v for v in data["analyses"].values()):
        put(stage / "duplicate_sensitivity.json", {k: v["duplicate_sensitivity"] for k, v in data["analyses"].items()
                    if "duplicate_sensitivity" in v})
    put(stage / "analysis_plan.json", job)
    put(stage / "report.md", report(job, data))
    for (name, plot), spec in zip(data["plot_data"].items(), job["analyses"]):
        put(stage / f"plot_{name}.svg", chart(name, plot, spec, data["analyses"][name]))
    put(stage / "members.json", {name: item["primary"]["included_keys"] for name, item in data["analyses"].items()})
    replay(stage, entry, job)
    return analysis_facts(data)


def print_receipt(options, code):
    """Show the published state, including when a rejected rerun left an earlier release intact."""
    path = options.release / "result.json"
    if not path.is_file():
        return
    result = read(path)
    valid = result.get("contract_valid", result.get("status") == "completed")
    checks = result.get("output_contract_check", {})
    facts = result
    if "analyses" not in result:
        for root in (options.release, options.bench / "evidence"):
            if (root / "analysis_evidence.json").is_file():
                facts = read(attachment(root.resolve(), "analysis_evidence.json"))["facts"]
                break
    items = facts.get("analyses", {})
    lines = [f"case_id = {result.get('case_id')}", f"status = {result.get('status')}",
             f"contract_valid = {str(valid).lower()}", f"result_bytes = {path.stat().st_size}",
             f"primary_analysis = {facts.get('primary_analysis', facts.get('mode', '-'))}",
             "id | method | n | estimate | p | status"]
    for name, item in items.items():
        row = item["primary"]
        value = next((row[k] for k in ("estimate", "r", "mean", "r_squared", "effect_size") if k in row), None)
        lines.append(" | ".join((name, row["method"], str(row["n"]), fmt(value), fmt(row.get("p")),
                                 item.get("status", "completed"))))
    if not items:
        lines.append(f"study | {facts.get('method', facts.get('mode', '-'))} | {facts.get('n', '-')} | "
                     f"{fmt(facts.get('effect_size'))} | {fmt(facts.get('p_value'))} | {result.get('status')}")
    lines += [f"warnings = {len(facts.get('warnings', []))}", f"report = {facts.get('report', '-')}",
              f"receipt = {path}"]
    if code and valid:
        lines.append("Attempt rejected. The receipt above is the previous release.")
    if not valid:
        fields = checks.get("needs_agent_mapping")
        missing = result.get("missing_files")
        if fields is None or missing is None:
            contract = read(attachment(options.inbox.resolve(), "case.json")).get("output_contract", {})
            fields = sorted(k for k in required_keys(contract) if result.get(k) is None)
            missing = sorted(set(contract_parts(contract)[1]) - set(snapshot(options.release.resolve())))
        lines += ["needs_agent_mapping = " + json.dumps(fields, ensure_ascii=False),
                  "missing_files = " + json.dumps(missing, ensure_ascii=False)]
        if facts.get("report"):
            lines.append(f'Next: python3 -B scripts/test_contrasts.py --inbox "{options.inbox}" '
                         f'--bench "{options.bench}" --release "{options.release}" --finalize-values contract_values.json')
        else:
            lines.append("Correct the design or source issue and rerun the analysis before --finalize-values.")
    sys.stdout.buffer.write(("\n".join(lines) + "\n").encode("utf-8"))


def compact_for_receipt(analyses, evidence_file="analyses.json"):
    """Project a fresh, bounded view. Never mutate canonical statistics or member lists."""
    vectors = {"fitted", "residuals", "leverage", "cooks_d", "ols_covariance", "hc3_covariance"}
    counts = {"flagged_keys": "flagged_cooks_count", "flagged_rows": "flagged_cooks_count",
              "influential_rows": "influential_count", "high_leverage_rows": "high_leverage_count",
              "omitted_keys": "omitted_count", "omitted_rows": "omitted_count"}

    def project(node):
        if not isinstance(node, dict):
            return node
        model = isinstance(node.get("cooks_d"), list)
        out = {}
        for key, value in node.items():
            if isinstance(value, list):
                if key == "included_keys" and (model or len(value) > 50):
                    out.update(included_count=len(value), full_evidence_file=evidence_file)
                    continue
                if key in vectors or key == "distances":
                    if key in ("cooks_d", "distances") and value:
                        out.update(max_cooks_d=max(value), flagged_cooks_count=sum(d > 4/len(value) for d in value))
                    out["full_evidence_file"] = evidence_file
                    continue
                if key in counts and (len(value) > 50 or counts[key] != "omitted_count"):
                    out[counts[key]] = len(value)
                    continue
            out[key] = value if key == "filter" else project(value)
        return out

    return project(analyses)


def analysis_facts(data):
    name = data["primary_analysis"]
    first = data["analyses"][name]["primary"]
    facts = dict(n=data["n"], analyses=data["analyses"], primary_analysis=name, flow=data["flow"],
                 report="report.md", warnings=data["warnings"], exclusions="exclusions.json",
                 members="members.json", plots=[f"plot_{k}.svg" for k in data["analyses"]],
                 reproduce="reproduce.py", analysis="analyses.json", findings=data["analyses"],
                 sample_size=first["n"], method=first["method"], sql_results=data["sql_results"])
    facts.update({key: first[key] for key in ("p", "r", "ci", "mean_difference", "mean", "holm_p") if key in first})
    if "p" in first:
        facts["p_value"] = first["p"]
    if first.get("effect_size") is not None:
        facts["effect_size"] = first["effect_size"]
    if first.get("coefficients") and len(first["coefficients"]) == 2:
        slope = first["coefficients"][1]
        facts.update(p_value=slope["p"], confidence_interval=slope["ci"])
    if first.get("ci"):
        facts["confidence_interval"] = first["ci"]
    facts.update(row_count=data["n"], included_keys=first["included_keys"], figure=f"plot_{name}.svg")
    return facts


def check_outputs(job, incoming, stage):
    """Reopen inputs, regenerate membership, then compare numeric fields and each visible mark."""
    job = normalize(job)
    data = calculate(job, incoming)
    require(read(stage / "analysis_plan.json") == job, "The saved plan differs")
    for key in ("analyses", "exclusions", "plot_data", "sql_results", "observations", "flow"):
        require(read(stage / (key + ".json")) == data[key], "Raw recomputation differs in " + key)
    if any("duplicate_sensitivity" in v for v in data["analyses"].values()):
        expected = {k: v["duplicate_sensitivity"] for k, v in data["analyses"].items()
                    if "duplicate_sensitivity" in v}
        require(read(stage / "duplicate_sensitivity.json") == expected, "Duplicate refit changed")
    keys = read(stage / "members.json")
    require(keys == {k: item["primary"]["included_keys"] for k, item in data["analyses"].items()},
            "Included keys differ")
    for (name, plot), spec in zip(data["plot_data"].items(), job["analyses"]):
        item = data["analyses"][name]
        if item["filter"] is not None:
            from cross_check_stats import verify_filter
            sources = data["observations"]
            if len({v["dataset"] for v in data["analyses"].values()}) > 1:
                sources = sources[item["dataset"]]
            verify_filter(spec["where"], item, sources, data["exclusions"], plot["points"])
        require(keys[name] == [p["key"] for p in plot["points"]], "Plot and test members differ")
        require((stage / f"plot_{name}.svg").read_bytes() == chart(name, plot, spec, data["analyses"][name]).encode(),
                "Plot changed for " + name)
        if item["status"] == "unavailable":
            from cross_check_stats import verify_unavailable
            verify_unavailable(item, plot["points"])
            continue
        independent_check(item["primary"], plot["points"])
        for refit in (item["sensitivity"], item.get("outlier_sensitivity"),
                      item.get("duplicate_sensitivity", {}).get("refit")):
            if refit and "reason" not in refit and refit != item["primary"]:
                members = set(refit["included_keys"])
                independent_check(refit, [p for p in plot["points"] if p["key"] in members])
    independent_families(data["analyses"])
    result = read(stage / "result.json")
    from study_report import render
    facts = analysis_facts(data)
    render(job, incoming, stage, facts, report(job, data))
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
    from study_files import receipt_facts
    facts = receipt_facts(job, facts, stage)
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
            if permitted is not None and origin in ("report", "report_path", "change_record", "reproduce", "figure", "analysis", "members",
                                                       "exclusions", "verification", "plots", "raw_snapshot",
                                                       "cleaned_data", "row_quality", "descriptives", "posthoc",
                                                       "assumptions_file", "interpretation", "diagnostics", "visual"):
                actual = result.get(key)
                paths = actual if isinstance(actual, list) else [actual]
                originals = value if isinstance(value, list) else [value]
                require(len(paths) == len(originals) and all(
                    isinstance(path, str) and (path == name if name in permitted else
                                               path.endswith("/evidence/" + name))
                    for path, name in zip(paths, originals)), "Path differs in " + key)
            else:
                require(key in result and result[key] == value, "Result differs in " + key)


def independent_holm(rows):
    """Rebuild the step-down ceiling from each ordered prefix of raw probabilities."""
    ceiling = 0.
    for rank, row in enumerate(sorted(rows, key=lambda r: r["p"])):
        ceiling = max(ceiling, row["p"] * (len(rows)-rank))
        require(math.isclose(row["holm_p"], min(1., ceiling), abs_tol=1e-12), "Holm probability differs")


def independent_families(analyses):
    for rows in correlation_families(analyses):
        independent_holm(rows)


def independent_check(row, points):
    """Check statistics and uncertainty using the complete observations from the source replay."""
    method, n, alpha = row["method"], len(points), row["alpha"]
    require(n == row["n"] and row["included_keys"] == [p["key"] for p in points], "Incorrect sample")

    def agree(x, y):
        if isinstance(y, (list, tuple)):
            require(isinstance(x, (list, tuple)) and len(x) == len(y), "Independent check found a wrong length")
            for actual, expected in zip(x, y):
                agree(actual, expected)
        elif y is None:
            require(x is None, "An undefined estimate was replaced")
        else:
            require(x is not None and math.isclose(x, y, rel_tol=1e-7, abs_tol=1e-9),
                    "Independent numeric check disagrees")

    if method == "describe":
        values = [p["y"] for p in points]
        agree(row["mean"], math.fsum(values)/n)
        agree(row["median"], st.median(values))
        agree(row["sd"], st.stdev(values) if n > 1 else None)
        return

    from cohort_tests import _runtime
    np, stats = _runtime()
    z = float(stats.norm.ppf(1-alpha/2))

    def check_t(test, delta, se, df):
        radius = stats.t.ppf(1-alpha/2, df)*se
        agree(test["mean_difference"], delta)
        agree(test["se"], se)
        agree(test["df"], df)
        agree(test["ci_half_width"], radius)
        agree(test["ci"], [delta-radius, delta+radius])

    def contrast(test, a, b):
        na, nb = len(a), len(b)
        diff = st.mean(a) - st.mean(b)
        agree(test["mean_difference"], diff)
        if test["method"] == "mann_whitney":
            ranks = stats.rankdata(a+b)
            u = sum(ranks[:na])-na*(na+1)/2
            agree(test["statistic"], u)
            agree(test["p"], stats.mannwhitneyu(b, a, alternative="two-sided").pvalue)
            effect = 2*u/(na*nb)-1
            agree(test["rank_biserial"], effect)
            count = na*nb
            cut = max(0, int(count/2 - z*math.sqrt(count*(na+nb+1)/12)))
            # A candidate order statistic is valid exactly when fewer than
            # rank+1 cells are below it and rank+1 or more are at most it.
            neg = sorted(-v for v in b)

            def check_rank(value, rank):
                lower = sum(bisect.bisect_left(neg, value, key=lambda y: x+y) for x in a)
                upper = sum(bisect.bisect_right(neg, value, key=lambda y: x+y) for x in a)
                require(lower <= rank < upper, "Wrong shift interval rank")

            check_rank(test["ci"][0], cut)
            check_rank(test["ci"][1], count-1-cut)
            if count <= 100000:
                median = float(np.median(np.subtract.outer(a, b)))
            else:
                middle = [shift_quantile(a, b, i) for i in ((count-1)//2, count//2)]
                for value, rank in zip(middle, ((count-1)//2, count//2)):
                    check_rank(value, rank)
                median = st.mean(middle)
            agree(test["hodges_lehmann"], median)
            agree(test["estimate"], median)
        else:
            pooled = test["method"] == "student_t"
            stat, p = stats.ttest_ind(a, b, equal_var=pooled)
            agree(test["statistic"], stat)
            agree(test["p"], p)
            dof = na+nb-2
            ss = sum((len(g)-1)*st.variance(g) for g in (a, b))
            var = ss/dof
            inv = [st.variance(g)/len(g) for g in (a, b)]
            se = math.sqrt(var*(1/na + 1/nb) if pooled else sum(inv))
            df = dof if pooled else 1/sum((v/sum(inv))**2/(len(g)-1) for g, v in zip((a,b), inv))
            check_t(test, diff, se, df)
            j = math.exp(math.lgamma(dof/2) - math.lgamma((dof-1)/2)) / math.sqrt(dof/2)
            effect = j*diff/math.sqrt(var)
            agree(test["hedges_g"], effect)
            agree(test["estimate"], diff)
        agree(test["effect_size"], effect)

    if method in ("paired_t", "wilcoxon", "pearson", "spearman"):
        x, y = ([p[k] for p in points] for k in ("x", "y"))
        if method in ("pearson", "spearman"):
            if method == "spearman":
                x, y = stats.rankdata(x).tolist(), stats.rankdata(y).tolist()
            mx, my = st.fmean(x), st.fmean(y)
            r = math.fsum((a-mx)*(b-my) for a,b in zip(x,y))/((n-1)*st.stdev(x)*st.stdev(y))
            r = max(-1., min(1., r))
            agree(row["r"], r)
            agree(row["effect_size"], r)
            # At n=3 a one-ulp change in a perfect correlation moves p by
            # roughly 1e-8. Compare the implied probability at stored precision.
            checked_r = row["r"] if n == 3 and abs(r) > 1-1e-14 else r
            agree(row["p"], 2*stats.beta.cdf((1-abs(checked_r))/2, (n-2)/2, (n-2)/2))
            bounds = None
            if n > 3:
                bounds = [r, r] if abs(r) >= 1. else [
                    math.tanh(math.atanh(r)+sign*z/math.sqrt(n-3)) for sign in (-1, 1)]
            agree(row["ci"], bounds)
        else:
            diffs = [b-a for a,b in zip(x,y)]
            delta, sd = st.mean(diffs), st.stdev(diffs)
            check_t(row, delta, sd/math.sqrt(n), n-1)
            if method == "paired_t":
                stat, p = stats.ttest_rel(y, x)
                effect = delta/sd
                agree(row["cohens_dz"], effect)
            elif any(diffs):
                stat, p = stats.wilcoxon(y, x, zero_method="wilcox", alternative="two-sided")
                ranks = stats.rankdata([abs(d) for d in diffs if d])
                positive = sum(rank for rank, d in zip(ranks, (v for v in diffs if v)) if d > 0)
                effect = 2*positive/sum(ranks)-1
                agree(row["matched_rank_biserial"], effect)
            else:
                stat, p, effect = 0., 1., 0.
            agree(row["statistic"], stat)
            agree(row["p"], p)
            agree(row["effect_size"], effect)
    elif method in ("student_t", "welch_t", "mann_whitney", "anova", "welch_anova", "kruskal"):
        samples = {level: [p["y"] for p in points if p["group"] == level] for level in row["levels"]}
        groups, k = list(samples.values()), len(samples)
        require(sum(map(len, groups)) == n, "Wrong group denominator")
        if method in ("student_t", "welch_t", "mann_whitney"):
            contrast(row, *groups)
        else:
            means = np.array([np.mean(g) for g in groups])
            sizes = np.array([len(g) for g in groups])
            grand = np.average(means, weights=sizes)
            between = float(sizes @ (means-grand)**2)
            within = sum(float(np.var(g))*len(g) for g in groups)
            if method == "kruskal":
                values = [v for g in groups for v in g]
                ranks = stats.rankdata(values)
                by_group = np.split(ranks, np.cumsum(sizes)[:-1])
                score = sum(len(g)*(g.mean()-(n+1)/2)**2 for g in by_group)
                statistic = 12*score/(n*(n+1)*stats.tiecorrect(ranks))
                df, p = k-1, stats.chi2.sf(statistic, k-1)
                effect = statistic/(n-1)
            else:
                if method == "welch_anova":
                    weights = sizes / np.array([np.var(g, ddof=1) for g in groups])
                    center = np.average(means, weights=weights)
                    denominator_df = (k*k-1)/(3*np.sum((1-weights/weights.sum())**2/(sizes-1)))
                    numerator = float(weights @ (means-center)**2)/(k-1)
                    statistic = numerator/(1 + 2*(k-2)/(3*denominator_df))
                    df = [k-1, denominator_df]
                else:
                    statistic = between*(n-k)/((k-1)*within)
                    df = [k-1, n-k]
                p = stats.f.sf(statistic, *df)
                effect = between/(between+within)
            agree(row["statistic"], statistic)
            agree(row["df"], df)
            agree(row["p"], p)
            if k >= 3:
                agree(row["effect_size"], effect)
                agree(row["epsilon_squared" if method == "kruskal" else "eta_squared"], effect)
            require(len(row["pairs"]) == k*(k-1)//2, "Missing post-hoc contrasts")
            for pair, (a, b) in zip(row["pairs"], combinations(samples, 2)):
                require([pair["first"], pair["second"]] == [a, b], "Incorrect contrast direction")
                contrast(pair, samples[a], samples[b])
            independent_holm(row["pairs"])
    elif method in ("chi_square", "fisher", "likelihood_ratio"):
        from cross_check_stats import event_check
        counts = Counter((p["group"], p["category"]) for p in points)
        table = [[counts[r, c] for c in row["categories"]] for r in row["levels"]]
        require(sum(map(sum, table)) == n and table == row["table"], "Wrong contingency table")
        obs = np.array(table)
        expected = np.outer(obs.sum(axis=1), obs.sum(axis=0))/n
        chi = float(np.sum((obs-expected)**2/expected))
        df = (len(table)-1)*(len(table[0])-1)
        agree(row["df"], df)
        agree(row["expected"], expected.tolist())
        agree(row["chi_square"], chi)
        agree(row["chi_square_p"], stats.chi2.sf(chi, df))
        v = math.sqrt(chi/(n*(min(obs.shape)-1)))
        agree(row["cramers_v"], v)
        agree(row["effect_size"], v)
        require(row["sparse"] == bool((expected < 5).any()), "Wrong expected-count warning")
        if obs.shape == (2, 2):
            event_check(table, alpha, row)
            conditional = stats.contingency.odds_ratio(table, kind="conditional")
            bounds = conditional.confidence_interval(confidence_level=1-alpha)
            agree(row["conditional_or_ci"], [float(v) if math.isfinite(v) else None for v in bounds])
            agree(row["conditional_odds_ratio"], conditional.statistic if math.isfinite(conditional.statistic) else None)
        if method == "fisher":
            agree(row["p"], row["fisher_p"])
            agree(row["ci"], row["risk_difference_ci"])
        else:
            if method == "likelihood_ratio":
                keep = obs > 0
                chi = 2*float(np.sum(obs[keep]*np.log(obs[keep]/expected[keep])))
            agree(row["statistic"], chi)
            agree(row["p"], stats.chi2.sf(chi, df))
    elif method == "ols":
        from cross_check_stats import verify_fit
        predictors = {k: [p["predictors"][k] for p in points] for k in points[0]["predictors"]}
        y = np.array([p["y"] for p in points])
        basic = dict(row)
        basic["coefficients"] = [{k: r[k] for k in ("term", "estimate", "hc3_se", "p", "ci")}
                                 for r in row["coefficients"]]
        basic["assumptions"] = {k: row["assumptions"][k] for k in (
            "normality", "heteroskedasticity", "leverage_threshold", "cooks_threshold",
            "high_leverage_rows", "influential_rows")}
        verify_fit(predictors, y.tolist(), alpha, basic)
        x = np.column_stack(list(predictors.values()))
        origin, scale = x.mean(axis=0), np.ptp(x, axis=0)
        design = np.column_stack((np.ones(n), (x-origin)/scale))
        inverse = np.linalg.pinv(design)
        centered = y-y.mean()
        residuals = centered - design @ (inverse @ centered)
        to_raw = np.diag(np.r_[1., 1/scale])
        to_raw[0, 1:] = -origin/scale
        df = n-design.shape[1]
        covariance = (to_raw @ inverse) @ (to_raw @ inverse).T * (residuals @ residuals)/df
        if len(predictors) > 1:
            rss = residuals @ residuals
            statistic = ((centered @ centered - rss) / len(predictors)) / (rss / df)
            agree(row["statistic"], statistic)
            agree(row["p"], stats.f.sf(statistic, len(predictors), df))
        else:
            agree(row["p"], row["coefficients"][1]["p"])
            agree(row["ci"], row["coefficients"][1]["ci"])
        agree(row["ols_covariance"], covariance.tolist())
        agree(row["adjusted_r_squared"], 1 - (1-row["r_squared"])*(n-1)/df)
        for i, c in enumerate(row["coefficients"]):
            b = c["estimate"]
            for family, se in (("ols", math.sqrt(covariance[i, i])), ("hc3", c["hc3_se"])):
                radius = stats.t.ppf(1-alpha/2, df)*se
                agree(c[family+"_se"], se)
                agree(c[family+"_t"], b/se)
                agree(c[family+"_p"], 2*stats.t.cdf(-abs(b/se), df))
                agree(c[family+"_ci"], [b-radius, b+radius])
            agree(c["ci_half_width"], radius)
    else:
        raise ValueError("Unknown method for independent review")
    if row.get("requested_method") == "auto":
        kind = METHODS[method]
        samples, table = {}, None
        if kind == "group_compare":
            samples = {k: [p["y"] for p in points if p["group"] == k] for k in row["levels"]}
            checks = diagnostics(samples, stats)
        elif kind == "categorical":
            table = row["table"]
            checks = dict(expected_below_five=int((expected < 5).sum()))
        else:
            values = {"differences": [p["y"]-p["x"] for p in points]} if kind == "paired_compare" else {
                k: [p[k] for p in points] for k in ("x", "y")}
            checks = dict(shapiro_wilk=normality(values, stats))
        chosen, alternative, reason = choose_method(kind, checks, alpha, samples, table)
        require((method, row["alternative_method"], row["selection_reason"]) == (chosen, alternative, reason),
                "Automatic selection disagrees with design or diagnostics")


def exploratory(job):
    return not extended(job) and not job.get("design")


def table_profile(fields, rows, semantics, config=None):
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
            role_spec = (config or {}).get("column_roles", {}).get(field, {})
            linked = role_spec.get("unit_column") if isinstance(role_spec, dict) else None
            if linked is None or linked in fields:
                units = column_units(rows, fields, config or {}, field, {})
                if len(units) > 1:
                    column["mixed_units"] = sorted(units)
                else:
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
            entry = table_profile(fields, rows, meanings, job)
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
    from study_report import render
    render(job, incoming, stage, facts, profile_report(facts["tables"]))
    if (stage / "analysis_evidence.json").is_file():
        saved = read(stage / "analysis_evidence.json")["facts"]
        require(saved.get("exploratory_screen") == facts["exploratory_screen"],
                "Full exploratory results differ from raw recomputation")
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
