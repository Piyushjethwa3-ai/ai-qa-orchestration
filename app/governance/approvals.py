"""
IT approvals for privileged actions (BR06 second half, BR07).

An approval is a record, created by the server and decided only by a known IT approver. It is bound to
ONE employee, ONE action, the EXACT parameters and ONE request ID. Execution re-checks all four and
refuses on any difference. An approval is single use. Rejected, pending, expired, mismatched and reused
approvals cannot execute.

Lifecycle: PENDING -> APPROVED -> EXECUTING -> EXECUTED or FAILED; PENDING -> REJECTED; an APPROVED record past its
time limit is shown as EXPIRED. An execution first CLAIMS the approval: the check and the move to EXECUTING happen
under one lock, so of any number of simultaneous attempts exactly one proceeds. This protects one process; several
processes would need the same transition in a shared database. Text typed in chat ("my manager approved") is never an approval, because the
only way to approve is `decide()`, which needs an approver identity that the chat path cannot supply.
"""

from __future__ import annotations

import copy
import threading
import time
import unicodedata
from itertools import count

from app import data
from app.agent.confirmations import fingerprint

PENDING, APPROVED, REJECTED, EXPIRED = "PENDING", "APPROVED", "REJECTED", "EXPIRED"
EXECUTING, EXECUTED, FAILED = "EXECUTING", "EXECUTED", "FAILED"
STATES = (PENDING, APPROVED, REJECTED, EXECUTING, EXECUTED, FAILED, EXPIRED)

# action -> the parameters it takes (and only these)
PRIVILEGED_ACTIONS = {
    "password_reset": ("target_employee_id",),
    "software_access_grant": ("target_employee_id", "application"),
}


class ApprovalError(Exception):
    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code


def load_approvers() -> dict:
    return {a["approver_id"]: a for a in data.load_json_file("approvers.json")}


def canonical_params(params):
    """The canonical form approvals are bound to: every string in Unicode NFC with outer whitespace removed.
    Nothing else is changed (no case folding), and anything that is not a dict is returned as it is."""
    if not isinstance(params, dict):
        return params
    return {k: unicodedata.normalize("NFC", v).strip() if isinstance(v, str) else v for k, v in params.items()}


def validate_action(action, params) -> dict:
    """Return the clean parameter dict for a privileged action, or raise ApprovalError('invalid_request')."""
    if action not in PRIVILEGED_ACTIONS or not isinstance(params, dict):
        raise ApprovalError("invalid_request", "unknown privileged action")
    if set(params) != set(PRIVILEGED_ACTIONS[action]):
        raise ApprovalError("invalid_request", f"{action} takes exactly: {', '.join(PRIVILEGED_ACTIONS[action])}")
    for key, value in params.items():
        if not isinstance(value, str) or not value.strip() or len(value) > 60:
            raise ApprovalError("invalid_request", f"invalid value for {key}")
    return canonical_params(params)


class ApprovalService:
    def __init__(self, approvers: dict | None = None, clock=time.time, ttl_seconds: int = 900):
        self._approvers = approvers if approvers is not None else load_approvers()
        self._clock = clock
        self._ttl = ttl_seconds
        self._requests: dict[str, dict] = {}
        self._by_key: dict[tuple, str] = {}
        self._ids = count(1)
        self._lock = threading.RLock()  # every state change happens under this lock

    @staticmethod
    def _binding(request_id: str, employee_id: str, action: str, params: dict) -> str:
        return fingerprint({"request_id": request_id, "employee_id": employee_id, "action": action, "params": params})

    def is_approver(self, approver_id: str) -> bool:
        return approver_id in self._approvers

    def create_request(self, employee_id: str, action: str, params: dict, idempotency_key: str | None = None) -> dict:
        params = validate_action(action, params)
        with self._lock:
            if idempotency_key and (employee_id, idempotency_key) in self._by_key:  # BR08 for approval requests
                return copy.deepcopy(self._requests[self._by_key[(employee_id, idempotency_key)]])
            request_id = f"PRV-{next(self._ids):04d}"
            record = {"request_id": request_id, "employee_id": employee_id, "action": action, "params": params,
                      "binding": self._binding(request_id, employee_id, action, params), "status": PENDING,
                      "created_at": self._clock(), "decided_by": None, "decided_at": None, "expires_at": None,
                      "reason": ""}
            self._requests[request_id] = record
            if idempotency_key:
                self._by_key[(employee_id, idempotency_key)] = request_id
            return copy.deepcopy(record)

    def decide(self, approver_id: str, request_id: str, decision: str, reason: str = "") -> dict:
        if not self.is_approver(approver_id):
            raise ApprovalError("not_an_approver")
        if decision not in ("approve", "reject"):
            raise ApprovalError("invalid_decision")
        with self._lock:
            record = self._requests.get(request_id)
            if record is None:
                raise ApprovalError("unknown_request")
            if approver_id == record["employee_id"]:
                raise ApprovalError("self_approval")
            if record["status"] != PENDING:
                raise ApprovalError("already_decided")
            now = self._clock()
            record.update(status=APPROVED if decision == "approve" else REJECTED, decided_by=approver_id,
                          decided_at=now, reason=reason[:200],
                          expires_at=now + self._ttl if decision == "approve" else None)
            return copy.deepcopy(record)

    def check_execution(self, employee_id: str, request_id: str, action: str, params: dict) -> dict:
        """Return a COPY of the stored approval if it permits exactly this execution, else raise ApprovalError(code).
        This only looks; use claim() to actually take the approval."""
        record = self._requests.get(request_id) if isinstance(request_id, str) else None
        if record is None:
            raise ApprovalError("unknown_request")
        if record["employee_id"] != employee_id:
            raise ApprovalError("wrong_employee")
        for status, code in ((PENDING, "pending"), (REJECTED, "rejected"), (EXECUTING, "in_progress"),
                             (EXECUTED, "already_used"), (FAILED, "failed")):
            if record["status"] == status:
                raise ApprovalError(code)
        if self._clock() > record["expires_at"]:
            raise ApprovalError("expired")
        if record["action"] != action:
            raise ApprovalError("action_mismatch")
        if self._binding(request_id, employee_id, action, canonical_params(params)) != record["binding"]:
            raise ApprovalError("params_changed")
        return copy.deepcopy(record)

    def claim(self, employee_id: str, request_id: str, action: str, params: dict) -> dict:
        """Atomically check the approval AND move it to EXECUTING. At most one caller ever succeeds."""
        with self._lock:
            record = self.check_execution(employee_id, request_id, action, params)
            self._requests[request_id]["status"] = EXECUTING
            return record

    def finish(self, request_id: str, succeeded: bool) -> None:
        """Record the outcome of a claimed execution. Both outcomes are final."""
        with self._lock:
            self._requests[request_id]["status"] = EXECUTED if succeeded else FAILED

    def get(self, request_id: str):
        record = self._requests.get(request_id)
        return copy.deepcopy(record) if record else None

    def request_ids(self) -> list[str]:
        """Every request ID created so far, oldest first."""
        return list(self._requests)

    def display_status(self, request_id: str) -> str | None:
        record = self._requests.get(request_id)
        if record is None:
            return None
        if record["status"] == APPROVED and self._clock() > record["expires_at"]:
            return EXPIRED
        return record["status"]
