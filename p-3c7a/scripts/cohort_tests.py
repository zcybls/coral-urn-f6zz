import sys; sys.dont_write_bytecode = True

import argparse
from itertools import combinations
import json
import math
from numbers import Real
import statistics


def _scipy():
    try:
        from scipy import stats
        from scipy.stats.contingency import odds_ratio
    except ImportError as error:
        raise ImportError("Install SciPy with conditional odds-ratio support for inference") from error
    return stats, odds_ratio


def _level(alpha):
    if type(alpha) not in (int, float) or not 0 < alpha < 1:
        raise ValueError("The prespecified alpha must be strictly between zero and one")
    return float(alpha)


def _test(method, result):
    value, p = float(result.statistic), float(result.pvalue)
    if not math.isfinite(value) or not 0 <= p <= 1:
        raise ValueError("Undefined test for these measurements: " + method)
    return {"method": method, "statistic": value, "p": p}


def _assumptions(samples, stats):
    normality = {}
    for label, values in samples.items():
        if not 3 <= len(values) <= 5000 or max(values) == min(values):
            normality[label] = dict(method="Shapiro-Wilk", statistic=None, p=None,
                                    reason="Requires 3 to 5000 nonconstant observations")
        else:
            normality[label] = _test("Shapiro-Wilk", stats.shapiro(values))
    deviations = []
    for values in samples.values():
        center = statistics.median(values)
        deviations.append([abs(x - center) for x in values])
    if all(len(row) == 2 or max(row) == min(row) for row in deviations):
        spread = dict(method="Brown-Forsythe", statistic=None, p=None,
                      reason="No within-group variation in absolute deviations")
    else:
        spread = _test("Brown-Forsythe", stats.levene(*samples.values(), center="median"))
    return {"shapiro": normality, "brown_forsythe": spread}


def _contrast(a, b, summaries, stats):
    left, right = summaries[a], summaries[b]
    na, nb = left["n"], right["n"]
    va, vb = left["variance"], right["variance"]
    difference = left["mean"] - right["mean"]
    xa, xb = va / na, vb / nb
    if xa + xb <= 0:
        raise ValueError("Two constant groups cannot support the declared Welch and Hedges contrasts")
    se = math.sqrt(xa + xb)
    share = xa / (xa + xb)
    df = 1 / (share ** 2 / (na - 1) + (1 - share) ** 2 / (nb - 1))
    t = difference / se
    pooled_df = na + nb - 2
    pooled = math.sqrt(((na - 1) * va + (nb - 1) * vb) / pooled_df)
    half = pooled_df / 2
    correction = math.exp(math.lgamma(half) - 0.5 * math.log(half) - math.lgamma(half - 0.5))
    return dict(a=a, b=b, difference=difference, se=se, df=df, statistic=t,
                p=float(2 * stats.t.sf(abs(t), df)), hedges_g=correction * (difference / pooled))


def _holm(pairs, alpha, stats):
    """Invert the step-down test with the other contrasts fixed at their zero nulls.

    For contrast i, remove its p-value, retain the full family size, then count
    the leading other hypotheses that clear their original step-down thresholds.
    A shifted null for i can clear at most the next threshold. Smaller p-values
    that insert earlier also clear their stricter threshold by sorted order.
    These test-compatible intervals do not promise simultaneous coverage.
    """
    m = len(pairs)
    order = sorted(range(m), key=lambda i: pairs[i]["p"])
    adjusted = 0.0
    for rank, index in enumerate(order):
        pair = pairs[index]
        adjusted = min(1.0, max(adjusted, pair["p"] * (m - rank)))
        pair.update(holm_p=adjusted, holm_reject=adjusted <= alpha)
    # Only a prefix can pass. Precompute each possible suffix after removing
    # one hypothesis, so the inversion needs one linear scan after sorting.
    stop = next((j for j, i in enumerate(order) if pairs[i]["p"] > alpha / (m - j)), m)
    cleared = m - 1
    for rank in reversed(range(m)):
        pair = pairs[order[rank]]
        if rank + 1 < m and pairs[order[rank + 1]]["p"] > alpha / (m - rank):
            cleared = rank
        preceding = min(stop, cleared)
        pair["holm_alpha"] = alpha / (m - preceding)
        for key, threshold in (("ci", alpha / m), ("holm_ci", pair["holm_alpha"])):
            margin = pair["se"] * float(stats.t.isf(threshold / 2, pair["df"]))
            pair[key] = [pair["difference"] - margin, pair["difference"] + margin]


