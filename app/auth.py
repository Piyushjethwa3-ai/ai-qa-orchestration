"""
Authenticated sessions (BR01): employees for the agent, tool and confirmation routes, and simulated IT approvers for
the approval and audit routes. An employee session never works as an approver session, or the other way round.

The SERVER issues a random session token for one synthetic employee. Those routes take the employee identity only
from that token: not from the demo header, a request body, chat text, or anything a model writes.

Deliberately small, and a training stand-in for a real identity provider:

- there is no login endpoint and no password anywhere; `python -m app.serve` prints one token per synthetic employee
  in the console of the person who started the server, and tests issue tokens in process
- only a digest of each token is kept, in memory; tokens are lost when the process stops
- tokens expire and can be revoked
"""

from __future__ import annotations

import hashlib
import secrets
import time

from app import data, rules
from app.governance.approvals import load_approvers

DEFAULT_TTL_SECONDS = 8 * 60 * 60


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class SessionAuthority:
    def __init__(self, clock=time.time, ttl_seconds: int = DEFAULT_TTL_SECONDS):
        self._clock = clock
        self._ttl = ttl_seconds
        self._sessions: dict[str, tuple] = {}  # token digest -> (role, principal_id, expires_at)

    def issue(self, employee_id: str) -> str:
        """Create a session for a known synthetic employee and return its token (shown once, never stored)."""
        if rules.find_employee_by_id(data.load_employees(), employee_id) is None:
            raise ValueError(f"unknown employee: {employee_id!r}")
        return self._new("employee", employee_id)

    def issue_approver(self, approver_id: str) -> str:
        """Create a session for a listed simulated IT approver."""
        if approver_id not in load_approvers():
            raise ValueError(f"unknown approver: {approver_id!r}")
        return self._new("it_approver", approver_id)

    def _new(self, role: str, principal_id: str) -> str:
        token = secrets.token_urlsafe(32)
        self._sessions[_digest(token)] = (role, principal_id, self._clock() + self._ttl)
        return token

    def employee_for(self, token) -> str | None:
        """The employee this token authenticates, or None if it is unknown, expired, revoked or not an employee's."""
        return self._principal(token, "employee")

    def approver_for(self, token) -> str | None:
        return self._principal(token, "it_approver")

    def _principal(self, token, wanted_role: str) -> str | None:
        if not isinstance(token, str) or not token:
            return None
        session = self._sessions.get(_digest(token))
        if session is None:
            return None
        role, principal_id, expires_at = session
        if self._clock() >= expires_at:
            self._sessions.pop(_digest(token), None)
            return None
        return principal_id if role == wanted_role else None

    def revoke(self, token: str) -> None:
        self._sessions.pop(_digest(token), None)
