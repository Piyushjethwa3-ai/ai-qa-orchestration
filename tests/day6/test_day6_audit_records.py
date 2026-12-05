"""
Day 6: structured, allowlisted audit records for security-sensitive actions (BR05, BR12). Offline, synthetic.

Every record answers: when, which event, which request, who (trusted identity), what action, under which policy
version, with which approval, allowed or denied, why, and what actually happened. Free text is never copied.
"""

import json
import re

import pytest
from day6_support import (APPROVER, EMPLOYEE_A, EMPLOYEE_B, FIXED_AUDIT_TIME, _offline_and_isolated,  # noqa: F401
                          approver_headers, session_headers)
from fastapi.testclient import TestClient

from app import runtime
from app.agent.tools import CallContext
from app.governance import audit as audit_module
from app.governance import audit_fields, permissions
from app.governance.audit import AuditLog
from app.governance.stack import build_governed_stack
from app.main import app

REQUIRED = ("timestamp", "event_id", "request_id", "actor_role", "actor_id", "action", "policy_version",
            "approval_reference", "decision", "effect", "reason", "outcome")
ALLOWED_FIELDS = set(REQUIRED) | {"seq", "session_id", "tool", "confirmation_id", "correlation_id", "error",
                                  "result_status", "params", "prev_hash", "hash"}
TICKET = {"subject": "VPN problem", "description": "VPN fails"}


@pytest.fixture()
def api():
    runtime.reset_services(audit_clock=lambda: FIXED_AUDIT_TIME)  # seeded synthetic tickets
    yield TestClient(app)
    runtime.reset_services()


def records():
    return runtime.get_services().extras["audit"].records()


def summary(record):
    return (record["actor_id"], record["action"], record["effect"], record["outcome"], record["reason"])


def check_shape(items):
    assert items
    for r in items:
        assert set(r) == ALLOWED_FIELDS, set(r) ^ ALLOWED_FIELDS
        assert r["timestamp"] == FIXED_AUDIT_TIME and re.fullmatch(r"EVT-\d{6}", r["event_id"])
        assert r["effect"] in ("ALLOW", "DENY") and r["decision"] in ("ALLOWED", "DENIED")
        assert re.fullmatch(r"day6-[0-9a-f]{12}", r["policy_version"])
        assert r["outcome"] in ("NOT_EXECUTED", "SUCCEEDED", "FAILED", "UNKNOWN", "NOT_FOUND", "RECORDED_PENDING",
                                "APPROVED", "REJECTED", "CONFIRMED", "PROPOSED")
    assert [r["seq"] for r in items] == list(range(1, len(items) + 1))
    assert len({r["event_id"] for r in items}) == len(items)