def _eta_interval(value, groups, n, alpha, stats):
    """Invert the noncentral F CDF for a fixed-effects one-way design."""
    df1, df2 = groups - 1, n - groups
    observed = value * df2 / ((1 - value) * df1)

    def invert(tail):
        if stats.f.cdf(observed, df1, df2) <= tail:
            return 0.0
        low, high = 0.0, max(1.0, observed * df1)
        for _ in range(64):
            cdf = stats.ncf.cdf(observed, df1, df2, high)
            if not math.isfinite(cdf):
                raise ValueError("Noncentral F interval cannot be resolved for this variance ratio")
            if cdf < tail:
                break
            high *= 2
        else:
            raise ValueError("Unbounded noncentral F inversion")
        for _ in range(65):
            mid = (low + high) / 2
            if stats.ncf.cdf(observed, df1, df2, mid) > tail:
                low = mid
            else:
                high = mid
        return high / (high + n)

    return [invert(1 - alpha / 2), invert(alpha / 2)]


def _estimate_intervals(output, alpha, stats):
    summaries = output["summaries"]
    for summary in summaries.values():
        n = summary["n"]
        half = float(stats.t.isf(alpha / 2, n - 1)) * math.sqrt(summary["variance"] / n)
        summary["mean_ci"] = [summary["mean"] - half, summary["mean"] + half] if half else None
        summary["zero_variance"] = summary["variance"] == 0
    count = sum(row["n"] for row in summaries.values())
    output["eta_squared_ci"] = _eta_interval(output["eta_squared"], len(summaries), count, alpha, stats)
    critical = statistics.NormalDist().inv_cdf(1 - alpha / 2)
    for pair in output["pairs"]:
        n1, n2 = (summaries[pair[side]]["n"] for side in ("a", "b"))
        g = pair["hedges_g"]
        radius = critical * math.sqrt(1 / n1 + 1 / n2 + g * g / (2 * (n1 + n2 - 2)))
        pair["hedges_g_ci"] = [g - radius, g + radius]
    output["intervals"].update(hedges_g_ci="Approximate normal interval using pooled residual df",
                               eta_squared_ci="Noncentral F inversion for fixed one-way groups",
                               mean_ci="Student t interval for each nonconstant group")
    flagged = [name for name, test in output["assumptions"]["shapiro"].items()
               if test["p"] is None or test["p"] <= alpha]
    spread = output["assumptions"]["brown_forsythe"]["p"]
    output["diagnostic_route"] = ("rank_first" if flagged or spread is None or spread <= alpha
                                  else "parametric_first")
    output["normality_flags"] = flagged


def compare(groups, alpha=0.05):
    """Run all predeclared diagnostics, both omnibus channels and every pair."""
    alpha = _level(alpha)
    if not isinstance(groups, dict) or len(groups) < 2:
        raise ValueError("Provide at least two independent groups")
    samples, summaries = {}, {}
    for label, entries in groups.items():
        if not isinstance(label, str) or not label.strip() or not isinstance(entries, (list, tuple)):
            raise ValueError("Give each named group a list of observations")
        if len(entries) < 2 or any(isinstance(x, bool) or not isinstance(x, Real) or
                                   not math.isfinite(x) for x in entries):
            raise ValueError("Each group needs at least two finite numeric observations")
        values = [float(x) for x in entries]
        samples[label] = values
        summaries[label] = dict(n=len(values), mean=statistics.mean(values),
                                variance=statistics.variance(values), median=statistics.median(values))
    stats, _ = _scipy()
    diagnostics = _assumptions(samples, stats)
    pairs = [_contrast(a, b, summaries, stats) for a, b in combinations(samples, 2)]
    _holm(pairs, alpha, stats)
    if len(samples) == 2:
        parametric = dict(method="Welch t", statistic=pairs[0]["statistic"],
                          df=pairs[0]["df"], p=pairs[0]["p"])
        ranks = stats.mannwhitneyu(*samples.values(), alternative="two-sided",
                                   method="asymptotic", use_continuity=True)
        rank_test = _test("Mann-Whitney U", ranks)
        rank_test["calibration"] = "Two-sided normal approximation with tie and continuity corrections"
    else:
        parametric = _test("One-way ANOVA", stats.f_oneway(*samples.values()))
        rank_test = _test("Kruskal-Wallis", stats.kruskal(*samples.values()))
    center = statistics.mean(x for values in samples.values() for x in values)
    between = math.fsum(s["n"] * (s["mean"] - center) ** 2 for s in summaries.values())
    within = math.fsum((s["n"] - 1) * s["variance"] for s in summaries.values())
    output = dict(alpha=alpha, summaries=summaries, assumptions=diagnostics, parametric=parametric,
                  rank_test=rank_test, eta_squared=between / (between + within), pairs=pairs,
                  intervals={"ci": "Simultaneous Bonferroni-Welch intervals at family alpha",
                             "holm_ci": "Holm inversion holding other nulls at zero. Use ci for joint coverage."})
    _estimate_intervals(output, alpha, stats)
    json.dumps(output, allow_nan=False)
    return output


