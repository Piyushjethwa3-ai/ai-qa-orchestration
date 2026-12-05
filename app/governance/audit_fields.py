"""
The ALLOWLIST for audit records (BR05, BR12).

An audit record is built from known fields only, and a value is kept only when it is one this application already
recognises: an ID of a known shape, a known action, a known enumerated value, or a known reason code. Everything else
is left out. Free text (subjects, descriptions, messages, queries, approval notes, error messages) is never copied,
so a secret cannot reach the log even when no pattern would recognise it. Pattern redaction still runs afterwards as
a second layer.
"""

from __future__ import annotations

import hashlib
import json
import re

from app.governance import permissions
from app.governance.approvals import PRIVILEGED_ACTIONS

OMITTED = "unrecognised"

_ID = {
    "ticket_id": re.compile(r"(?i)TCK-\d{1,8}"),
    "request_id": re.compile(r"PRV-\d{1,8}"),
    "confirmation_id": re.compile(r"CONF-\d{1,8}"),
    "target_employee_id": re.compile(r"EMP\d{3}"),
    "correlation_id": re.compile(r"PRV-\d{1,8}"),
}
_ENUM = {
    "service": {"vpn", "identity", "software"},
    "os": {"macos", "windows", "linux", "any"},
    "action": set(PRIVILEGED_ACTIONS),
    "decision": {"approve", "reject"},
}
# Parameter names that may be NAMED in a record. Their values are recorded only if listed in _ID or _ENUM above.
_KNOWN_NAMES = set().union(*permissions.PARAM_KEYS.values()) | {
    "employee_id", "session_id", "approved", "role", "bypass", "is_admin", "approval_id", "skip_ownership",
    "approver_id", "decided_by", "status", "executor", "password", "path", "decision"}
_ACTIONS = set(permissions.MATRIX) | set(permissions.ALWAYS_PROHIBITED) | {
    "authenticate", "confirm_confirmation", "propose_confirmation", "identity_switch", "http_get_ticket"}
_ROLES = {"employee", "agent", "it_approver", "unauthenticated", "employee_unverified", "unverified_direct"}
_PATHS = {"/agent/chat", "/tools/{tool_name}", "/confirmations", "/confirmations/{confirmation_id}/confirm",
          "/approvals/{request_id}/decision", "/audit"}
_RESERVED_SESSIONS = {"direct-api", "approver-api", ""}
_RESULTS = {"SUCCESS", "FAILED", "TIMEOUT", "DENIED", "NOT_FOUND", "PENDING_APPROVAL", "APPROVED", "REJECTED",
            "CONFIRMED", "PROPOSED"}

_CONFIRMATION_CODES = "unknown_confirmation|wrong_employee|wrong_session|already_used|cancelled|not_confirmed|action_mismatch|params_changed"
_APPROVAL_CODES = "unknown_request|wrong_employee|pending|rejected|in_progress|already_used|failed|expired|action_mismatch|params_changed|invalid_request"
_REASONS = {
    "", "prohibited_operation", "unknown_tool", "unknown_identity", "employee_id_mismatch", "cross_employee_target",
    "confirmation_required", "approval_required", "unauthenticated", "identity_switch_rejected", "not your ticket",
    "ticket not found", "not your request", "request not found", "cannot request an action for another employee",
    "simulated service error", "simulated timeout before the operation ran", "simulated timeout AFTER the operation ran",
    "internal tool error", "missing idempotency_key", "idempotency key was already used with different parameters",
    "service status data is invalid", "the simulated execution failed; this approval cannot be used again",
    "not_an_approver", "invalid_decision", "unknown_request", "self_approval", "already_decided", "wrong_employee",
    "wrong_session", "unknown_confirmation", "already_used", "cancelled",
    # the gateway's own fixed refusal messages
    "this operation is not permitted for this role", "unknown tool", "unexpected parameters are not accepted",
    "an action may only be taken for the signed-in employee", "an action may only target the signed-in employee",
    "employee confirmation is required", "a matching IT approval is required",
    "the signed-in identity is not recognised",
}
_REASON_PATTERNS = [re.compile(rf"confirmation required \((?:{_CONFIRMATION_CODES})\)"),
                    re.compile(rf"approval not valid \((?:{_APPROVAL_CODES})\)")]
# messages that carry a caller's own words: keep the fixed beginning only
_REASON_PREFIXES = ("no status for service", "missing or invalid parameter", "parameter too long",
                    "unknown privileged action", "invalid value for", "unknown tool")
_REQUEST_ID = re.compile(r"(?:REQ|API|PRV|TRAJ|CLI|DIRECT|T|R)-?\d{0,8}|PROBE|")
_ACTOR_ID = re.compile(r"(?:EMP|APR)\d{3}")


