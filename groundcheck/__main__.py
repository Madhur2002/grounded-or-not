"""Command line: python3 -m groundcheck --help"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .checker import GROUNDED, Report, check
from .evaluate import claim_score, load_cases, mismatches, run_case

LABELS = {
    "supported": "SUPPORTED",
    "partial": "PARTIAL",
    "unsupported": "UNSUPPORTED",
    "contradicted": "CONTRADICTED",
}


def format_report(report: Report) -> str:
    lines = [f"Overall: {report.overall}"]
    for c in report.claims:
        lines.append(f"  [{LABELS[c.verdict]:<12}] {c.claim}")
        lines.append(f"  {'':14} score {c.score:.2f}: {c.reason}")
        for sentence in c.evidence:
            lines.append(f"  {'':14} evidence: \"{sentence}\"")
    for fact in report.missing_facts:
        lines.append(f"  [MISSING     ] {fact}")
    return "\n".join(lines)


def run_cases(path: str, as_json: bool) -> int:
    cases = load_cases(path)
    right = total = 0
    limit_right = limit_total = 0
    failed = []
    output = []
    for case in cases:
        report = run_case(case)
        problems = mismatches(case, report)
        r, t = claim_score(case, report)
        if case.get("known_limitation"):
            limit_right, limit_total = limit_right + r, limit_total + t
            status = "KNOWN LIMIT" if problems else "NOW PASSES"
        else:
            right, total = right + r, total + t
            status = "FAIL" if problems else "PASS"
            if problems:
                failed.append(case["name"])
        if as_json:
            output.append({"name": case["name"], "status": status,
                           "problems": problems, "report": report.to_dict()})
            continue
        print(f"=== {status}: {case['name']} ({case['kind']})")
        print(f"Answer: {case['answer']}")
        print(format_report(report))
        for p in problems:
            print(f"  ! {p}")
        if case.get("note"):
            print(f"  note: {case['note']}")
        print()
    if as_json:
        print(json.dumps(output, indent=2))
    else:
        print(f"Labelled cases: {right}/{total} claims right, "
              f"{len([c for c in cases if not c.get('known_limitation')]) - len(failed)} cases pass"
              + (f", FAILED: {', '.join(failed)}" if failed else ""))
        if limit_total:
            print(f"Known-limitation cases: {limit_right}/{limit_total} claims right "
                  "(these document where the checker is wrong)")
    return 1 if failed else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="groundcheck",
        description="Say which claims in an AI answer a reference document supports.")
    parser.add_argument("-r", "--reference", help="path to the reference document")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("-a", "--answer", help="the answer text")
    source.add_argument("--answer-file", help="path to a file holding the answer")
    parser.add_argument("--require", action="append", default=[], metavar="FACT",
                        help="a fact the answer must include (repeatable)")
    parser.add_argument("--cases", metavar="FILE",
                        help="run every labelled case in FILE and compare with its labels")
    parser.add_argument("--json", action="store_true", help="print JSON instead of text")
    args = parser.parse_args(argv)

    if args.cases:
        return run_cases(args.cases, args.json)

    if not args.reference or not (args.answer or args.answer_file):
        parser.error("give --reference and --answer (or --answer-file), or --cases")
    reference = Path(args.reference).read_text(encoding="utf-8")
    answer = args.answer if args.answer is not None else \
        Path(args.answer_file).read_text(encoding="utf-8")

    report = check(reference, answer, args.require)
    print(json.dumps(report.to_dict(), indent=2) if args.json else format_report(report))
    # Exit 0 only for a fully grounded, complete answer, so this can gate CI.
    return 0 if report.overall == GROUNDED and not report.missing_facts else 1


if __name__ == "__main__":
    sys.exit(main())