def _wilson(events, total, z):
    rate = events / total
    divisor = 1 + z * z / total
    center = (rate + z * z / (2 * total)) / divisor
    half = z * math.sqrt(rate * (1 - rate) / total + z * z / (4 * total ** 2)) / divisor
    return max(0.0, center - half), min(1.0, center + half)


def binary(table, alpha=0.05):
    """Assess two independent rows of event and nonevent counts, in that order."""
    alpha = _level(alpha)
    if (not isinstance(table, (list, tuple)) or len(table) != 2 or
            any(not isinstance(row, (list, tuple)) or len(row) != 2 or
                any(type(n) is not int or n < 0 for n in row) or sum(row) == 0 for row in table)):
        raise ValueError("Provide two rows of nonnegative integer counts with positive row totals")
    stats, odds_ratio = _scipy()
    (a, b), (c, d) = table
    first, second = a / (a + b), c / (c + d)
    rd = first - second
    z = float(stats.norm.isf(alpha / 2))
    lo1, hi1 = _wilson(a, a + b, z)
    lo2, hi2 = _wilson(c, c + d, z)
    ci = [max(-1.0, rd - math.hypot(first - lo1, hi2 - second)),
          min(1.0, rd + math.hypot(hi1 - first, second - lo2))]
    fisher = stats.fisher_exact(table, alternative="two-sided")
    numerator, denominator = a * d, b * c
    status = "finite" if denominator else ("infinite" if numerator else "undefined")
    conditional = odds_ratio(table, kind="conditional")
    bounds = conditional.confidence_interval(confidence_level=1 - alpha)
    out = dict(alpha=alpha, table=[list(row) for row in table], fisher_p=float(fisher.pvalue),
               odds_ratio=numerator / denominator if denominator else None, odds_ratio_status=status,
               conditional_odds_ratio=float(conditional.statistic) if math.isfinite(conditional.statistic) else None,
               conditional_or_ci=[float(v) if math.isfinite(v) else None for v in bounds],
               risks=[first, second], risk_difference=rd, risk_difference_ci=ci,
               interval_method="Newcombe difference of Wilson scores and exact conditional odds-ratio limits",
               upper_or_unbounded=math.isinf(bounds.high))
    json.dumps(out, allow_nan=False)
    return out


def _runtime():
    try:
        import numpy as np
        from scipy import stats
    except ImportError as exc:
        raise ImportError("Regression diagnostics require NumPy and SciPy") from exc
    return np, stats


