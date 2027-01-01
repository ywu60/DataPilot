"""A test server for the browser checks, where some questions are slow or fail on purpose.

Not a test module. ``scripts/check_web.mjs`` starts it and reads the address it prints.
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from stand_in import RULES  # noqa: E402
from datapilot.agent import analyze  # noqa: E402
from datapilot.gateway import Limits  # noqa: E402
from datapilot.web import HOST, Server  # noqa: E402


def run_question(question, dataset, planner, mode):
    if question.startswith("SLOW "):
        time.sleep(1.5)
        question = question.removeprefix("SLOW ")
    if question.startswith("CRASH"):
        raise RuntimeError("private detail /Users/someone")
    if question.startswith("LIMIT "):  # a real failure of the backend: no work is allowed
        return analyze(question.removeprefix("LIMIT "), dataset, planner, mode, Limits(max_steps=1000))
    return analyze(question, dataset, planner, mode)


if __name__ == "__main__":
    with Server(0, run_question, planner=RULES) as server:
        print(f"http://{HOST}:{server.server_port}/", flush=True)
        server.serve_forever()
