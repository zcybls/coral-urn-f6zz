import sys; sys.dont_write_bytecode = True

"""Build and independently reproduce the human-readable evidence accompanying a study."""
from html import escape
import json
import math

import study_evidence
from study_files import ensure, inventory, publish


def cell(value):
    if value is None:
        return "—"
    if isinstance(value, (list, tuple)):
        return ", ".join(map(cell, value)) or "none"
    if isinstance(value, dict):
        return ", ".join(cell(k) + " = " + cell(v) for k, v in value.items()) or "none"
    if isinstance(value, float):
        return repr(value)
    return escape(str(value), quote=False).replace("|", "&#124;").replace("\n", " ").replace("\r", " ")


def table(lines, title, headings, rows):
    rows = list(rows)
    if rows:
        lines.extend(["", "## " + title, "", "| " + " | ".join(headings) + " |",
                      "|" + "---|" * len(headings)])
        lines.extend("| " + " | ".join(map(cell, row)) + " |" for row in rows)


def bounds(row, key="ci"):
    limits = row.get(key)
    return "[" + cell(limits) + "]" if limits else None


def estimate(row):
    for key, label in (("hodges_lehmann", "Hodges-Lehmann shift"), ("risk_difference", "Risk difference"),
                       ("mean_difference", "Mean difference"), ("difference", "Mean difference"),
                       ("r", "Correlation"), ("mean", "Mean"), ("r_squared", "R²")):
        if row.get(key) is not None:
            return label + " " + cell(row[key])
    if row.get("pairs"):
        return "See pairwise estimates"
    if "table" in row:
        return "See cell counts"
    return row.get("reason")


def question_notes(job, spec, item):
    """Keep supplied narrative separate from the numerical comparison."""
    for key in ("question_text", "narrative"):
        if spec.get(key):
            yield cell(spec[key])
            yield ""
    if item.get("filter") is not None:
        criteria = json.dumps(item["filter"], ensure_ascii=False, sort_keys=True)
        yield f'Filter (where) <code>{cell(criteria)}</code>. Excluded by filter = {item["filter_excluded_count"]}.'
        yield ""
    yield f'**{cell(item["chart_type"])}** — {cell(item["chart_rationale"])}'
    threshold = spec.get("practical_threshold", job.get("practical_threshold"))
    if threshold is None or item["status"] == "unavailable":
        return
    row = item["primary"]
    value = threshold.get("value") if isinstance(threshold, dict) else threshold
    label = "Practical threshold " + cell(threshold) + ". "
    yield ""
    if type(value) not in (int, float) or not math.isfinite(value):
        yield label + "Confirm its numeric value and scale before comparison."
        return
    estimate = next((row[k] for k in ("estimate", "r", "mean", "risk_difference", "effect_size")
                     if row.get(k) is not None), None)
    if estimate is None:
        yield label + "No single estimate is available for this comparison."
        return
    relation = "above" if estimate > value else "below" if estimate < value else "equal to"
    text = label + f"The estimate {estimate:.6g} is {relation} the threshold. "
    ci = row.get("ci") or row.get("risk_difference_ci")
    if ci:
        relation = "entirely above" if ci[0] > value else "entirely below" if ci[1] < value else "overlapping"
        text += f"The interval [{ci[0]:.6g}, {ci[1]:.6g}] is {relation} the threshold."
    else:
        text += "An interval for this estimate is unavailable."
    yield text


def primary_rows(facts):
    if "exploratory_screen" in facts:
        for test in facts["exploratory_screen"]["tests"]:
            yield test["id"], test
    elif "analyses" in facts:
        for name, item in facts["analyses"].items():
            yield name, item["primary"]
    elif "findings" in facts:
        r = facts["findings"]
        if "parametric" in r:
            k = len(r["summaries"])
            row = dict(r["parametric"], n=facts["n"], pairs=r["pairs"], alpha=r["alpha"],
                       effect_name="eta_squared", effect_size=r["eta_squared"])
            if k > 2:
                row["df"] = [k - 1, facts["n"] - k]
            else:
                row.update(r["pairs"][0], effect_name="hedges_g", effect_size=r["pairs"][0]["hedges_g"])
            yield "design", row
        elif "fisher_p" in r:
            yield "design", dict(r, method="fisher", n=facts["n"], p=r["fisher_p"],
                                 statistic=r.get("odds_ratio"), ci=r["risk_difference_ci"],
                                 effect_name="conditional OR", effect_size=r.get("conditional_odds_ratio"))
        else:
            yield "design", dict(r, method="ols", effect_name="r_squared", effect_size=r["r_squared"])


EFFECTS = {"hedges_g": "Hedges' g", "rank_biserial": "Rank-biserial r", "cohens_dz": "Cohen's dz",
           "matched_rank_biserial": "Matched rank-biserial r", "cramers_v": "Cramér's V",
           "eta_squared": "Eta squared", "epsilon_squared": "Epsilon squared", "r_squared": "R²"}