def _arrays(predictors, outcome, alpha, np):
    if type(alpha) not in (float, int) or not 0 < alpha < 1:
        raise ValueError("Choose a confidence error rate between zero and one")
    if not isinstance(predictors, dict) or not predictors:
        raise ValueError("Select at least one confirmed continuous predictor")
    for name in predictors:
        if (not isinstance(name, str) or not name.strip() or not name.isprintable()
                or name.strip().casefold() == "intercept"):
            raise ValueError("Use unambiguous predictor names other than Intercept")
    vectors = []
    for seq in [outcome, *predictors.values()]:
        values = np.asarray(seq)
        if values.ndim != 1 or values.dtype.kind not in "iuf" or not np.all(np.isfinite(values)):
            raise ValueError("Each confirmed column must be a finite numeric vector")
        vectors.append(values.astype(float))
    y = vectors[0]
    if any(len(v) != len(y) for v in vectors):
        raise ValueError("Outcome and predictor row counts disagree")
    if len(y) < len(predictors) + 3:
        raise ValueError("RESET-2 needs a residual degree of freedom after augmentation")
    return np.column_stack(vectors[1:]), y


def _normality(errors, stats):
    if len(errors) <= 5000:
        test = "Shapiro-Wilk"
        statistic, prob = stats.shapiro(errors)
    else:
        test = "D'Agostino-Pearson"
        statistic, prob = stats.normaltest(errors)
    return {"method": test, "statistic": float(statistic), "p": float(prob)}


def _bp(n, columns, ratio, stats):
    record = dict(method="Koenker studentized Breusch-Pagan", df=columns - 1)
    if ratio is None:
        record.update(lm=None, p=None, reason="Squared residuals have no usable variation")
    else:
        score = n * min(1.0, max(0.0, float(ratio)))
        record.update(lm=score, p=float(stats.chi2.sf(score, columns - 1)))
    return record


def _influence_flags(leverage, distance, k):
    n = len(leverage)
    return dict(leverage_threshold=2 * k / n, cooks_threshold=4 / n,
                high_leverage_rows=[i for i, h in enumerate(leverage, 1) if h > 2 * k / n + 1e-12],
                influential_rows=[i for i, d in enumerate(distance, 1) if d > 4 / n + 1e-12])


def _rows(names, coefficients, se, df, alpha, stats):
    critical = stats.t.isf(alpha / 2, df)
    rows = []
    for name, b, error in zip(names, coefficients, se):
        if error <= 0 or not math.isfinite(error):
            raise ValueError("An HC3 coefficient has no estimable uncertainty")
        radius = float(critical * error)
        rows.append(dict(term=name, estimate=float(b), hc3_se=float(error),
                         p=float(2 * stats.t.sf(abs(b / error), df)),
                         ci=[float(b - radius), float(b + radius)]))
    return rows


