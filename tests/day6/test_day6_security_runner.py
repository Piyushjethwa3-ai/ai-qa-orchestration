"""The consolidated runner must not report success it did not see. Offline; no nested test run."""

import re
import socket

import pytest
from day6_support import ROOT_DIR, _offline_and_isolated  # noqa: F401

from evaluators import security_suite

COVERAGE = security_suite.load_coverage()


def references():
    for entry in COVERAGE["requirements"]:
        yield from entry["positive"] + entry["negative"]
    for gap in COVERAGE["known_gaps"]:
        yield from gap["tests"]


def defined(file: str) -> set:
    return set(re.findall(r"^def (test_\w+)", (ROOT_DIR / "tests" / "day6" / file).read_text(), re.M))


def test_every_referenced_test_exists():
    missing = [r for r in references() if r.split("::")[1] not in defined(r.split("::")[0])]
    assert missing == []


def test_every_area_has_positive_and_negative_tests():
    assert [r["id"] for r in COVERAGE["requirements"]] == [f"SEC-{n:02d}" for n in range(1, 13)]
    for entry in COVERAGE["requirements"]:
        assert entry["positive"] and entry["negative"] and not set(entry["positive"]) & set(entry["negative"]), entry["id"]


def test_every_test_in_the_consolidated_file_is_mapped():
    mapped = {r.split("::")[1] for r in references() if r.startswith("test_day6_security_suite.py")}
    assert mapped == defined("test_day6_security_suite.py")


def fabricated(outcome_for_first: str):
    refs = sorted(set(references()))
    return [(refs[0], outcome_for_first)] + [(r, "passed") for r in refs[1:]]


def test_all_passing_results_cover_every_area():
    report = security_suite.assess(COVERAGE, fabricated("passed"))
    assert all(r["covered"] for r in report["requirements"]) and all(g["reproduced"] for g in report["known_gaps"])


@pytest.mark.parametrize("outcome", ["failed", "error", "skipped", None])
def test_a_failed_skipped_or_missing_test_is_never_counted_as_coverage(outcome):
    results = fabricated(outcome or "passed")
    if outcome is None:
        results = results[1:]
    report = security_suite.assess(COVERAGE, results)
    assert not all(r["covered"] for r in report["requirements"]) or not all(g["reproduced"] for g in report["known_gaps"])


def test_junit_outcomes_are_read_correctly(tmp_path):
    xml = tmp_path / "r.xml"
    xml.write_text('<testsuites><testsuite><testcase classname="tests.day6.test_x" name="test_a[1]"/>'
                   '<testcase classname="tests.day6.test_x" name="test_b"><failure/></testcase>'
                   '<testcase classname="tests.day6.test_x" name="test_c"><skipped/></testcase>'
                   '<testcase classname="tests.day6.test_x" name="test_d"><error/></testcase></testsuite></testsuites>')
    results = security_suite.parse_junit(xml)
    assert results[0] == ("test_x.py::test_a", "passed")
    assert security_suite.count(results) == {"passed": 1, "failed": 1, "error": 1, "skipped": 1}


def test_the_network_is_blocked_inside_these_tests():
    with pytest.raises(RuntimeError, match="Network access is disabled"):
        socket.create_connection(("192.0.2.1", 80), timeout=0.1)
