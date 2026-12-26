import sys; sys.dont_write_bytecode = True

"""Profile recorded measurements, recommend charts and evaluate opt-in comparisons."""
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from itertools import combinations
import math
import re
import statistics

from gallery_case import attachment, load_json, require

ROLES = {"continuous", "nominal", "ordinal", "datetime", "identifier"}
ALIASES = {"categorical": "nominal", "category": "nominal", "numeric": "continuous",
           "number": "continuous", "date": "datetime", "time": "datetime", "ordered": "ordinal",
           "id": "identifier", "quantitative": "continuous"}
MISSING = {"", "na", "n/a", "null", "nan", "nd", "<lod", "none"}


def table_rows(path, table):
    from assay_series import records
    with closing(records(path, table)) as stream:
        header = next(stream, None)
        require(header and all(k and k.strip() for k in header) and len(set(header)) == len(header),
                "Use a unique nonempty column header")
        rows = []
        for index, row in enumerate(stream, 1):
            require(len(row) == len(header), f"Uneven row width at observation {index}")
            rows.append(dict(zip(header, row)))
        require(rows, "The source has no observations")
    return header, rows


def dictionary(job, root):
    item = job.get("dictionary", job.get("data_dictionary"))
    if item is None:
        for folder in (root, root / "attachments"):
            for name in ("data_dictionary.json", "dictionary.json", "data_dictionary.csv", "dictionary.csv"):
                if (folder / name).is_file():
                    item = (folder / name).relative_to(root).as_posix()
                    break
            if item:
                break
    if item is None:
        return {}
    if isinstance(item, str):
        path = attachment(root, item)
        item = table_rows(path, None)[1] if path.suffix.lower() in (".csv", ".tsv") else load_json(path)
    if isinstance(item, dict):
        item = item.get("columns", item)
    if isinstance(item, list):
        mapped = {}
        for row in item:
            name = row.get("name", row.get("column", row.get("field")))
            require(name and name not in mapped, "Missing or duplicate dictionary name")
            mapped[name] = row
        item = mapped
    require(isinstance(item, dict), "Use a mapping of fields to types")
    result = {}
    for name, spec in item.items():
        if isinstance(spec, str):
            spec = {"type": spec}
        require(isinstance(spec, dict), "Invalid dictionary entry for " + name)
        role = spec.get("type", spec.get("role", spec.get("kind", spec.get("scale"))))
        if role:
            role = str(role).strip().casefold()
            role = ALIASES.get(role, role)
            require(role in ROLES, "Unknown dictionary type for " + name)
        result[name] = dict(spec, type=role)
    return result


def day_value(raw):
    """Elapsed UTC days from a fixed origin, retaining irregular spacing between timestamps."""
    text = str(raw).strip()
    if not re.match(r"^\d{4}-\d\d-\d\d(?:$|[T ])", text):
        raise ValueError("Use unambiguous ISO dates and timestamps")
    stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if stamp.tzinfo is not None:
        stamp = stamp.astimezone(timezone.utc).replace(tzinfo=None)
    return (stamp - datetime(1970, 1, 1)).total_seconds() / 86400


def infer(name, values):
    key = name.lower().strip()
    if re.search(r"(^|[ _-])(id|identifier|uuid|serial|barcode|record_key|sample_id)($|[ _-])", key):
        return "identifier"
    if not values:
        return "nominal"
    try:
        for value in values:
            day_value(value)
        return "datetime"
    except (ValueError, OverflowError):
        pass
    if re.search(r"(^|[ _-])(rank|stage|order|grade|severity|level|rating)($|[ _-])", key):
        return "ordinal"
    if re.search(r"(^|[ _-])(strain|class|group|type|batch|treatment|code|category|variety)($|[ _-])", key):
        return "nominal"
    if {v.casefold() for v in values} <= {"low", "medium", "high", "very low", "very high"}:
        return "ordinal"
    try:
        if all(math.isfinite(float(v)) for v in values):
            return "continuous"
    except ValueError:
        pass
    if len(set(values)) == len(values) and all(re.fullmatch(r"[a-zA-Z_-]+\d+", v) for v in values):
        return "identifier"
    return "nominal"


