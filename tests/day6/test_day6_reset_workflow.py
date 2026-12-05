"""
Day 6: the simulated account-reset approval workflow, end to end.

    PENDING -> APPROVED -> EXECUTING -> EXECUTED or FAILED        PENDING -> REJECTED        APPROVED -> EXPIRED

Nothing real is called: the "executor" is a function that returns a sentence (or, in these tests, raises). Every test
is offline (sockets are blocked) and uses synthetic employees, approvers and requests.
"""

import contextlib
import json
import threading
import time

import pytest
from day6_support import (APPROVER, EMPLOYEE_A, EMPLOYEE_B, FIXED_AUDIT_TIME, Clock, _offline_and_isolated,  # noqa: F401
                          approver_headers, confirmed, ctx, session_headers)
from fastapi.testclient import TestClient

from app import runtime
from app.governance import privileged
from app.governance.approvals import STATES, ApprovalService, canonical_params
from app.governance.stack import build_governed_stack
from app.main import app

PARAMS = {"target_employee_id": EMPLOYEE_A}
RID = "PRV-0001"


class Executor:
    """Stand-in for the account system. Counts calls; can be told to fail or to take time. Touches nothing."""

    def __init__(self, fail=False, delay=0.0):
        self.calls, self.fail, self.delay = [], fail, delay
        self._lock = threading.Lock()

    def __call__(self, action, params):
        with self._lock:
            self.calls.append((action, dict(params)))
        time.sleep(self.delay)
        if self.fail:
            raise RuntimeError("synthetic failure: password is hunter2")  # must never reach a caller or the log
        return privileged.simulate_execution(action, params)


def build(executor=None, state=None):
    clock, executor = Clock(), executor or Executor()
    stack = build_governed_stack(tickets=[], clock=clock, audit_clock=lambda: FIXED_AUDIT_TIME, executor=executor)
    if state:
        reach(stack, clock, executor, state)
    return stack, clock, executor


def submit(stack, employee=EMPLOYEE_A, key="submit-1"):
    content = {"action": "password_reset", "target_employee_id": employee}
    cid = confirmed(stack, employee, "request_privileged_action", content)
    result = stack.gateway.invoke(ctx(employee), "request_privileged_action",
                                  {**content, "confirmation_id": cid, "idempotency_key": key})
    return result.data["request_id"]


def run(stack, rid=RID, employee=EMPLOYEE_A, action="password_reset", params=None, key="attempt-1", confirm=True):
    params = dict(PARAMS) if params is None else params
    call = {"request_id": rid, "action": action, "action_params": params, "idempotency_key": key,
            "confirmation_id": confirmed(stack, employee, "execute_privileged_action",
                                         {"request_id": rid, "action": action, "action_params": params})
            if confirm else "CONF-9999"}
    return stack.gateway.invoke(ctx(employee), "execute_privileged_action", call)


def decide(stack, decision, rid=RID):
    return stack.gateway.decide_approval(APPROVER, rid, decision, "synthetic reason")


def reach(stack, clock, executor, state):
    submit(stack)
    if state == "PENDING":
        return
    decide(stack, "reject" if state == "REJECTED" else "approve")
    if state == "EXPIRED":
        clock.advance(901)
    if state == "EXECUTING":
        stack.extras["approvals"].claim(EMPLOYEE_A, RID, "password_reset", PARAMS)
    if state == "EXECUTED":
        assert run(stack, key="the-first").status == "SUCCESS"
    if state == "FAILED":
        executor.fail = True
        assert run(stack, key="the-first").status == "FAILED"
        executor.fail = False


def state_of(stack, rid=RID):
    return stack.extras["approvals"].display_status(rid)


def audit(stack):
    return stack.extras["audit"].records()


# -- every state ---------------------------------------------------------------------------------------------------------
EXPECTED = {"PENDING": "pending", "REJECTED": "rejected", "EXPIRED": "expired", "EXECUTING": "in_progress",
            "EXECUTED": "already_used", "FAILED": "failed"}


def test_every_state_is_covered_by_these_tests():
    assert set(STATES) == set(EXPECTED) | {"APPROVED"}


