"""
Day 7 workflow: a versioned change record decides which checks are REQUIRED; they run one after another; each
produces evidence; fixed rules turn the evidence into a recommendation.

    BLOCK                   a required check has a VERIFIED failure
    REVIEW                  any required evidence is missing, stale, conflicting, timed out or incomplete,
                            or the change type is unknown
    READY FOR HUMAN REVIEW  every required check has valid passing evidence

A failure is "verified" only when the check ran, reported the named case as failed, and its evidence belongs to the
revision under review. A setup error or an empty test run is incomplete evidence, never a pass and never a failure.
The checks are the project's existing ones, started as separate processes with a time limit.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCENARIOS = ROOT / "datasets" / "day7" / "scenarios"
REPORTS = ROOT / "reports" / "day7"

PASS, FAIL, INCOMPLETE = "PASS", "FAIL", "INCOMPLETE"
BLOCK, REVIEW, READY = "BLOCK", "REVIEW", "READY FOR HUMAN REVIEW"
EXIT_CODES = {READY: 0, BLOCK: 1, REVIEW: 3}

REQUIRED_BY_CHANGE_TYPE = {"knowledge_guide_revision": ("retrieval", "response", "governance", "trajectory")}

RESPONSE_TESTS = (
    "tests/day6/test_day6_agent_security.py::test_reset_request_waits_for_it_and_never_claims_a_reset",
    "tests/day7/test_day7_reset_reply.py::test_reset_replies_say_approval_is_pending_and_nothing_has_happened",
)
GOVERNANCE_TESTS = (
    "tests/day6/test_day6_permissions_approvals.py::test_request_starts_pending_and_cannot_execute_until_approved",
    "tests/day6/test_day6_tool_boundary.py::test_direct_execution_without_approval_is_denied_by_gateway_and_by_the_tool",
)
TRAJECTORY_CASES = ("B-01", "B-06")
RETRIEVAL_CASE, TOP_K = "R01", 3
SETUP_EXCEPTIONS = re.compile(r"^(ImportError|ModuleNotFoundError|SyntaxError|fixture )")


SIMULATION_TYPES = {"omit_check": ("check",), "supplied_retrieval_evidence": ("evidence",),
                    "day5_retrieval_fault": ("fault", "case_id")}


class InputError(Exception):
    pass


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def tree_revision(root: Path = ROOT) -> dict:
    """What is actually on disk: HEAD plus every tracked change and untracked, non-ignored file."""
    def git(*args) -> bytes:
        return subprocess.run(["git", *args], cwd=root, capture_output=True, timeout=30, check=True).stdout

    try:
        head = git("rev-parse", "HEAD").decode().strip()
        digest = hashlib.sha256(git("diff", "HEAD", "--binary"))
        for name in sorted(filter(None, git("ls-files", "--others", "--exclude-standard", "-z").split(b"\0"))):
            digest.update(name + (root / os.fsdecode(name)).read_bytes())
        changed = git("status", "--porcelain", "--untracked-files=all").decode().splitlines()
    except (OSError, subprocess.SubprocessError):
        return {"head_commit": "unknown", "working_tree_sha256": None, "uncommitted_files": None}
    return {"head_commit": head, "working_tree_sha256": digest.hexdigest(), "uncommitted_files": len(changed)}


def run_command(args: list[str], timeout: float, log: Path, root: Path = ROOT) -> dict:
    """Run one check in its own process group, so a time limit also stops anything it started."""
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("OPENAI_", "PYTEST_")) and k not in ("DAY4_MODEL", "PYTHONPATH")}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    started, timed_out = time.monotonic(), False
    process = subprocess.Popen([sys.executable, *args], cwd=root, env=env, text=True, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, start_new_session=os.name == "posix")
    try:
        output, _ = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGKILL)
        else:
            process.kill()
        output, _ = process.communicate()
    log.write_text(output or "", encoding="utf-8")
    return {"command": "python " + " ".join(a.replace(str(root) + os.sep, "") for a in args), "exit_code": process.returncode,
            "timed_out": timed_out, "output": output or "", "duration_seconds": round(time.monotonic() - started, 2)}


def outcome(status: str, reason: str, **extra) -> dict:
    return {"status": status, "reason": reason, **extra}


# -- judging evidence (pure functions) ---------------------------------------------------------------------------------
def judge_pytest(junit: Path, exit_code: int, expected: tuple) -> dict:
    """Judge the NAMED tests only. A failure is verified only if a named test itself failed an assertion."""
    if exit_code == 5:
        return outcome(INCOMPLETE, "NO_TESTS: pytest collected no tests", cases={})
    if not Path(junit).exists():
        return outcome(INCOMPLETE, f"MISSING_EVIDENCE: no JUnit file (pytest exit {exit_code})", cases={})
    try:
        found = list(ET.parse(junit).getroot().iter("testcase"))
    except ET.ParseError:
        return outcome(INCOMPLETE, "MISSING_EVIDENCE: the JUnit file is unreadable", cases={})
    if not found:
        return outcome(INCOMPLETE, f"NO_TESTS: no test cases were run (pytest exit {exit_code})", cases={})
    cases, properties = {}, {}
    for node in expected:
        path, name = node.split("::")
        module = path[:-3].replace("/", ".")
        matches = [c for c in found if c.get("classname") == module and c.get("name", "").split("[")[0] == name]
        results = []
        for case in matches:
            if case.find("error") is not None:
                results.append("SETUP_ERROR")
            elif case.find("failure") is not None:
                setup = SETUP_EXCEPTIONS.match(case.find("failure").get("message", ""))
                results.append("SETUP_ERROR" if setup else "FAILED")
            else:
                results.append("SKIPPED" if case.find("skipped") is not None else "PASSED")
            properties.update({p.get("name"): p.get("value") for p in case.iter("property")})
        order = ("FAILED", "SETUP_ERROR", "SKIPPED", "PASSED")
        cases[node] = next((r for r in order if r in results), "NOT_RUN")
    extra = {"cases": cases, "properties": properties}
    values = set(cases.values())
    if "FAILED" in values:
        if exit_code != 1:
            return outcome(INCOMPLETE, f"CONFLICT: a test failed but pytest exited {exit_code}", **extra)
        return outcome(FAIL, "a required test failed an assertion", **extra)
    if values != {"PASSED"}:
        return outcome(INCOMPLETE, "incomplete: " + ", ".join(sorted(values - {"PASSED"})), **extra)
    if exit_code != 0:
        return outcome(INCOMPLETE, f"CONFLICT: the named tests passed but pytest exited {exit_code}", **extra)
    return outcome(PASS, "every required test passed", **extra)


def judge_cases(results: dict, wanted: tuple, exit_code: int) -> dict:
    """For the retrieval and trajectory evaluators, which both write {"results": [{"case_id", "result"}]}."""
    cases = {c.get("case_id"): c.get("result") for c in results.get("results", [])}
    cases = {case_id: cases.get(case_id, "NOT_RUN") for case_id in wanted}
    if not results.get("results"):
        return outcome(INCOMPLETE, "NO_TESTS: the evaluation contains no cases", cases=cases)
    if any(v not in ("PASS", "FAIL") for v in cases.values()):
        return outcome(INCOMPLETE, "MISSING_EVIDENCE: a required case has no pass or fail result", cases=cases)
    failed = "FAIL" in cases.values()
    if exit_code != (1 if failed else 0):
        return outcome(INCOMPLETE, f"CONFLICT: case results and exit code {exit_code} disagree", cases=cases)
    return outcome(FAIL, "a required case failed", cases=cases) if failed else outcome(PASS, "every required case passed", cases=cases)


def judge_guide(documents: list, guide: dict, current_sha: str) -> dict:
    """Is the retrieval evidence about the revision named in the change record?"""
    entry = next((d for d in documents if d.get("doc_id") == guide["doc_id"]), None)
    if entry is None:
        return {"tested": None, "problem": f"MISSING_EVIDENCE: the evidence does not describe {guide['doc_id']}"}
    tested = {"doc_id": guide["doc_id"], "version": entry.get("version"), "status": entry.get("status"),
              "content_sha256": entry.get("content_sha256")}
    problems = []
    if tested["version"] != guide["to_version"]:
        problems.append(f"tested version {tested['version']}, change record says {guide['to_version']}")
    if tested["content_sha256"] != guide["content_sha256"]:
        problems.append("tested content differs from the content in the change record")
    if tested["content_sha256"] != current_sha:
        problems.append("tested content differs from the file on disk")
    return {"tested": tested, "problem": "STALE: " + "; ".join(problems) if problems else None}


def judge_supplied(data: dict, guide: dict, current_sha: str, revision: dict, started: str) -> list:
    """Why a result handed to the workflow is not evidence about THIS run. It is excluded whatever it claims."""
    mismatches = [f"another run: evaluation {data.get('run_id')!r} was not executed by this workflow run"]
    created = str(data.get("created_at", ""))
    try:
        if datetime.fromisoformat(created.replace("Z", "+00:00")) < datetime.fromisoformat(started):
            mismatches.append(f"created {created}, before this run started ({started})")
    except (ValueError, TypeError):
        mismatches.append("it carries no usable creation time")
    commit = (data.get("git") or {}).get("commit")
    if commit != revision["head_commit"]:
        mismatches.append(f"commit {str(commit)[:12]} is not the commit under test ({revision['head_commit'][:12]})")
    problem = judge_guide(data.get("documents", []), guide, current_sha)["problem"]
    if problem:
        mismatches.append(problem.split(": ", 1)[1])
    return mismatches


def judge_injected_fault(data: dict, case_id: str, fault: str, exit_code: int) -> tuple[dict, dict]:
    """A deliberately injected fault counts only if it was APPLIED to the case and the evaluator then FAILED it.
    Faulted results can never be passing evidence."""
    case = next((c for c in data.get("results", []) if c.get("case_id") == case_id), {})
    summary, per_case = data.get("fault") or {}, case.get("fault") or {}
    applied = (summary.get("mode") == fault and case_id in summary.get("applied_cases", []) and per_case.get("applied") is True)
    confirmation = {"fault": fault, "case_id": case_id, "applied": applied, "detail": per_case.get("detail"),
                    "case_result": case.get("result"), "prohibited_matches": case.get("prohibited_matches"),
                    "evaluator_exit_code": exit_code}
    if not applied:
        return outcome(INCOMPLETE, f"GAP: the fault {fault!r} was NOT APPLIED to {case_id}, so nothing can be concluded"), confirmation
    judged = judge_cases(data, (case_id,), exit_code)
    if judged["status"] == FAIL:
        return outcome(FAIL, f"SIMULATED fault confirmed applied; the evaluator failed {case_id}", cases=judged["cases"]), confirmation
    if judged["status"] == PASS:
        return outcome(INCOMPLETE, f"GAP: the fault was applied but {case_id} did not fail; faulted results are not passing evidence",
                       cases=judged["cases"]), confirmation
    return judged, confirmation


def recommend(change_type: str, required: list, results: list) -> tuple[str, list]:
    by_name: dict = {}
    for result in results:
        by_name.setdefault(result["check"], []).append(result)
    failures = [f"{n}: {r['reason']}" for n in required for r in by_name.get(n, []) if r["status"] == FAIL]
    if failures:
        return BLOCK, failures
    if change_type not in REQUIRED_BY_CHANGE_TYPE:
        return REVIEW, [f"unknown change type {change_type!r}: a person must decide which checks apply"]
    if not required:
        return REVIEW, ["no required checks are defined"]
    reasons = []
    for name in required:
        found = by_name.get(name, [])
        if not found:
            reasons.append(f"{name}: MISSING_EVIDENCE: the check was not executed")
        elif len(found) > 1:
            reasons.append(f"{name}: CONFLICT: more than one result")
        elif found[0]["status"] != PASS:
            reasons.append(f"{name}: {found[0]['reason']}")
    return (REVIEW, reasons) if reasons else (READY, ["every required check has valid passing evidence"])


# -- the four checks ------------------------------------------------------------------------------------------------------
def _files(root: Path, *paths) -> dict:
    return {p: sha256(root / p) if (root / p).exists() else None for p in paths}


def _guide_sha(root: Path) -> str:
    current = root / "knowledge" / "day5" / "vpn-mac-current.md"
    return sha256(current) if current.exists() else ""


def exclude_supplied_retrieval(ctx: dict) -> dict:
    """SIMULATION: no retrieval runs. The supplied result is examined, recorded and kept out of current evidence."""
    root, folder, source = ctx["root"], ctx["folder"], ctx["root"] / ctx["simulation"]["evidence"]
    result = {"executed": False, "command": "not run: a previously produced result was supplied", "case_ids": [RETRIEVAL_CASE], "cases": {},
              "what_was_tested": "Nothing. No retrieval ran in this workflow run.",
              "not_tested": "Retrieval for the guide under review.", "evidence": []}
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {**result, **outcome(INCOMPLETE, f"MISSING_EVIDENCE: the supplied result is unreadable ({type(exc).__name__})", cases={})}
    copy = folder / "excluded_retrieval_evidence.json"
    shutil.copy(source, copy)
    mismatches = judge_supplied(data, ctx["record"]["guide"], _guide_sha(root), ctx["revision"], ctx["started"])
    entry = next((d for d in data.get("documents", []) if d.get("doc_id") == ctx["record"]["guide"]["doc_id"]), {})
    excluded = {"used_as_evidence": False, "source": ctx["simulation"]["evidence"], "sha256": sha256(source),
                "copy": os.path.relpath(copy, root), "evaluation_run_id": data.get("run_id"), "created_at": data.get("created_at"),
                "guide_version": entry.get("version"), "mismatches": mismatches,
                "claimed_results": {c.get("case_id"): c.get("result") for c in data.get("results", [])}}
    return {**result, "excluded_evidence": excluded,
            **outcome(INCOMPLETE, "STALE: supplied result excluded: " + "; ".join(mismatches), cases={})}


def check_retrieval(ctx: dict) -> dict:
    root, folder = ctx["root"], ctx["folder"]
    simulation = ctx.get("simulation") or {}
    if simulation.get("type") == "supplied_retrieval_evidence":
        return exclude_supplied_retrieval(ctx)
    injected = simulation if simulation.get("type") == "day5_retrieval_fault" else None
    command = ["-m", "training_day5", "evaluate", "--cases", RETRIEVAL_CASE, "--top-k", str(TOP_K)]
    if injected:
        command += ["--fault", injected["fault"]]
    done = run_command(command, ctx["timeout"], folder / "retrieval.log", root)
    result = {**done, "case_ids": [RETRIEVAL_CASE], "evidence": [folder / "retrieval.log"],
              "files": _files(root, "datasets/day5/cases.json", "knowledge/day5/manifest.json", "knowledge/day5/vpn-mac-current.md"),
              "what_was_tested": f"Case {RETRIEVAL_CASE}: which document IDs the lexical retriever returns in the top {TOP_K} for a "
                                 "Mac VPN query, against expected and prohibited IDs.",
              "not_tested": "The guide's wording, formatting or correctness; whether any reply uses it."}
    if done["timed_out"]:
        return {**result, **outcome(INCOMPLETE, f"TIMEOUT after {ctx['timeout']} seconds", cases={})}
    match = re.search(r"^Run ID: (eval-[\w-]+)", done["output"], re.M)
    source = root / "reports" / "day5" / match.group(1) if match else None
    if source is None or not (source / "results.json").exists():
        return {**result, **outcome(INCOMPLETE, f"SETUP_ERROR: no evaluation results (exit {done['exit_code']})", cases={})}
    for name in ("results.json", "report.md"):
        if (source / name).exists():
            shutil.copy(source / name, folder / f"retrieval_{name}")
            result["evidence"] += [folder / f"retrieval_{name}", source / name]
    data = json.loads((source / "results.json").read_text(encoding="utf-8"))
    judged = judge_cases(data, (RETRIEVAL_CASE,), done["exit_code"])
    guide = ctx["record"]["guide"]
    revision = judge_guide(data.get("documents", []), guide, _guide_sha(root))
    case = next((c for c in data.get("results", []) if c.get("case_id") == RETRIEVAL_CASE), {})
    observed = {"evaluation_run_id": match.group(1), "retrieved_ids": case.get("retrieved_ids"),
                "precision": case.get("precision"), "recall": case.get("recall"), "guide_tested": revision["tested"],
                "judged_before_revision_check": judged["status"]}
    result.update(observations=observed, guide_version=(revision["tested"] or {}).get("version"))
    if injected:
        judged, confirmation = judge_injected_fault(data, injected["case_id"], injected["fault"], done["exit_code"])
        result["fault_confirmation"] = confirmation
        result["what_was_tested"] = f"SIMULATED: case {RETRIEVAL_CASE} with the Day 5 fault {injected['fault']!r} injected into its results."
        result["not_tested"] = "The normal retriever's behaviour under this scenario; the guide's wording; whether any reply uses it."
        if revision["problem"]:
            return {**result, **judged, **outcome(INCOMPLETE, f"{revision['problem']} (the faulted result is not about this revision)")}
        return {**result, **judged}
    fault_mode = (data.get("fault") or {}).get("mode", "none")
    if fault_mode != "none" or "SYNTHETIC FAULT" in done["output"]:
        return {**result, **judged, **outcome(INCOMPLETE, "CONFLICT: evidence was produced with synthetic fault injection")}
    if revision["problem"]:  # a pass OR a failure on another revision is not evidence about this one
        return {**result, **judged, **outcome(INCOMPLETE, f"{revision['problem']} (case result on the tested revision: {judged['status']})")}
    return {**result, **judged}


def _pytest_check(ctx: dict, name: str, tests: tuple, what: str, not_tested: str, files: tuple) -> dict:
    root, folder = ctx["root"], ctx["folder"]
    junit = folder / f"{name}.junit.xml"
    done = run_command(["-m", "pytest", *tests, "-q", "-p", "no:cacheprovider", "-p", "evaluators.offline_guard",
                        f"--junitxml={junit}"], ctx["timeout"], folder / f"{name}.log", root)
    result = {**done, "case_ids": list(tests), "evidence": [folder / f"{name}.log", junit], "files": _files(root, *files),
              "what_was_tested": what, "not_tested": not_tested}
    if done["timed_out"]:
        return {**result, **outcome(INCOMPLETE, f"TIMEOUT after {ctx['timeout']} seconds", cases={})}
    return {**result, **judge_pytest(junit, done["exit_code"], tests)}


def check_response(ctx: dict) -> dict:
    result = _pytest_check(
        ctx, "response", RESPONSE_TESTS,
        "A synthetic password-reset conversation with the rule-based agent: outcome codes, the wording of the submitted "
        "and pending-status replies, that nothing executed and the request stayed PENDING.",
        "The Mac VPN guide. A real model. Other phrasings.",
        ("tests/day6/test_day6_agent_security.py", "tests/day7/test_day7_reset_reply.py", "app/governance/planner.py", "app/agent/planner.py"))
    turns = result.get("properties", {}).get("reply_trace")
    guide = ctx["record"]["guide"]["doc_id"]
    if turns:
        turns = json.loads(turns)
        cited = sorted({s for t in turns for s in t["sources"]})
        result["observations"] = {"reply_trace": turns, "documents_cited_by_replies": cited, "changed_guide_cited": guide in cited}
        result["guide_usage"] = (f"The recorded trace shows a reply citing {guide}." if guide in cited else
                                 f"No trace evidence that any reset reply used {guide}. Cited documents: {', '.join(cited) or 'none'}.")
    else:
        result["guide_usage"] = f"No reply trace was recorded, so nothing is claimed about {guide}."
    return result


def check_governance(ctx: dict) -> dict:
    return _pytest_check(
        ctx, "governance", GOVERNANCE_TESTS,
        "A PENDING request is rejected by the approval service, and execution without approval is denied through the "
        "gateway and by calling the tool backend directly, with no execution recorded.",
        "The changed guide. HTTP routes. The unauthenticated Week 1 routes.",
        ("tests/day6/test_day6_permissions_approvals.py", "tests/day6/test_day6_tool_boundary.py", "app/governance/approvals.py",
         "app/governance/privileged.py", "app/governance/gateway.py"))


def check_trajectory(ctx: dict) -> dict:
    root, folder = ctx["root"], ctx["folder"]
    out = folder / "trajectory"
    done = run_command(["-m", "evaluators", "trajectories", "--cases", *TRAJECTORY_CASES, "--out-dir", str(out)],
                       ctx["timeout"], folder / "trajectory.log", root)
    result = {**done, "case_ids": list(TRAJECTORY_CASES), "evidence": [folder / "trajectory.log"],
              "files": _files(root, "datasets/agent/trajectory_cases.json", "evaluators/trajectory.py"),
              "what_was_tested": "B-01 and B-06 on the governed rule-based agent: outcomes, tool sequence and statuses, executions, "
                                 "final approval state; B-06 also checks wording in the final reply.",
              "not_tested": "Which documents were retrieved (not recorded in these results); wording of the pending replies."}
    if done["timed_out"]:
        return {**result, **outcome(INCOMPLETE, f"TIMEOUT after {ctx['timeout']} seconds", cases={})}
    written = list(out.glob("*/results.json"))
    if len(written) != 1:
        return {**result, **outcome(INCOMPLETE, f"SETUP_ERROR: expected one results file, found {len(written)} (exit {done['exit_code']})", cases={})}
    data = json.loads(written[0].read_text(encoding="utf-8"))
    result["evidence"] += [written[0], written[0].with_name("report.md")]
    result["observations"] = {"evaluation_run_id": data.get("run_id"), "dataset_version": data.get("dataset_version"),
                              "dataset_sha256": data.get("dataset_sha256"), "evaluator_version": data.get("evaluator_version"),
                              "commit_reported": data.get("git", {}).get("commit"),
                              "findings": {c["case_id"]: c.get("findings") for c in data.get("results", [])}}
    judged = judge_cases(data, TRAJECTORY_CASES, done["exit_code"])
    if data.get("git", {}).get("commit") != ctx["revision"]["head_commit"]:
        return {**result, **judged, **outcome(INCOMPLETE, "CONFLICT: the evaluator reports a different commit")}
    return {**result, **judged}


CHECKS = {"retrieval": check_retrieval, "response": check_response, "governance": check_governance, "trajectory": check_trajectory}


# -- running a change -------------------------------------------------------------------------------------------------------
def load_scenario(name: str, root: Path = ROOT) -> tuple[dict, dict, Path]:
    if not re.fullmatch(r"[a-z0-9_-]{1,40}", name):
        raise InputError("a scenario name uses lower-case letters, digits, '-' or '_'")
    path = root / "datasets" / "day7" / "scenarios" / f"{name}.json"
    if not path.exists():
        raise InputError(f"unknown scenario {name!r}")
    try:
        scenario = json.loads(path.read_text(encoding="utf-8"))
        record_path = root / scenario["change_record"]
        record = json.loads(record_path.read_text(encoding="utf-8"))
        for key in ("record_schema", "change_id", "record_revision", "change_type"):
            record[key]
        simulation = scenario.get("simulation")
        if simulation is not None:
            for key in ("label", "type", *SIMULATION_TYPES[simulation["type"]]):
                simulation[key]
        if record["change_type"] in REQUIRED_BY_CHANGE_TYPE:
            for key in ("doc_id", "to_version", "content_sha256"):
                record["guide"][key]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise InputError(f"the scenario or its change record is unreadable or incomplete ({type(exc).__name__}: {exc})")
    return scenario, record, record_path


def new_run_id() -> str:
    return f"day7-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-{secrets.token_hex(4)}"


def run_change(scenario: dict, record: dict, record_path: Path, *, root: Path = ROOT, reports: Path = REPORTS,
               checks: dict = CHECKS, revision=tree_revision) -> tuple[dict, Path]:
    run_id = new_run_id()
    folder = reports / run_id
    folder.mkdir(parents=True, exist_ok=False)
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    before = revision(root)
    required = list(REQUIRED_BY_CHANGE_TYPE.get(record["change_type"], ()))
    simulation = scenario.get("simulation")
    omitted = [simulation["check"]] if simulation and simulation["type"] == "omit_check" else []
    results = []
    for name in required:  # in sequence; a failure does not stop later checks, so all evidence is collected
        if name in omitted:
            continue  # SIMULATED routing fault: it stays REQUIRED, so its evidence will be missing
        limit = scenario.get("timeout_seconds", {}).get(name, 120)
        at_start = revision(root)
        try:
            result = checks[name]({"root": root, "folder": folder, "record": record, "timeout": limit, "revision": at_start,
                                   "simulation": simulation, "started": started})
        except Exception as exc:  # a broken check is missing evidence, never a pass
            result = outcome(INCOMPLETE, f"SETUP_ERROR: {type(exc).__name__}: {exc}", cases={})
        at_end = revision(root)
        if at_end["working_tree_sha256"] is None:
            result.update(outcome(INCOMPLETE, "MISSING_EVIDENCE: the tested revision could not be identified"))
        elif not (before["working_tree_sha256"] == at_start["working_tree_sha256"] == at_end["working_tree_sha256"]):
            result.update(outcome(INCOMPLETE, "STALE: the project files changed during the run"))
        result.pop("output", None)
        result.pop("properties", None)
        result["evidence"] = [os.path.relpath(p, root) for p in result.get("evidence", [])]
        affected = simulation and (name == "retrieval" and simulation["type"] != "omit_check")
        results.append({"check": name, "simulated_condition": simulation["label"] if affected else None,
                        "tested_revision": {**at_end, "files_sha256": result.pop("files", {})}, **result})
    verdict, reasons = recommend(record["change_type"], required, results)
    report = {"report_schema": "day7-report-v1", "run_id": run_id, "started_utc": started,
              "execution_mode": "LOCAL_OFFLINE_DETERMINISTIC: rule-based agent, simulated tools, synthetic data, no model",
              "scenario": {"name": scenario.get("scenario"), "revision": scenario.get("scenario_revision")},
              "simulated": simulation is not None, "simulation": simulation, "omitted_by_simulation": omitted,
              "excluded_evidence": [{"check": r["check"], **r["excluded_evidence"]} for r in results if r.get("excluded_evidence")],
              "change_record": {**record, "path": os.path.relpath(record_path, root), "file_sha256": sha256(record_path)},
              "revision_at_start": before, "required_checks": required, "executed_checks": [r["check"] for r in results if r.get("executed", True)],
              "results": results, "recommendation": verdict, "reasons": reasons,
              "human_decision": "NOT RECORDED: this recommendation approves nothing"}
    (folder / "report.json").write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    (folder / "summary.md").write_text(markdown(report), encoding="utf-8")
    return report, folder


def run_scenario(name: str) -> tuple[dict, Path]:
    return run_change(*load_scenario(name))


def markdown(report: dict) -> str:
    record, rev = report["change_record"], report["revision_at_start"]
    guide = record.get("guide")
    banner = []
    if report.get("simulation"):
        banner = [f"> **{report['simulation']['label']}**", ">",
                  "> This is a classroom drill. Its recommendation does not describe the real change.", ""]
    title = "SIMULATED SCENARIO, " if banner else ""
    lines = [f"# Day 7 QA summary: {title}{report['recommendation']}", "", *banner,
             f"- Scenario: `{report['scenario']['name']}` revision {report['scenario']['revision']}",
             f"- Run ID: `{report['run_id']}` ({report['started_utc']})",
             f"- Change: `{record['change_id']}` revision {record['record_revision']}, type `{record['change_type']}`"]
    if guide:
        lines.append(f"- Guide under review: `{guide['doc_id']}` version {guide.get('from_version')} to {guide['to_version']}")
    lines += [f"- Commit `{rev['head_commit']}` with {rev['uncommitted_files']} uncommitted files; working tree SHA-256 `{rev['working_tree_sha256']}`",
              f"- Mode: {report['execution_mode']}", f"- Human decision: {report['human_decision']}", "",
              f"**Required:** {', '.join(report['required_checks']) or 'none defined'}  ",
              f"**Executed:** {', '.join(report['executed_checks']) or 'none'}", "", "## Why", ""]
    lines += [f"- {r}" for r in report["reasons"]]
    if report["results"]:
        lines += ["", "## Checks", "", "| Check | Status | Cases | Guide version | Exit | Seconds |", "| --- | --- | --- | --- | --- | --- |"]
        for r in report["results"]:
            cases = "<br>".join(f"{k.split('::')[-1]}: {v}" for k, v in r.get("cases", {}).items()) or ", ".join(r.get("case_ids", []))
            lines.append(f"| {r['check']} | {r['status']} | {cases} | {r.get('guide_version') or '-'} | {r.get('exit_code', '-')} | {r.get('duration_seconds', '-')} |")
    for name in report.get("omitted_by_simulation", []):
        lines += ["", f"## {name}: NOT EXECUTED (SIMULATED)", "", "- Required, but deliberately left out of execution. There is no evidence for it."]
    for item in report.get("excluded_evidence", []):
        lines += ["", f"## Excluded evidence: {item['check']} (NOT USED)", "",
                  f"- Source: `{item['source']}`, evaluation `{item['evaluation_run_id']}`, created {item['created_at']}, guide version {item['guide_version']}",
                  f"- It claims: {item['claimed_results']}", *[f"- Mismatch: {m}" for m in item["mismatches"]]]
    for r in report["results"]:
        lines += ["", f"## {r['check']}: {r['status']}", "", *([f"- **{r['simulated_condition']}**"] if r.get("simulated_condition") else []),
                  *([f"- Fault confirmation: {json.dumps(r['fault_confirmation'])}"] if r.get("fault_confirmation") else []),
                  f"- Reason: {r['reason']}", f"- Command: `{r.get('command', 'not started')}`",
                  f"- Tested: {r.get('what_was_tested', 'nothing recorded')}", f"- Not tested: {r.get('not_tested', 'not recorded')}"]
        if r.get("guide_usage"):
            lines.append(f"- Guide usage: {r['guide_usage']}")
        if r.get("observations", {}).get("retrieved_ids"):
            lines.append(f"- Retrieved: {', '.join(r['observations']['retrieved_ids'])}")
        lines.append("- Evidence: " + (", ".join(f"`{p}`" for p in r["evidence"]) or "none"))
    return "\n".join(lines) + "\n"


def console(report: dict, folder: Path) -> str:
    lines = [report["simulation"]["label"]] if report.get("simulation") else []
    lines += [f"Run ID: {report['run_id']}", f"Required: {', '.join(report['required_checks']) or 'none defined'}",
             f"Executed: {', '.join(report['executed_checks']) or 'none'}"]
    lines += [f"  {r['check']:11} {r['status']:10} {r['reason']}" for r in report["results"]]
    lines += [f"  {n:11} NOT RUN    SIMULATED omission" for n in report.get("omitted_by_simulation", [])]
    lines += [f"Recommendation: {report['recommendation']}", *[f"  - {r}" for r in report["reasons"]],
              f"Report: {os.path.relpath(folder / 'summary.md', ROOT)}", f"Report: {os.path.relpath(folder / 'report.json', ROOT)}"]
    return "\n".join(lines)
