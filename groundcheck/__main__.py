"""Command line: python3 -m groundcheck --help"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .checker import GROUNDED, Report, check
from .evaluate import (confusion, format_confusion, load_cases, metrics,
                       mismatches, run_case)


def format_report(report: Report) -> str:
    lines = [f"Overall: {report.overall}"]
    for c in report.claims:
        lines.append(f"  [{c.verdict.upper():<12}] {c.claim}")
        lines.append(f"  {'':14} score {c.score:.2f}: {c.reason}")
        for sentence in c.evidence:
            lines.append(f"  {'':14} evidence: \"{sentence}\"")
    for fact in report.missing_facts:
        lines.append(f"  [MISSING     ] {fact}")
    return "\n".join(lines)


def format_metrics(m: dict) -> str:
    return (f"{m['correct']}/{m['claims']} claims right ({m['accuracy']:.0%}); "
            f"false approvals {m['false_approvals']}/{m['should_not_approve']}; "
            f"'supported' precision {m['precision']:.0%}, recall {m['recall']:.0%}")


def run_cases(path: str, as_json: bool, quiet: bool) -> int:
    cases = load_cases(path)
    labelled = [c for c in cases if not c.get("known_limitation")]
    failed, results = [], []
    for case in cases:
        report = run_case(case)
        problems = mismatches(case, report)
        if case.get("known_limitation"):
            status = "KNOWN LIMIT" if problems else "NOW PASSES"
        else:
            status = "FAIL" if problems else "PASS"
            if problems:
                failed.append(case["name"])
        results.append({"name": case["name"], "status": status,
                        "problems": problems, "report": report.to_dict()})
        if as_json or (quiet and status == "PASS"):
            continue
        print(f"=== {status}: {case['name']} ({case['kind']})")
        print(f"Answer: {case['answer']}")
        print(format_report(report))
        for p in problems:
            print(f"  ! {p}")
        if case.get("note"):
            print(f"  note: {case['note']}")
        print()

    everything = metrics(confusion(cases))
    if as_json:
        print(json.dumps({"file": path, "cases": results, "metrics": everything}, indent=2))
    else:
        print(f"--- {path}")
        print(f"Cases: {len(labelled) - len(failed)}/{len(labelled)} pass"
              + (f", FAILED: {', '.join(failed)}" if failed else "")
              + f"; {len(cases) - len(labelled)} known limitations")
        print(f"All cases, known limitations included: {format_metrics(everything)}")
        print(format_confusion(confusion(cases)))
        print()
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
    parser.add_argument("--cases", nargs="+", metavar="FILE",
                        help="run every labelled case in each FILE and compare with its labels")
    parser.add_argument("-q", "--quiet", action="store_true",
                        help="with --cases, print only failures, known limits and the totals")
    parser.add_argument("--json", action="store_true", help="print JSON instead of text")
    args = parser.parse_args(argv)

    try:
        if args.cases:
            return max(run_cases(path, args.json, args.quiet) for path in args.cases)

        if not args.reference or not (args.answer or args.answer_file):
            parser.error("give --reference and --answer (or --answer-file), or --cases")
        reference = Path(args.reference).read_text(encoding="utf-8")
        answer = args.answer if args.answer is not None else \
            Path(args.answer_file).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError, ValueError, KeyError) as error:
        parser.exit(2, f"groundcheck: error: {error}\n")

    report = check(reference, answer, args.require)
    print(json.dumps(report.to_dict(), indent=2) if args.json else format_report(report))
    # Exit 0 only for a fully grounded, complete answer, so this can gate CI.
    return 0 if report.overall == GROUNDED and not report.missing_facts else 1


if __name__ == "__main__":
    sys.exit(main())
