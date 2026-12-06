"""
    python -m orchestrator day7 --scenario baseline

Exit code: 0 READY FOR HUMAN REVIEW, 1 BLOCK, 3 REVIEW, 2 invalid input (nothing was run).
Offline: no model and no network is used. The recommendation never approves or merges anything.
"""

from __future__ import annotations

import argparse
import sys

from orchestrator import day7


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m orchestrator", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("day7", help="Run the Day 7 checks for a scenario's change record.")
    run.add_argument("--scenario", required=True, help="baseline, bad-routing, stale-evidence or required-failure "
                     "(the last three are labelled classroom simulations)")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0)
    try:
        report, folder = day7.run_scenario(args.scenario)
    except day7.InputError as exc:
        print(f"Invalid input: {exc}", file=sys.stderr)
        return 2
    print(day7.console(report, folder))
    return day7.EXIT_CODES[report["recommendation"]]


if __name__ == "__main__":
    raise SystemExit(main())
