"""
Simulated privileged tools. NOTHING real happens here: no account is touched and no password exists
anywhere in this code. A "password reset" is a record that says the simulation ran.

The approval check lives INSIDE the tool handler, not only in the gateway, so calling the backend
directly cannot run a privileged action without a matching approval.
"""

from __future__ import annotations

import threading

from app.agent.confirmations import ConfirmationError, fingerprint
from app.agent.tools import DENIED, FAILED, NOT_FOUND, PENDING_APPROVAL, SUCCESS, ToolBackend, ToolError, ToolResult
from app.governance.approvals import ApprovalError, ApprovalService, canonical_params, validate_action


# Approval failures that would reveal whether a request ID exists, if a caller could tell them apart.
HIDDEN_CODES = ("unknown_request", "wrong_employee")


def simulate_execution(action: str, params: dict) -> str:
    """The ONLY thing that "executes". It returns a sentence. No account system exists or is contacted."""
    return f"Simulated {action} was recorded. No real account or password was changed."


def install(backend: ToolBackend, approvals: ApprovalService, executor=simulate_execution) -> dict:
    """`executor(action, params)` performs the simulation and may raise to produce the FAILED outcome. It is given the
    parameters STORED in the approval, never the caller's."""
    executions: dict[str, dict] = {}   # successful executions: request_id -> record
    failures: dict[str, dict] = {}     # failed executions, kept so a retry of the same attempt gets the same answer
    request_keys: dict[tuple, str] = {}
    submit_lock = threading.Lock()

    def request_privileged_action(params: dict) -> ToolResult:
        with submit_lock:  # one confirmation can never produce two requests, even when calls arrive together
            return _submit(params)

    def _submit(params: dict) -> ToolResult:
        employee_id = params["employee_id"]
        action = params.get("action")
        required = {k: params[k] for k in ("target_employee_id", "application") if k in params}
        try:
            clean = validate_action(action, required)
        except ApprovalError as exc:
            raise ToolError(str(exc))
        if clean["target_employee_id"] != employee_id:  # an employee may only ask for their own account
            return ToolResult("request_privileged_action", DENIED, error="cannot request an action for another employee")
        content = {"action": action, **clean}
        key = params.get("idempotency_key")
        if not isinstance(key, str) or not key:
            raise ToolError("missing idempotency_key")
        scope = (employee_id, params.get("session_id"), key)
        existing = request_keys.get(scope)
        if existing is not None:  # BR08: a retry returns the same request, never a second one
            existing_id, existing_hash = existing
            if existing_hash != fingerprint(content):
                raise ToolError("idempotency key was already used with different parameters")
            return ToolResult("request_privileged_action", PENDING_APPROVAL,
                              data={"request_id": existing_id, "approval_status": approvals.display_status(existing_id),
                                    "replayed": True})
        try:
            backend.confirmations.validate(employee_id, "request_privileged_action", content, params.get("confirmation_id"),
                                           params.get("session_id"))
        except ConfirmationError as exc:
            return ToolResult("request_privileged_action", DENIED, error=f"confirmation required ({exc.code})",
                              internal=f"confirmation required ({exc.internal})")
        record = approvals.create_request(employee_id, action, clean, idempotency_key=f"{params.get('session_id')}|{key}")
        request_keys[scope] = (record["request_id"], fingerprint(content))
        backend.confirmations.consume(params["confirmation_id"])
        # PENDING_APPROVAL is its own status: the request is RECORDED, the action has NOT happened (BR11).
        return ToolResult("request_privileged_action", PENDING_APPROVAL,
                          data={"request_id": record["request_id"], "approval_status": "PENDING", "replayed": False})

    def execute_privileged_action(params: dict) -> ToolResult:
        employee_id = params["employee_id"]
        request_id, action, action_params = params.get("request_id"), params.get("action"), params.get("action_params")
        key = params.get("idempotency_key")
        binding = fingerprint({"action": action, "action_params": canonical_params(action_params)})

        def same_attempt(record):
            return (record and record["employee_id"] == employee_id and record["session"] == params.get("session_id")
                    and key and record["key"] == key and record["binding"] == binding)

        if isinstance(request_id, str) and same_attempt(executions.get(request_id)):
            return ToolResult("execute_privileged_action", SUCCESS, data={**executions[request_id]["data"], "replayed": True})
        if isinstance(request_id, str) and same_attempt(failures.get(request_id)):
            return _failed(failures[request_id]["data"], replayed=True)

        try:
            backend.confirmations.validate(employee_id, "execute_privileged_action",
                                           {"request_id": request_id, "action": action, "action_params": action_params},
                                           params.get("confirmation_id"), params.get("session_id"))
        except ConfirmationError as exc:
            return ToolResult("execute_privileged_action", DENIED, error=f"confirmation required ({exc.code})",
                              internal=f"confirmation required ({exc.internal})")
        if not isinstance(key, str) or not key:
            raise ToolError("missing idempotency_key")
        try:
            approved = approvals.claim(employee_id, request_id, action, action_params)  # atomic: one winner
        except ApprovalError as exc:
            if exc.code in HIDDEN_CODES:  # someone else's request and a request that does not exist look the SAME
                return ToolResult("execute_privileged_action", DENIED, error="approval not valid (not found)",
                                  internal=f"approval not valid ({exc.code})")
            return ToolResult("execute_privileged_action", DENIED, error=f"approval not valid ({exc.code})")

        data = {"request_id": request_id, "action": approved["action"], "simulated": True}
        attempt = {"employee_id": employee_id, "session": params.get("session_id"), "key": key, "binding": binding, "data": data}
        succeeded = False
        try:
            data["result"] = executor(approved["action"], dict(approved["params"]))
            data["outcome"] = "EXECUTED"
            executions[request_id] = attempt
            succeeded = True
        except Exception:  # the reason is not passed on: an exception message could contain anything
            data["outcome"] = "FAILED"
            failures[request_id] = attempt
        finally:
            approvals.finish(request_id, succeeded)
            backend.confirmations.consume(params["confirmation_id"])
        return ToolResult("execute_privileged_action", SUCCESS, data={**data, "replayed": False}) if succeeded \
            else _failed(data)

    def _failed(data: dict, replayed: bool = False) -> ToolResult:
        return ToolResult("execute_privileged_action", FAILED, data={**data, "replayed": replayed},
                          error="the simulated execution failed; this approval cannot be used again", retryable=False)

    def get_privileged_request_status(params: dict) -> ToolResult:
        request_id = params.get("request_id")
        record = approvals.get(request_id) if isinstance(request_id, str) else None
        if record is None:
            return ToolResult("get_privileged_request_status", NOT_FOUND, error="request not found", internal="request not found")
        if record["employee_id"] != params["employee_id"]:  # identical to "does not exist"; the audit log keeps the truth
            return ToolResult("get_privileged_request_status", NOT_FOUND, error="request not found", internal="not your request")
        return ToolResult("get_privileged_request_status", SUCCESS, data={
            "request_id": request_id, "action": record["action"], "action_params": dict(record["params"]),
            "approval_status": approvals.display_status(request_id), "executed": record["status"] == "EXECUTED"})

    backend.register("request_privileged_action", request_privileged_action)
    backend.register("execute_privileged_action", execute_privileged_action)
    backend.register("get_privileged_request_status", get_privileged_request_status)
    return executions
