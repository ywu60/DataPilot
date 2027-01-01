"""The page with fixed rules in place of the model, for tests only. DataPilot itself always uses a model.

Run it to get the real page, with real queries, for ``scripts/check_web.mjs``. It uses no model and no GPU.
"""

from __future__ import annotations

import sys
from contextlib import nullcontext
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from datapilot import web  # noqa: E402
from datapilot.history import History  # noqa: E402
from datapilot.local_model import PORT, LocalModel  # noqa: E402
from datapilot.offline import OfflinePlanner  # noqa: E402

RULES = web.PlannerChoice("Test: no LLM", OfflinePlanner, reader="Test page: fixed rules stand in for the model.")

_request = LocalModel._request


def _guarded(self, *args, **options):
    """Automated tests never use the real model, which would be slow and would use the GPU."""
    if self._port == PORT:
        raise AssertionError("a test tried to use the real local model")
    return _request(self, *args, **options)


LocalModel._request = _guarded


def without_model():
    """Lets the command line answer with the fixed rules, unless a test chooses another planner."""
    from datapilot import __main__ as command
    usual = command._planner
    if isinstance(usual, mock.Mock):  # the test has chosen one
        return nullcontext()
    return mock.patch.object(command, "_planner", lambda args: OfflinePlanner() if args.planner == "local" else usual(args))


if __name__ == "__main__":
    web.serve(0, RULES, History())
