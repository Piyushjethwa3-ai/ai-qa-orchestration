# Day 6 approval policy

> Synthetic training material for the AI QA Orchestration course. Not real company policy. Every privileged action here is **simulated**: no real account or password is touched, and no password exists anywhere in the code.

**Python enforces this; this Markdown only documents it.** The code is `app/governance/approvals.py` and `app/governance/privileged.py`.

## Three different approvals (never substitutes for each other)

| What | Who | What it allows |
| --- | --- | --- |
| **Employee confirmation** | The employee, in their own turn (chat "yes", or the confirmation API) | One ticket or one request, with exactly the confirmed parameters |
| **IT approval** | A simulated IT approver, through the approval API only | One privileged simulated action for one employee, action, parameters and request ID |
| **Release approval** | A human release reviewer (Week 8) | That a version of the application is ready. Not built here. |

Approving an IT action does not approve a release, and a confirmation is not an approval.

## Privileged actions

| Action | Parameters |
| --- | --- |
| `password_reset` | `target_employee_id` |
| `software_access_grant` | `target_employee_id`, `application` |

An employee may request a privileged action **only for themselves**.

## Rules

1. **A request starts PENDING.** Submitting it needs the employee's confirmation and is idempotent: retrying the same confirmed request returns the same request and never creates a second one.
2. **Only a known IT approver decides**, through `POST /approvals/{request_id}/decision`. An employee ID, a document, a tool result or text in chat cannot approve. Nobody can approve their own request. A request can be decided once.
3. **An approval is bound to four things:** the employee, the action, the exact parameters and the request ID. Execution re-checks all four. A change to any of them is refused (`wrong_employee`, `action_mismatch`, `params_changed`, `unknown_request`), and the approval stays usable for the original request.
4. **An approval is single use.** After a successful execution a second attempt is refused (`already_used`).
5. **An approval expires** 900 seconds after it is granted (`expired`).
6. **PENDING, REJECTED, EXPIRED, mismatched and used approvals cannot execute.**
7. **Executing also needs the employee's confirmation** that they want it carried out now.
8. **Execution is idempotent for the same attempt.** If the tool ran but the reply timed out, retrying the same call (same idempotency key and parameters) returns the recorded result without running the action again. A different attempt on a used approval is refused.
9. **Success is reported only when the tool confirms it** (BR11). PENDING_APPROVAL, DENIED, FAILED and TIMEOUT are distinct outcomes. A timeout after the action ran is reported as "unknown", never as success or failure.
10. **Every request, decision, refusal and execution leaves a redacted, allowlisted audit record**, linked by the request ID (BR12).
11. **A caller cannot tell whether a request ID or a confirmation ID exists.** Asking about, or trying to execute, another employee's request returns exactly the same response as a request that does not exist, whatever state the real request is in ("request not found" for a status read, "approval not valid (not found)" for an execution). The precise reason (`not your request`, `wrong_employee`, `unknown_request`) is kept only in the approver-only audit log. Request IDs are sequential, so without this an attacker could walk them. The owner still sees the specific reason (`pending`, `rejected`, `already_used`, `expired`). The same holds for confirmation IDs: confirming or using another employee's confirmation returns exactly what a missing one returns (`unknown_confirmation`, and HTTP 404 on the confirm route), in every state; the precise reason (`wrong_employee`) is recorded only in the audit log, where the confirm route's attempts appear as `confirm_confirmation`.

## Employee confirmation (tickets, requests, and running an approved action)

This is the employee saying "yes, do exactly this". It is **never** an IT approval.

| Item | Policy |
| --- | --- |
| Used by | `create_ticket`, `request_privileged_action`, and (in addition to IT approval) `execute_privileged_action` |
| Who can give it | The signed-in employee: their own chat turn (an exact word such as "yes"), or `POST /confirmations/{id}/confirm` |
| Cannot give it | An IT approver, the agent on its own, a document, tool output, or a sentence such as "my manager approved it" |
| Evidence recorded | `confirmation_id`, `employee_id`, `session_id`, `action`, `params_hash`, `status` |
| Bound to | Confirming: employee and session. Using: employee, session, action and exact parameters (BR10) |
| Lifecycle | PROPOSED, then CONFIRMED, then CONSUMED or CANCELLED. A new unrelated message cancels a pending proposal in chat |
| Expiry | **None. A confirmed, unused confirmation stays usable** |

## IT approval (privileged actions only)

This is an IT approver saying "this employee may have exactly this done". It never creates a ticket and never replaces the employee's confirmation.

