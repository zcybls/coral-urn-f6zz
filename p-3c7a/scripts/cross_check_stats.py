import sys; sys.dont_write_bytecode = True

import argparse
from collections import Counter
from contextlib import closing
from itertools import combinations
import json
import math
from pathlib import Path
import statistics

try:
    from cohort_tests import _runtime, _arrays, _normality, _bp, _influence_flags
    from study_files import ensure, attachment, parse, inventory
except ImportError as exc:
    raise ImportError("Install the inference scripts side by side") from exc


def _agree(actual, expected, label):
    if isinstance(expected, dict):
        if not isinstance(actual, dict) or set(actual) != set(expected):
            raise ValueError("Field mismatch at " + label)
        for key in expected:
            _agree(actual[key], expected[key], label + "." + key)
    elif isinstance(expected, list):
        if not isinstance(actual, list) or len(actual) != len(expected):
            raise ValueError("Length mismatch at " + label)
        for index, (a, b) in enumerate(zip(actual, expected)):
            _agree(a, b, label + "[" + str(index) + "]")
    elif isinstance(expected, float):
        if type(actual) not in (int, float) or not math.isclose(actual, expected,
                                                               rel_tol=1e-7, abs_tol=1e-9):
            raise ValueError("Numeric mismatch at " + label)
    elif type(actual) is not type(expected) or actual != expected:
        raise ValueError("Value mismatch at " + label)


def verify_fit(predictors, outcome, alpha, result, *, coefficient_audit=None):
    """Recompute via SVD, an explicit sandwich, case deletion and an augmented regression."""
    np, stats = _runtime()
    x, y = _arrays(predictors, outcome, alpha, np)
    n, m = x.shape
    k, df = m + 1, n - m - 1
    origin = x.min(axis=0)
    extent = np.ptp(x, axis=0)
    if (extent <= 0).any():
        raise ValueError("Cannot verify a constant predictor")
    z = np.column_stack((np.ones(n), (x - origin) / extent))
    offset = y[0]
    b, _, rank, _ = np.linalg.lstsq(z, y - offset, rcond=None)
    if rank != k:
        raise ValueError("Cannot verify a singular model")
    fitted = z @ b
    residual = y - offset - fitted
    ss = float(residual @ residual)
    total = float(np.sum((y - y.mean()) ** 2))
    if total == 0 or ss <= 1e-22 * total:
        raise ValueError("Cannot verify a constant or exact fit")
    inverse = np.linalg.pinv(z)
    hat = np.sum(z * inverse.T, axis=1)
    if np.any(1 - hat < 1e-10):
        raise ValueError("Cannot verify HC3 at unit leverage")
    # HC3 in the rescaled model, then linear transformation to original units.
    bread = inverse @ inverse.T
    deleted = residual / (1 - hat)
    meat = z.T @ (z * (deleted ** 2)[:, None])
    conversion = np.diag(np.r_[1.0, 1.0 / extent])
    conversion[0, 1:] = -origin / extent
    sandwich = conversion @ bread @ meat @ bread @ conversion.T
    beta = conversion @ b
    beta[0] += offset
    deleted_changes = inverse.T * deleted[:, None]
    movement = np.sum((deleted_changes @ (z.T @ z)) * deleted_changes, axis=1)
    cooks = movement / (k * (ss / df))
    deviation = fitted - fitted.mean()
    if np.max(np.abs(deviation)) == 0:
        raise ValueError("Cannot verify RESET-2 for constant predictions")
    augmented = np.column_stack((z, (deviation / np.max(np.abs(deviation))) ** 2))
    more, _, rank, _ = np.linalg.lstsq(augmented, y - offset, rcond=None)
    augmented_ss = float(np.sum((y - offset - augmented @ more) ** 2))
    if rank != k + 1 or augmented_ss <= 1e-22 * total:
        raise ValueError("RESET-2 cannot be independently estimated")
    test = max(0.0, (ss - augmented_ss) * (df - 1) / augmented_ss)
    rows = []
    for i, term in enumerate(["Intercept", *predictors]):
        se = math.sqrt(float(sandwich[i, i]))
        if not se > 0:
            raise ValueError("HC3 uncertainty cannot be verified")
        radius = -float(stats.t.ppf(alpha / 2, df)) * se
        value = float(beta[i])
        rows.append(dict(term=term, estimate=value, hc3_se=se,
                         p=float(2 * stats.t.cdf(-abs(value / se), df)),
                         ci=[value - radius, value + radius]))
    squared = residual ** 2
    spread = float(np.sum((squared - squared.mean()) ** 2))
    ratio = None
    if spread > 1e-22 * float(squared @ squared):
        auxiliary, _, _, _ = np.linalg.lstsq(z, squared, rcond=None)
        ratio = 1 - np.sum((squared - z @ auxiliary) ** 2) / spread
    assumptions = _influence_flags(hat, cooks, k)
    assumptions.update(normality=_normality(residual, stats),
                       heteroskedasticity=_bp(n, k, ratio, stats))
    checks = dict(n=n, residual_df=df, alpha=alpha, r_squared=1 - ss / total,
                  coefficients=rows, hc3_covariance=sandwich.tolist(), fitted=(fitted + offset).tolist(),
                  residuals=residual.tolist(), leverage=hat.tolist(), cooks_d=cooks.tolist(),
                  reset2=dict(f=test, p=float(stats.f.sf(test, 1, df - 1)), df=[1, df - 1]),
                  assumptions=assumptions)
    for key, expected in checks.items():
        if key not in result:
            raise ValueError("Missing regression field " + key)
        _agree(result[key], expected, key)
    if coefficient_audit is not None:
        ols = conversion @ bread @ conversion.T * (ss / df)
        extended = []
        for i, row in enumerate(rows):
            expected = dict(row)
            for family, se in (("ols", math.sqrt(ols[i, i])), ("hc3", row["hc3_se"])):
                t = row["estimate"] / se
                radius = -float(stats.t.ppf(alpha / 2, df)) * se
                expected[family + "_se"] = se
                expected[family + "_t"] = t
                expected[family + "_p"] = float(2 * stats.t.cdf(-abs(t), df))
                expected[family + "_ci"] = [row["estimate"] - radius, row["estimate"] + radius]
            extended.append(expected)
        _agree(coefficient_audit, extended, "coefficient audit")
    return list(checks)


