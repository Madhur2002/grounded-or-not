"""Runs every labelled case in cases/*.json against the checker."""
import unittest
from pathlib import Path

from groundcheck.evaluate import confusion, load_cases, metrics, mismatches, run_case

CASES_DIR = Path(__file__).resolve().parent.parent / "cases"
FILES = ("cases.json", "second_set.json")
CASES = {name: load_cases(CASES_DIR / name) for name in FILES}


class LabelledCases(unittest.TestCase):
    def test_core_cases_exist(self):
        kinds = {c["kind"] for c in CASES["cases.json"]}
        for kind in ("core: supported", "core: not supported", "core: in between"):
            self.assertIn(kind, kinds)

    def test_labelled_cases(self):
        for file, cases in CASES.items():
            for case in cases:
                if case.get("known_limitation"):
                    continue
                with self.subTest(file=file, case=case["name"]):
                    problems = mismatches(case, run_case(case))
                    self.assertEqual(problems, [], "\n".join(problems))

    def test_known_limitations_are_still_wrong(self):
        """These cases are labelled with the right answer, which the checker
        does not give yet. If one starts passing, that's good news: drop its
        known_limitation flag so it is guarded like the others."""
        for file, cases in CASES.items():
            for case in cases:
                if not case.get("known_limitation"):
                    continue
                with self.subTest(file=file, case=case["name"]):
                    self.assertNotEqual(mismatches(case, run_case(case)), [],
                                        "now passes: remove known_limitation from this case")

    def test_no_false_approvals(self):
        """The costliest mistake is approving a claim the policy doesn't back,
        so this holds across every case, known limitations included."""
        for file, cases in CASES.items():
            with self.subTest(file=file):
                self.assertEqual(metrics(confusion(cases))["false_approvals"], 0)


if __name__ == "__main__":
    unittest.main()