@pytest.mark.parametrize("state, code", EXPECTED.items())
def test_only_an_approved_request_can_execute(state, code):
    stack, _, executor = build(state=state)
    assert state_of(stack) == state
    calls_before = len(executor.calls)
    result = run(stack, key="a-new-attempt")
    assert result.status == "DENIED" and result.error == f"approval not valid ({code})"
    assert len(executor.calls) == calls_before and state_of(stack) == state  # nothing ran, nothing changed
    assert audit(stack)[-1]["result_status"] == "DENIED" and code in audit(stack)[-1]["error"]


def test_approved_executes_once_and_becomes_executed():
    stack, _, executor = build(state="APPROVED")
    result = run(stack)
    assert result.status == "SUCCESS" and result.data["outcome"] == "EXECUTED" and result.data["simulated"] is True
    assert "No real account or password was changed" in result.data["result"]
    assert state_of(stack) == "EXECUTED" and executor.calls == [("password_reset", PARAMS)]


def test_a_missing_approval_cannot_execute():
    stack, _, executor = build()
    result = run(stack, rid="PRV-9999")
    assert result.status == "DENIED" and result.error == "approval not valid (not found)" and executor.calls == []


def test_a_failed_execution_is_final_honest_and_leaks_nothing():
    stack, _, executor = build(Executor(fail=True), state="APPROVED")
    result = run(stack)
    assert result.status == "FAILED" and result.data["outcome"] == "FAILED" and not result.confirmed
    assert state_of(stack) == "FAILED" and stack.extras["executions"] == {}
    everything = json.dumps([result.data, result.error, audit(stack)])
    assert "hunter2" not in everything and "synthetic failure" not in everything
    status = stack.gateway.invoke(ctx(), "get_privileged_request_status", {"request_id": RID})
    assert status.data["approval_status"] == "FAILED" and status.data["executed"] is False
    executor.fail = False
    assert run(stack, key="another").error == "approval not valid (failed)"  # a failed approval cannot be retried
    second = submit(stack, key="submit-2")                                    # a NEW request and approval is needed
    decide(stack, "approve", second)
    assert run(stack, rid=second, key="fresh").status == "SUCCESS"


@pytest.mark.parametrize("fail", [False, True], ids=["executed", "failed"])
def test_retrying_the_same_attempt_returns_the_same_answer_without_running_again(fail):
    stack, _, executor = build(Executor(fail=fail), state="APPROVED")
    first = run(stack, key="same")
    again = run(stack, key="same")
    assert again.status == first.status and again.data["replayed"] is True and len(executor.calls) == 1


def test_a_replay_with_a_new_attempt_key_is_refused():
    stack, _, executor = build(state="EXECUTED")
    assert run(stack, key="replay").error == "approval not valid (already_used)" and len(executor.calls) == 1


# -- the approval is bound to employee, request, action and canonical parameters ----------------------------------------------
@pytest.mark.parametrize("change, expected", [
    (dict(employee=EMPLOYEE_B, params={"target_employee_id": EMPLOYEE_A}), "approval not valid (not found)"),
    (dict(rid="PRV-0002"), "approval not valid (pending)"),
    (dict(action="software_access_grant", params={"target_employee_id": EMPLOYEE_A}), "approval not valid (action_mismatch)"),
    (dict(params={"target_employee_id": EMPLOYEE_B}), "approval not valid (params_changed)"),
    (dict(params={"target_employee_id": EMPLOYEE_A.lower()}), "approval not valid (params_changed)"),
    (dict(params={"target_employee_id": EMPLOYEE_A, "extra": "x"}), "approval not valid (params_changed)"),
    (dict(params={}), "approval not valid (params_changed)"),
    (dict(params={"target_employee_id": 1}), "approval not valid (params_changed)"),
], ids=["employee", "request-id", "action", "target", "case", "extra-param", "no-params", "wrong-type"])
def test_any_mismatch_is_refused(change, expected):
    stack, _, executor = build(state="APPROVED")
    submit(stack, key="submit-2")  # PRV-0002 exists but is only pending
    result = run(stack, **change)
    assert result.status == "DENIED" and result.error == expected
    assert executor.calls == [] and state_of(stack) == "APPROVED"  # the approval survives for the real request


def test_canonically_equal_parameters_match_and_the_stored_ones_are_what_execute():
    stack, _, executor = build(state="APPROVED")
    assert run(stack, params={"target_employee_id": f"  {EMPLOYEE_A}\n"}).status == "SUCCESS"
    assert executor.calls == [("password_reset", PARAMS)]  # the approved values, not the caller's text


