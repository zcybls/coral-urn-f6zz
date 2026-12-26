import sys; sys.dont_write_bytecode = True

import json
import math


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


def _reset2(signal, errors, q, tss, df, np, stats):
    """A two-level predictor can identify a slope without identifying a quadratic term."""
    missing = dict(f=None, p=None, df=[1, df - 1])
    if signal @ signal <= tss * 1e-22:
        return dict(missing, reason="RESET-2 is unavailable because fitted values are constant.")
    square = (signal / np.max(np.abs(signal))) ** 2
    extra = square - q @ (q.T @ square)
    if np.linalg.norm(extra) <= 1e-10 * np.linalg.norm(square):
        return dict(missing, reason="RESET-2 cannot identify an additional squared fitted term.")
    direction = extra / np.linalg.norm(extra)
    projection = float(direction @ errors)
    remaining = errors - projection * direction
    rss_full = float(remaining @ remaining)
    if rss_full <= tss * 1e-22:
        return dict(missing, reason="RESET-2 has no residual variance in the augmented fit.")
    f_stat = projection ** 2 * (df - 1) / rss_full
    return dict(f=f_stat, p=float(stats.f.sf(f_stat, 1, df - 1)), df=[1, df - 1])


def fit(predictors, outcome, alpha=0.05):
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
    adjusted = errors / (1 - leverage)
    changes = transform * adjusted
    covariance = changes @ changes.T
    distances = adjusted ** 2 * leverage / (k * rss / df)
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
                  reset2=_reset2(signal, errors, q, tss, df, np, stats),
                  assumptions=assumptions)
    json.dumps(result, allow_nan=False)
    return result