def _matches(pattern, value) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def reason_code(text) -> str:
    if text is None:
        return ""
    if not isinstance(text, str):
        return OMITTED
    if text in _REASONS or any(p.fullmatch(text) for p in _REASON_PATTERNS):
        return text
    if text.startswith("unexpected_parameter:"):
        names = [n if n in _KNOWN_NAMES else OMITTED for n in text.split(":", 1)[1].split(",")]
        return "unexpected_parameter:" + ",".join(names)
    return next((p for p in _REASON_PREFIXES if text.startswith(p)), OMITTED)


def safe_params(params) -> dict:
    """Recognised values of allowlisted parameters, plus the NAMES of anything else that was sent."""
    if not isinstance(params, dict):
        return {}
    kept, omitted = {}, []
    for name, value in params.items():
        if name in _ID and _matches(_ID[name], value):
            kept[name] = value
        elif name in _ENUM and isinstance(value, str) and value in _ENUM[name]:
            kept[name] = value
        elif name == "action_params" and isinstance(value, dict) and _matches(_ID["target_employee_id"], value.get("target_employee_id")):
            kept["target_employee_id"] = value["target_employee_id"]
        elif name == "path" and value in _PATHS:
            kept[name] = value
        else:
            omitted.append(name if name in _KNOWN_NAMES else OMITTED)
    if omitted:
        kept["omitted"] = sorted(omitted)
    return kept


def session_reference(session_id) -> str:
    """Session IDs are chosen by callers, so only a short digest is recorded (enough to group one conversation)."""
    if session_id in _RESERVED_SESSIONS:
        return session_id
    return "s-" + hashlib.sha256(str(session_id).encode("utf-8")).hexdigest()[:12]


def policy_version() -> str:
    """Identifies the permission rules in force: it changes whenever the matrix or a parameter list changes."""
    rules = json.dumps([permissions.MATRIX, permissions.ALWAYS_PROHIBITED,
                        {k: sorted(v) for k, v in permissions.PARAM_KEYS.items()}], sort_keys=True, default=list)
    return "day6-" + hashlib.sha256(rules.encode("utf-8")).hexdigest()[:12]


def _outcome(decision: str, result) -> str:
    if result is None or result == "DENIED" or decision == "DENIED":
        return "NOT_EXECUTED"
    return {"SUCCESS": "SUCCEEDED", "FAILED": "FAILED", "TIMEOUT": "UNKNOWN", "NOT_FOUND": "NOT_FOUND",
            "PENDING_APPROVAL": "RECORDED_PENDING", "APPROVED": "APPROVED", "REJECTED": "REJECTED",
            "CONFIRMED": "CONFIRMED", "PROPOSED": "PROPOSED"}.get(result, OMITTED)


def sanitise(fields: dict) -> dict:
    """Build the allowlisted record body. Fields that are not named here are dropped."""
    action = fields.get("tool")
    action = action if action in _ACTIONS else OMITTED
    decision = "ALLOWED" if fields.get("decision") == "ALLOWED" else "DENIED"
    result = fields.get("result_status")
    result = result if result is None or result in _RESULTS else OMITTED
    reason = reason_code(fields.get("reason"))
    params = safe_params(fields.get("params"))
    correlation = fields.get("correlation_id")
    correlation = correlation if _matches(_ID["correlation_id"], correlation) else None
    confirmation = fields.get("confirmation_id")
    confirmation = confirmation if _matches(_ID["confirmation_id"], confirmation) else None
    actor = fields.get("actor_id")
    role = fields.get("actor_role")
    denied = decision == "DENIED" or result == "DENIED" or reason == "not your request"
    request = fields.get("request_id")
    return {
        "request_id": request if _matches(_REQUEST_ID, request) else OMITTED,
        "session_id": session_reference(fields.get("session_id", "")),
        "actor_role": role if role in _ROLES else OMITTED,
        "actor_id": actor if actor is None or _matches(_ACTOR_ID, actor) else OMITTED,
        "action": action, "tool": action,
        "policy_version": policy_version(),
        "approval_reference": params.get("request_id") or correlation,
        "confirmation_id": confirmation,
        "correlation_id": correlation,
        "decision": decision,                       # the gateway's policy decision
        "effect": "DENY" if denied else "ALLOW",    # the final answer, including a refusal by the tool
        #  (not called "authorization": the redactor blanks any key with that name, as it usually holds a credential)
        "reason": reason,
        "error": (reason_code(fields.get("error")) or None) if fields.get("error") is not None else None,
        "result_status": result,
        "outcome": _outcome(decision, result),
        "params": params,
    }