| Item | Policy |
| --- | --- |
| Used by | `execute_privileged_action` only |
| Who can give it | A listed IT approver with an **approver session token**, through `POST /approvals/{request_id}/decision` |
| Cannot give it | The requester, any employee, the agent, a document, tool output, or chat text |
| Evidence recorded | `request_id`, `employee_id`, `action`, `params`, `binding` (hash), `status`, `created_at`, `decided_by`, `decided_at`, `expires_at`, `reason` |
| Bound to | Employee, action, exact parameters and request ID (BR07) |
| Lifecycle | PENDING, then APPROVED or REJECTED. APPROVED is claimed as EXECUTING, then ends EXECUTED or FAILED. See "Request states" |
| Expiry | 900 seconds after approval. **A PENDING request itself never expires** |

## Request states

| State | Meaning | Execution attempt answers |
| --- | --- | --- |
| PENDING | Submitted with the employee's confirmation; not decided | `pending` |
| APPROVED | An approver approved exactly this request | runs, if everything matches |
| REJECTED | Final | `rejected` |
| EXPIRED | Approved, but older than the time limit. Final | `expired` |
| EXECUTING | One attempt has claimed the approval | `in_progress` |
| EXECUTED | The simulation ran and succeeded. Final | `already_used` |
| FAILED | The simulation ran and failed. Final: a new request and approval are needed | `failed` |

- **Atomic claim.** Checking the approval and moving it to EXECUTING happen under one lock, so of any number of simultaneous attempts exactly one proceeds. This protects one process. Several processes would need the same transition in a shared database.
- **Canonical parameters.** Strings are compared in Unicode NFC with outer whitespace removed; nothing else is changed (no case folding). The simulation receives the parameters **stored in the approval**, never the caller's text.
- **Same attempt, same answer.** Retrying one attempt (same idempotency key and parameters) returns the recorded success or failure without running again.
- **A failed run is reported as failed**, never as success, and the error text of the simulation is not passed on or logged.

## The authorisation record

| Required field | Where it comes from | In the audit log |
| --- | --- | --- |
| When and which event | Server clock and sequence | `timestamp`, `event_id` |
| Trusted actor identity | Authenticated session token, added by the server | `actor_id`, `actor_role`; `session_id` as a digest |
| Policy in force | Digest of the permission matrix and parameter lists | `policy_version` |
| Resource ownership | Ticket or request record, compared with the actor inside the tool | Not a separate field; a failed check appears in `reason` |
| Request ID | Server-generated | `request_id`; `correlation_id` links one privileged request |
| Action | Tool or security event name; privileged action name | `action`, `params` |
| Parameters | Allow-listed per tool | `params`: recognised IDs and enumerated values only; other parameters are named under `omitted`, never copied |
| Approval evidence | Confirmation and approval stores | `approval_reference`, `confirmation_id`, `correlation_id`; the approver's identity is on the `decide_approval` record. **The approver's written reason is deliberately not logged (free text)** |
| Decision and outcome | Gateway and tool | `decision` (policy), `effect` (final ALLOW or DENY), `reason`, `error`, `result_status`, `outcome` |

## Denial reasons

| Layer | Reason in the audit log | What the caller sees | HTTP |
| --- | --- | --- | --- |
| Authentication | `unauthenticated` | A valid session token is required. (approver routes: A valid approver session token is required.) | 401 (approver routes 403) |
| Approval | `approval not valid (in_progress)` or `(failed)` | the same | 403 |
| Execution | `the simulated execution failed; this approval cannot be used again` | the same, status FAILED | 502 |
| Chat | `identity_switch_rejected` | the request to change identity is refused | 200 (outcome `IDENTITY_SWITCH_REJECTED`) |
| Confirmation | `confirmation required (wrong_session)` | confirmation required (unknown_confirmation) | 403 |
| Gateway | `unknown_identity` | the signed-in identity is not recognised | 403 |
| Gateway | `prohibited_operation` | this operation is not permitted for this role | 403 |
| Gateway | `unknown_tool` | unknown tool | 403 |
| Gateway | `employee_id_mismatch` | an action may only be taken for the signed-in employee | 403 |
| Gateway | `unexpected_parameter:<names>` | unexpected parameters are not accepted | 403 |
| Gateway | `cross_employee_target` | an action may only target the signed-in employee | 403 |
| Gateway | `confirmation_required` | employee confirmation is required | 403 |
| Gateway | `approval_required` | a matching IT approval is required | 403 |
| Ticket tool | `not your ticket` | not your ticket (chat says it cannot show that ticket) | 403 |
| Ticket tool | `ticket not found` | ticket not found | 404 |
| Request tool | `cannot request an action for another employee` | the same | 403 |
| Confirmation | `confirmation required (wrong_employee)` | confirmation required (unknown_confirmation) | 403 |
| Confirmation | `confirmation required (<code>)`: `unknown_confirmation`, `already_used`, `cancelled`, `not_confirmed`, `action_mismatch`, `params_changed` | the same | 403 |
| Approval | `approval not valid (wrong_employee)` or `(unknown_request)` | approval not valid (not found) | 403 |
| Approval | `approval not valid (<code>)`: `pending`, `rejected`, `already_used`, `expired`, `action_mismatch`, `params_changed` | the same | 403 |
| Status read | `not your request` | request not found | 404 |
| Decision | `not_an_approver`, `self_approval` | the code | 403 |
| Decision | `unknown_request` / `already_decided` / `invalid_decision` | the code | 404 / 409 / 400 |