def equal(value, expected, field):
    ensure(type(value) in (float, int) and math.isclose(value, expected, rel_tol=2e-7, abs_tol=2e-10),
           "Independent calculation disagrees on " + field)


def event_check(table, alpha, result):
    (a, b), (c, d) = table
    ensure(result["table"] == table, "Event table changed")
    n, m, events = a + b, c + d, a + c
    # Integer counts of all tables with the same margins. Advance by ratio
    # instead of computing two new binomial coefficients for every cell.
    start, end = max(0, events - m), min(events, n)
    weight = math.comb(n, start) * math.comb(m, events - start)
    observed = math.comb(n, a) * math.comb(m, c)
    included = total = 0
    for k in range(start, end + 1):
        total += weight
        if weight <= observed:
            included += weight
        weight = weight * (n - k) * (events - k) // ((k + 1) * (m - events + k + 1))
    equal(result["fisher_p"], included / total, "Fisher two-sided probability")
    delta = (a * m - c * n) / (n * m)
    equal(result["risk_difference"], delta, "risk difference")
    for value, rate in zip(result["risks"], (a / n, c / m)):
        equal(value, rate, "event rate")
    if b * c:
        equal(result["odds_ratio"], a * d / (b * c), "sample odds ratio")
        ensure(result["odds_ratio_status"] == "finite", "Incorrect finite odds marker")
    else:
        ensure(result["odds_ratio"] is None and result["odds_ratio_status"] ==
               ("infinite" if a * d else "undefined"), "Incorrect zero-cell handling")
    z = statistics.NormalDist().inv_cdf(1 - alpha / 2)

    def distance(value, size, side):
        p = value / size
        root = math.sqrt(z * z + 4 * value * (1 - p))
        endpoint = (2 * value + z * z + side * z * root) / (2 * (size + z * z))
        return (endpoint - p) ** 2

    for i, side in enumerate((-1, 1)):
        limit = delta + side * math.sqrt(distance(a, n, side) + distance(c, m, -side))
        equal(result["risk_difference_ci"][i], min(1, max(-1, limit)), "risk interval")
    return ["table", "fisher_p", "odds_ratio", "risk_difference", "risk_difference_ci"]