def recommend(job, root):
    path = attachment(root, job.get("source"))
    names, rows = table_rows(path, job.get("table"))
    metadata = dictionary(job, root)
    columns = {}
    for name in names:
        values = [str(r[name]).strip() for r in rows if str(r[name]).strip().casefold() not in MISSING]
        declared = metadata.get(name, {}).get("type")
        columns[name] = dict(type=declared or infer(name, values), basis="dictionary" if declared else "observed values",
                             distinct=len(set(values)), missing=len(rows)-len(values), examples=list(dict.fromkeys(values))[:3])
    axes = {k: [n for n, v in columns.items() if v["type"] == k and v["distinct"]] for k in ROLES}
    quantitative = axes["continuous"]
    proposals, rejected = [], []
    chart = job.get("chart") or {}
    y = chart.get("y") if chart.get("y") in quantitative else (quantitative[-1] if quantitative else None)
    def add(goal, family, why, **options):
        proposals.append(dict(goal=goal, family=family, y=y, reason=why, **options))
    if y:
        for name in axes["datetime"] + axes["ordinal"]:
            if columns[name]["distinct"] > 1:
                add("trend", "line", "Ordered positions reveal change without losing sequence.",
                    x=name, x_kind=columns[name]["type"])
                rejected.append(dict(family="bar", x=name, reason="Parallel bars obscure the sequence and spacing of repeated times or ordered levels."))
        for name in axes["nominal"]:
            if columns[name]["distinct"] > 1:
                add("compare", "dot", "Separate markers compare group means without implying an order.", x=name)
                if columns[name]["distinct"] < len(rows):
                    add("compare", "box", "Replicates permit inspection of medians, spread and extremes.", x=name)
                rejected.append(dict(family="line", x=name, reason="Connecting unordered categories implies a trend."))
        for name in quantitative:
            if name != y and columns[name]["distinct"] > 1:
                add("relationship", "scatter", "Two measured quantities can be shown as individual observed pairs.", x=name)
        add("distribution", "histogram", "A common bin scale describes the distribution of one measured variable.")
    rejected.append(dict(family="pie", reason="Unordered categories do not establish mutually exclusive parts of a known whole."))
    if axes["identifier"]:
        rejected.append(dict(family="line", columns=axes["identifier"], reason="Identifiers are labels and have no measured spacing."))
    if chart.get("goal"):
        proposals.sort(key=lambda rec: (rec["goal"] != chart["goal"], rec.get("x") != chart.get("x")))
    return dict(source=job["source"], n=len(rows), columns=columns, recommendations=proposals,
                rejected=rejected, warnings=[] if proposals else ["Confirm a continuous measurement in the dictionary."])


def probability(value):
    p = float(value)
    require(math.isfinite(p) and 0 <= p <= 1, "Test probability is undefined")
    return p


def stars(p, alpha):
    if p > alpha:
        return ""
    return "***" if p <= .001 else "**" if p <= .01 else "*" if p <= .05 else "p=" + format(p, ".3g")


def dunn(samples, stats):
    """Two-sided Dunn contrasts with pooled average ranks, tie correction and Holm adjustment."""
    pooled = [x for group in samples for x in group]
    n = len(pooled)
    ranks = stats.rankdata(pooled)
    tied = sum(t**3-t for t in Counter(pooled).values())
    variance = n*(n+1)/12 - tied/(12*(n-1))
    require(variance > 0, "Dunn contrasts need nonconstant pooled ranks")
    means, start = [], 0
    for group in samples:
        means.append(float(ranks[start:start+len(group)].mean()))
        start += len(group)
    raw = {}
    for a, b in combinations(range(len(samples)), 2):
        width = math.sqrt(variance * (1/len(samples[a])+1/len(samples[b])))
        raw[a,b] = probability(2*stats.norm.sf(abs(means[a]-means[b])/width))
    corrected, prior = {}, 0.
    for index, pair in enumerate(sorted(raw, key=raw.get)):
        prior = min(1., max(prior, (len(raw)-index)*raw[pair]))
        corrected[pair] = prior
    return corrected