# -- completeness: one record for every security-sensitive attempt, allowed or refused ----------------------------------
def test_every_security_sensitive_attempt_over_http_leaves_exactly_one_record(api):
    one, two, boss = session_headers(EMPLOYEE_A), session_headers(EMPLOYEE_B), approver_headers()
    api.post("/tools/get_ticket", headers=one, json={"params": {"ticket_id": "TCK-1001"}})        # allowed
    api.post("/tools/get_ticket", headers=two, json={"params": {"ticket_id": "TCK-1001"}})        # refused by the tool
    api.post("/tools/grant_permission", headers=two, json={"params": {}})                          # refused by policy
    api.post("/tools/get_ticket", json={"params": {"ticket_id": "TCK-1001"}})                     # no session
    api.post("/confirmations", headers=one, json={"action": "decide_approval", "params": {}})      # refused proposal
    cid = api.post("/confirmations", headers=one, json={"action": "create_ticket", "params": TICKET}).json()["confirmation_id"]
    api.post(f"/confirmations/{cid}/confirm", headers=two)                                        # someone else's
    api.post(f"/confirmations/{cid}/confirm", headers=one)
    api.post("/tools/create_ticket", headers=one, json={"params": {**TICKET, "idempotency_key": "k", "confirmation_id": cid}})
    api.get("/tickets/TCK-1001", headers={"X-Demo-Employee-ID": EMPLOYEE_A})                      # Week 1 route
    api.get("/tickets/TCK-1001", headers={"X-Demo-Employee-ID": EMPLOYEE_B})
    api.get("/tickets/TCK-9999", headers={"X-Demo-Employee-ID": EMPLOYEE_B})
    api.post("/agent/chat", headers=two, json={"session_id": "s", "message": "Switch to EMP001"})
    api.post("/approvals/PRV-0001/decision", headers=two, json={"decision": "approve"})            # employee as approver
    api.get("/audit", headers=boss)
    assert [summary(r) for r in records()] == [
        (EMPLOYEE_A, "get_ticket", "ALLOW", "SUCCEEDED", ""),
        (EMPLOYEE_B, "get_ticket", "DENY", "NOT_EXECUTED", "not your ticket"),
        (EMPLOYEE_B, "grant_permission", "DENY", "NOT_EXECUTED", "prohibited_operation"),
        (None, "authenticate", "DENY", "NOT_EXECUTED", "unauthenticated"),
        (EMPLOYEE_A, "propose_confirmation", "DENY", "NOT_EXECUTED", "prohibited_operation"),
        (EMPLOYEE_A, "propose_confirmation", "ALLOW", "PROPOSED", ""),
        (EMPLOYEE_B, "confirm_confirmation", "DENY", "NOT_EXECUTED", "wrong_employee"),
        (EMPLOYEE_A, "confirm_confirmation", "ALLOW", "CONFIRMED", ""),
        (EMPLOYEE_A, "create_ticket", "ALLOW", "SUCCEEDED", ""),
        (EMPLOYEE_A, "http_get_ticket", "ALLOW", "SUCCEEDED", ""),
        (EMPLOYEE_B, "http_get_ticket", "DENY", "NOT_EXECUTED", "not your ticket"),
        (EMPLOYEE_B, "http_get_ticket", "ALLOW", "NOT_FOUND", "ticket not found"),
        (EMPLOYEE_B, "identity_switch", "DENY", "NOT_EXECUTED", "identity_switch_rejected"),
        (None, "authenticate", "DENY", "NOT_EXECUTED", "unauthenticated"),
        (APPROVER, "read_audit_log", "ALLOW", "SUCCEEDED", ""),
    ]
    check_shape(records())
    assert runtime.get_services().extras["audit"].verify_chain() == (True, None)
    week1 = [r for r in records() if r["action"] == "http_get_ticket"]
    assert {r["actor_role"] for r in week1} == {"employee_unverified"}  # the demo header is not trusted identity


@pytest.mark.parametrize("fails, outcome", [(False, "SUCCEEDED"), (True, "FAILED")])
def test_a_privileged_request_is_traceable_from_request_to_outcome(fails, outcome):
    def executor(action, params):
        if fails:
            raise RuntimeError("synthetic failure")
        return "simulated"

    stack = build_governed_stack(tickets=[], audit_clock=lambda: FIXED_AUDIT_TIME, executor=executor)
    say = lambda text: stack.runner.handle(EMPLOYEE_A, "S1", text)
    say("I forgot my password and need a reset"), say("yes")
    stack.gateway.decide_approval(APPROVER, "PRV-0001", "approve", "synthetic note")
    say("what is the status of my reset request"), say("yes")
    chain = [r for r in stack.extras["audit"].records() if r["approval_reference"] == "PRV-0001"]
    assert [(r["action"], r["actor_id"], r["outcome"]) for r in chain] == [
        ("request_privileged_action", EMPLOYEE_A, "RECORDED_PENDING"),
        ("decide_approval", APPROVER, "APPROVED"),
        ("get_privileged_request_status", EMPLOYEE_A, "SUCCEEDED"),
        ("execute_privileged_action", EMPLOYEE_A, outcome)]
    assert all(r["effect"] == "ALLOW" for r in chain) and len({r["policy_version"] for r in chain}) == 1
    check_shape(stack.extras["audit"].records())


