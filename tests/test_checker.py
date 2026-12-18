"""Unit tests for the pieces the verdicts depend on."""
import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from groundcheck import CONTRADICTED, PARTIAL, SUPPORTED, UNSUPPORTED, check
from groundcheck.__main__ import main
from groundcheck.checker import bag, split_claims, stem

POLICY_PATH = Path(__file__).resolve().parent.parent / "cases" / "policy.txt"
POLICY = POLICY_PATH.read_text(encoding="utf-8")


def verdicts(answer, reference=POLICY):
    return [c.verdict for c in check(reference, answer).claims]


class Normalising(unittest.TestCase):
    def test_word_forms_share_a_stem(self):
        for group in (["refund", "refunds", "refunded", "refundable"],
                      ["ship", "shipping", "shipped"],
                      ["fee", "fees"],
                      ["package", "packaging"],
                      ["exchange", "exchanges", "exchanged"]):
            with self.subTest(group=group):
                self.assertEqual(len({stem(w) for w in group}), 1, [stem(w) for w in group])

    def test_numbers_are_read_in_any_form(self):
        self.assertEqual(bag("thirty days").numbers, bag("30 days").numbers)
        self.assertEqual(bag("$6.95").numbers, {"6.95"})
        self.assertEqual(bag("$6.95").currencies, {"$"})
        self.assertEqual(bag("5.00").numbers, {"5"})
        self.assertEqual(bag("5-7 days").numbers, {"5", "7"})
        self.assertEqual(bag("5-7 days").ranges, {("5", "7")})

    def test_large_numbers_stay_exact(self):
        # Used to compare as 1.23457e+06 and so match each other.
        self.assertNotEqual(bag("$1,234,567").numbers, bag("$1,234,568").numbers)
        self.assertEqual(bag("100").numbers, {"100"})

    def test_negation_forms(self):
        for text in ("can't", "cannot", "is not", "won't", "never", "non-members",
                     "unavailable", "ineligible"):
            with self.subTest(text=text):
                self.assertTrue(bag(text).negated)
        self.assertFalse(bag("Refunds are issued").negated)


class Splitting(unittest.TestCase):
    def test_sentences_and_clauses(self):
        self.assertEqual(
            split_claims("Shipping is free, and refunds take a week. Gift cards are final; sorry."),
            ["Shipping is free", "refunds take a week.", "Gift cards are final", "sorry."])

    def test_filler_is_not_a_claim(self):
        self.assertEqual(split_claims("Yes! Hope that helps."), [])

    def test_bullets(self):
        self.assertEqual(split_claims("- Returns are free\n- Gift cards are final"),
                         ["Returns are free", "Gift cards are final"])

    def test_questions_are_not_claims(self):
        self.assertEqual(split_claims("Do you want a refund? Refunds take a week."),
                         ["Refunds take a week."])


class Verdicts(unittest.TestCase):
    def test_exact_restatement_is_supported(self):
        self.assertEqual(verdicts("Gift cards are not refundable."), [SUPPORTED])

    def test_wrong_number_is_a_contradiction(self):
        self.assertEqual(verdicts("Non-members pay a flat return shipping fee of $9.95."),
                         [CONTRADICTED])

    def test_invented_number_with_no_figure_in_reference_is_unsupported(self):
        self.assertEqual(verdicts("Refunds are issued to the original payment method within 3 days."),
                         [UNSUPPORTED])

    def test_contradiction_outranks_invented_figure(self):
        # Found while writing the README: this used to come out "unsupported"
        # because the invented "30" was checked before the flipped negation.
        self.assertEqual(verdicts("Gift cards can be refunded within 30 days."), [CONTRADICTED])

    def test_dropped_condition_is_partial(self):
        self.assertEqual(verdicts("Return shipping is free for everyone."), [PARTIAL])

    def test_stray_shared_word_does_not_pull_in_a_negation(self):
        # "fee" also appears in the "not Trailhead Club members" sentence; that
        # sentence must not be paired in, or its "not" would flip the verdict.
        report = check(POLICY, "Exchanges for a different size are charged a fee.")
        self.assertEqual(len(report.claims[0].evidence), 1)
        self.assertNotIn("not", report.claims[0].evidence[0])

    def test_dropped_condition_is_partial_not_supported(self):
        self.assertEqual(verdicts("Refunds are available.", "Refunds are available for unopened items."),
                         [PARTIAL])
        self.assertEqual(verdicts("You can return items within 30 days of delivery for a full refund."),
                         [PARTIAL])   # policy says "most items"

    def test_all_where_reference_says_most_is_a_contradiction(self):
        self.assertEqual(verdicts("You can return all items within 30 days of delivery for a full refund."),
                         [CONTRADICTED])

    def test_narrowed_range_is_unsupported(self):
        self.assertEqual(verdicts("Refunds are processed within 5 business days."), [UNSUPPORTED])
        self.assertEqual(verdicts("Refunds are processed within 5-7 business days."), [SUPPORTED])

    def test_other_currency_is_unsupported(self):
        self.assertEqual(verdicts("Gift wrapping costs €4.", "Gift wrapping costs $4."), [UNSUPPORTED])

    def test_different_figure_on_a_loose_match_is_not_a_contradiction(self):
        self.assertEqual(verdicts("Standard shipping costs $5.", "Express shipping costs $10."),
                         [UNSUPPORTED])

    def test_reference_that_contradicts_itself(self):
        report = check("Returns are free. Returns are not free.", "Returns are free.")
        self.assertEqual(report.claims[0].verdict, UNSUPPORTED)
        self.assertIn("both", report.claims[0].reason)

    def test_question_in_reference_is_not_evidence(self):
        self.assertEqual(verdicts("Pickup is free.", "Is pickup free?"), [UNSUPPORTED])

    def test_empty_inputs(self):
        self.assertEqual(check(POLICY, "").overall, "no claims")
        self.assertEqual(check("", "Gift cards are final.").claims[0].verdict, UNSUPPORTED)

    def test_missing_facts_are_reported_in_order(self):
        report = check(POLICY, "Gift cards are not refundable.",
                       ["Gift cards are not refundable", "A receipt is required", "30 days"])
        self.assertEqual(report.missing_facts, ["A receipt is required", "30 days"])

    def test_contradicting_a_required_fact_does_not_count_as_stating_it(self):
        # Used to pass: the negation was ignored when checking for the fact.
        report = check(POLICY, "Gift cards are refundable.", ["Gift cards are not refundable"])
        self.assertEqual(report.missing_facts, ["Gift cards are not refundable"])


class CommandLine(unittest.TestCase):
    def run_cli(self, *args):
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(list(args))
        return code, out.getvalue()

    def test_grounded_answer_exits_zero(self):
        code, out = self.run_cli("-r", str(POLICY_PATH), "-a", "Gift cards are not refundable.")
        self.assertEqual(code, 0)
        self.assertIn("[SUPPORTED", out)

    def test_bad_answer_exits_one_and_json_is_valid(self):
        code, out = self.run_cli("-r", str(POLICY_PATH), "-a", "Gift cards can be refunded.", "--json")
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["claims"][0]["verdict"], CONTRADICTED)

    def test_missing_file_is_a_clean_error(self):
        err = io.StringIO()
        with redirect_stderr(err), self.assertRaises(SystemExit) as stop:
            main(["-r", "no-such-file.txt", "-a", "anything"])
        self.assertEqual(stop.exception.code, 2)
        self.assertIn("no-such-file.txt", err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())


if __name__ == "__main__":
    unittest.main()
