"""
Start the API for classroom use and hand out synthetic session tokens.

    python -m app.serve
    python -m app.serve --port 8001

Prints one session token per synthetic employee and per simulated IT approver, then serves on 127.0.0.1 only. The tokens are random for every
run, live in memory, and are meant to be read from this console by the person running the lab. Starting the app any
other way (for example `uvicorn app.main:app`) issues no tokens, so the agent and tool routes cannot be used.
"""

from __future__ import annotations

import argparse
import sys

from app import data, runtime
from app.governance.approvals import load_approvers

HOST = "127.0.0.1"  # loopback only: these are training credentials


def main(argv=None, *, run=None, out=None) -> int:
    out = out or sys.stdout
    parser = argparse.ArgumentParser(prog="python -m app.serve", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=8000)
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0)
    authority = runtime.get_authority()
    print("Synthetic session tokens for this run (send as: Authorization: Bearer <token>)\n", file=out)
    for employee in data.load_employees():
        print(f"  {employee['employee_id']}  {authority.issue(employee['employee_id'])}", file=out)
    print("\nSimulated IT approver tokens (give these only to whoever plays the approver)\n", file=out)
    for approver_id in load_approvers():
        print(f"  {approver_id}  {authority.issue_approver(approver_id)}", file=out)
    print(f"\nServing on http://{HOST}:{args.port}  (Ctrl+C to stop)", file=out, flush=True)
    if run is None:
        import uvicorn
        run = uvicorn.run
    from app.main import app
    run(app, host=HOST, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