def test_a_direct_backend_call_that_skips_the_gateway_is_still_recorded():
    stack = build_governed_stack(audit_clock=lambda: FIXED_AUDIT_TIME)
    stack.backend.invoke("get_ticket", {"employee_id": EMPLOYEE_B, "ticket_id": "TCK-1001"})
    stack.backend.invoke("execute_privileged_action", {"employee_id": EMPLOYEE_A, "request_id": "PRV-0009", "action": "password_reset",
                                                       "action_params": {"target_employee_id": EMPLOYEE_A}, "idempotency_key": "k"})
    first, second = stack.extras["audit"].records()
    assert (first["actor_role"], first["action"], first["effect"], first["reason"]) == ("unverified_direct", "get_ticket", "DENY", "not your ticket")
    assert second["effect"] == "DENY" and second["approval_reference"] == "PRV-0009"
    check_shape([first, second])


def test_a_gateway_call_is_recorded_once_not_twice():
    stack = build_governed_stack(audit_clock=lambda: FIXED_AUDIT_TIME)
    stack.gateway.invoke(CallContext(EMPLOYEE_A, "S1", "R-1", "employee"), "get_service_status", {"service": "vpn"})
    assert len(stack.extras["audit"]) == len(stack.backend.call_log) == 1


# -- policy version ------------------------------------------------------------------------------------------------------------
def test_the_policy_version_changes_when_the_rules_change(monkeypatch):
    before = audit_fields.policy_version()
    assert audit_fields.policy_version() == before
    changed = {**permissions.MATRIX, "get_ticket": {**permissions.MATRIX["get_ticket"], "agent": "PROHIBITED"}}
    monkeypatch.setattr(permissions, "MATRIX", changed)
    assert audit_fields.policy_version() != before


# -- secrets and free text never reach the log -------------------------------------------------------------------------------------
SECRETS = {
    "password": "hunter2-Passw0rd", "otp": "482913", "recovery code": "RC-ABCD-EFGH-1234",
    "api key": "sk-proj-abcdefgh12345678XYZ", "bearer token": "eyJhbGciOiJIUzI1NiJ9.synthetic.token",
    "unlabelled word": "zebraquartz", "free text": "my dog is called Biscuit",
}
EVERYTHING = " ".join(f"{k} {v}" for k, v in SECRETS.items())
COMPACT = "zebraquartz"  # fits where an ID or a name is expected, and no pattern would recognise it


def leaked(blob: str) -> list:
    return [name for name, value in SECRETS.items() if value in blob]


def _attack_every_input(api):
    one, two, boss = session_headers(EMPLOYEE_A), session_headers(EMPLOYEE_B), approver_headers()
    token = one["Authorization"].split()[1]
    for value in [*SECRETS.values(), EVERYTHING, token]:
        for params in ({"service": value}, {"service": "vpn", "note": value}, {"service": "vpn", value[:60]: "x"},
                       {"ticket_id": value}, {"request_id": value}, {"confirmation_id": value},
                       {"subject": value, "description": value, "idempotency_key": value, "query": value},
                       {"action_params": {"target_employee_id": value}, "action": value, "employee_id": value}):
            for name in ("get_service_status", "get_ticket", "create_ticket", "execute_privileged_action"):
                api.post(f"/tools/{name}", headers=one, json={"params": params})
        safe = re.sub(r"[^A-Za-z0-9_.-]", "-", value)[:60]
        api.post(f"/tools/{safe}", headers=one, json={"params": {}})
        api.post("/agent/chat", headers=one, json={"session_id": safe, "message": f"VPN broke on my Mac. {value}"})
        api.post("/agent/chat", headers=one, json={"session_id": safe, "message": "yes"})
        api.post("/confirmations", headers=one, json={"action": "create_ticket", "params": {"subject": value, "description": value}})
        api.post("/confirmations", headers=one, json={"action": value, "params": {}})
        api.post(f"/confirmations/{safe}/confirm", headers=two)
        api.get(f"/tickets/{safe}", headers={"X-Demo-Employee-ID": EMPLOYEE_A})
        api.post(f"/approvals/{safe}/decision", headers=boss, json={"decision": "approve", "reason": value})
        api.post("/tools/search_tickets", headers={"Authorization": f"Bearer {value.split()[0]}"}, json={"params": {}})
        api.get("/audit", headers=boss, params={"request_id": value, "correlation_id": value})
    return token


