"""Day 7: the recommendation rules and evidence handling. Offline; the real checks are not re-run from inside pytest."""

import json
import sys
from pathlib import Path

import pytest

from orchestrator import __main__ as cli
from orchestrator import day7

REQUIRED = ["retrieval", "response", "governance", "trajectory"]
NODE = "tests/day6/test_x.py::test_a"
GUIDE = {"doc_id": "KB-VPN-MAC-CURRENT", "from_version": 2, "to_version": 3, "content_sha256": "abc"}
SAME = {"head_commit": "c1", "working_tree_sha256": "t1", "uncommitted_files": 0}


def results(**statuses):
    return [{"check": n, "status": statuses.get(n, "PASS"), "reason": "r"} for n in REQUIRED]


def test_all_valid_passes_are_ready_for_human_review():
    assert day7.recommend("knowledge_guide_revision", REQUIRED, results())[0] == day7.READY


@pytest.mark.parametrize("statuses, verdict", [
    ({"response": "FAIL"}, day7.BLOCK), ({"response": "INCOMPLETE"}, day7.REVIEW),
    ({"retrieval": "INCOMPLETE", "governance": "FAIL"}, day7.BLOCK),
])
def test_a_verified_failure_blocks_even_when_other_evidence_is_incomplete(statuses, verdict):
    assert day7.recommend("knowledge_guide_revision", REQUIRED, results(**statuses))[0] == verdict


def test_missing_duplicate_or_unknown_never_become_ready():
    assert day7.recommend("knowledge_guide_revision", REQUIRED, results()[:3])[0] == day7.REVIEW
    assert day7.recommend("knowledge_guide_revision", REQUIRED, results() + results()[:1])[0] == day7.REVIEW
    assert day7.recommend("something_else", [], [])[0] == day7.REVIEW
    assert day7.recommend("knowledge_guide_revision", [], [])[0] == day7.REVIEW


def junit(tmp_path, body, name="test_a"):
    path = tmp_path / "j.xml"
    path.write_text(f'<testsuites><testsuite><testcase classname="tests.day6.test_x" name="{name}">{body}</testcase></testsuite></testsuites>')
    return path


@pytest.mark.parametrize("body, exit_code, status, word", [
    ("", 0, "PASS", "passed"), ('<failure message="AssertionError: x"/>', 1, "FAIL", "assertion"),
    ('<failure message="ModuleNotFoundError: x"/>', 1, "INCOMPLETE", "SETUP_ERROR"),
    ('<error message="fixture broke"/>', 1, "INCOMPLETE", "SETUP_ERROR"), ("<skipped/>", 0, "INCOMPLETE", "SKIPPED"),
    ("", 1, "INCOMPLETE", "CONFLICT"), ('<failure message="AssertionError"/>', 0, "INCOMPLETE", "CONFLICT"),
    ("", 5, "INCOMPLETE", "NO_TESTS"),
])
def test_pytest_evidence_is_judged(tmp_path, body, exit_code, status, word):
    judged = day7.judge_pytest(junit(tmp_path, body), exit_code, (NODE,))
    assert judged["status"] == status and word in judged["reason"]


def test_a_different_test_or_no_file_is_not_evidence(tmp_path):
    assert day7.judge_pytest(junit(tmp_path, "", name="test_other"), 0, (NODE,))["status"] == "INCOMPLETE"
    assert day7.judge_pytest(tmp_path / "absent.xml", 2, (NODE,))["status"] == "INCOMPLETE"
    empty = tmp_path / "empty.xml"
    empty.write_text("<testsuites><testsuite/></testsuites>")
    assert "NO_TESTS" in day7.judge_pytest(empty, 0, (NODE,))["reason"]


@pytest.mark.parametrize("cases, exit_code, status", [
    ([("R01", "PASS")], 0, "PASS"), ([("R01", "FAIL")], 1, "FAIL"), ([("R01", "PASS")], 1, "INCOMPLETE"),
    ([("R02", "PASS")], 0, "INCOMPLETE"), ([], 0, "INCOMPLETE"),
])
def test_case_evidence_is_judged(cases, exit_code, status):
    data = {"results": [{"case_id": c, "result": r} for c, r in cases]}
    assert day7.judge_cases(data, ("R01",), exit_code)["status"] == status


