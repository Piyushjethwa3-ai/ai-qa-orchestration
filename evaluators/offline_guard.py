"""
Pytest plugin: blocks network connections and removes model variables for the WHOLE test session.

    python -m pytest -p evaluators.offline_guard

It covers this Python process. Child processes started by a test inherit the cleaned environment but not the
socket block.
"""

import os
import socket

MODEL_VARIABLES = ("OPENAI_API_KEY", "OPENAI_MODEL", "OPENAI_JUDGE_MODEL", "DAY4_MODEL")
_NETWORK = (socket.AF_INET, socket.AF_INET6)


class NetworkBlocked(RuntimeError):
    pass


def _refuse(*args, **kwargs):
    raise NetworkBlocked("Network access is disabled for this offline test run.")


def pytest_configure(config):
    for variable in MODEL_VARIABLES:
        os.environ.pop(variable, None)
    for name in ("connect", "connect_ex"):
        original = getattr(socket.socket, name)

        def guarded(self, address, _original=original):
            if self.family in _NETWORK:
                _refuse()
            return _original(self, address)

        setattr(socket.socket, name, guarded)
    socket.create_connection = _refuse
    socket.getaddrinfo = _refuse