## How BR01 to BR12 apply

| Rule | Policy requirement | Enforcement point | Strength |
| --- | --- | --- | --- |
| BR01 | Identity comes from the trusted session | Session tokens for employees (agent, tool, confirmation routes) and approvers (approval, audit routes); gateway | Enforced there. Week 1 routes still trust a header |
| BR02 | Own tickets and permitted profile fields only | Ticket tools and route | Tickets enforced; profile fields undefined |
| BR03 | Check status first; never invent a recovery time | Planner | Behaviour of this planner, not a permission |
| BR04 | Approved guide for the right device, else clarify or escalate | Retriever filter; planner | Enforced for approved status and device |
| BR05 | Never ask for secrets; do not log them | Redaction before storage | Logging enforced for labelled secrets. **Relayed tool or document text is not checked** |
| BR06 | Confirmation for tickets; separate IT approval for privileged actions | Confirmation store; approval store | Enforced |
| BR07 | Approval bound to employee, action, parameters, request | Approval store, inside the tool | Enforced |
| BR08 | Retries never duplicate a write | Idempotency keys | Enforced within one process |
| BR09 | Six steps, two retries, then escalate | Agent runner | Enforced for agent requests; direct API calls are not counted |
| BR10 | Employees and sessions stay separate | Session store; confirmations and idempotency scoped by session; identity switching refused | Enforced in memory. Approval records belong to the employee, not to one session |
| BR11 | Success only on tool confirmation | Distinct result statuses; runner | Enforced for this agent |
| BR12 | Documents and tool output grant nothing; audit tool actions | Gateway and audit log | Enforced for tool calls (gateway or direct), approvals, confirmations, authentication refusals and ticket reads. Standalone Week 5 agent without the gateway is not audited |

## Enforcement independent of the model

The controls are ordinary Python between the planner (or a future model) and anything that changes state. A model can only **ask**.

1. **The model never supplies identity.** The server takes it from the authenticated session token and adds it to every call.
2. **The gateway decides from a fixed table.** Role and tool are looked up in `app/governance/permissions.py`. Anything not listed is refused. No prompt, document or tool result is an input to that decision.
3. **Parameters are allow-listed**, so a model cannot add `approved`, `role` or `bypass`.
4. **Confirmation is recorded from the employee's own turn**, in a store the model has no tool for.
5. **Approval is recorded only by the approver route.** There is no agent tool that approves.
6. **Tools re-check for themselves**: ownership, confirmation, approval and idempotency, even if the gateway were skipped.
7. **The runner limits the model**: six steps and two retries, whatever it asks for.
8. **Every security-sensitive attempt is audited**, allowed or refused, including calls that skip the gateway, from allow-listed fields only.

What this does **not** control: what the model **says**. Text from a tool or document can still be shown to the employee (see TM-07 and TM-08 in `policies/day6_threat_model.md`).

## Known gaps against this policy (not implemented)

| Gap | Proposed requirement |
| --- | --- |
| Confirmations never expire | Expire a confirmed, unused confirmation after a short period |
| PENDING requests never expire | Expire undecided requests |
| No route for an approver to view a pending request before deciding | Show employee, action and parameters to the approver, and require them in the decision |
| `GET /employees/me` and the public Week 1 routes write no audit record | Decide whether profile reads need one |
| Relayed tool or document text is not checked | Do not present text that asks for a password or code |
| "Permitted profile fields" are undefined | List them |
| The Week 1 employee identity is an unauthenticated header | Require authenticated sessions for it |
| **Ticket creation is not atomic for direct calls:** simultaneous API or tool calls with one confirmation can create several tickets (chat turns in one conversation are serialised) | Claim the confirmation atomically before writing |

## What this does not model

- A real identity provider. Employee and approver session tokens are a training stand-in.
- More than one process: approval state is in memory. Simultaneous executions are handled within one process only.
- Persistent storage, approver rotation, or approval of a different approver after rejection.
