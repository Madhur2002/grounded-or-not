"""Runs every labelled case in cases/cases.json against the checker."""
import unittest
from pathlib import Path

from groundcheck.evaluate import load_cases, mismatches, run_case

CASES = load_cases(Path(__file__).resolve().parent.parent / "cases" / "cases.json")


class LabelledCases(unittest.TestCase):
    def test_core_cases_exist(self):
        kinds = {c["kind"] for c in CASES}
        for kind in ("core: supported", "core: not supported", "core: in between"):
            self.assertIn(kind, kinds)

    def test_labelled_cases(self):
        for case in CASES:
            if case.get("known_limitation"):
                continue
            with self.subTest(case=case["name"]):
                problems = mismatches(case, run_case(case))
                self.assertEqual(problems, [], "\n".join(problems))

    def test_known_limitations_are_still_wrong(self):
        """These cases are labelled with the right answer, which the checker
        does not give yet. If one starts passing, that's good news: drop its
        known_limitation flag so it is guarded like the others."""
        for case in CASES:
            if not case.get("known_limitation"):
                continue
            with self.subTest(case=case["name"]):
                self.assertNotEqual(mismatches(case, run_case(case)), [],
                                    "now passes: remove known_limitation from this case")


if __name__ == "__main__":
    unittest.main()
