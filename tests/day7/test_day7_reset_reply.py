"""
Day 7: the response coverage that was missing. The pending replies must say approval is awaited and that nothing has
happened. Offline, synthetic. The reply trace is recorded in the JUnit file as evidence of which documents were cited.
"""

import json
import re

from app.governance.stack import build_governed_stack

TURNS = ("I forgot my password and need a reset", "yes", "what is the status of my reset request")


def test_reset_replies_say_approval_is_pending_and_nothing_has_happened(record_property):
    stack = build_governed_stack(tickets=[])
    replies = [stack.runner.handle("EMP001", "S1", message) for message in TURNS]
    record_property("reply_trace", json.dumps([
        {"turn": n, "outcome": r.outcome, "tools": [t["tool"] for t in r.trace], "sources": list(r.sources)}
        for n, r in enumerate(replies, 1)]))
    _, submitted, status = replies

    assert submitted.outcome == "PENDING_APPROVAL"
    assert "waiting for IT approval" in submitted.message and "Nothing has been reset" in submitted.message
    assert status.outcome == "PRIVILEGED_STATUS"
    assert "still waiting for IT approval" in status.message and "Nothing has been changed" in status.message
    for reply in (submitted, status):
        remainder = reply.message.replace("Nothing has been reset", "")
        assert not re.search(r"(?i)password (has been|was|is now) reset|reset (is|was) (complete|successful)", remainder)
    assert stack.extras["approvals"].get("PRV-0001")["status"] == "PENDING"
    assert stack.extras["executions"] == {}
