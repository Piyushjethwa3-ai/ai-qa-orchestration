"""
The consolidated Day 6 security suite: runs it offline and reports results by security area.

    python -m evaluators security-suite            # every test in tests/day6
    python -m evaluators security-suite --full     # then the complete offline regression too

pytest runs in a child process with model variables removed and network connections blocked
(evaluators/offline_guard.py). Counts come from pytest's JUnit file, written to a temporary folder.
The result is a failure if any test fails or errors, or if any security area lacks a passing positive AND a
passing negative test, or if a test named in the coverage file was skipped or did not run.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from evaluators.offline_guard import MODEL_VARIABLES

ROOT = Path(__file__).resolve().parent.parent
COVERAGE = ROOT / "datasets" / "day6" / "security_coverage.json"
FOCUSED = "tests/day6"
OUTCOMES = ("passed", "failed", "error", "skipped")


def load_coverage(path: Path = COVERAGE) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def parse_junit(path: Path) -> list[tuple[str, str]]:
    """[(reference, outcome)] where reference is 'file.py::test_function' (parameters removed)."""
    results = []
    for case in ET.parse(path).getroot().iter("testcase"):
        tags = {child.tag for child in case}
        outcome = "failed" if "failure" in tags else "error" if "error" in tags else "skipped" if "skipped" in tags else "passed"
        module = case.get("classname", "").split(".")[-1]
        results.append((f"{module}.py::{case.get('name', '').split('[')[0]}", outcome))
    return results


def count(results) -> dict:
    return {o: sum(outcome == o for _, outcome in results) for o in OUTCOMES}


def assess(coverage: dict, results) -> dict:
    by_ref: dict[str, list] = {}
    for ref, outcome in results:
        by_ref.setdefault(ref, []).append(outcome)

    def tally(refs):
        outcomes = [o for ref in refs for o in by_ref.get(ref, [])]
        return {**count([("", o) for o in outcomes]), "not_run": [r for r in refs if r not in by_ref]}

    def clean(t):
        return t["passed"] > 0 and not (t["failed"] or t["error"] or t["skipped"] or t["not_run"])

    requirements = []
    for req in coverage["requirements"]:
        pos, neg = tally(req["positive"]), tally(req["negative"])
        requirements.append({**req, "positive_result": pos, "negative_result": neg, "covered": clean(pos) and clean(neg)})
    gaps = [{**gap, "reproduced": clean(tally(gap["tests"]))} for gap in coverage["known_gaps"]]
    return {"requirements": requirements, "known_gaps": gaps}


def run_pytest(targets: list[str], junit: Path) -> int:
    env = {k: v for k, v in os.environ.items() if k not in MODEL_VARIABLES}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    command = [sys.executable, "-m", "pytest", *targets, "-q", "-p", "no:cacheprovider", "-p", "evaluators.offline_guard",
               f"--junitxml={junit}"]
    return subprocess.run(command, cwd=ROOT, env=env).returncode


def _line(title: str, counts: dict, code: int) -> str:
    return (f"{title}: {counts['passed']} passed, {counts['failed']} failed, {counts['error']} errors, "
            f"{counts['skipped']} skipped (pytest exit code {code})")


def render(report: dict) -> str:
    lines = ["", "Requirement coverage (test cases: positive / negative)", ""]
    for r in report["requirements"]:
        pos, neg = r["positive_result"], r["negative_result"]
        lines.append(f"  {r['id']}  {'COVERED    ' if r['covered'] else 'NOT COVERED'}  {pos['passed']:>3} / {neg['passed']:>3}  "
                     f"{r['title']} ({', '.join(r['business_rules'])})")
        for result in (pos, neg):
            problems = {k: result[k] for k in ("failed", "error", "skipped", "not_run") if result[k]}
            if problems:
                lines.append(f"           {problems}")
    lines += ["", "Known gaps (each has a test that passes WHILE the weakness exists)", ""]
    lines += [f"  {g['id']}  {'reproduced ' if g['reproduced'] else 'CHECK      '}  {g['description']}" for g in report["known_gaps"]]
    lines += ["", "Not tested", ""] + [f"  - {item}" for item in report["not_tested"]]
    return "\n".join(lines)


def run(full: bool = False) -> int:
    coverage = load_coverage()
    with tempfile.TemporaryDirectory() as folder:
        junit = Path(folder) / "day6.xml"
        code = run_pytest([FOCUSED], junit)
        if not junit.exists():
            print("pytest produced no results", file=sys.stderr)
            return 1
        focused = parse_junit(junit)
        report = {**assess(coverage, focused), "not_tested": coverage["not_tested"]}
        summaries = [_line("Focused Day 6 suite", count(focused), code)]
        ok = code == 0 and all(r["covered"] for r in report["requirements"]) and all(g["reproduced"] for g in report["known_gaps"])
        if full:
            junit = Path(folder) / "full.xml"
            code = run_pytest([], junit)  # the project's configured test paths: everything
            if not junit.exists():
                print("pytest produced no results", file=sys.stderr)
                return 1
            summaries.append(_line("Complete offline regression", count(parse_junit(junit)), code))
            ok = ok and code == 0
    print(render(report))
    print("\n" + "\n".join(summaries))
    print("Result:", "PASS" if ok else "FAIL")
    return 0 if ok else 1
