"""Run labelled cases through the checker and compare with the labels.

Used by both the CLI (`--cases`) and the tests, so there is one definition
of what "the checker got this case right" means.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import List, Tuple

from .checker import Report, check


def load_cases(path: str | Path) -> List[dict]:
    """Read a cases file and attach the reference text to every case."""
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    default_ref = data.get("reference")
    cases = []
    for case in data["cases"]:
        ref_file = path.parent / case.get("reference", default_ref)
        cases.append({**case, "reference_text": ref_file.read_text(encoding="utf-8")})
    return cases


def run_case(case: dict) -> Report:
    return check(case["reference_text"], case["answer"], case.get("required_facts", []))


def mismatches(case: dict, report: Report) -> List[str]:
    """Every way the report differs from the case's labels (empty = correct)."""
    want = case["expected"]
    problems = []
    if report.overall != want["overall"]:
        problems.append(f"overall: wanted {want['overall']!r}, got {report.overall!r}")
    got_claims = [c.verdict for c in report.claims]
    if len(got_claims) != len(want["claims"]):
        problems.append(f"found {len(got_claims)} claims, labels have {len(want['claims'])}")
    for i, (w, g) in enumerate(zip(want["claims"], got_claims), 1):
        if w != g:
            problems.append(f"claim {i} ({report.claims[i - 1].claim!r}): wanted {w}, got {g}")
    if "missing_facts" in want and report.missing_facts != want["missing_facts"]:
        problems.append(f"missing facts: wanted {want['missing_facts']}, got {report.missing_facts}")
    return problems


def claim_score(case: dict, report: Report) -> Tuple[int, int]:
    """(labelled claims the checker got right, labelled claims)."""
    want = case["expected"]["claims"]
    got = [c.verdict for c in report.claims]
    return sum(w == g for w, g in zip(want, got)), len(want)