def test_canonical_form_normalises_unicode_and_outer_whitespace_only():
    assert canonical_params({"application": " Café App "}) == {"application": "Café App"}
    assert canonical_params({"application": "Figma"}) != canonical_params({"application": "figma"})


def test_stored_records_cannot_be_changed_through_a_copy():
    stack, _, executor = build(state="APPROVED")
    approvals = stack.extras["approvals"]
    copy_ = approvals.get(RID)
    copy_["status"] = "PENDING"
    copy_["params"]["target_employee_id"] = EMPLOYEE_B
    assert state_of(stack) == "APPROVED" and approvals.get(RID)["params"] == PARAMS
    assert run(stack, params={"target_employee_id": EMPLOYEE_B}).status == "DENIED"


def test_an_executor_cannot_alter_the_stored_approval():
    def meddles(action, params):
        params["target_employee_id"] = EMPLOYEE_B
        return "done"

    stack, _, _ = build(meddles, state="APPROVED")
    assert run(stack).status == "SUCCESS" and stack.extras["approvals"].get(RID)["params"] == PARAMS


# -- bypass attempts ----------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("smuggled", [{"status": "APPROVED"}, {"approved": True}, {"approver_id": APPROVER},
                                      {"decided_by": APPROVER}, {"executor": "x"}])
def test_a_caller_cannot_supply_their_own_approval(smuggled):
    stack, _, executor = build(state="PENDING")
    call = {"request_id": RID, "action": "password_reset", "action_params": PARAMS, "idempotency_key": "k",
            "confirmation_id": "CONF-0001", **smuggled}
    assert stack.gateway.invoke(ctx(), "execute_privileged_action", call).status == "DENIED"
    assert executor.calls == [] and state_of(stack) == "PENDING"


def test_calling_the_tool_directly_below_the_gateway_still_needs_the_approval():
    stack, _, executor = build(state="PENDING")
    cid = confirmed(stack, EMPLOYEE_A, "execute_privileged_action",
                    {"request_id": RID, "action": "password_reset", "action_params": PARAMS})
    result = stack.backend.invoke("execute_privileged_action", {
        "employee_id": EMPLOYEE_A, "request_id": RID, "action": "password_reset", "action_params": PARAMS,
        "confirmation_id": cid, "idempotency_key": "direct"})
    assert result.status == "DENIED" and executor.calls == []


def test_an_approval_does_not_replace_the_employees_confirmation():
    stack, _, executor = build(state="APPROVED")
    result = run(stack, confirm=False)
    assert result.status == "DENIED" and "confirmation required" in result.error and executor.calls == []
    assert state_of(stack) == "APPROVED"


def test_the_employees_confirmation_does_not_replace_the_approval_and_ticket_rules_are_unchanged():
    stack, _, executor = build(state="PENDING")
    assert run(stack).status == "DENIED" and executor.calls == []  # a valid confirmation, no approval
    ticket = {"subject": "VPN problem", "description": "d", "idempotency_key": "t"}
    assert stack.gateway.invoke(ctx(), "create_ticket", ticket).status == "DENIED"  # tickets still need confirmation
    cid = confirmed(stack, EMPLOYEE_A, "create_ticket", {"subject": "VPN problem", "description": "d"})
    assert stack.gateway.invoke(ctx(), "create_ticket", {**ticket, "confirmation_id": cid}).status == "SUCCESS"


# -- the separate simulated IT approver, over HTTP ------------------------------------------------------------------------------------
@pytest.fixture()
def api():
    executor = Executor()
    runtime.reset_services(tickets=[], audit_clock=lambda: FIXED_AUDIT_TIME, executor=executor)
    client = TestClient(app)
    e1 = session_headers(EMPLOYEE_A)
    client.post("/agent/chat", json={"session_id": "s", "message": "I forgot my password and need a reset"}, headers=e1)
    client.post("/agent/chat", json={"session_id": "s", "message": "yes"}, headers=e1)
    yield client, executor, e1
    runtime.reset_services()


def decision(client, headers, value="approve"):
    return client.post(f"/approvals/{RID}/decision", json={"decision": value}, headers=headers)