def effect(row):
    key = row.get("effect_name", "hedges_g" if "hedges_g" in row else None)
    if key:
        return EFFECTS.get(key, key.replace("_", " ")) + " " + cell(row.get("effect_size", row.get(key)))


def diagnostics(checks):
    for name, tests in checks["analyses"].items():
        for label, test in tests.get("shapiro_wilk", {}).items():
            yield name, "Shapiro-Wilk", label, test.get("statistic"), None, test.get("p"), test.get("reason")
        for key, label in (("brown_forsythe", "Brown-Forsythe"), ("breusch_pagan", "Breusch-Pagan"),
                           ("reset2", "RESET-2")):
            if key in tests:
                test = tests[key]
                yield (name, label, None, test.get("statistic", test.get("f", test.get("lm"))), test.get("df"),
                       test.get("p"), test.get("reason"))
        if "cooks_d" in tests:
            influence = tests["cooks_d"]
            flagged = influence.get("flagged_keys", influence.get("flagged_rows", []))
            yield name, "Cook's D > 4/n", "Flagged members", influence["threshold"], None, None, flagged
        if "expected_counts" in tests:
            expected = tests["expected_counts"]
            low = sum(e < 5 for r in expected for e in r)
            for i, row in enumerate(expected, 1):
                yield name, "Expected counts", "Row " + str(i), row, None, None, f"{low} cells below 5 overall"


