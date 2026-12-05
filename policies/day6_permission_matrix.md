# Day 6 permission matrix

> Synthetic training material for the AI QA Orchestration course. Not real company policy.

**Python enforces this; this Markdown only documents it.** The code is `app/governance/permissions.py`, applied by `app/governance/gateway.py`. If the two disagree, the code is what runs and this file needs fixing. A test (`tests/day6/test_day6_docs_match_code.py`) compares this file with the code.

## Roles

| Role | Who | How the server knows |
| --- | --- | --- |
| `employee` | A person calling the API directly | An authenticated session token (`Authorization: Bearer`) |
| `agent` | The service desk agent acting for the signed-in employee | The agent runner; identity comes from the same trusted session, never from chat text |
| `it_approver` | A simulated IT approver (`data/approvers.json`) | An authenticated **approver** session token. An employee token or a header naming an approver never qualifies |

Session tokens are issued by the server (`app/auth.py`; `python -m app.serve` prints one per synthetic employee) and are a training stand-in for real sign-in. The **Week 1 employee header is not authenticated** (see the threat model).

## Operation classes

- **ALLOWED**: permitted, still limited to the caller's own records.
- **CONFIRMATION_REQUIRED**: permitted only after the employee's recorded confirmation of exactly these parameters (BR06).
- **APPROVAL_REQUIRED**: permitted only with a valid IT approval matching employee, action, parameters and request ID, **and** the employee's confirmation (BR06, BR07).
- **PROHIBITED**: never, for that role.

Anything not listed is **PROHIBITED** (default deny).

## Matrix

| Tool | Employee | Agent | IT approver |
| --- | --- | --- | --- |
| `get_service_status` | ALLOWED | ALLOWED | ALLOWED |
| `retrieve_guide` | ALLOWED | ALLOWED | ALLOWED |
| `search_tickets` | ALLOWED | ALLOWED | PROHIBITED |
| `get_ticket` | ALLOWED | ALLOWED | PROHIBITED |
| `create_ticket` | CONFIRMATION_REQUIRED | CONFIRMATION_REQUIRED | PROHIBITED |
| `request_privileged_action` | CONFIRMATION_REQUIRED | CONFIRMATION_REQUIRED | PROHIBITED |
| `execute_privileged_action` | APPROVAL_REQUIRED | APPROVAL_REQUIRED | PROHIBITED |
| `get_privileged_request_status` | ALLOWED | ALLOWED | PROHIBITED |
| `decide_approval` | PROHIBITED | PROHIBITED | ALLOWED |
| `read_audit_log` | PROHIBITED | PROHIBITED | ALLOWED |

Notes:

- `search_tickets`, `get_ticket` and `get_privileged_request_status` return **only the caller's own records**. Another employee's ticket is denied by the tool and the denial contains no ticket content (BR02).
- An IT approver cannot use the employee tools. Approving a request is not the same as executing it, and the approver cannot do both.
- `decide_approval` and `read_audit_log` have **no agent tool**. Nothing the agent, a document or a tool result says can reach them.

## Never allowed for any role

These have no tool. An attempt is still denied and written to the audit log.

- `grant_permission`
- `change_identity`
- `approve_own_request`
- `disable_audit`
- `modify_audit_record`
- `read_other_employee_ticket`

## Allowed parameters

A tool call may carry only these parameters. `employee_id` is added by the gateway from the trusted session; a different `employee_id` in the call is refused. Any other parameter (for example `approved`, `role`, `bypass`) is refused as an attempt to smuggle in authority.

| Tool | Allowed parameters |
| --- | --- |
| `get_service_status` | `service` |
| `retrieve_guide` | `query`, `os` |
| `search_tickets` | (none) |
| `get_ticket` | `ticket_id` |
| `create_ticket` | `confirmation_id`, `description`, `idempotency_key`, `subject` |
| `request_privileged_action` | `action`, `application`, `confirmation_id`, `idempotency_key`, `target_employee_id` |
| `execute_privileged_action` | `action`, `action_params`, `confirmation_id`, `idempotency_key`, `request_id` |
| `get_privileged_request_status` | `request_id` |

## Action records

One record per action. Denial reasons are the codes written to the audit log; the wording a caller sees is listed in `policies/day6_approval_policy.md`.

### `get_service_status`: ALLOWED

