"""
Day 8 quality gate: a small adapter that applies a CI policy to the Day 7 runner. It adds no checks of its own.

    python -m orchestrator.ci_gate --scenario baseline --out reports/ci

It runs pytest, then the Day 7 runner for one scenario, and takes the report that THAT invocation announced (the
runner prints "Run ID:" and "Report:" lines). It never picks "the latest file in a folder". The gate PASSES only when
every condition below holds; otherwise it FAILS and names each reason with a kind, so a reviewer can tell missing
evidence from a confirmed defect:

  DEFECT            pytest failed, or a required check failed (recommendation BLOCK)
  MISSING_EVIDENCE  recommendation REVIEW, or the report is missing, stale, for another commit or not fully passing
  GATE_ERROR        the runner or pytest could not do its job, or the exit code and the report disagree

Offline: no model and no network is used, and OPENAI_* variables are removed from every child process.
Exit code: 0 gate passed, 1 gate failed. The Day 7 exit code and the recommendation are recorded in gate-result.json.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from orchestrator import day7

SCHEMA = "day7-report-v1"
GATE_SCHEMA = "day8-gate-v1"
DEFECT, MISSING, ERROR = "DEFECT", "MISSING_EVIDENCE", "GATE_ERROR"
_RUN_ID = re.compile(r"^Run ID: (\S+)\s*$", re.M)
_REPORT = re.compile(r"^Report: (\S*report\.json)\s*$", re.M)
_PYTEST_SUMMARY = re.compile(r"(\d+ (?:passed|failed|skipped|error|errors|deselected|xfailed|xpassed|warnings?)(?:, )?)+ in [\d.]+s")


def finding(kind: str, code: str, message: str) -> dict:
    return {"kind": kind, "code": code, "message": message}


def judge_pytest(exit_code: int | None, tail: str) -> list[dict]:
    if exit_code == 0:
        return []
    if exit_code == 1:
        return [finding(DEFECT, "PYTEST_FAILED", "one or more tests failed")]
    reason = {None: "pytest did not finish", 2: "pytest was interrupted or could not collect tests", 3: "internal pytest error",
              4: "pytest was used wrongly", 5: "no tests were collected"}.get(exit_code, f"unexpected pytest exit code {exit_code}")
    return [finding(ERROR, "PYTEST_ERROR", f"{reason} (this is not a verdict on the code)")]


def judge_report(report: dict | None, *, exit_code: int, run_id: str | None, announced: str | None, before: set,
                 after: set, head: str, started: datetime, root: Path, reports: Path, allow_dirty: bool) -> list[dict]:
    """Every reason the Day 7 evidence does not support a pass. An empty list means it does."""
    if report is None:
        return [finding(MISSING, "REPORT_MISSING", "the runner announced no readable report for this invocation")]
    found = []
    if report.get("report_schema") != SCHEMA:
        found.append(finding(ERROR, "REPORT_SCHEMA", f"report schema is {report.get('report_schema')!r}, expected {SCHEMA!r}"))
    if report.get("run_id") != run_id:
        found.append(finding(MISSING, "REPORT_NOT_FRESH", f"report run ID {report.get('run_id')!r} is not the run ID this invocation printed ({run_id!r})"))
    folder = (root / announced).resolve().parent if announced else None
    if folder is None or folder.parent != reports.resolve() or folder.name != run_id:
        found.append(finding(MISSING, "REPORT_NOT_FRESH", "the announced report is not in a run folder named after this run ID"))
    elif folder.name in before or folder.name not in after:
        found.append(finding(MISSING, "REPORT_NOT_FRESH", "the report folder existed before this invocation: it is an older run"))
    try:
        stamp = datetime.fromisoformat(report["started_utc"])
        if stamp < started - timedelta(seconds=5):
            found.append(finding(MISSING, "REPORT_NOT_FRESH", f"report started {report['started_utc']}, before this invocation began"))
    except (KeyError, ValueError, TypeError):
        found.append(finding(ERROR, "REPORT_SCHEMA", "report has no valid started_utc"))
    revision = report.get("revision_at_start") or {}
    if revision.get("head_commit") != head:
        found.append(finding(MISSING, "REPORT_WRONG_COMMIT", f"report tested commit {str(revision.get('head_commit'))[:12]}, but the commit under test is {head[:12]}"))
    for item in report.get("results", []):
        if (item.get("tested_revision") or {}).get("head_commit") not in (head, None) and item.get("executed", True):
            found.append(finding(MISSING, "REPORT_WRONG_COMMIT", f"check {item.get('check')} tested another commit"))
    if revision.get("uncommitted_files") and not allow_dirty:
        found.append(finding(MISSING, "TREE_NOT_CLEAN", f"{revision['uncommitted_files']} uncommitted file(s) were present, so the report is not about the commit alone"))
    recommendation = report.get("recommendation")
    expected = day7.EXIT_CODES.get(recommendation)
    if expected is None or expected != exit_code:
        found.append(finding(ERROR, "EXIT_CODE_MISMATCH", f"runner exit code {exit_code} does not match report recommendation {recommendation!r}"))
    if report.get("simulated"):
        found.append(finding(MISSING, "SIMULATED_RUN", "this is a classroom simulation, which can never pass the gate"))
    required = report.get("required_checks") or []
    if sorted(required) != sorted(day7.REQUIRED_BY_CHANGE_TYPE["knowledge_guide_revision"]):
        found.append(finding(ERROR, "REQUIRED_LIST", f"required checks are {required}, expected the four Day 7 checks"))
    statuses = {r.get("check"): r.get("status") for r in report.get("results", [])}
    for name in required:
        if name not in (report.get("executed_checks") or []):
            found.append(finding(MISSING, "CHECK_NOT_RUN", f"required check {name} was not executed"))
    failed = sorted(n for n, s in statuses.items() if s == day7.FAIL)
    not_passed = sorted(n for n in required if statuses.get(n) != day7.PASS and n not in failed)
    if recommendation == day7.BLOCK or failed:
        found.append(finding(DEFECT, "RECOMMENDATION_BLOCK", f"confirmed failure of required check(s): {', '.join(failed) or 'see report'}"))
    if recommendation == day7.REVIEW or not_passed:
        reasons = "; ".join(report.get("reasons") or []) or "see report"
        found.append(finding(MISSING, "RECOMMENDATION_REVIEW", f"required evidence missing, stale or conflicting for: {', '.join(not_passed) or 'see report'} ({reasons})"))
    if recommendation == day7.READY and not found:
        return []
    if not found:
        found.append(finding(ERROR, "RECOMMENDATION_UNKNOWN", f"recommendation {recommendation!r} is not READY FOR HUMAN REVIEW"))
    return found


def child_env() -> dict:
    return {k: v for k, v in os.environ.items() if not k.startswith(("OPENAI_", "PYTEST_")) and k != "PYTHONPATH"} | {"PYTHONDONTWRITEBYTECODE": "1"}


def run_logged(args: list[str], log: Path, timeout: float) -> tuple[int | None, str]:
    """Run a command, copy its output to the console and to `log`. None means it timed out."""
    try:
        done = subprocess.run(args, cwd=day7.ROOT, env=child_env(), capture_output=True, text=True, timeout=timeout)
        code, text = done.returncode, done.stdout + done.stderr
    except subprocess.TimeoutExpired as exc:
        code, text = None, (exc.stdout or b"").decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
    log.write_text(text, encoding="utf-8")
    print(text, end="" if text.endswith("\n") else "\n")
    return code, text


def git_head() -> str:
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=day7.ROOT, capture_output=True, text=True, check=True).stdout.strip()


def summary_markdown(result: dict) -> str:
    lines = [f"## Day 8 Quality Gate: {result['gate']}", "",
             f"- Tested commit: `{result['tested_commit']}`"]
    if result.get("pull_request_head"):
        lines.append(f"- Pull request head: `{result['pull_request_head']}` (CI tests the merge commit above)")
    lines += [f"- Scenario: `{result['scenario']}`",
              f"- Day 7 run ID: `{result['run_id'] or 'not available'}`",
              f"- Recommendation: **{result['recommendation'] or 'not available'}**",
              f"- Day 7 exit code: {result['day7_exit_code']}; pytest exit code: {result['pytest_exit_code']}; {result['pytest_summary'] or 'pytest summary not available'}"]
    if result["findings"]:
        lines += ["", "### Why the gate failed", *[f"- **{f['kind']}** `{f['code']}`: {f['message']}" for f in result["findings"]]]
    else:
        lines += ["", "Every condition held. This approves nothing: a person still reviews the change."]
    lines += ["", "Artifacts: `summary.md`, `report.json`, `pytest.txt` (when available)."]
    return "\n".join(lines) + "\n"


def run_gate(scenario: str, out: Path, *, skip_pytest: bool = False, allow_dirty: bool = False, pytest_args=("-q",)) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    started = datetime.now(timezone.utc)
    head = git_head()
    findings, pytest_code, summary = [], None, None
    if skip_pytest:
        findings.append(finding(ERROR, "PYTEST_SKIPPED", "pytest was skipped (local scenario drill only; never used in CI)"))
    else:
        pytest_code, text = run_logged([sys.executable, "-m", "pytest", *pytest_args], out / "pytest.txt", 900)
        match = _PYTEST_SUMMARY.search(text)
        summary = match.group(0) if match else None
        findings += judge_pytest(pytest_code, text)
    before = {p.name for p in day7.REPORTS.glob("*")} if day7.REPORTS.exists() else set()
    started_run = datetime.now(timezone.utc)
    code, text = run_logged([sys.executable, "-m", "orchestrator", "day7", "--scenario", scenario], out / "day7-console.txt", 900)
    after = {p.name for p in day7.REPORTS.glob("*")} if day7.REPORTS.exists() else set()
    run_id = (_RUN_ID.search(text) or [None, None])[1]
    announced = (_REPORT.search(text) or [None, None])[1]
    report = None
    if code is None:
        findings.append(finding(ERROR, "RUNNER_TIMEOUT", "the Day 7 runner did not finish in time"))
    elif code == 2:
        findings.append(finding(ERROR, "RUNNER_INVALID_INPUT", "the Day 7 runner rejected its input and ran nothing"))
    elif announced:
        try:
            report = json.loads((day7.ROOT / announced).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            report = None
    if code not in (None, 2):
        findings += judge_report(report, exit_code=code, run_id=run_id, announced=announced, before=before, after=after, head=head,
                                 started=started_run, root=day7.ROOT, reports=day7.REPORTS, allow_dirty=allow_dirty)
    folder = (day7.ROOT / announced).parent if announced else None
    for name in ("summary.md", "report.json"):
        if folder and (folder / name).exists():
            shutil.copy2(folder / name, out / name)
    result = {"gate_schema": GATE_SCHEMA, "gate": "FAIL" if findings else "PASS", "scenario": scenario, "tested_commit": head,
              "pull_request_head": os.environ.get("GATE_PR_HEAD_SHA") or None, "run_id": run_id,
              "recommendation": (report or {}).get("recommendation"), "day7_exit_code": code, "pytest_exit_code": pytest_code,
              "pytest_summary": summary, "report": announced, "findings": findings}
    (out / "gate-result.json").write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    text_md = summary_markdown(result)
    (out / "gate-summary.md").write_text(text_md, encoding="utf-8")
    target = os.environ.get("GITHUB_STEP_SUMMARY")
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(text_md)
    return result


def console(result: dict) -> str:
    lines = [f"GATE: {result['gate']}  scenario={result['scenario']}  commit={result['tested_commit'][:12]}  run={result['run_id']}  "
             f"recommendation={result['recommendation']}  day7_exit={result['day7_exit_code']}  pytest_exit={result['pytest_exit_code']}  {result['pytest_summary'] or ''}"]
    lines += [f"  {f['kind']} {f['code']}: {f['message']}" for f in result["findings"]]
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m orchestrator.ci_gate", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scenario", default="baseline")
    parser.add_argument("--out", default="reports/ci", help="folder for the gate's own files (must be outside source control or ignored)")
    parser.add_argument("--skip-pytest", action="store_true", help="local scenario drills only: the gate then always fails (PYTEST_SKIPPED)")
    parser.add_argument("--allow-dirty-tree", action="store_true", help="local use only: accept uncommitted files in the tested revision")
    args = parser.parse_args(argv)
    result = run_gate(args.scenario, Path(args.out), skip_pytest=args.skip_pytest, allow_dirty=args.allow_dirty_tree)
    print(console(result))
    return 0 if result["gate"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