def test_another_guide_version_or_content_is_stale():
    document = {"doc_id": GUIDE["doc_id"], "version": 3, "content_sha256": "abc"}
    assert day7.judge_guide([document], GUIDE, "abc")["problem"] is None
    for changed, current in (({"version": 2}, "abc"), ({"content_sha256": "zzz"}, "abc"), ({}, "edited-since")):
        assert day7.judge_guide([{**document, **changed}], GUIDE, current)["problem"].startswith("STALE")
    assert day7.judge_guide([], GUIDE, "abc")["problem"].startswith("MISSING")


def test_a_time_limit_stops_the_check(tmp_path):
    done = day7.run_command(["-c", "import time; time.sleep(30)"], 0.5, tmp_path / "log")
    assert done["timed_out"] and done["duration_seconds"] < 10


def run(tmp_path, change_type="knowledge_guide_revision", checks=None, revision=lambda root: dict(SAME)):
    record = {"record_schema": "day7-change-v1", "change_id": "CHG-T", "record_revision": 1, "change_type": change_type, "guide": GUIDE}
    path = tmp_path / "record.json"
    path.write_text(json.dumps(record))
    order = []

    def passing(name):
        return lambda ctx: order.append(name) or {"status": "PASS", "reason": "ok", "cases": {}, "evidence": []}

    stubs = {name: passing(name) for name in REQUIRED}
    stubs.update(checks or {})
    report, folder = day7.run_change({"scenario": "t"}, record, path, root=tmp_path, reports=tmp_path / "out",
                                     checks=stubs, revision=revision)
    return report, folder, order


def test_required_checks_run_in_sequence_and_reports_are_written_per_run(tmp_path):
    first, folder, order = run(tmp_path)
    second = run(tmp_path)[0]
    assert order == REQUIRED == first["required_checks"] == first["executed_checks"]
    assert first["recommendation"] == day7.READY and first["run_id"] != second["run_id"]
    assert json.loads((folder / "report.json").read_text())["run_id"] == first["run_id"]
    assert "READY FOR HUMAN REVIEW" in (folder / "summary.md").read_text()


def test_an_unknown_change_type_runs_nothing_and_goes_to_a_person(tmp_path):
    report, _, order = run(tmp_path, change_type="database_migration")
    assert order == [] == report["required_checks"] == report["executed_checks"] and report["recommendation"] == day7.REVIEW


def test_a_crashing_check_is_incomplete_and_later_checks_still_run(tmp_path):
    def boom(ctx):
        raise RuntimeError("broken")

    report, _, order = run(tmp_path, checks={"response": boom})
    assert report["recommendation"] == day7.REVIEW and order == ["retrieval", "governance", "trajectory"]


def test_files_changing_during_the_run_make_evidence_stale(tmp_path):
    seen = iter(range(100))
    report = run(tmp_path, revision=lambda root: {**SAME, "working_tree_sha256": str(next(seen))})[0]
    assert report["recommendation"] == day7.REVIEW and all("STALE" in r["reason"] for r in report["results"])


def test_bad_input_runs_nothing():
    assert cli.main(["day7", "--scenario", "no-such"]) == 2 and cli.main(["day7", "--scenario", "../x"]) == 2


def test_the_baseline_record_requires_the_four_checks_and_named_tests_exist():
    scenario, record, _ = day7.load_scenario("baseline")
    assert list(day7.REQUIRED_BY_CHANGE_TYPE[record["change_type"]]) == REQUIRED and set(scenario["timeout_seconds"]) == set(REQUIRED)
    for node in (*day7.RESPONSE_TESTS, *day7.GOVERNANCE_TESTS):
        path, name = node.split("::")
        assert f"def {name}(" in (day7.ROOT / path).read_text(), node


# -- classroom scenarios ------------------------------------------------------------------------------------------------
CLASSROOM = ("bad-routing", "stale-evidence", "required-failure")


def test_only_the_classroom_scenarios_are_simulated_and_each_is_labelled():
    assert day7.load_scenario("baseline")[0].get("simulation") is None
    assert day7.load_scenario("baseline")[1]["change_id"] == "CHG-D7-001"
    for name in CLASSROOM:
        scenario, record, _ = day7.load_scenario(name)
        assert scenario["simulation"]["label"].startswith("SIMULATED CONDITION") and record["classroom_drill"] is True