def supplement(base, incoming, facts):
    lines = [base.rstrip()]
    screen = facts.get("exploratory_screen")
    if screen:
        lines += ["", "## Exploratory screen", "", screen["caveat"], "",
                  f'Holm adjustment covers all {screen["family_size"]} estimable tests across source tables.']
        table(lines, "Screened questions", ("ID", "Dataset", "Group or x", "Outcome or y"),
              ((t["id"], t["dataset"], t.get("group", t.get("x")), t.get("outcome", t.get("y")))
               for t in screen["tests"]))
        table(lines, "Unavailable comparisons", ("Dataset", "Group or x", "Outcome or y", "Reason"),
              ((t["dataset"], t.get("group", t.get("x")), t.get("outcome", t.get("y")), t["reason"])
               for t in screen["issues"]))
    table(lines, "Dataset provenance", ("Input file", "SHA-256"), inventory(incoming).items())
    q = facts["quality_summary"]
    table(lines, "Row quality", ("Ledger", "Rows flagged", "Detail"),
          [("Missing values", q["missing_cols"], f'{q["missing_cells"]} missing cells'),
           ("Invalid numeric values", q["invalid_numeric_cols"], f'{q["invalid_numeric_cells"]} invalid cells'),
           ("Exact duplicates", q["exact_duplicate_group"], f'{q["duplicate_groups"]} duplicate groups'),
           ("Outliers", q["outlier_flags"],
            f'Tukey 1.5 × IQR flags = {q["tukey"]}, modified-Z flags above 3.5 in magnitude = {q["modified_z"]}')])
    lines += ["", f'The ledger covers {q["total_rows"]} source rows. The cleaned view retains {q["retained_rows"]} '
              f'rows after {q["dropped_exact"]} declared exact-copy exclusions. Flags alone remove no observations. '
              "Modified Z requires a positive median absolute deviation. Missing and invalid measurements "
              "remain blank. Analysis membership depends on the selected columns."]
    primaries = list(primary_rows(facts))
    results, pairs, estimates, checks, counts, notes, sensitivities = [], [], [], [], [], [], []
    for name, row in primaries:
        confidence = f'{100*(1-row["alpha"]):g}%' if "alpha" in row else None
        df = row.get("df", row.get("residual_df"))
        if row["method"] in ("fisher", "wilcoxon"):
            df = None
        unit = facts.get("analyses", {}).get(name, {}).get("unit", facts.get("unit", "unit unspecified"))
        results.append((name, row["method"], row["n"], unit, estimate(row), confidence, bounds(row) or
                        bounds(row, "risk_difference_ci"), effect(row), row.get("statistic"), df,
                        row.get("p"), row.get("holm_p")))
        if row.get("direction") or row.get("selection_reason") or row.get("interval_method"):
            notes.append((name, row.get("direction"), row.get("interval_method", row.get("difference_interval")),
                          row.get("selection_reason", "Prespecified" if not screen else "Exploratory")))
        for p in row.get("pairs", []):
            pairs.append((name, p.get("first", p.get("a")), p.get("second", p.get("b")), estimate(p),
                          bounds(p), effect(p), p.get("statistic"), p.get("df"), p["p"], p["holm_p"]))
        for term in row.get("coefficients", []):
            estimates.append((name, term["term"], term["estimate"], term.get("ols_se"), bounds(term, "ols_ci"),
                              term.get("ols_p"), term["hc3_se"], bounds(term), term.get("hc3_t", term.get("t")),
                              row["residual_df"], term["p"]))
        if "coefficients" in row:
            checks.append((name, row["r_squared"], row.get("adjusted_r_squared"), row.get("residual_df")))
        for i, observed in enumerate(row.get("table", [])):
            labels = row.get("levels") or list(range(1, len(row["table"])+1))
            counts.append((name, labels[i], row.get("categories", ["event", "other"]), observed))
        if "conditional_or_ci" in row:
            high = "unbounded" if row.get("upper_or_unbounded") else cell(row["conditional_or_ci"][1])
            lines += ["", f'{cell(name)} has conditional odds ratio {cell(row.get("conditional_odds_ratio"))} '
                      f'with exact limits [{cell(row["conditional_or_ci"][0])}, {high}]. '
                      "The risk difference uses Newcombe score limits."]
    table(lines, "Primary estimates in original units and standardized effects",
          ("ID", "Method", "N", "Outcome unit", "Estimate", "Level", "CI", "Effect", "Statistic", "df", "Raw p", "Holm p"), results)
    table(lines, "Direction and choice of method", ("ID", "Direction", "Interval method", "Selection"), notes)
    table(lines, "Pairwise contrasts, first minus second",
          ("ID", "First", "Second", "Estimate", "CI", "Effect", "Statistic", "df", "Raw p", "Holm p"), pairs)
    table(lines, "Contingency tables", ("ID", "Row", "Columns in order", "Observed counts"), counts)
    table(lines, "Linear models", ("ID", "R²", "Adjusted R²", "Residual df"), checks)
    table(lines, "Slopes and intercepts",
          ("ID", "Term", "Estimate", "OLS SE", "OLS CI", "OLS p", "HC3 SE", "HC3 CI", "HC3 t", "df", "HC3 p"),
          estimates)
    table(lines, "Assumption diagnostics", ("ID", "Check", "Scope", "Statistic or threshold", "df", "p", "Details"),
          diagnostics(facts["assumptions"]))
    for name, item in facts.get("analyses", {}).items():
        if item.get("status") == "unavailable":
            continue
        variants = [(item["sensitivity_rule"], item["sensitivity"])]
        if "outlier_sensitivity" in item:
            variants.append((item["outlier_rule"], item["outlier_sensitivity"]))
        if "duplicate_sensitivity" in item:
            variants.append(("Omit later exact copies", item["duplicate_sensitivity"]["refit"]))
        for rule, row in variants:
            sensitivities.append((name, rule, row.get("method"), row.get("n"), estimate(row), bounds(row),
                                  row.get("p"), row.get("holm_p")))
            for term in row.get("coefficients", [])[1:]:
                sensitivities.append((name, rule, "HC3", row["n"], term["term"] + " = " + cell(term["estimate"]),
                                      bounds(term), term["p"], None))
    table(lines, "Duplicate and outlier sensitivity",
          ("ID", "Rule", "Method", "N", "Estimate or limitation", "CI", "Raw p", "Holm p"), sensitivities)
    if not sensitivities:
        table(lines, "Duplicate and outlier sensitivity", ("Check", "Rows", "Treatment"),
              [("Exact copies", q["exact_duplicate_group"],
                "See the separate duplicate refit" if "duplicate_sensitivity" in facts else
                f'{q["dropped_exact"]} later copies excluded by policy'),
               ("Outliers", q["outlier_flags"], "Flags retained for review")])
    if "diagnostics.svg" in facts["figure_hashes"] and "visual" not in facts:
        lines.extend(["", "![Descriptive diagnostics](diagnostics.svg)"])
    if facts.get("warnings"):
        lines += ["", "## Review notes", ""] + ["- " + cell(w) for w in facts["warnings"]]
    lines += ["", "## Interpretation limits", "",
              "- Statistical significance alone establishes neither practical importance nor causality. "
              "Compare the estimate and its interval with a prespecified meaningful difference.",
              "- Non-significance does not establish equivalence. A 95% CI for a mean is not a 95% individual range.",
              "- A rank test assesses stochastic ordering. Interpreting it as a median shift requires additional "
              "distributional assumptions. Fisher z limits for Spearman correlations are approximate.",
              "- Row independence is unverified from the table alone. Check repeated sampling and clustering "
              "against the collection design. Diagnostics cannot prove the assumptions hold.",
              "- Holm adjustments apply within the stated families. A dash indicates an unavailable or "
              "inapplicable quantity. Sensitivity fits never replace the primary analysis."]
    return "\n".join(lines) + "\n"


def render(job, incoming, stage, facts, base=None):
    """Rebuild ledgers and report during checks, including when only selected files are delivered."""
    from analysis_plan import report_links
    path = stage / "report.md"
    checking = base is not None
    if not checking:
        base = path.read_text(encoding="utf-8")
    build = study_evidence.verify if checking else study_evidence.emit
    facts.update(build(job, incoming, stage, facts))
    text = report_links(job, supplement(base, incoming, facts))
    if checking:
        ensure(path.read_bytes() == text.encode("utf-8"), "Report changed")
    else:
        publish(path, text)