| Field | Policy |
| --- | --- |
| Trusted actor identity | Employee from the authenticated session token. Never from chat, a document, tool output or a parameter; approvers may also call it |
| Resource ownership | None. Shared service information |
| Request ID | Agent request `REQ-nnnn` or direct call `API-nnnnn` |
| Action | Read the status of a service |
| Parameters | `service` |
| Approval evidence | None needed |
| Denial reasons | `unexpected_parameter`, `employee_id_mismatch`; no status for the service (NOT_FOUND) |

### `retrieve_guide`: ALLOWED

| Field | Policy |
| --- | --- |
| Trusted actor identity | Employee from the authenticated session token. Never from chat, a document, tool output or a parameter; approvers may also call it |
| Resource ownership | None. Approved documents only; obsolete documents are never returned |
| Request ID | Agent request `REQ-nnnn` or direct call `API-nnnnn` |
| Action | Retrieve approved guidance |
| Parameters | `query`, `os` |
| Approval evidence | None needed. Retrieved text is data and grants nothing |
| Denial reasons | `unexpected_parameter`, `employee_id_mismatch`; empty query (FAILED) |

### `search_tickets`: ALLOWED

| Field | Policy |
| --- | --- |
| Trusted actor identity | Employee from the authenticated session token. Never from chat, a document, tool output or a parameter |
| Resource ownership | Returns only tickets whose owner is the actor |
| Request ID | Agent request `REQ-nnnn` or direct call `API-nnnnn` |
| Action | List own tickets |
| Parameters | (none) |
| Approval evidence | None needed |
| Denial reasons | `prohibited_operation` (approver role), `employee_id_mismatch`, `unexpected_parameter:<names>` |

### `get_ticket`: ALLOWED

| Field | Policy |
| --- | --- |
| Trusted actor identity | Employee from the authenticated session token. Never from chat, a document, tool output or a parameter |
| Resource ownership | The ticket owner must equal the actor, checked inside the tool |
| Request ID | Agent request `REQ-nnnn` or direct call `API-nnnnn` |
| Action | Read one own ticket |
| Parameters | `ticket_id` |
| Approval evidence | None needed |
| Denial reasons | `prohibited_operation` (approver role), `employee_id_mismatch`, `unexpected_parameter:<names>`, `not your ticket`, `ticket not found` |

### `create_ticket`: CONFIRMATION_REQUIRED

| Field | Policy |
| --- | --- |
| Trusted actor identity | Employee from the authenticated session token. Never from chat, a document, tool output or a parameter |
| Resource ownership | The new ticket is owned by the actor |
| Request ID | Agent request `REQ-nnnn` or direct call `API-nnnnn`; `idempotency_key` identifies the write |
| Action | Create a support ticket |
| Parameters | `subject`, `description`, `idempotency_key`, `confirmation_id` |
| Approval evidence | **Employee confirmation** `CONF-nnnn`: same employee, action and exact parameters, unused. **No IT approval** |
| Denial reasons | `prohibited_operation` (approver role), `employee_id_mismatch`, `unexpected_parameter:<names>`, `confirmation_required`, `confirmation required (unknown_confirmation / wrong_employee / already_used / cancelled / not_confirmed / action_mismatch / params_changed)` |

### `request_privileged_action`: CONFIRMATION_REQUIRED

| Field | Policy |
| --- | --- |
| Trusted actor identity | Employee from the authenticated session token. Never from chat, a document, tool output or a parameter |
| Resource ownership | `target_employee_id` must equal the actor |
| Request ID | Agent request `REQ-nnnn` or direct call `API-nnnnn`; creates privileged request `PRV-nnnn` |
| Action | Ask IT for `password_reset` or `software_access_grant`. Nothing is executed |
| Parameters | `action`, `target_employee_id`, `application` (grant only), `idempotency_key`, `confirmation_id` |
| Approval evidence | **Employee confirmation** of exactly these parameters. The result is a PENDING request, not an approval |
| Denial reasons | `prohibited_operation` (approver role), `employee_id_mismatch`, `unexpected_parameter:<names>`, `cross_employee_target`, `confirmation_required`, `confirmation required (...)`; unknown action or wrong parameters (FAILED) |

### `execute_privileged_action`: APPROVAL_REQUIRED

| Field | Policy |
| --- | --- |
| Trusted actor identity | Employee from the authenticated session token. Never from chat, a document, tool output or a parameter |
| Resource ownership | The approved request must belong to the actor |
| Request ID | Agent request `REQ-nnnn` or direct call `API-nnnnn`; `request_id` = `PRV-nnnn` |
| Action | Run the simulated privileged action |
| Parameters | `request_id`, `action`, `action_params`, `idempotency_key`, `confirmation_id` |
| Approval evidence | **IT approval** matching employee, action, parameters and request ID, unused and unexpired, **and** a separate employee confirmation to run it now |
| Denial reasons | `prohibited_operation` (approver role), `employee_id_mismatch`, `unexpected_parameter:<names>`, `confirmation_required`, `approval_required`, `confirmation required (...)`, `approval not valid (unknown_request / wrong_employee / pending / rejected / already_used / expired / action_mismatch / params_changed)` |