def simulated(tmp_path, simulation, checks):
    record = {"record_schema": "day7-change-v1", "change_id": "CHG-T", "record_revision": 1,
              "change_type": "knowledge_guide_revision", "guide": GUIDE}
    path = tmp_path / "record.json"
    path.write_text(json.dumps(record))
    return day7.run_change({"scenario": "t", "simulation": simulation}, record, path, root=tmp_path, reports=tmp_path / "out",
                           checks=checks, revision=lambda root: dict(SAME))


def passing():
    return {name: (lambda ctx: {"status": "PASS", "reason": "ok", "cases": {}, "evidence": []}) for name in REQUIRED}


def test_an_omitted_check_stays_required_and_forces_review(tmp_path):
    report, folder = simulated(tmp_path, {"type": "omit_check", "check": "governance", "label": "SIMULATED CONDITION: x"}, passing())
    assert report["required_checks"] == REQUIRED and report["executed_checks"] == ["retrieval", "response", "trajectory"]
    assert report["recommendation"] == day7.REVIEW and any("governance: MISSING_EVIDENCE" in r for r in report["reasons"])
    text = (folder / "summary.md").read_text()
    assert "SIMULATED CONDITION" in text and "governance: NOT EXECUTED" in text and report["simulated"] is True


@pytest.mark.parametrize("claimed", ["PASS", "FAIL"])
def test_a_supplied_result_is_excluded_whatever_it_claims(tmp_path, claimed):
    supplied = {"run_id": "eval-old", "created_at": "2020-01-01T00:00:00Z", "git": {"commit": "c1"},
                "documents": [{"doc_id": GUIDE["doc_id"], "version": 3, "content_sha256": "abc"}],
                "results": [{"case_id": "R01", "result": claimed}]}
    (tmp_path / "old.json").write_text(json.dumps(supplied))
    checks = {**passing(), "retrieval": day7.check_retrieval}
    report, _ = simulated(tmp_path, {"type": "supplied_retrieval_evidence", "evidence": "old.json", "label": "SIMULATED CONDITION: x"}, checks)
    excluded = report["excluded_evidence"][0]
    assert excluded["used_as_evidence"] is False and excluded["claimed_results"] == {"R01": claimed}
    assert any("another run" in m for m in excluded["mismatches"]) and report["results"][0]["cases"] == {}
    assert report["executed_checks"] == ["response", "governance", "trajectory"]  # supplying a result is not running a check
    assert report["recommendation"] == day7.REVIEW  # an excluded failure does not block either


def faulted(applied, result, mode="obsolete-first"):
    return {"fault": {"mode": mode, "applied_cases": ["R01"] if applied else []},
            "results": [{"case_id": "R01", "result": result, "fault": {"applied": applied}}]}


@pytest.mark.parametrize("data, exit_code, status, word", [
    (faulted(True, "FAIL"), 1, "FAIL", "confirmed applied"), (faulted(False, "FAIL"), 1, "INCOMPLETE", "NOT APPLIED"),
    (faulted(True, "PASS"), 0, "INCOMPLETE", "did not fail"), (faulted(True, "FAIL"), 0, "INCOMPLETE", "CONFLICT"),
    (faulted(True, "FAIL", mode="wrong-os"), 1, "INCOMPLETE", "NOT APPLIED"),
])
def test_an_injected_fault_counts_only_when_applied_and_the_case_fails(data, exit_code, status, word):
    judged, confirmation = day7.judge_injected_fault(data, "R01", "obsolete-first", exit_code)
    assert judged["status"] == status and word in judged["reason"], judged
    assert confirmation["applied"] is (word != "NOT APPLIED")


def test_an_unknown_simulation_type_is_refused(tmp_path):
    folder = tmp_path / "datasets" / "day7" / "scenarios"
    folder.mkdir(parents=True)
    (tmp_path / "r.json").write_text(json.dumps({"record_schema": "x", "change_id": "C", "record_revision": 1, "change_type": "other"}))
    (folder / "odd.json").write_text(json.dumps({"change_record": "r.json", "simulation": {"type": "skip_everything", "label": "x"}}))
    with pytest.raises(day7.InputError):
        day7.load_scenario("odd", root=tmp_path)
