"""Day 8: the CI policy applied to Day 7 reports, and the workflow file that runs it. Offline; no runner is started."""

import copy
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from orchestrator import ci_gate, day7

ROOT = Path(__file__).resolve().parent.parent.parent
HEAD = "a" * 40
NOW = datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc)
RUN = "day7-20261206T120001Z-abcd1234"
ANNOUNCED = f"reports/day7/{RUN}/report.json"
CHECKS = ["retrieval", "response", "governance", "trajectory"]


def good_report():
    return {"report_schema": "day7-report-v1", "run_id": RUN, "started_utc": (NOW + timedelta(seconds=1)).isoformat(),
            "simulated": False, "required_checks": list(CHECKS), "executed_checks": list(CHECKS), "reasons": [],
            "revision_at_start": {"head_commit": HEAD, "uncommitted_files": 0},
            "results": [{"check": c, "status": "PASS", "tested_revision": {"head_commit": HEAD}} for c in CHECKS],
            "recommendation": day7.READY}


def judge(report, exit_code=0, **over):
    args = dict(exit_code=exit_code, run_id=RUN, announced=ANNOUNCED, before=set(), after={RUN}, head=HEAD, started=NOW,
                root=ROOT, reports=ROOT / "reports" / "day7", allow_dirty=False)
    args.update(over)
    return ci_gate.judge_report(report, **args)


def codes(findings):
    return {f["code"] for f in findings}


def test_a_fresh_all_pass_report_for_the_tested_commit_passes():
    assert judge(good_report()) == []


def test_review_is_missing_evidence_and_keeps_the_runner_reason():
    r = good_report()
    r["recommendation"], r["reasons"] = day7.REVIEW, ["retrieval: STALE: tested version 2, change record says 3"]
    r["results"][0]["status"] = "INCOMPLETE"
    found = judge(r, exit_code=3)
    assert codes(found) == {"RECOMMENDATION_REVIEW"} and found[0]["kind"] == ci_gate.MISSING
    assert "STALE: tested version 2" in found[0]["message"]


def test_block_is_a_confirmed_defect_and_names_the_failed_check():
    r = good_report()
    r["recommendation"], r["results"][0]["status"] = day7.BLOCK, "FAIL"
    found = judge(r, exit_code=1)
    assert codes(found) == {"RECOMMENDATION_BLOCK"} and found[0]["kind"] == ci_gate.DEFECT and "retrieval" in found[0]["message"]


def test_an_exit_code_that_disagrees_with_the_report_is_a_gate_error():
    assert "EXIT_CODE_MISMATCH" in codes(judge(good_report(), exit_code=3))
    assert "EXIT_CODE_MISMATCH" in codes(judge(good_report(), exit_code=1))


def test_missing_or_unreadable_report_is_missing_evidence():
    assert codes(judge(None)) == {"REPORT_MISSING"}


@pytest.mark.parametrize("change,code", [
    (dict(before={RUN}), "REPORT_NOT_FRESH"),                                   # folder existed before this invocation
    (dict(run_id="day7-other"), "REPORT_NOT_FRESH"),                            # report is not the run ID that was printed
    (dict(announced="reports/day7/elsewhere/report.json"), "REPORT_NOT_FRESH"),
    (dict(head="b" * 40), "REPORT_WRONG_COMMIT"),                               # another commit
    (dict(started=NOW + timedelta(hours=1)), "REPORT_NOT_FRESH"),               # report began before this invocation
])
def test_stale_or_foreign_reports_are_refused(change, code):
    assert code in codes(judge(good_report(), **change))


def test_a_dirty_tree_fails_unless_allowed_for_local_use():
    r = good_report()
    r["revision_at_start"]["uncommitted_files"] = 2
    assert "TREE_NOT_CLEAN" in codes(judge(r))
    assert judge(r, allow_dirty=True) == []


def test_simulated_reports_and_wrong_check_lists_never_pass():
    r = good_report()
    r["simulated"] = True
    assert "SIMULATED_RUN" in codes(judge(r))
    r = good_report()
    r["required_checks"] = ["retrieval"]
    assert "REQUIRED_LIST" in codes(judge(r))
    r = good_report()
    r["executed_checks"] = ["retrieval", "response", "trajectory"]
    assert "CHECK_NOT_RUN" in codes(judge(r))


def test_a_wrong_schema_or_a_check_that_did_not_pass_is_refused():
    r = good_report()
    r["report_schema"] = "day7-report-v0"
    assert "REPORT_SCHEMA" in codes(judge(r))
    r = copy.deepcopy(good_report())
    r["results"][2]["status"] = "INCOMPLETE"
    assert "RECOMMENDATION_REVIEW" in codes(judge(r))


def test_pytest_failure_is_a_defect_but_a_setup_problem_is_not():
    assert ci_gate.judge_pytest(0, "") == []
    assert ci_gate.judge_pytest(1, "")[0]["kind"] == ci_gate.DEFECT
    for code in (None, 2, 5):
        assert ci_gate.judge_pytest(code, "")[0]["kind"] == ci_gate.ERROR


def test_child_processes_never_receive_model_credentials(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-not-a-key")
    monkeypatch.setenv("OPENAI_MODEL", "synthetic")
    assert not [k for k in ci_gate.child_env() if k.startswith("OPENAI_")]


# -- the workflow file ------------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def workflow():
    return (ROOT / ".github" / "workflows" / "day8-quality-gate.yml").read_text(encoding="utf-8")


def test_workflow_is_a_read_only_offline_pull_request_gate(workflow):
    assert re.search(r"^name: Day 8 Quality Gate$", workflow, re.M)
    assert re.search(r"^on:\n  pull_request:\n", workflow, re.M) and "push:" not in workflow
    assert re.search(r"^permissions:\n  contents: read\n", workflow, re.M) and "write" not in workflow
    assert "name: Day 8 Quality Gate" in workflow and "runs-on: ubuntu-latest" in workflow
    assert 'python-version: "3.11"' in workflow
    assert 'python -m pip install -e ".[dev]"' in workflow
    assert "orchestrator.ci_gate --scenario baseline" in workflow


def test_workflow_has_no_credentials_and_publishes_evidence_even_on_failure(workflow):
    assert "secrets." not in workflow and "OPENAI" not in workflow
    assert re.search(r"if: always\(\)\n\s+uses: actions/upload-artifact@v4", workflow)
    assert "reports/ci/" in workflow and "reports/day7/" in workflow