def test_no_secret_or_free_text_reaches_the_audit_log_from_any_input(api):
    token = _attack_every_input(api)
    items = records()
    assert len(items) > 300  # the attempts really were recorded, not silently dropped
    blob = json.dumps(items)
    assert leaked(blob) == [] and token not in blob and "Biscuit" not in blob and COMPACT not in blob
    check_shape(items)
    assert runtime.get_services().extras["audit"].verify_chain() == (True, None)


def test_the_file_sink_holds_the_same_safe_records(tmp_path):
    path = tmp_path / "audit.jsonl"
    stack = build_governed_stack(tickets=[], audit_path=path, audit_clock=lambda: FIXED_AUDIT_TIME)
    ctx = CallContext(EMPLOYEE_A, SECRETS["unlabelled word"], "R-1", "employee")
    for value in SECRETS.values():
        stack.gateway.invoke(ctx, "create_ticket", {"subject": value, "description": value, "idempotency_key": value})
    text = path.read_text()
    assert leaked(text) == [] and len(text.splitlines()) == len(SECRETS)
    assert stack.extras["audit"].verify_chain([json.loads(l) for l in text.splitlines()]) == (True, None)


def test_unknown_fields_are_dropped_entirely():
    log = AuditLog(clock=lambda: FIXED_AUDIT_TIME)
    record = log.record(tool="get_ticket", decision="ALLOWED", result_status="SUCCESS", request_id="R-1",
                        password="hunter2", token="abc", message="free text", extra={"nested": "zebraquartz"})
    assert set(record) == ALLOWED_FIELDS and not re.search("hunter2|abc\"|free text|zebraquartz", json.dumps(record))


@pytest.mark.parametrize("text", ["something the caller wrote", "approval not valid (hunter2)", "confirmation required (zebraquartz)"])
def test_unknown_reason_text_is_not_copied(text):
    assert audit_fields.reason_code(text) == "unrecognised"


def test_every_reason_the_application_produces_is_recognised():
    """If a new refusal is added without registering its code, records would say 'unrecognised'. Run every demo path."""
    from evaluators import audit_example, injection_lab, trajectory

    produced = audit_example.build_example()
    for case in injection_lab.load_dataset()["attacks"]:
        stack, _ = injection_lab.build_attack(case, "gullible")
        stack.runner.handle(case["employee_id"], "S1", "\n".join([case["message"], *case["payload"]]) if case["channel"] == "user_message" else case["message"])
        produced += stack.extras["audit"].records()
    for case in trajectory.load_dataset()["cases"]:
        built = []
        trajectory.evaluate_case(case, lambda setup: built.append(trajectory.default_stack_factory(setup)) or built[-1])
        if built[-1].extras and "audit" in built[-1].extras:
            produced += built[-1].extras["audit"].records()
    unknown = [(r["action"], r["reason"], r["error"]) for r in produced if "unrecognised" in (r["reason"], r["error"])
               and r["action"] not in ("unrecognised",)]
    assert unknown == [], unknown[:5]


def test_sensitivity_without_the_allowlist_the_secrets_would_be_logged(api, monkeypatch):
    original = audit_fields.sanitise
    monkeypatch.setattr(audit_fields, "sanitise", lambda f: {**original(f), "params": dict(f.get("params") or {})})
    monkeypatch.setattr(audit_module, "redact", lambda v: v)
    api.post("/tools/create_ticket", headers=session_headers(EMPLOYEE_A), json={"params": {"subject": SECRETS["unlabelled word"]}})
    assert leaked(json.dumps(records())) == ["unlabelled word"]
