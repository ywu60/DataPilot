#!/usr/bin/env python3
"""Ask the web page questions with the real local model, and compare the answers with known figures.

Usage: python3 scripts/check_model.py OUTPUT_FOLDER [CASE ...]

The model must be running (see docs/GUIDE.md). The script starts its own page on a free port and uses it over
HTTP. All questions in eval/website_cases.json take several minutes. The folder gets one file for each
conversation, with the page's replies and the traces. Exits 0 if every conversation ends as expected.
"""

from __future__ import annotations

import argparse
import http.client
import json
import re
import sys
import threading
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from datapilot.local_model import DEADLINE_SECONDS  # noqa: E402
from datapilot.local_planner import LocalPlanner  # noqa: E402
from datapilot.web import HOST, Server, local_page  # noqa: E402

MODEL = "qwen3:4b"
CASES = ROOT / "eval" / "website_cases.json"


class Visitor:
    """One browser session with the page."""

    def __init__(self, port: int) -> None:
        self._host = f"{HOST}:{port}"
        page, html = self._send("GET", "/")
        self._cookie = page.getheader("Set-Cookie").split(";")[0]
        self._token = re.search(rb'name="datapilot-token" content="([^"]+)"', html)[1].decode()

    def _send(self, method: str, path: str, body: str | None = None, **headers: str) -> tuple[Any, bytes]:
        link = http.client.HTTPConnection(self._host, timeout=200)
        try:
            link.request(method, path, body, headers)
            reply = link.getresponse()
            return reply, reply.read()
        finally:
            link.close()

    def say(self, text: str, conversation: dict[str, Any] | None, dataset: str = "retail-demo",
            mode: str = "agent") -> tuple[dict[str, Any], dict[str, Any]]:
        """Ask, or reply in a conversation. Returns what the page gets, and the trace."""
        said = {"question": text} if conversation is None else {
            "conversation": conversation["id"], "turn": conversation["turn"], "reply": text}
        _, raw = self._send("POST", "/analyze", json.dumps({"dataset": dataset, "mode": mode, **said}), **{
            "Origin": f"http://{self._host}", "Content-Type": "application/json",
            "X-DataPilot-Token": self._token, "Cookie": self._cookie})
        page = json.loads(raw)
        if not page.get("downloads"):
            return page, {}
        return page, json.loads(self._send("GET", page["downloads"]["trace.json"], Cookie=self._cookie)[1])


def run(case: dict[str, Any], visitor: Visitor, output: Path) -> bool:
    print(f"\n{case['id']}")
    steps, conversation, requests = [], None, 0
    for text in case["say"]:  # later replies are left out if the page does not ask
        page, trace = visitor.say(text, conversation)
        steps.append({"said": text, "page": page, "trace": trace})
        requests += trace.get("usage", {}).get("model_calls", 0)
        claims = [claim["text"] for claim in trace.get("claims", [])]
        print(f"  you:  {text}\n  page: {page.get('outcome') or page}: {' '.join(claims) or trace.get('planner_message') or ''}")
        conversation = page.get("conversation")
        # Only these cases go on after an answer. In the others, a later reply is for a needless question.
        if not conversation or conversation["follows"] and not case.get("follow_up"):
            break
    right = page.get("outcome") == case["end"] and all(part in " ".join(claims) for part in case.get("shows", []))
    print(f"  {'RIGHT' if right else 'NOT RIGHT, expected ' + ' '.join([case['end'], *case.get('shows', [])])}")
    saved = {"case": case, "right": right, "model_requests": requests, "steps": steps}
    (output / f"{case['id']}.json").write_text(json.dumps(saved, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return right


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("output", type=Path, help="a new folder for the conversations")
    parser.add_argument("cases", nargs="*", metavar="CASE", help="only these, by their id")
    options = parser.parse_args()
    cases = json.loads(CASES.read_text(encoding="utf-8"))
    if unknown := set(options.cases) - {case["id"] for case in cases}:
        parser.error(f"unknown cases: {', '.join(sorted(unknown))}")
    chosen = [case for case in cases if not options.cases or case["id"] in options.cases]
    options.output.mkdir(parents=True)
    page = local_page(MODEL, lambda: LocalPlanner.ready(MODEL), int(DEADLINE_SECONDS) + 15)
    with Server(0, planner=page) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        visitor = Visitor(server.server_port)
        right = sum(run(case, visitor, options.output) for case in chosen)
        server.shutdown()
    print(f"\n{right} of {len(chosen)} conversations ended as expected")
    return 0 if right == len(chosen) else 1


if __name__ == "__main__":
    sys.exit(main())