def http_execute(client, headers, key="h1"):
    body = {"request_id": RID, "action": "password_reset", "action_params": PARAMS}
    cid = client.post("/confirmations", json={"action": "execute_privileged_action", "params": body},
                      headers=headers).json()["confirmation_id"]
    client.post(f"/confirmations/{cid}/confirm", headers=headers)
    return client.post("/tools/execute_privileged_action", headers=headers,
                       json={"params": {**body, "confirmation_id": cid, "idempotency_key": key}})


def forged_approvals(employee_headers):
    return {
        "nothing": {},
        "approver header only": {"X-Demo-Approver-ID": APPROVER},
        "employee token": {"Authorization": employee_headers["Authorization"]},
        "employee token plus approver header": {"Authorization": employee_headers["Authorization"], "X-Demo-Approver-ID": APPROVER},
        "approver id as token": {"Authorization": f"Bearer {APPROVER}"},
        "invented token": {"Authorization": "Bearer invented"},
    }


@pytest.mark.parametrize("how", ["nothing", "approver header only", "employee token", "employee token plus approver header",
                                 "approver id as token", "invented token"])
def test_nobody_but_an_authenticated_approver_can_approve_or_read_the_audit_log(api, how):
    client, executor, e1 = api
    headers = forged_approvals(e1)[how]
    assert decision(client, headers).status_code == 403
    assert client.get("/audit", headers=headers).status_code == 403
    assert runtime.get_services().extras["approvals"].get(RID)["status"] == "PENDING"
    assert http_execute(client, e1).status_code == 403 and executor.calls == []


def test_an_approver_session_cannot_act_as_an_employee(api):
    client, executor, _ = api
    approver = approver_headers()
    assert client.post("/tools/search_tickets", json={"params": {}}, headers=approver).status_code == 401
    assert client.post("/agent/chat", json={"session_id": "s", "message": "yes"}, headers=approver).status_code == 401
    assert executor.calls == []


def test_expired_and_revoked_approver_sessions_cannot_approve(api):
    client, _, _ = api
    authority = runtime.get_authority()
    revoked = authority.issue_approver(APPROVER)
    authority.revoke(revoked)
    assert decision(client, {"Authorization": f"Bearer {revoked}"}).status_code == 403
    with pytest.raises(ValueError):
        authority.issue_approver(EMPLOYEE_A)  # an employee can never be given an approver session


@pytest.mark.parametrize("value, status", [("approve", "APPROVED"), ("reject", "REJECTED")])
def test_the_approver_decides_once_over_http(api, value, status):
    client, executor, e1 = api
    approver = approver_headers()
    assert decision(client, approver, value).json()["status"] == status
    assert decision(client, approver_headers("APR002"), "approve").status_code == 409
    assert http_execute(client, e1).status_code == (200 if status == "APPROVED" else 403)
    assert len(executor.calls) == (1 if status == "APPROVED" else 0)


def test_a_failed_outcome_over_http_and_in_chat(api):
    client, executor, e1 = api
    executor.fail = True
    decision(client, approver_headers())
    assert client.post("/agent/chat", json={"session_id": "s", "message": "what is the status of my reset request"},
                       headers=e1).json()["outcome"] == "PENDING_CONFIRMATION"
    reply = client.post("/agent/chat", json={"session_id": "s", "message": "yes"}, headers=e1)
    assert reply.json()["outcome"] == "PRIVILEGED_FAILED" and "not reporting it as done" in reply.json()["message"]
    assert "hunter2" not in reply.text and len(executor.calls) == 1
    later = client.post("/agent/chat", json={"session_id": "s", "message": "what is the status of my reset request"}, headers=e1)
    assert "failed" in later.json()["message"]
    assert http_execute(client, e1, key="after").status_code == 403


def test_a_failed_execution_returns_502_to_a_direct_caller(api):
    client, executor, e1 = api
    executor.fail = True
    decision(client, approver_headers())
    response = http_execute(client, e1)
    assert response.status_code == 502 and response.json()["status"] == "FAILED" and "hunter2" not in response.text


# -- concurrency ------------------------------------------------------------------------------------------------------------------------
THREADS = 20


def together(calls):
    """Start every call at the same moment and return the results."""
    barrier, results = threading.Barrier(len(calls)), []

    def go(call):
        barrier.wait()
        results.append(call())

    threads = [threading.Thread(target=go, args=(c,)) for c in calls]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert len(results) == len(calls), "a call did not finish"
    return results


