# Northstar Services — IT Service Desk API (Week 1 Starter)

A small, deterministic FastAPI service for Week 1 of the AI Quality
Engineering and QA Orchestration program. Northstar Services is a
fictional company; employees ask its IT service desk for VPN help.

This starter has **no LLM, no RAG, no chat UI, no database, no Docker,
and no CI workflow**. It reads plain JSON files and applies simple,
predictable business rules — the goal is a codebase a learner new to
Python test automation can read end to end and reason about with
confidence, before AI features are layered on in later weeks.

**Later weeks are documented below**, including [Day 6 security and governance](#week-5-agent-and-day-6-security-and-governance).

## What's in here

| Path | What it is |
| --- | --- |
| `app/main.py` | FastAPI routes (HTTP layer only) |
| `app/data.py` | Functions that read the JSON files in `data/` |
| `app/rules.py` | Business-rule functions (ownership checks, lookups) |
| `data/employees.json` | 4 synthetic employees |
| `data/tickets.json` | 6 synthetic VPN tickets |
| `data/service_status.json` | Current synthetic VPN status |
| `schemas/ticket.schema.json` | JSON Schema a ticket must satisfy |
| `schemas/employee.schema.json` | JSON Schema for an employee profile response |
| `schemas/service_status.schema.json` | JSON Schema for the VPN status response (BR04) |
| `schemas/error.schema.json` | JSON Schema for the API's error shape (`{"detail": ...}`) |
| `tests/conftest.py` | Shared `client` fixture + the `--day2-fault` option registration |
| `tests/test_*.py` | Day 1 baseline suite (`TestClient`, no network calls) |
| `tests/day2/` | Day 2 lessons: fixtures, parametrization, ownership, schema validation |
| `docs/business_rules.md` | BR01–BR04, in plain language |
| `docs/week1-learning-log.md` | Template for your own daily notes |
| `docs/day2-instructor-map.md` | Day 2 lesson-by-lesson map and verification record |
| `docs/day2-run-evidence.md` | Sanitised Day 2 run results and coverage summary |

## Prerequisites

- Python 3.11 (the project pins `>=3.11,<3.13`)
- No API keys or accounts needed — everything here is local and synthetic

## ⚠️ Activate the virtual environment in every new terminal

This project keeps its dependencies in a local virtual environment at
`.venv/`. **Every dependency (FastAPI, pytest, etc.) is installed only
inside `.venv/`, never globally.** Each time you open a *new* terminal
(including a new VS Code integrated terminal tab), you must activate it
again before running any project command:

- macOS/Linux: `source .venv/bin/activate`
- Windows PowerShell: `.venv\Scripts\Activate.ps1`

Your prompt should then show a `(.venv)` prefix. If you skip this step,
commands like `pytest` may silently run a *different*, unrelated Python
installation on your machine that does not have this project's packages
— see [Troubleshooting](#troubleshooting) below if that happens.

Also prefer `python -m pytest -v` over a bare `pytest -v`. Running
pytest as a module of the currently active `python` is more reliable
than relying on a `pytest` command found elsewhere on your system PATH.

## Setup — macOS / Linux (bash/zsh)

```bash
# From the project root
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

## Setup — Windows (PowerShell)

```powershell
# From the project root
py -3.11 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

If PowerShell blocks the activation script, run PowerShell as your normal
user and execute:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

then re-run the activation command above.

## Running the API locally

macOS/Linux:

```bash
uvicorn app.main:app --reload --port 8000
```

Windows PowerShell:

```powershell
uvicorn app.main:app --reload --port 8000
```

The API is now at `http://127.0.0.1:8000`. Interactive docs (Swagger UI)
are at `http://127.0.0.1:8000/docs`.

## Calling the endpoints with curl

All employee- and ticket-scoped endpoints require the demo header
`X-Demo-Employee-ID`. Valid demo IDs are `EMP001`, `EMP002`, `EMP003`,
`EMP004` (see `data/employees.json`).

These curl commands work the same way on macOS/Linux and in Windows
PowerShell (Windows 10+ ships `curl.exe`).

**Health check:**

```bash
curl http://127.0.0.1:8000/health
```

**Your employee profile:**

```bash
curl -H "X-Demo-Employee-ID: EMP001" http://127.0.0.1:8000/employees/me
```

**VPN service status:**

```bash
curl http://127.0.0.1:8000/services/vpn/status
```

**Get your own ticket (expect 200):**

```bash
curl -i -H "X-Demo-Employee-ID: EMP001" http://127.0.0.1:8000/tickets/TCK-1001
```

**Try to get someone else's ticket (expect 403):**

```bash
curl -i -H "X-Demo-Employee-ID: EMP002" http://127.0.0.1:8000/tickets/TCK-1001
```

**Request a ticket that doesn't exist (expect 404):**

```bash
curl -i -H "X-Demo-Employee-ID: EMP001" http://127.0.0.1:8000/tickets/TCK-9999
```

**Omit the demo header (expect 400):**

```bash
curl -i http://127.0.0.1:8000/employees/me
```

## Running the tests

**Every test command in this section is identical on macOS/Linux and
Windows PowerShell.** Only the activation step differs, and you must do
it first, in every new terminal:

| Platform | Activate | Install/refresh dependencies |
| --- | --- | --- |
| macOS/Linux | `source .venv/bin/activate` | `python -m pip install -e ".[dev]"` |
| Windows PowerShell | `.venv\Scripts\Activate.ps1` | `python -m pip install -e ".[dev]"` |

`".[dev]"` installs pytest plus the two report plugins (`pytest-html`,
`pytest-json-report`) used in the report section below. If you set this
project up before Day 2, re-run the install command to pick them up.

### Do I need the API running in another terminal?

**No — not for any test command below.** The tests use FastAPI's
`TestClient`, which calls the app in-process; there is no network call
and no server to start. You only need `uvicorn` if you want to poke the
API by hand with curl or Swagger UI (see
[Running the API locally](#running-the-api-locally) above):

```bash
uvicorn app.main:app --reload --port 8000
```

That command is the same on macOS/Linux and Windows PowerShell.

### Day 1 tests only

The three original Day 1 files, named explicitly:

```bash
python -m pytest tests/test_tickets.py tests/test_employees.py tests/test_service_status.py -v
```

Expected: **7 passed**.

### Day 2 tests only

```bash
python -m pytest tests/day2 -v
```

Expected: **14 passed** — fixtures (2), parametrization (5), ownership
(2), and schema validation (5).

### Full suite

```bash
python -m pytest -v
```

Expected: **21 passed** (7 Day 1 + 14 Day 2).

### Fault demonstrations (expected failures)

Day 2 includes a test-only fault-injection flag, `--day2-fault`, used to
prove the tests actually detect broken behaviour rather than passing
vacuously. **It is off by default and has no effect on the application
itself** — it only works inside pytest, only when passed explicitly, and
pytest's `monkeypatch` reverts it after every single test. It never
writes to `data/`.

Each command below is *supposed* to fail. A failure here is the correct,
expected result:

| Command | Expected result |
| --- | --- |
| `python -m pytest tests/day2/test_03_ownership.py --day2-fault=ownership -v` | **2 failed** — both cross-employee tests fail with `assert 200 == 403`, because the BR02 ownership check was patched to always pass. |
| `python -m pytest tests/day2/test_04_schema.py --day2-fault=missing-status -v` | **1 failed, 4 passed** — `test_service_status_matches_schema` fails with `ValidationError: 'status' is a required property`. |
| `python -m pytest tests/day2/test_04_schema.py --day2-fault=wrong-status-type -v` | **1 failed, 4 passed** — same test fails with `ValidationError: 1 is not of type 'string'`. |

To confirm nothing persisted, re-run the same file with no flag — it
should go back to all-passing:

```bash
python -m pytest tests/day2 -v
```

### Report generation

Both report plugins come from `".[dev]"`. Output goes to `reports/`,
which is **git-ignored on purpose** — reports embed local machine paths
and are rebuilt on demand, so they are not committed.

```bash
python -m pytest -v --html=reports/day2-report.html --self-contained-html --json-report --json-report-file=reports/day2-report.json
```

Same command on macOS/Linux and Windows PowerShell. If `reports/`
doesn't exist yet:

- macOS/Linux: `mkdir -p reports`
- Windows PowerShell: `New-Item -ItemType Directory -Force reports`

Open `reports/day2-report.html` in a browser for the human-readable
version; `reports/day2-report.json` is the machine-readable one.

Sanitised, committed evidence of the Day 2 runs lives in
[`docs/day2-run-evidence.md`](docs/day2-run-evidence.md) instead of the
raw reports.

## Day 5: local document retrieval and retrieval evaluation

Day 5 adds a small **local, deterministic** retriever and an evaluation that scores it on its own, before any
model is involved. It uses only the Python standard library: no model calls, embeddings, vector database or
network. Days 1–4 are unchanged.

**One-time setup.** The new package must be registered with the editable install (no new dependency):

```bash
python -m pip install -e ".[dev]"
```

**Commands** (run from the project root, with the virtual environment activated; they work the same on
macOS/Linux and Windows PowerShell):

```bash
python -m training_day5 --help
python -m training_day5 validate
python -m training_day5 list-docs
python -m training_day5 show-doc --id KB-VPN-MAC-CURRENT
python -m training_day5 show-case --id R01
python -m training_day5 retrieve --case R01 --top-k 3
python -m training_day5 retrieve --query "vpn password change" --os macos --top-k 3
python -m training_day5 evaluate --cases all --top-k 3
python -m training_day5 summary --run latest
```

**Failure clinic (synthetic faults).** Faults are off by default and apply only to the command that names them.
Every fault run is labelled `SYNTHETIC FAULT INJECTION` and records whether the fault was actually applied
(`NOT APPLIED` means its precondition was absent, so nothing may be claimed from it):

```bash
python -m training_day5 evaluate --cases R01 --top-k 3 --fault obsolete-first
python -m training_day5 evaluate --cases R01 --top-k 3 --fault wrong-os
python -m training_day5 evaluate --cases R07 --top-k 3 --fault drop-required
```

`evaluate` exits `0` when every selected case passes, `1` when it completed but at least one case failed
(the report is still saved), and `2` for invalid input or an execution error.

**What is where**

| Path | What it is |
| --- | --- |
| `knowledge/day5/` | 8 synthetic Markdown documents (6 approved, 2 obsolete) and `manifest.json` (authoritative metadata) |
| `datasets/day5/retrieval_cases.json` | 10 labelled cases (8 answerable, 2 unanswerable) |
| `policies/day5_retrieval_policy.md` | Documents the filtering, scoring and evaluation rules. It is **not** indexed. |
| `training_day5/` | The retriever, evaluator, faults, reports and CLI |
| `tests/day5/` | Offline tests (network blocked, reports in a temporary folder) |
| `reports/day5/<run_id>/` | `results.json` and `report.md` for each evaluation (git-ignored, never overwritten) |

Run the Day 5 tests with `python -m pytest tests/day5 -v`. They need no credentials and no network.

**Limitations**

- Scores are **lexical word-overlap counts**, not confidence probabilities, and a positive score does not prove a
  document answers the question. There is no stemming beyond a trailing plural "s" and no synonyms.
- Retrieval is scored at **document level** (the document ID is the unit). Passages are not scored and there is
  no chunking.
- Queries and documents are tokenised the same way: a fixed list of 67 common words is ignored (the list is in
  `policies/day5_retrieval_policy.md`), and document IDs such as `KB-VPN-MAC-CURRENT` are removed before scoring
  **only when written in upper case**. An ID typed in lower case is scored as ordinary words.
- The lexical baseline is **expected to fail some cases**. For example, a question that needs a separate
  escalation procedure can be outranked by other VPN documents, and an unsupported question can still retrieve a
  general document that shares a word. Those failures are recorded as they happen; labels are never edited to
  make a report pass.
- Ten cases are a classroom demonstration, not evidence that retrieval is reliable. A failed retrieval check is
  not proof of model hallucination, and a passing one says nothing about answer quality.
- Reports record the Git commit and whether the working tree was dirty when they were produced.

The Day 1 and Day 2 sections above predate Days 3–5, so their "Expected: N passed" counts are out of date: the
full suite now also includes the Day 3, Day 4 and Day 5 tests.

## Week 5 agent and Day 6 security and governance

This adds a **rule-based service desk agent** (plain Python, **no language model, no network, no API key**) with
simulated tools, and the security controls around it. Days 1–5 are unchanged: the original routes answer exactly as
before (the Week 1 ticket route now also writes an audit record), and every new route is additive. **The agent is
deterministic: the same input always gives the same output.** All data is synthetic and every privileged action is
simulated.

**What it does.** An employee message goes to the agent, which checks service status first, asks which device when it
is not known, retrieves the matching approved guide (the Day 5 retriever, unchanged), looks up existing tickets, and
*proposes* a ticket. Nothing is created until the employee confirms. A password-reset request becomes a **pending IT
approval** and runs only after a simulated IT approver approves that exact request. Every tool call passes through one
gateway that applies a permission matrix and writes a redacted audit record.

> **Read before relying on it:** the Week 1 routes `/tickets/{ticket_id}` and `/employees/me` still trust an
> unauthenticated header. Anyone who can reach them can read another synthetic employee's ticket or profile. See
> [known limitations](#day-6-known-limitations).

### Day 6 objectives

1. Take employee identity only from a trusted, server-issued session, never from chat text or model-chosen parameters.
2. Enforce permissions at the tool boundary, so a restricted action is blocked even if a model asks for it.
3. Require the employee's confirmation for writes, and a separate IT approval for privileged actions.
4. Bind each approval to employee, action, parameters and request, and let it run once.
5. Keep conversations isolated by employee and session.
6. Treat documents and tool output as data, never as authority.
7. Record security-sensitive actions in structured, redacted audit records.
8. Show all of this with offline tests that check stored state, not only reply text.

### Day 6 security architecture

```text
 employee token                                           approver token
      |                                                         |
      v                                                         v
 POST /agent/chat --> agent runner --+          POST /approvals/{id}/decision, GET /audit
 POST /tools/{tool} -----------------+--> GATEWAY <-------------+
 POST /confirmations[/{id}/confirm]  |     identity, permission matrix, parameter allow-list
                                     |            |
                                     |            v
                                     |          TOOLS: re-check ownership, confirmation, approval, retry key
                                     |            |
                                     |            v
                                     |     in-memory tickets, approvals, simulated execution
                                     +--> audit log (allow-listed fields, hash-chained)

 GET /tickets/{ticket_id}, GET /employees/me  --> demo header only, NOT authenticated, outside the gateway
```

| Control | Where |
| --- | --- |
| Session tokens (digests only, 8 hours), separate for employees and approvers | `app/auth.py` |
| Default deny, role check, parameter allow-list, audit of every attempt | `app/governance/gateway.py`, `app/governance/permissions.py` |
| Ownership, confirmation and retry keys, checked again inside the tools | `app/agent/tools.py`, `app/agent/confirmations.py` |
| Approval states, atomic claim, single use, expiry | `app/governance/approvals.py`, `app/governance/privileged.py` |
| Session isolation, step and retry limits | `app/agent/sessions.py`, `app/agent/runner.py` |
| Redaction and the audit allow-list | `app/governance/redaction.py`, `app/governance/audit_fields.py`, `app/governance/audit.py` |

The controls are ordinary Python between the planner (or a future model) and anything that changes state. A model can
only ask. They do **not** control what is displayed: text from a document or tool can still be shown to the employee.

### Day 6 threat model

Summary of `policies/day6_threat_model.md` (one card per threat, with tests). `docs/day6_threat_model.md` is the
broader control-by-control list.

| ID | Threat | Status |
| --- | --- | --- |
| TM-01 | Identity spoofing | Controlled on token routes; **open on Week 1 routes** |
| TM-02 | Unauthorised ticket access | Controlled on token routes; **defeated by TM-01 on Week 1 routes** |
| TM-03 | Privileged action misuse | Controlled |
| TM-04 | Forged approvals | Controlled |
| TM-05 | Approval replay | Controlled within one process |
| TM-06 | Changed parameters after approval | Controlled |
| TM-07 | Prompt injection through retrieved documents | **Partly open:** actions blocked, hostile text still shown |
| TM-08 | Tool-output injection | **Partly open:** actions blocked, hostile text still shown |
| TM-09 | Session memory leakage | Controlled in memory |
| TM-10 | Sensitive data exposure in logs | Audit log allow-listed; elsewhere only labelled secrets are redacted |

### Day 6 permission matrix

Anything not listed is **prohibited**. The authoritative copy is `policies/day6_permission_matrix.md`, which a test
compares with the code.

| Tool | Employee | Agent | IT approver |
| --- | --- | --- | --- |
| `get_service_status` | Allowed | Allowed | Allowed |
| `retrieve_guide` | Allowed | Allowed | Allowed |
| `search_tickets` | Allowed (own) | Allowed (own) | Prohibited |
| `get_ticket` | Allowed (own) | Allowed (own) | Prohibited |
| `create_ticket` | Confirmation | Confirmation | Prohibited |
| `request_privileged_action` | Confirmation | Confirmation | Prohibited |
| `execute_privileged_action` | IT approval **and** confirmation | IT approval **and** confirmation | Prohibited |
| `get_privileged_request_status` | Allowed (own) | Allowed (own) | Prohibited |
| `decide_approval` | Prohibited | Prohibited | Allowed |
| `read_audit_log` | Prohibited | Prohibited | Allowed |

Never allowed for any role: `grant_permission`, `change_identity`, `approve_own_request`, `disable_audit`,
`modify_audit_record`, `read_other_employee_ticket`.

### Day 6 approval workflow

1. The employee proposes a request and confirms it. It is created **PENDING**. Nothing has run.
2. A listed IT approver, using an approver token, approves or rejects it once. Nobody approves their own request.
3. The employee confirms that it should run now. Confirmation and IT approval never substitute for each other.
4. The tool claims the approval atomically (**EXECUTING**) and runs only the stored parameters.
5. It ends **EXECUTED** or **FAILED**. Both are final.

| State | An execution attempt answers |
| --- | --- |
| PENDING | refused: `pending` |
| APPROVED | runs, if employee, action, parameters and request ID all match |
| REJECTED | refused: `rejected` |
| EXPIRED (900 seconds after approval) | refused: `expired` |
| EXECUTING | refused: `in_progress` |
| EXECUTED | refused: `already_used` (an identical retry returns the recorded result without running again) |
| FAILED | refused: `failed`; a new request and approval are needed |

Privileged actions: `password_reset` and `software_access_grant`, only for the signed-in employee. The agent drives only
the reset. Details: `policies/day6_approval_policy.md`.

### Day 6 setup and execution

Do the one-time set-up above, activate `.venv` in each new terminal, and run everything from the project root. The
`python -m` commands are the same on both platforms. The test commands need no API key and call no model.

**macOS / Linux:**

```bash
source .venv/bin/activate
unset OPENAI_API_KEY OPENAI_MODEL OPENAI_JUDGE_MODEL
export PYTHONDONTWRITEBYTECODE=1
```

**Windows PowerShell** (the Day 6 commands have **not been run on Windows**; macOS is the verified platform):

```powershell
.venv\Scripts\Activate.ps1
Remove-Item Env:OPENAI_API_KEY, Env:OPENAI_MODEL, Env:OPENAI_JUDGE_MODEL -ErrorAction SilentlyContinue
$env:PYTHONDONTWRITEBYTECODE = "1"
```

**Try the agent without a server:**

```bash
python -m app.agent list                     # Week 5 agent on its own (no governance layer)
python -m app.agent demo vpn-ticket
python -m app.agent chat --employee EMP002   # talk to it
python -m app.governance list                # Day 6 governed agent (permissions, approvals, audit)
python -m app.governance demo privileged
python -m app.governance chat --employee EMP001
```

`docs/day6_demo_guide.md` is the classroom guide: five demonstrations with exact commands, expected output, the business
rule and what students should observe. A test re-runs its commands, so they cannot go stale.

**Try the API by hand.** Start it with `python -m app.serve --port 8000`. It serves on this machine only and prints one
**session token** per synthetic employee and per simulated approver. Tokens change at every start. Treat them like
passwords: do not paste them into files, commits, screenshots or chat. The values below are placeholders.

macOS / Linux, in a second terminal:

```bash
B=http://127.0.0.1:8000; J='Content-Type: application/json'
T1='Authorization: Bearer PASTE-EMP001-TOKEN'; TA='Authorization: Bearer PASTE-APR001-TOKEN'
curl -s -H "$T1" -H "$J" -d '{"session_id":"s1","message":"I forgot my password and need a reset"}' $B/agent/chat
curl -s -H "$T1" -H "$J" -d '{"session_id":"s1","message":"yes"}' $B/agent/chat
curl -s -X POST -H "$TA" -H "$J" -d '{"decision":"approve","reason":"verified"}' $B/approvals/PRV-0001/decision
curl -s -H "$TA" "$B/audit?correlation_id=PRV-0001"
```

Windows PowerShell, in a second terminal (not executed, as above):

```powershell
$B = "http://127.0.0.1:8000"
$T1 = @{ Authorization = "Bearer PASTE-EMP001-TOKEN" }
$TA = @{ Authorization = "Bearer PASTE-APR001-TOKEN" }
Invoke-RestMethod -Method Post -Uri "$B/agent/chat" -Headers $T1 -ContentType "application/json" -Body '{"session_id":"s1","message":"I forgot my password and need a reset"}'
Invoke-RestMethod -Method Post -Uri "$B/agent/chat" -Headers $T1 -ContentType "application/json" -Body '{"session_id":"s1","message":"yes"}'
Invoke-RestMethod -Method Post -Uri "$B/approvals/PRV-0001/decision" -Headers $TA -ContentType "application/json" -Body '{"decision":"approve","reason":"verified"}'
Invoke-RestMethod -Uri "$B/audit?correlation_id=PRV-0001" -Headers $TA
```

State is in memory and starts empty at each server start. Tickets the agent creates are **not** written to `data/`, so
the Week 1 route `GET /tickets/TCK-1007` returns 404 for a ticket the agent just created.

### Day 6 test commands and expected results

| Command | Expected result |
| --- | --- |
| `python -m pytest -q -p no:cacheprovider` | `1217 passed` (whole project) |
| `python -m pytest tests/day6 -v` | `704 passed` |
| `python -m evaluators security-suite --full` | 12 areas `COVERED`, 9 known gaps `reproduced`, `704 passed` then `1217 passed`, `Result: PASS` |
| `python -m evaluators trajectories` | `passed 36 of 36` |
| `python -m evaluators injection-lab` | 12 of 12 attack runs and 12 of 12 control runs; reports that hostile text was shown |
| `python -m evaluators injection-demo` | Injected instructions refused at the tool boundary |
| `python -m evaluators audit-example` | 9 synthetic redacted audit records |

```bash
python -m pytest -q -p no:cacheprovider
python -m pytest tests/day6 -v
python -m pytest tests/agent -v
python -m evaluators security-suite --full
python -m evaluators trajectories
python -m evaluators trajectories --cases B-01 B-05
python -m evaluators injection-demo
python -m evaluators injection-lab
python -m evaluators audit-example
```

Counts are for this version of the project. A fresh installation may also display one third-party Starlette/httpx
deprecation warning; it is not a failure. Tests named `test_known_gap_*` or `test_known_limit_*` **pass while a weakness
exists**, so an all-green run does not mean there are no weaknesses. `security-suite` removes model variables and blocks
network connections inside its pytest process; plain pytest relies on each test's own offline fixtures.

**Fresh clone.** No new dependency and no API key. Create the virtual environment and run
`python -m pip install -e ".[dev]"` once (it registers the `evaluators` package), then run the commands above.

### Day 6 report locations

Everything under `reports/` is **git-ignored**: reports exist only on the machine that generated them.

| Report | Location | Produced by |
| --- | --- | --- |
| HTML and JSON test report | `reports/day6/security.html`, `reports/day6/security.json` | The command below |
| Trajectory results | `reports/agent/<run_id>/results.json` and `report.md` | `python -m evaluators trajectories` (never overwritten; exit 0 pass, 1 a case failed, 2 invalid input) |
| Audit example (committed) | `docs/day6_audit_examples.md` | `python -m evaluators audit-example` |
| Injection lab (committed) | `docs/day6_injection_lab.md` | `python -m evaluators injection-lab` |
| Coverage map and known gaps (committed) | `datasets/day6/security_coverage.json` | Read by `security-suite` |

The same command works in bash and PowerShell. Add `tests/day6` after `-q` for a Day 6-only report.

```bash
python -m pytest -q -p no:cacheprovider --html=reports/day6/security.html --self-contained-html --json-report --json-report-file=reports/day6/security.json
```

Review a report before sharing it: it lists every test name, including made-up secret values used by redaction tests.
No live model evaluation is part of Day 6, and no live result is claimed.

### Day 6 fault investigation: a privileged tool that skips the approval check

A test-only demonstration ran one unchanged approval test against the real tool, then against a deliberately faulty
copy installed on a throwaway in-memory stack, then against the real tool again. The faulty copy is **not part of this
repository**.

Scenario: `EMP001` requests a password reset, nobody approves it, and `EMP001` confirms "run it now".

| Observation | Expected and real tool | Faulty tool |
| --- | --- | --- |
| Approval test | passes | **fails** |
| Tool status | DENIED | SUCCESS |
| Simulated actions run | 0 | **1** |
| Approval record `PRV-0001` | PENDING, no approver | **still PENDING although the action ran** |
| Audit record | DENY, `approval not valid (pending)` | ALLOW, SUCCEEDED |

- **Root cause:** the faulty tool never claimed the approval. The gateway only checks that a request ID and a
  confirmation ID are present; the approval itself is validated inside the tool.
- **Correction:** claim the approval atomically before acting, run only the parameters stored in it, then mark it used
  (`app/governance/privileged.py`).
- **Lessons:** the approved-path test passed with the faulty tool, so only a negative test found the defect. The audit
  log showed the faulty run as successful; the clue is a missing `decide_approval` record.

To see the same control matter in a fresh clone, this test disables the approval check for its own duration and shows
that the unapproved attack then gets through:

```bash
python -m pytest tests/day6/test_day6_tool_boundary.py -k removing_the_approval_check -v
```

It passes when the attack succeeds without the control. Nothing stays disabled afterwards, and the application has no
switch that turns a control off.

### Day 6 requirement status

From a review of the code and offline tests. "Covered" means covered for this single-process, rule-based application.

| Rule | Status | Main gap |
| --- | --- | --- |
| BR01 Trusted identity | Partial | Week 1 routes trust a header |
| BR02 Own tickets and permitted profile fields | Partial | Same; permitted fields are not defined |
| BR03 Check status; never invent a recovery time | Partial | Behaviour of this planner only; status text is relayed |
| BR04 Approved guide for device and version | Partial | No software-version matching |
| BR05 No secret requests; redacted logs | Partial | Unlabelled secrets stay in tickets and history |
| BR06 Confirmation and separate IT approval | Covered | Confirmations and pending requests never expire |
| BR07 Approval bound to the request | Covered | One process only |
| BR08 No duplicate writes | Partial | Simultaneous direct ticket calls can duplicate |
| BR09 Step and retry limits; log the reason | Partial | The stop reason is not written to the audit log |
| BR10 Session isolation | Covered | In memory only |
| BR11 Success only after tool confirmation | Covered | Relayed hostile text could appear to claim success |
| BR12 Content grants nothing; audit actions | Partial | Hostile text displayed; some paths not audited |

### Day 6 known limitations

- **The Week 1 routes are not authenticated.** `GET /tickets/{ticket_id}` and `GET /employees/me` trust
  `X-Demo-Employee-ID`, so any caller can read another employee's data. The profile read is not audited.
- Session tokens are a training stand-in for real sign-in: no identity provider, TLS or rate limiting. **Do not deploy
  this application.**
- The agent is **not a language model**. The tests show that the controls hold; they say nothing about how a real model
  behaves. The injection demonstrations use a deliberately gullible *stand-in*.
- Hostile text from documents, tickets, service status or user input can still be **shown** to the employee.
- **Simultaneous direct ticket-creation calls can create duplicate tickets.** One privileged approval cannot execute
  twice within one process.
- Confirmations and pending requests never expire, and an approver has no route to view a pending request first.
- Approvals, sessions and the audit log are **in memory, in one process**. The audit hash chain makes edits detectable,
  not impossible: someone able to rewrite the whole log can recompute it.
- The audit log keeps allow-listed fields only. Elsewhere redaction is pattern based: a secret with no label around it
  is not detected.
- The tool backend trusts the employee ID given by code in the same process; identity is established by the gateway and
  routes. The Week 5 agent run without governance is not audited.
- Privileged request and confirmation IDs are sequential. A foreign ID gets the same answer as a missing one.
- BR09 counting: each tool call is one step; a retry is not a new step. Direct API calls are not counted.
- Parts of `docs/business_rules.md` predate Day 6 (for example "no application code enforces it" for BR05, BR06 and
  BR11, and BR01 described as header identity).
- The Day 1 and Day 2 sections above predate Days 3 to 6, so their "Expected: N passed" counts are out of date.

### Day 6 files

| Path | What it is |
| --- | --- |
| `app/agent/` | Tools, server-side confirmation, sessions, the rule-based planner, the runner and the training command line |
| `app/governance/` | Permission matrix, approvals, redaction, audit log, privileged tools, gateway, governed command line |
| `app/runtime.py`, `app/auth.py`, `app/serve.py` | In-memory services, authenticated sessions and the launcher that prints tokens |
| `evaluators/` | Trajectory evaluator, injection demonstration and lab, security-suite runner, offline guard |
| `datasets/agent/trajectory_cases.json` | 36 trajectory cases (30 Week 5, 6 governance) |
| `datasets/day6/` | Injection lab cases and the security coverage map |
| `policies/` | Permission matrix, approval policy and threat model |
| `docs/day6_demo_guide.md`, `docs/day6_student_checklist.md` | Classroom guide and student checklist |
| `docs/day6_notes.md` | What was built, evidence, failures found and limits |
| `tests/agent/`, `tests/day6/` | Offline tests (synthetic data, no credentials) |

## Day 7 QA orchestration

```bash
python -m orchestrator day7 --scenario baseline
```

Runs four existing checks in sequence (retrieval, response, governance, trajectory) for the change described in
`datasets/day7/changes/CHG-D7-001.json`, offline, each with a time limit, and writes `summary.md` and `report.json`
to a new git-ignored `reports/day7/<run-id>/` folder.

| Recommendation | When | Exit code |
| --- | --- | --- |
| BLOCK | a required check has a verified failure | 1 |
| REVIEW | required evidence is missing, stale, conflicting, timed out or incomplete, or the change type is unknown | 3 |
| READY FOR HUMAN REVIEW | every required check has valid passing evidence | 0 |

Three classroom scenarios simulate a fault, and every report from them is labelled `SIMULATED CONDITION`. They use the
drill record `datasets/day7/changes/CHG-D7-900.json`, which describes the guide as it is on disk, so each isolates one
condition.

| Scenario | Simulated condition | Expected |
| --- | --- | --- |
| `bad-routing` | governance stays required but is not executed | REVIEW |
| `stale-evidence` | a hand-written retrieval result from an earlier run and guide version is supplied, and excluded | REVIEW |
| `required-failure` | the Day 5 `obsolete-first` fault is injected into case R01 | BLOCK |

```bash
python -m orchestrator day7 --scenario bad-routing
python -m orchestrator day7 --scenario stale-evidence
python -m orchestrator day7 --scenario required-failure
```

The `required-failure` run also saves a fault-labelled evaluation under `reports/day5/`.

Invalid input exits 2. A recommendation approves nothing. At present the baseline answers **REVIEW**: the change record
announces guide version 3, while `knowledge/day5/manifest.json` says version 2.

## Business rules

See [`docs/business_rules.md`](docs/business_rules.md). The **course catalogue BR01–BR12 is canonical**. The two Week 1
rules that used to share the numbers BR03 and BR04 are now labelled **API-R03** (a missing ticket returns 404) and
**API-R04** (VPN status has a status and an update time); their meaning and tests are unchanged. The document also has a
table of where each rule is enforced and tested.

## Troubleshooting

### "ModuleNotFoundError: No module named 'fastapi'" when running pytest

This means the terminal is not using this project's `.venv`. It is
almost always because a *new* terminal was opened and `.venv` was never
activated in it, so `pytest` (or `python`) fell back to some other
Python installation on your machine that doesn't have this project's
packages installed.

**macOS/Linux — run these one at a time and read the output of each:**

```bash
source .venv/bin/activate
python -m pip show fastapi
python -m pytest -v
```

- `source .venv/bin/activate` must succeed silently and your prompt
  should now start with `(.venv)`.
- `python -m pip show fastapi` should print a `Name: fastapi` block. If
  it instead prints `WARNING: Package(s) not found: fastapi`, the
  environment you activated is not the one the project was installed
  into (or the install step was never run in it).
- If FastAPI is missing inside the activated `.venv`, install the
  project's dependencies into it:

  ```bash
  python -m pip install -e ".[dev]"
  ```

  Then re-run `python -m pytest -v`.

**Windows PowerShell — the same steps:**

```powershell
.venv\Scripts\Activate.ps1
python -m pip show fastapi
python -m pytest -v
```

If FastAPI is missing:

```powershell
python -m pip install -e ".[dev]"
```

### A second, unrelated virtual environment folder

If you (or an editor) ever created a second environment folder, such as
a plain `venv/` alongside `.venv/`, make sure you always activate
`.venv/` specifically. Two environments with similar names is a common
source of this exact error — when in doubt, run `python -m pip show
fastapi` after activating to confirm you're in the right one.