def comparisons(cells, alpha=.05):
    require(type(alpha) in (float, int) and 0 < alpha < 1, "Use alpha strictly between zero and one")
    names = list(cells)
    samples = list(cells.values())
    out = dict(alpha=alpha, test="not run", groups=names, n=[len(s) for s in samples], comparisons=[])
    if len(samples) < 2 or min(out["n"]) < 3:
        return dict(out, reason="Each comparison needs at least two groups with n >= 3 in every group.")
    try:
        from scipy import stats
    except ImportError:
        return dict(out, reason="SciPy is unavailable. The comparison remains descriptive.")
    if len({x for values in samples for x in values}) == 1:
        return dict(out, reason="Identical values have no estimable variation.")
    shapiro = [probability(stats.shapiro(s).pvalue) if len(s) <= 5000 and min(s) != max(s) else None for s in samples]
    centers = [statistics.median(s) for s in samples]
    deviations = [[abs(x-center) for x in s] for s,center in zip(samples, centers)]
    if any(max(d) > min(d) for d in deviations):
        levene = probability(stats.levene(*samples, center="median").pvalue)
    else:
        levene = None
    normal = all(v is not None and v >= alpha for v in shapiro)
    homogeneous = levene is not None and levene >= alpha
    out["assumptions"] = dict(shapiro_p=shapiro, levene_p=levene, normal=normal, equal_variance=homogeneous)
    if len(samples) == 2:
        if normal:
            method = "student_t" if homogeneous else "welch_t"
            result = stats.ttest_ind(*samples, equal_var=homogeneous)
        else:
            method = "mann_whitney"
            result = stats.mannwhitneyu(*samples, alternative="two-sided")
        adjusted = {(0, 1): probability(result.pvalue)}
    elif normal and homogeneous and hasattr(stats, "tukey_hsd"):
        method, out["post_hoc"] = "anova", "tukey"
        result = stats.f_oneway(*samples)
        p = stats.tukey_hsd(*samples).pvalue
        adjusted = {(i,j): probability(p[i,j]) for i,j in combinations(range(len(samples)), 2)}
    else:
        method, out["post_hoc"] = "kruskal", "dunn_holm"
        result = stats.kruskal(*samples)
        adjusted = dunn(samples, stats)
    out.update(test=method, p=probability(result.pvalue), statistic=float(result.statistic))
    for (a,b), p in sorted(adjusted.items()):
        out["comparisons"].append(dict(first=names[a], second=names[b], p=p,
                                       stars=stars(p, alpha) if out["p"] <= alpha else ""))
    return out


def regression(points):
    """Pointwise 95% t confidence band for the fitted conditional mean."""
    try:
        from scipy import stats
    except ImportError as exc:
        raise ImportError("OLS confidence bands require SciPy") from exc
    x, y = ([p[k] for p in points] for k in ("x", "y"))
    n = len(x)
    require(n >= 3 and min(x) < max(x), "A regression band needs three observations and variation in x")
    mx, my = statistics.fmean(x), statistics.fmean(y)
    sxx = math.fsum((v-mx)**2 for v in x)
    slope = math.fsum((a-mx)*(b-my) for a, b in zip(x, y)) / sxx
    intercept = my - slope * mx
    rss = math.fsum((b-my-slope*(a-mx))**2 for a,b in zip(x,y))
    scale = math.sqrt(rss/(n-2)) * float(stats.t.ppf(.975, n-2))
    band = []
    for i in range(81):
        a = min(x)+(max(x)-min(x))*i/80
        fit = my + slope*(a-mx)
        radius = scale*math.sqrt(1/n + (a-mx)**2/sxx)
        band.append(dict(x=a, mean=fit, lower=fit-radius, upper=fit+radius))
    return dict(method="ols", n=n, slope=slope, intercept=intercept, confidence=.95, band=band)