def rank_check(samples, result, special):
    frequencies = Counter(v for group in samples for v in group)
    positions = {}
    n = 0
    for x, freq in sorted(frequencies.items()):
        positions[x] = n + (freq + 1) / 2
        n += freq
    correction = 1 - sum(k ** 3 - k for k in frequencies.values()) / (n ** 3 - n)
    sums = [math.fsum(positions[v] for v in row) for row in samples]
    if len(samples) == 2:
        a, b = map(len, samples)
        value = sums[0] - a * (a + 1) / 2
        sigma = math.sqrt(a * b * (n + 1) * correction / 12)
        z = max(0, abs(value - a * b / 2) - 0.5) / sigma
        probability = math.erfc(z / math.sqrt(2))
    else:
        centered = sum(len(g) * (s / len(g) - (n + 1) / 2) ** 2 for g, s in zip(samples, sums))
        value = 12 * centered / (n * (n + 1) * correction)
        probability = special.gammaincc((len(samples) - 1) / 2, value / 2)
    equal(result["statistic"], value, "rank statistic")
    equal(result["p"], probability, "rank probability")


def group_check(groups, alpha, result):
    try:
        from scipy import special
    except ImportError as exc:
        raise ImportError("SciPy special functions are required for the independent check") from exc
    samples = list(groups.values())
    combined = [x for row in samples for x in row]
    n, k = len(combined), len(groups)
    mean = math.fsum(combined) / n
    total = math.fsum((x - mean) ** 2 for x in combined)
    within = 0
    for name, values in groups.items():
        expected = result["summaries"][name]
        equal(expected["n"], len(values), "group N")
        center = math.fsum(values) / len(values)
        equal(expected["mean"], center, "group mean")
        deviations = math.fsum((v - center) ** 2 for v in values)
        equal(expected["variance"], deviations / (len(values) - 1), "sample variance")
        equal(expected["median"], statistics.median(values), "group median")
        ensure(expected["zero_variance"] == (min(values) == max(values)), "Zero-variance flag changed")
        if expected["zero_variance"]:
            ensure(expected["mean_ci"] is None, "Constant group cannot estimate uncertainty")
        else:
            radius = -special.stdtrit(len(values) - 1, alpha / 2) * statistics.stdev(values) / math.sqrt(len(values))
            for i in (0, 1):
                equal(expected["mean_ci"][i], center + (2*i - 1) * radius, "mean interval")
        within += deviations
    equal(result["eta_squared"], 1 - within / total, "eta squared")
    f = max(0, (total - within) / (k - 1)) / (within / (n - k))
    try:
        from scipy import stats
    except ImportError as exc:
        raise ImportError("SciPy is required for probability checks") from exc
    for endpoint, probability in zip(result["eta_squared_ci"], (1 - alpha / 2, alpha / 2)):
        ensure(0 <= endpoint < 1, "Invalid eta squared interval")
        if endpoint == 0:
            ensure(stats.f.cdf(f, k - 1, n - k) <= probability + 1e-9, "Incorrect zero interval endpoint")
        else:
            noncentrality = endpoint * n / (1 - endpoint)
            equal(float(stats.ncf.cdf(f, k - 1, n - k, noncentrality)), probability, "eta squared interval")
    if k > 2:
        equal(result["parametric"]["statistic"], f, "ANOVA F")
        equal(result["parametric"]["p"], special.fdtrc(k - 1, n - k, f), "ANOVA p")
    rank_check(samples, result["rank_test"], special)
    pairs = result["pairs"]
    ensure(len(pairs) == k * (k - 1) // 2, "Missing pairwise contrasts")
    raw = []
    for (a, b), pair in zip(combinations(groups, 2), pairs):
        ensure((a, b) == (pair["a"], pair["b"]), "Changed contrast order")
        x, y = groups[a], groups[b]
        nx, ny = len(x), len(y)
        delta = math.fsum(x) / nx - math.fsum(y) / ny
        varx, vary = statistics.variance(x), statistics.variance(y)
        var = varx / nx + vary / ny
        df = var ** 2 / ((varx / nx) ** 2 / (nx - 1) + (vary / ny) ** 2 / (ny - 1))
        t = delta / math.sqrt(var)
        probability = float(special.stdtr(df, -abs(t)) * 2)
        raw.append(probability)
        for key, value in (("difference", delta), ("se", math.sqrt(var)), ("df", df),
                           ("statistic", t), ("p", probability)):
            equal(pair[key], value, "Welch " + key)
        if k == 2:
            equal(result["parametric"]["statistic"], t, "Welch t")
            equal(result["parametric"]["p"], probability, "Welch p")
        pooled = ((nx - 1) * varx + (ny - 1) * vary) / (nx + ny - 2)
        half = (nx + ny - 2) / 2
        j = math.sqrt(math.pi / half) / special.beta(half - 0.5, 0.5)
        g = j * delta / math.sqrt(pooled)
        equal(pair["hedges_g"], g, "Hedges g")
        width = -special.ndtri(alpha / 2) * math.sqrt((nx + ny) / (nx * ny) + g*g / (2*(nx+ny-2)))
        for i in (0, 1):
            equal(pair["hedges_g_ci"][i], g + (2*i - 1) * width, "Hedges g interval")
    m = len(raw)
    ordered = sorted(range(m), key=raw.__getitem__)
    adjusted = 0
    for rank, index in enumerate(ordered):
        pair = pairs[index]
        adjusted = min(1, max(adjusted, (m - rank) * raw[index]))
        equal(pair["holm_p"], adjusted, "Holm p")
        ensure(pair["holm_reject"] is (adjusted <= alpha), "Changed Holm decision")
        remaining = m
        for other in ordered:
            if other != index:
                if raw[other] > alpha / remaining:
                    break
                remaining -= 1
        equal(pair["holm_alpha"], alpha / remaining, "Holm inversion threshold")
        for key, size in (("holm_ci", remaining), ("ci", m)):
            width = -special.stdtrit(pair["df"], alpha / (2 * size)) * pair["se"]
            for i in (0, 1):
                equal(pair[key][i], pair["difference"] + (2 * i - 1) * width, key)
    return ["summaries", "mean_ci", "parametric", "rank_test", "eta_squared", "eta_squared_ci",
            "hedges_g", "hedges_g_ci", "holm_p", "ci", "holm_ci"]


def check_numbers(mode, data, alpha, result):
    equal(result["alpha"], alpha, "prespecified alpha")
    if mode == "regression":
        return verify_fit(data["predictors"], data["outcome"], alpha, result)
    if mode == "binary":
        return event_check(data["table"], alpha, result)
    return group_check(data["groups"], alpha, result)



def _source_values(job, incoming, design):
    # The confirmation gate must pass again. Rebuild the arrays directly from
    # original columns instead of consuming the arrays used by the estimator.
    from analysis_plan import input_table
    _, records = input_table(job, incoming)
    outcome = design["outcome"]
    if design["mode"] == "regression":
        return dict(outcome=[float(row[outcome]) for row in records],
                    predictors={name: [float(row[name]) for row in records] for name in design["predictors"]})
    grouped = {key: [] for key in design["levels"]}
    for record in records:
        grouped[str(record[design["group"]])].append(record[outcome])
    if design["mode"] == "binary":
        counts = []
        for observations in grouped.values():
            hit = sum(str(value) == design["event"] for value in observations)
            counts.append([hit, len(observations) - hit])
        return dict(table=counts)
    return dict(groups={key: list(map(float, obs)) for key, obs in grouped.items()})


def recompute(job, incoming, stage):
    try:
        from test_contrasts import screen, predeclare
    except ImportError as exc:
        raise ImportError("Confirmation and verification scripts must be installed together") from exc
    import analysis_plan as plans
    if plans.exploratory(job):
        return plans.check_profile(job, incoming, stage)
    if plans.extended(job):
        return plans.check_outputs(job, incoming, stage)["verified"]
    profile, arrays = screen(job, incoming)
    ensure(arrays is not None and profile["confirmed"], "Unconfirmed source cannot be verified")
    ensure(parse(stage / "column_review.json") == profile, "Column review differs from the source")
    for name, entries in profile["audits"].items():
        ensure(parse(stage / (name + ".json")) == entries, "Raw audit changed: " + name)
    plan = predeclare(job)
    ensure(parse(stage / "analysis_plan.json") == plan, "Prespecified methods changed")
    design = plan["design"]
    rebuilt = _source_values(job, incoming, design)
    ensure(rebuilt == arrays, "Raw columns differ from the estimator inputs")
    result = parse(stage / "inference.json")
    return check_numbers(design["mode"], rebuilt, design["alpha"], result)


def verify_filter(where, item, sources, exclusions, points):
    """Replay declared conditions from original source cells without calling select_rows."""
    from analysis_plan import missing, strict_number
    conditions = [(k, "in" if isinstance(v, list) else "==", v) for k, v in where.items()] if isinstance(
        where, dict) else [(c["column"], c["op"], c["value"]) for c in where]

    def accepts(value, op, target):
        if missing(value):
            return False
        if op in ("in", "not_in", "==", "!="):
            choices = target if isinstance(target, list) else [target]
            found = any((str(value) if isinstance(x, str) else strict_number(str(value))) == x for x in choices)
            return found if op in ("==", "in") else not found
        a, b = strict_number(str(value)), float(target)
        return a is not None and {">": a > b, "<": a < b, ">=": a >= b, "<=": a <= b}[op]

    dropped = {k for k, r in sources.items() if not all(accepts(r[c], op, v) for c, op, v in conditions)}
    logged = [e["key"] for e in exclusions if e["scope"] == "filter" and e["analysis_id"] == item["analysis_id"]]
    ensure(item["filter"] == where and len(dropped) == item["filter_excluded_count"] == len(logged)
           and dropped == set(logged), "Filter exclusions disagree with source predicates")
    ensure(all(key in sources and key not in dropped for p in points for key in p.get("source_keys", [p["key"]])),
           "An excluded member entered the analysis")


def verify_unavailable(item, points):
    """Recount eligible observations independently of the failed estimator."""
    row = item["primary"]
    ensure(row.get("status") == "unavailable" and row.get("reason") == item.get("reason")
           and row.get("reason") and "p" not in row and "estimate" not in row, "Invalid unavailable result")
    ensure(row["n"] == item["n"] == len(points) and row["included_keys"] == [p["key"] for p in points],
           "Unavailable sample differs from the source")
    if "sizes" in row:
        counts = Counter(p["group"] for p in points)
        ensure(counts == Counter(row["sizes"]) and item["sizes"] == row["sizes"], "Group counts changed")
        for key, summary in row["summaries"].items():
            values = [p["y"] for p in points if p["group"] == key]
            ensure(summary["n"] == len(values), "Unavailable group size differs")
            if "mean" in summary:
                equal(summary["mean"], math.fsum(values)/len(values), "group mean")
                equal(summary["median"], statistics.median(values), "group median")
                if len(values) > 1:
                    equal(summary["sd"], statistics.stdev(values), "group SD")


def review_case(options):
    try:
        from test_contrasts import verify
    except ImportError as exc:
        raise ImportError("Install the verification and analysis scripts together") from exc
    incoming = options.inbox.resolve()
    before = inventory(incoming)
    from study_files import resolve_job, saved_job
    from analysis_plan import evidence, extended, exploratory
    job = resolve_job(parse(attachment(incoming, "case.json")), options.bench.resolve(), options)
    with evidence(job, options.bench.resolve(), options.release.resolve()) as stage:
        if not getattr(options, "plan", None) and (stage / "analysis_evidence.json").is_file():
            job = saved_job(job, stage)
        envelope = parse(stage / "result.json")
        ensure(job["case_id"] == envelope.get("case_id"), "Wrong case identifier")
        if "source_hashes" in envelope:
            ensure(envelope["source_hashes"] == before, "Source files changed")
        if extended(job) or exploratory(job):
            verified = verify(job, incoming, stage)
        else:
            verified = recompute(job, incoming, stage)
            verify(job, incoming, stage)
        ensure(parse(stage / "recalculation.json")["verified"] == verified,
               "The stored verification coverage changed")
        ensure(inventory(incoming) == before, "Input changed during independent verification")
    return verified


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Recompute saved estimates from the original confirmed variables.")
    parser.add_argument("--inbox", type=Path, default=Path("/input"))
    parser.add_argument("--bench", type=Path, default=Path("/app/work"))
    parser.add_argument("--release", type=Path, default=Path("/app/output"))
    parser.add_argument("--plan", help="Original supplemental study JSON, relative to the work directory")
    parser.add_argument("--finalize", "--contract-overlay", help="Original result key binding file")
    parser.add_argument("--finalize-values", help="Original contract values file, relative to the work directory")
    parser.add_argument("record", type=Path, nargs="?", help="Optional self-contained regression audit record")
    args = parser.parse_args()
    try:
        if args.record:
            data = parse(args.record)
            fields = verify_fit(data["predictors"], data["outcome"], data["alpha"], data["result"])
        else:
            fields = review_case(args)
    except (OSError, ImportError, ValueError, ArithmeticError, TypeError, KeyError, IndexError) as exc:
        parser.error(str(exc))
    print(json.dumps({"verified": fields}, indent=2))