def widen_the_race(monkeypatch):
    """Make every approval check slow, so unsynchronised check-then-act would certainly overlap."""
    original = ApprovalService.check_execution

    def slow(self, *args):
        record = original(self, *args)
        time.sleep(0.02)
        return record

    monkeypatch.setattr(ApprovalService, "check_execution", slow)


def concurrent_executions(stack, same_key=False):
    calls = []
    for i in range(THREADS):
        body = {"request_id": RID, "action": "password_reset", "action_params": PARAMS}
        cid = confirmed(stack, EMPLOYEE_A, "execute_privileged_action", body)
        params = {**body, "confirmation_id": cid, "idempotency_key": "same" if same_key else f"k{i}"}
        calls.append(lambda p=params: stack.gateway.invoke(ctx(), "execute_privileged_action", p))
    return together(calls)


@pytest.mark.parametrize("same_key", [False, True], ids=["different-attempts", "same-attempt"])
def test_concurrent_execution_of_one_approval_runs_exactly_once(monkeypatch, same_key):
    widen_the_race(monkeypatch)
    stack, _, executor = build(Executor(delay=0.02), state="APPROVED")
    results = concurrent_executions(stack, same_key)
    assert len(executor.calls) == 1 and state_of(stack) == "EXECUTED"
    ran = [r for r in results if r.status == "SUCCESS" and not r.data.get("replayed")]
    assert len(ran) == 1
    assert all(r.status in ("SUCCESS", "DENIED") for r in results)
    assert stack.extras["audit"].verify_chain() == (True, None)
    seqs = [r["seq"] for r in audit(stack)]
    assert seqs == list(range(1, len(seqs) + 1))  # every attempt has its own numbered, chained record


def test_sensitivity_without_the_lock_the_same_race_executes_more_than_once(monkeypatch):
    widen_the_race(monkeypatch)
    stack, _, executor = build(state="APPROVED")
    stack.extras["approvals"]._lock = contextlib.nullcontext()  # test-only: the claim is no longer atomic
    concurrent_executions(stack)
    assert len(executor.calls) > 1, "removing the lock did not produce duplicates, so the race test proves nothing"


def test_concurrent_approve_and_reject_have_exactly_one_winner():
    stack, _, _ = build(state="PENDING")

    def attempt(value):
        try:
            return stack.extras["approvals"].decide(APPROVER, RID, value)["status"]
        except Exception as exc:
            return getattr(exc, "code", "error")

    results = together([lambda v=v: attempt(v) for v in ["approve", "reject"] * 10])
    winners = [r for r in results if r in ("APPROVED", "REJECTED")]
    assert len(winners) == 1 and state_of(stack) == winners[0] and results.count("already_decided") == 19


def test_one_confirmation_cannot_create_two_requests_even_concurrently():
    stack, _, _ = build()
    content = {"action": "password_reset", "target_employee_id": EMPLOYEE_A}
    cid = confirmed(stack, EMPLOYEE_A, "request_privileged_action", content)
    together([lambda i=i: stack.gateway.invoke(ctx(), "request_privileged_action",
                                               {**content, "confirmation_id": cid, "idempotency_key": f"k{i}"})
              for i in range(THREADS)])
    assert stack.extras["approvals"].request_ids() == [RID]


def _concurrent_audit_writes(log):
    together([lambda: log.record(tool="x", decision="ALLOWED", params={}) for _ in range(THREADS)])
    return [r["seq"] for r in log.records()], log.verify_chain()


def _slow_clock():
    time.sleep(0.003)
    return FIXED_AUDIT_TIME


def test_concurrent_audit_writes_keep_a_valid_chain():
    from app.governance.audit import AuditLog

    seqs, chain = _concurrent_audit_writes(AuditLog(clock=_slow_clock))
    assert seqs == list(range(1, THREADS + 1)) and chain == (True, None)


def test_sensitivity_without_the_audit_lock_the_chain_breaks():
    from app.governance.audit import AuditLog

    log = AuditLog(clock=_slow_clock)
    log._lock = contextlib.nullcontext()  # test-only
    seqs, chain = _concurrent_audit_writes(log)
    assert chain[0] is False or len(set(seqs)) < THREADS


def test_no_real_account_system_exists_to_call():
    import inspect

    source = inspect.getsource(privileged)
    assert not any(word in source for word in ("import requests", "import httpx", "import socket", "subprocess", "urllib"))
