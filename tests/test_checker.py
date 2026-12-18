"""Unit tests for the pieces the verdicts depend on."""
import io
import json
import unittest
from contextlib import redirect_stdout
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
        self.assertEqual(bag("5.00").numbers, {"5"})
        self.assertEqual(bag("5-7 days").numbers, {"5", "7"})

    def test_negation_forms(self):
        for text in ("can't", "cannot", "is not", "won't", "never", "non-members"):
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

    def test_empty_inputs(self):
        self.assertEqual(check(POLICY, "").overall, "no claims")
        self.assertEqual(check("", "Gift cards are final.").claims[0].verdict, UNSUPPORTED)

    def test_missing_facts_are_reported_in_order(self):
        report = check(POLICY, "Gift cards are not refundable.",
                       ["Gift cards are not refundable", "A receipt is required", "30 days"])
        self.assertEqual(report.missing_facts, ["A receipt is required", "30 days"])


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


if __name__ == "__main__":
    unittest.main()