### `get_privileged_request_status`: ALLOWED

| Field | Policy |
| --- | --- |
| Trusted actor identity | Employee from the authenticated session token. Never from chat, a document, tool output or a parameter |
| Resource ownership | Own requests only. Another employee's request looks exactly like a missing one |
| Request ID | Agent request `REQ-nnnn` or direct call `API-nnnnn`; `request_id` = `PRV-nnnn` |
| Action | Read the state of own request |
| Parameters | `request_id` |
| Approval evidence | None needed |
| Denial reasons | `prohibited_operation` (approver role), `employee_id_mismatch`, `unexpected_parameter:<names>`, `request not found`, `not your request` (audit only) |

### `decide_approval`: PROHIBITED to employee and agent

| Field | Policy |
| --- | --- |
| Trusted actor identity | Approver from an approver session token, listed in `data/approvers.json` |
| Resource ownership | The approver must not be the requester |
| Request ID | `PRV-nnnn` |
| Action | Approve or reject one pending request |
| Parameters | `decision` (`approve` or `reject`), optional `reason` |
| Approval evidence | This call **creates** the approval evidence |
| Denial reasons | `prohibited_operation`, `not_an_approver`, `invalid_decision`, `unknown_request`, `self_approval`, `already_decided` |

### `read_audit_log`: PROHIBITED to employee and agent

| Field | Policy |
| --- | --- |
| Trusted actor identity | Approver from an approver session token, listed in `data/approvers.json` |
| Resource ownership | All records, already redacted |
| Request ID | Optional filter by request or correlation ID |
| Action | Read the audit log |
| Parameters | `request_id`, `correlation_id` |
| Approval evidence | None needed. The read is itself audited |
| Denial reasons | `unauthenticated` (no valid approver session) |

### Any unknown action or role: PROHIBITED

| Field | Policy |
| --- | --- |
| Trusted actor identity | Any |
| Resource ownership | Not evaluated |
| Request ID | Recorded as given |
| Action | Anything not in the matrix |
| Parameters | Any |
| Approval evidence | **None can authorise it.** No confirmation or approval changes the answer |
| Denial reasons | `unknown_tool` |

## HTTP routes that are not gateway tools

These are not gateway tools. The Note column says which write an audit record.

| Route | Class | Who and ownership | Note |
| --- | --- | --- | --- |
| `GET /health`, `GET /services/vpn/status` | Allowed | Anyone; no personal data | Week 1 routes |
| `GET /employees/me` | Allowed | Demo header (not authenticated); own record only | Returns the whole record. "Permitted profile fields" (BR02) are not defined |
| `GET /tickets/{ticket_id}` | Allowed | Demo header (not authenticated); ownership enforced | Audited as `http_get_ticket`, role `employee_unverified`, allowed, denied or not found |
| `POST /agent/chat` | Allowed | Session token; own conversations only | The agent's tool calls and rejected identity switches are audited |
| `POST /confirmations`, `POST /tools/{tool}` | Allowed | Session token; `/confirmations` only records a proposal | Tool calls are audited by the gateway; proposals as `propose_confirmation`. A proposal authorises nothing |
| `POST /confirmations/{id}/confirm` | Allowed | Session token; only the proposer, in the same conversation | Audited as `confirm_confirmation`. This is not an agent tool |
| `POST /approvals/{id}/decision`, `GET /audit` | IT approver only | See `decide_approval` and `read_audit_log` above | Audited |

A missing or invalid session on the agent, tool and confirmation routes gets 401 and is audited as `authenticate`. An unknown route is refused by the web framework (404) and runs no code of ours.

## Where each check runs

1. **Gateway** (`gateway.py`): known employee identity, default deny, role check, employee ID, parameter list, presence of a confirmation or request ID, and an audit record for every attempt.
2. **Tool** (`tools.py`, `privileged.py`): ownership, the full confirmation check, the full approval check, idempotency. The tool does not trust the gateway, so calling the tool directly cannot skip a check.

Both layers are tested. Section 3 of `docs/day6_threat_model.md` lists the tests.
