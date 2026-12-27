import sys
import unittest
from pathlib import Path

if __package__:
    from .fixture_workspace import workspace
else:
    from fixture_workspace import workspace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
try:
    import source_trace as trace
finally:
    sys.path.pop(0)


class LocalEvidence(unittest.TestCase):
    def setUp(self):
        self.folder = workspace(self)
        self.paper = self.folder / "paper.txt"

    def plan(self, quote, **fields):
        self.paper.write_text(quote, encoding="utf-8")
        data = dict(assertion="The reported groups differ", beats=["Read this in context"],
                    speech="These results apply to the observed setting.",
                    support=dict(file=self.paper.name, page=1, quote=quote, kind="measured"))
        return dict(data, **fields)

    def check(self, plan):
        return trace.check_evidence(self.folder, plan)

    def test_academic_abbreviations_and_speech_budget(self):
        clause = ("Dr. Lin et al. compare Fig. 1 vs. Figs. 1–2, Table 2, Eq. 3, Ref. 4, "
                  "e.g. ca. 1.25, i.e. approx. 1.3 on p. 2, pp. 4–6, No. 3.")
        self.assertEqual(trace.sentence_count(clause), 1)
        block = dict(explain=clause + " A second sentence. A third.", qualify="Scope is limited.", bridge="Now compare.")
        plan = self.plan("A comparison was reported.", speech=block)
        self.assertEqual(self.check(plan)["speech"], block)
        with self.assertRaises(ValueError):
            self.check(dict(plan, speech=dict(block, explain=block["explain"] + " One more.")))
        with self.assertRaises(ValueError):
            self.check(dict(plan, speech=dict(block, qualify="字" * 501)))
        self.assertEqual(trace.normalize_speech("甲。乙。丙。"), dict(explain="甲。", qualify="乙。", bridge="丙。"))
        self.assertEqual(trace.normalize_speech("A single sentence.")["qualify"], "")

    def test_counts_comments_group_letters_and_translated_legend(self):
        plan = self.plan("A reached 6 g/L and C reached 7 g/L.", note="free annotation",
                         beats=["First: 2 groups; 3 steps", "Slide 3, Table 2, Fig. 1", "In 2024 on p. 4", "字"*140],
                         speech="Discuss C/m/s/t/A over 30 s. Discuss Fig. 1.",
                         plot=dict(categories=["A", "C"], values=[6, 7], legend="产率", unit="g/L", note="labels"))
        plan["support"]["memo"] = "manual review"
        self.assertEqual(self.check(plan)["plot"]["legend"], "产率")
        for name in ("C", "m", "s", "t", "A"):
            self.check(dict(plan, plot=dict(plan["plot"], legend=name)))
            table = dict(headers=["Group", name], rows=[["A", 6], ["C", 7]])
            self.check(dict(self.plan("A had 6 and C had 7."), table=table))
            self.paper.write_text(plan["support"]["quote"], encoding="utf-8")
        for beats in ([], ["a"]*5, ["x"*141]):
            with self.subTest(beats=beats), self.assertRaises(ValueError):
                self.check(dict(plan, beats=beats))
        for legend in ("产率 (mg/L)", "产率 98%"):
            with self.assertRaises(ValueError):
                self.check(dict(plan, plot=dict(plan["plot"], legend=legend)))

    def test_source_units_do_not_float_to_a_different_number(self):
        for unit in trace.UNITS + ["percentage points", "μg/L", "μM"]:
            with self.subTest(unit=unit):
                plan = self.plan(f"The reading was 45 {unit}.", assertion=f"Observed 45 {unit}")
                self.check(plan)
                with self.assertRaises(ValueError):
                    self.check(dict(plan, speech=f"The reading was 46 {unit}."))
        self.check(self.plan("Time was measured.", speech="30 s"))
        with self.assertRaises(ValueError):
            self.check(self.plan("Time was 45 min.", speech="The reaction took 90 s."))
        for a, b in (("min", "h"), ("t/ha", "kg/ha"), ("g/L", "mg/L"), ("m", "s")):
            with self.subTest(original=a), self.assertRaises(ValueError):
                self.check(self.plan(f"First 45 {a}, then 21 {b}.", beats=[f"First 45 {b}"]))

    def test_signed_counts_and_percentages_stay_bound(self):
        plan = self.plan("Flux changed by -12 and uptake was 80%.")
        for claim in ("Change +12", "Change +99", "Rate 81%", "Rate 80‰"):
            with self.subTest(claim=claim), self.assertRaises(ValueError):
                self.check(dict(plan, assertion=claim))

    def test_unsupported_quote_and_wrong_page_are_always_hard_errors(self):
        for fake in ("Fresh invented text without numbers.", "Real sentence on the second page."):
            plan = self.plan("Other evidence.\fReal sentence on the second page.")
            plan["support"].update(quote=fake, summary="Other evidence.")
            with self.assertRaisesRegex(ValueError, "^Quote is not present on the cited physical page$"):
                self.check(plan)
        self.assertTrue(trace.check_anchor("The ﬁnal cali-\nbration.", "The final calibration.", 1, True)[3])

    def test_summary_keeps_the_matched_sentence_only(self):
        plan = self.plan("Active reached 70% and Control reached 60%. A later run measured 99%.")
        del plan["support"]["quote"]
        plan["support"]["summary"] = "Control was 60% and Active was 70%."
        self.assertEqual(self.check(plan)["anchor_status"], "unverified_warning")
        with self.assertRaises(ValueError):
            self.check(dict(plan, beats=["Rate was 99%"]))
        plan["support"]["summary"] = "A fabricated finding."
        with self.assertRaises(ValueError):
            self.check(plan)

    def test_comparison_does_not_transfer_prior_ownership(self):
        for text in ("Compared with Chen et al. and prior work, our method reached 91.4%.",
                     "Chen et al. reported 73%. This study reached 91.4%.",
                     "与前人基线相比，本方法达到 91.4%。"):
            self.check(self.plan(text, assertion="Current result 91.4%"))
        with self.assertRaisesRegex(ValueError, "prior baseline"):
            self.check(self.plan("Chen et al. reported 73%."))

    def test_role_swaps_in_both_languages_and_all_text_fields(self):
        for a, b in (("新方法", "传统热解"), ("Solvent-assisted", "Conventional pyrolysis"),
                     ("Active", "Control"), ("Drought", "Irrigated"), ("F07", "PV-007")):
            text = (f"{a}达到 80%，{b}达到 70%。" if not a.isascii() else
                    f"{a} reached 80%, while {b} reached 70%.")
            plan = self.plan(text)
            self.check(dict(plan, assertion=f"{b} 70%"))
            for field in ("beats", "assertion", "speech"):
                with self.subTest(a=a, field=field), self.assertRaisesRegex(ValueError, "wrong category"):
                    wrong = f"{a} 70%"
                    self.check(dict(plan, **{field: [wrong] if field == "beats" else wrong}))

        for source, claim in (
            ("Active and Control reached 81% and 62%, respectively.", "Control reached 81%"),
            ("F07 and PV-007 measured 80 and 70 kg, respectively.", "PV-007 reached 80 kg"),
            ("新方法转换效率达到 81%，传统热解转换效率达到 62%。", "新方法为 62%"),
            ("新方法和传统热解分别为 81% 和 62%。", "传统热解为 81%")):
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, "wrong category"):
                self.check(self.plan(source, assertion=claim))

    def test_ambiguous_or_unrelated_assignments_are_not_swaps(self):
        for text in ("Active reached 70% and Control reached 70%.",
                     "Active was 80% in May. Active was 70% in June.",
                     "Active reached 70% and Control reached 80%."):
            self.check(self.plan(text, assertion="Active reached 70%"))

    def test_native_percentages_category_labels_and_table_swaps(self):
        plan = self.plan("新方法为 80%，传统热解为 70%。")
        labels = ["新方法", "传统热解"]
        for values in ([80, 70], [70, 80]):
            for spec in (dict(plot=dict(legend="占比", categories=labels, values=values, unit="%")),
                         dict(table=dict(headers=["类型", "效率 (%)"], rows=[list(x) for x in zip(labels, values)]))):
                if values[0] == 80:
                    self.check(dict(plan, **spec))
                else:
                    with self.assertRaisesRegex(ValueError, "category"):
                        self.check(dict(plan, **spec))

    def test_scoped_boundary_reversal_does_not_suppress_other_results(self):
        for source, good, bad in [
                ("本方法显著提高效率，但超过 50 mL 放大尚未测试。", "本方法显著提高效率", "超过 50 mL 放大已完成验证"),
                ("Efficiency improved significantly, but scale-up was not evaluated.",
                 "Efficiency improved significantly.", "Scale-up was verified."),
                ("No significant difference in output was found.", "Input rose significantly.", "Output increased significantly."),
                ("功率无显著差异。", "效率显著提高", "功率显著提高"),
                ("Single device efficiency reached 20%.", "Mean voltage rose.", "Mean efficiency reached 20%."),
                ("单批次产量为 6 kg。", "平均长度提高", "平均产量为 6 kg")]:
            plan = self.plan(source, assertion=good)
            with self.subTest(source=source):
                self.check(plan)
                with self.assertRaisesRegex(ValueError, "boundary"):
                    self.check(dict(plan, speech=bad))
        self.check(self.plan("Not tested.", assertion="Validated performance"))
        self.check(self.plan("Batch efficiency improved significantly, but field efficiency was not significant.",
                             assertion="Batch efficiency improved significantly"))
        self.check(self.plan("实验室效率显著提高，但现场效率不显著。", assertion="实验室效率显著提高"))

    def test_bounded_calculation_and_recomputed_evidence(self):
        for unit in ("percentage points", "个百分点", "百分点"):
            claim = dict(formula="abs(active - control)", inputs=dict(active=90, control=80), value=10, unit=unit)
            plan = self.plan("Active was 90% and Control was 80%.", assertion=f"Difference 10 {unit}", computed=claim)
            record = self.check(plan)["computed_claims"][0]
            self.assertEqual(record["recomputed"], "10")
            self.assertEqual([x["unit"] for x in record["operand_evidence"]], ["%", "%"])
        for formula in ("round((90-80)/80*100, 1)", "round((90/80-1)*100, 1)"):
            self.check(dict(plan, assertion="Relative change 12.5%", computed=dict(formula=formula, value=12.5, unit="%")))

    def test_independent_operand_page_and_aggregation(self):
        plan = self.plan("Mean mass was 10 kg.", assertion="Change 3 kg")
        (self.folder / "control.md").write_text("Other page.\fMean mass was 7 kg.", encoding="utf-8")
        base = dict(file="control.md", page=2, quote="Mean mass was 7 kg.", unit="kg", value=7, aggregation="mean")
        def change(control):
            return dict(plan, computed_claims=[dict(formula="a-b", value=3, unit="kg", inputs=dict(a=10, b=control))])
        record = self.check(change(base))["computed_claims"][0]
        self.assertEqual(record["operand_evidence"][1]["page"], 2)
        for field, value in (("value", 6), ("unit", "g"), ("page", 1), ("aggregation", "single"),
                             ("file", "../control.md"), ("quote", "This was 7 kg.")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.check(change(dict(base, **{field:value})))

    def test_wrong_baseline_dimensions_formula_and_double(self):
        plan = self.plan("Active was 90 kg and Control was 80 kg.", assertion="Mass rose by 10 kg")
        for formula in ("90-75", "90-80+80", "pow(2, 3)", "abs(90-80,2)", "round(90-80, True)", "90.__class__"):
            with self.subTest(formula=formula), self.assertRaises(ValueError):
                self.check(dict(plan, computed=dict(value=10, formula=formula, unit="kg")))
        with self.assertRaisesRegex(ValueError, "operand missing"):
            self.check(dict(plan, assertion="Gain 15 kg", computed=dict(value=15, formula="90-75", unit="kg")))
        for term in ("doubled", "twice", "翻倍"):
            with self.assertRaisesRegex(ValueError, "doubled"):
                self.check(dict(plan, speech=f"The quantity {term}.",
                                computed=dict(value=10, formula="90-80", unit="kg")))
        with self.assertRaisesRegex(ValueError, "unlike units"):
            self.check(self.plan("Active was 90 kg and Control was 80 g.", assertion="Change 10 kg",
                                 computed=dict(value=10, formula="90-80", unit="kg")))
        with self.assertRaisesRegex(ValueError, "single"):
            self.check(self.plan("Single sample: 90 kg. Mean mass: 80 kg.", assertion="Change 10 kg",
                                 computed=dict(value=10, formula="90-80", unit="kg")))

    def test_series_and_category_major_readings(self):
        for source in ("Control: F07 12 g/L and F08 14 g/L. Active: F07 16 g/L and F08 19 g/L.",
                       "F07: Control 12 g/L, Active 16 g/L. F08: Control 14 g/L, Active 19 g/L."):
            plan = self.plan(source, plot=dict(type="line", unit="g/L", categories=["F07", "F08"],
                             series=[dict(legend="Control", values=[12, 14]), dict(name="Active", values=[16, 19])]))
            self.check(plan)
            plan["plot"]["series"][0]["values"].reverse()
            with self.assertRaises(ValueError):
                self.check(plan)


if __name__ == "__main__":
    unittest.main()