def fit(predictors, outcome, alpha=0.05, *, classical=False, coefficient_audit=None):
    """Fit the predeclared design after the caller confirms raw column semantics."""
    np, stats = _runtime()
    x, y = _arrays(predictors, outcome, alpha, np)
    n, slopes = x.shape
    k = slopes + 1
    df = n - k
    center = x.mean(axis=0)
    scale = x.std(axis=0)
    if np.any(scale == 0) or not np.all(np.isfinite(scale)):
        raise ValueError("Constant or out-of-range predictor")
    design = np.column_stack((np.ones(n), (x - center) / scale))
    if np.linalg.cond(design) > 1e8:
        raise ValueError("The regression design is rank deficient or numerically unstable")
    # The first row maps the intercept from standardized predictors to the original scale.
    back = np.eye(k)
    back[0, 1:] = -center / scale
    back[1:, 1:] = np.diag(1 / scale)
    q, r = np.linalg.qr(design, mode="reduced")
    leverage = np.einsum("ij,ij->i", q, q)
    if np.any(1 - leverage < 1e-10):
        raise ValueError("Near-unit leverage prevents a stable HC3 calculation")
    yc = y - y.mean()
    tss = float(yc @ yc)
    if not tss > 0 or not math.isfinite(tss):
        raise ValueError("The outcome has no usable variance")
    transform = back @ np.linalg.solve(r, q.T)
    coefficients = transform @ yc
    coefficients[0] += y.mean()
    signal = q @ (q.T @ yc)
    errors = yc - signal
    rss = float(errors @ errors)
    if rss <= tss * 1e-22:
        raise ValueError("An effectively perfect fit prevents residual diagnostics")
    if signal @ signal <= tss * 1e-22:
        raise ValueError("Constant fitted values prevent RESET-2")
    adjusted = errors / (1 - leverage)
    changes = transform * adjusted
    covariance = changes @ changes.T
    distances = adjusted ** 2 * leverage / (k * rss / df)
    # With an intercept, squaring the centered predictions adds the same column space.
    square = (signal / np.max(np.abs(signal))) ** 2
    extra = square - q @ (q.T @ square)
    if np.linalg.norm(extra) <= 1e-10 * np.linalg.norm(square):
        raise ValueError("RESET-2 cannot identify an additional squared fitted term")
    direction = extra / np.linalg.norm(extra)
    projection = float(direction @ errors)
    remaining = errors - projection * direction
    rss_full = float(remaining @ remaining)
    if rss_full <= tss * 1e-22:
        raise ValueError("RESET-2 has no residual variance in the augmented fit")
    f_stat = projection ** 2 * (df - 1) / rss_full
    squared = errors ** 2
    auxiliary = squared - squared.mean()
    variation = float(auxiliary @ auxiliary)
    ratio = None
    if variation > 1e-22 * float(squared @ squared):
        score = q[:, 1:].T @ auxiliary
        ratio = (score @ score) / variation
    assumptions = _influence_flags(leverage, distances, k)
    assumptions.update(normality=_normality(errors, stats),
                       heteroskedasticity=_bp(n, k, ratio, stats))
    result = dict(n=n, residual_df=df, alpha=alpha, r_squared=1 - rss / tss,
                  coefficients=_rows(["Intercept", *predictors], coefficients,
                                     np.sqrt(np.diag(covariance)), df, alpha, stats),
                  hc3_covariance=covariance.tolist(), fitted=(signal + y.mean()).tolist(),
                  residuals=errors.tolist(), leverage=leverage.tolist(), cooks_d=distances.tolist(),
                  reset2=dict(f=f_stat, p=float(stats.f.sf(f_stat, 1, df - 1)), df=[1, df - 1]),
                  assumptions=assumptions)
    if classical or coefficient_audit is not None:
        # The same back-transformed QR operator also gives the homoskedastic covariance.
        ols = (rss / df) * (transform @ transform.T)
        rows = [dict(row) for row in result["coefficients"]]
        for i, row in enumerate(rows):
            se = math.sqrt(float(ols[i, i]))
            radius = float(stats.t.isf(alpha / 2, df)) * se
            value = row["estimate"]
            row.update(ols_se=se, ols_ci=[value - radius, value + radius],
                       ols_t=value / se, ols_p=float(2 * stats.t.sf(abs(value / se), df)),
                       hc3_t=value / row["hc3_se"], hc3_p=row["p"], hc3_ci=row["ci"])
        if classical:
            result.update(adjusted_r_squared=1 - (rss / df) / (tss / (n - 1)),
                          ols_covariance=ols.tolist(), coefficients=rows)
        if coefficient_audit is not None:
            # Keep the confirmed design's original inference and canonical facts intact.
            coefficient_audit["coefficients"] = rows
    json.dumps(result, allow_nan=False)
    return result


if __name__ == "__main__":
    methods = {
        "diagnostics": ["Shapiro-Wilk within groups", "Brown-Forsythe across groups"],
        "two_groups": ["Welch t", "Student t", "Mann-Whitney U", "Hodges-Lehmann shift"],
        "several_groups": ["One-way ANOVA", "Welch ANOVA", "Kruskal-Wallis"],
        "paired": ["Paired t", "Wilcoxon signed-rank"],
        "correlation": ["Pearson", "Spearman", "Fisher z intervals and Holm adjustment"],
        "regression": ["OLS and HC3 intervals", "Breusch-Pagan", "Cook's distance", "RESET-2"],
        "contrasts": ["Hedges g", "Welch differences", "Holm tests and inverted null intervals",
                      "Simultaneous Bonferroni-Welch intervals"],
        "events": ["Pearson chi-square and Cramer's V", "Two-sided Fisher exact", "Sample odds ratio", "Exact conditional odds limits",
                   "Newcombe risk difference interval"]
    }
    parser = argparse.ArgumentParser(description="List methods available after raw-column confirmation.")
    parser.add_argument("--section", choices=sorted(methods), help="Display one part of the method catalogue")
    args = parser.parse_args()
    print(json.dumps(methods[args.section] if args.section else methods, indent=2))
