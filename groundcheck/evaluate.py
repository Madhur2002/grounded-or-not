"""Run labelled cases through the checker and compare with the labels.

Used by both the CLI (`--cases`) and the tests, so there is one definition
of what "the checker got this case right" means.
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Dict, Iterable, List, Tuple

from .checker import CONTRADICTED, PARTIAL, SUPPORTED, UNSUPPORTED, Report, check

LABELS = (SUPPORTED, PARTIAL, UNSUPPORTED, CONTRADICTED)
SPLIT_ERROR = "split error"


def load_cases(path: str | Path) -> List[dict]:
    """Read a cases file. A case's reference is either inline ("policy") or
    a file named by "reference" (on the case, or once for the whole file)."""
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    cases = []
    for case in data["cases"]:
        if "policy" in case:
            text = case["policy"]
        else:
            text = (path.parent / case.get("reference", data.get("reference"))).read_text(encoding="utf-8")
        cases.append({**case, "reference_text": text})
    return cases


def run_case(case: dict) -> Report:
    return check(case["reference_text"], case["answer"], case.get("required_facts", []))


def mismatches(case: dict, report: Report) -> List[str]:
    """Every way the report differs from the case's labels (empty = correct)."""
    want = case["expected"]
    problems = []
    if "overall" in want and report.overall != want["overall"]:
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


def confusion(cases: Iterable[dict]) -> Counter:
    """(label, verdict) -> count over every labelled claim. If the checker
    split an answer into a different number of claims, each of that case's
    labels counts as a split error rather than guessing an alignment."""
    counts: Counter = Counter()
    for case in cases:
        want = case["expected"]["claims"]
        got = [c.verdict for c in run_case(case).claims]
        if len(got) != len(want):
            counts.update((w, SPLIT_ERROR) for w in want)
        else:
            counts.update(zip(want, got))
    return counts


def metrics(counts: Counter) -> Dict[str, float]:
    """Accuracy, plus how the checker does on the claims that matter most:
    a false approval is a claim that should NOT be approved but was."""
    total = sum(counts.values())
    correct = sum(counts[label, label] for label in LABELS)
    approved = sum(n for (w, g), n in counts.items() if g == SUPPORTED)
    true_approvals = counts[SUPPORTED, SUPPORTED]
    should_approve = sum(n for (w, g), n in counts.items() if w == SUPPORTED)
    false_approvals = approved - true_approvals
    precision = true_approvals / approved if approved else 0.0
    recall = true_approvals / should_approve if should_approve else 0.0
    return {
        "claims": total,
        "correct": correct,
        "accuracy": correct / total if total else 0.0,
        "false_approvals": false_approvals,
        "should_not_approve": total - should_approve,
        "precision": precision,
        "recall": recall,
        "f1": 2 * precision * recall / (precision + recall) if precision + recall else 0.0,
    }


def format_confusion(counts: Counter) -> str:
    columns = (*LABELS, SPLIT_ERROR)
    width = 13
    lines = ["label \\ verdict".ljust(width) + "".join(c.rjust(width) for c in columns)]
    for label in LABELS:
        if any(counts[label, c] for c in columns):
            lines.append(label.ljust(width) + "".join(str(counts[label, c]).rjust(width) for c in columns))
    return "\n".join(lines)


def claim_score(case: dict, report: Report) -> Tuple[int, int]:
    """(labelled claims the checker got right, labelled claims)."""
    want = case["expected"]["claims"]
    got = [c.verdict for c in report.claims]
    return sum(w == g for w, g in zip(want, got)), len(want)
