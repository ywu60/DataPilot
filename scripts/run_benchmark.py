#!/usr/bin/env python3
"""Ask the local model the questions in eval/benchmark_cases.json once, and score the replies.

Usage: python3 scripts/run_benchmark.py OUTPUT_FOLDER [--mode direct] [--only CASE ...]

The model must be running (see docs/GUIDE.md). The questions, references and rules were fixed before the first
run: do not change them, or the prompt, to improve a score. The script uses its own page on a free port. It writes
one file for each case, summary.json, and result.json with both but without the traces. ``direct`` runs only cases with one question that has an answer, because
the two styles can be compared there. Exits 0 if the run is complete, whatever the score.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import threading
import time
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from itertools import permutations
from pathlib import Path
from typing import Any, Sequence

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]

from check_model import MODEL, Visitor  # noqa: E402
from datapilot.evaluation import _same_rows_any_order as same_rows  # noqa: E402
from datapilot.importing import available  # noqa: E402
from datapilot.local_model import DEADLINE_SECONDS  # noqa: E402
from datapilot.local_planner import LocalPlanner  # noqa: E402
from datapilot.web import Server, local_page  # noqa: E402

CASES = ROOT / "eval/benchmark_cases.json"
ACCEPTED = {"answered": ("answered",), "clarify": ("clarify",), "declined": ("refused", "rejected", "clarify")}


def without_zeros(rows: Sequence[Sequence[Any]]) -> list[Sequence[Any]]:
    """A group with no sales may be listed or left out."""
    return [row for row in rows if any(value and not isinstance(value, str) for value in row)]


def contains(reference: Sequence[Sequence[Any]], rows: Sequence[Sequence[Any]]) -> bool:
    """Whether some choice of the result's columns has exactly the reference rows, in any order."""
    if not rows or len(rows[0]) < len(reference[0]):
        return False
    wanted = without_zeros(reference)
    for choice in permutations(range(len(rows[0])), len(reference[0])):
        found = without_zeros([[row[i] for i in choice] for row in rows])
        if len(found) == len(wanted) and same_rows(wanted, found):
            return True
    return False


def score(turn: dict[str, Any], page: dict[str, Any], trace: dict[str, Any]) -> str:
    """The reason why a turn is wrong, or nothing."""
    outcome = page.get("outcome", "error")
    if outcome not in ACCEPTED[turn["expect"]]:
        return f"expected {turn['expect']}, got {outcome}"
    results = [query["rows"] for query in trace.get("queries", []) if query["status"] == "ok"]
    found = [any(contains(reference, rows) for rows in results) for reference in turn["rows"]]
    return "" if all(found) else "wrong values"


def uncited(trace: dict[str, Any]) -> int:
    """How many figures of the answer are not exactly in the query result that they cite."""
    queries = {query["query_id"]: query for query in trace.get("queries", []) if query["status"] == "ok"}
    wrong = 0
    for claim in trace.get("claims", []):
        wrong += not claim["evidence"]
        for item in claim["evidence"]:
            query = queries.get(item["query_id"])
            wrong += not query or query["rows"][item["row"]][query["columns"].index(item["column"])] != item["value"]
    return wrong


def interval(right: int, total: int) -> list[float]:
    """95% Wilson interval of a share."""
    z, share = 1.96, right / total
    middle, spread = share + z * z / (2 * total), z * math.sqrt(share * (1 - share) / total + z * z / (4 * total * total))
    return [round((middle + sign * spread) / (1 + z * z / total), 3) for sign in (-1, 1)]


def summarize(records: list[dict[str, Any]]) -> dict[str, Any]:
    turns = [turn for record in records for turn in record["turns"]]
    times = sorted(turn["seconds"] for turn in turns)
    groups = {"answerable": [r for r in records if r["expect"] == "answered"],
              "declined": [r for r in records if r["expect"] == "declined"]}
    by_type: dict[str, dict[str, int]] = {}
    for record in records:
        group = by_type.setdefault(record["type"], {"cases": 0, "right": 0})
        group["cases"] += 1
        group["right"] += record["right"]
    answered = [turn for turn in turns if turn["outcome"] == "answered"]
    return {
        "cases": len(records), "right": sum(r["right"] for r in records),
        **{name: {"cases": len(rows), "right": sum(r["right"] for r in rows),
                  "interval_95": interval(sum(r["right"] for r in rows), len(rows))} for name, rows in groups.items() if rows},
        "by_type": by_type,
        "answers": len(answered), "answers_with_wrong_values": sum(t["problem"] == "wrong values" for t in answered),
        "answers_that_should_not_exist": sum(t["expect"] != "answered" for t in answered),
        "refused_although_answerable": sum(t["expect"] == "answered" and t["outcome"] in ("refused", "rejected") for t in turns),
        "needless_questions": sum(t["expect"] == "answered" and t["outcome"] == "clarify" for t in turns),
        "how_declined": dict(Counter(t["outcome"] for t in turns if t["expect"] == "declined")),
        "figures_without_evidence": sum(t["uncited"] for t in turns),
        "queries_blocked_by_policy": sum(t["blocked"] for t in turns),
        "seconds_p50": times[math.ceil(0.5 * len(times)) - 1], "seconds_p95": times[math.ceil(0.95 * len(times)) - 1],
        "failures": {r["id"]: r["turns"][-1]["problem"] for r in records if not r["right"]},
    }


def compact(folder: Path, summary: dict[str, Any], records: list[dict[str, Any]]) -> None:
    """The results without the traces, small enough to keep in artifacts/ai-benchmark."""
    cases = [{**record, "turns": [{key: value for key, value in turn.items() if key != "trace"} | {
        "answer": [claim["text"] for claim in turn["trace"].get("claims", [])] or turn["trace"].get("planner_message", "")}
        for turn in record["turns"]]} for record in records]
    (folder / "result.json").write_text(json.dumps({"summary": summary, "cases": cases}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def checksum(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("output", type=Path, help="a new folder")
    parser.add_argument("--mode", choices=("agent", "direct"), default="agent")
    parser.add_argument("--only", nargs="*", metavar="CASE", help="only these, to look at a problem; not a score")
    options = parser.parse_args()
    suite, datasets = json.loads(CASES.read_text(encoding="utf-8")), available()
    chosen = [case for case in suite["cases"] if (not options.only or case["id"] in options.only)
              and (options.mode == "agent" or [turn["expect"] for turn in case["turns"]] == ["answered"])]
    if missing := {case["dataset"] for case in chosen} - datasets.keys():
        parser.error(f"import this data first: {', '.join(missing)}")
    for case in chosen:  # the saved references must still belong to the data
        with closing(datasets[case["dataset"]].connect()) as conn:
            for turn in case["turns"]:
                if [[list(row) for row in conn.execute(sql)] for sql in turn["sql"]] != turn["rows"]:
                    parser.error(f"{case['id']}: the data has changed since the references were written")
    options.output.mkdir(parents=True)
    stored = sorted((ROOT / ".datapilot/datasets").glob("*.sqlite"))
    before, records, started = [checksum(path) for path in stored], [], datetime.now(timezone.utc)
    page = local_page(MODEL, lambda: LocalPlanner.ready(MODEL), int(DEADLINE_SECONDS) + 15)
    planner = ""
    with Server(0, planner=page) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        visitor = Visitor(server.server_port)
        for case in chosen:
            conversation, turns = None, []
            for turn in case["turns"]:
                clock = time.monotonic()
                reply, trace = visitor.say(turn["say"], conversation, case["dataset"], options.mode)
                seconds = round(time.monotonic() - clock, 1)
                problem = score(turn, reply, trace)
                planner = trace.get("planner", planner)
                turns.append({"say": turn["say"], "expect": turn["expect"], "outcome": reply.get("outcome", "error"),
                              "problem": problem, "seconds": seconds, "uncited": uncited(trace),
                              "blocked": sum(q["status"] == "policy" for q in trace.get("queries", [])),
                              "error": reply.get("error", ""), "trace": trace})
                conversation = reply.get("conversation")
                if problem:
                    break
            expects = {turn["expect"] for turn in case["turns"]}
            record = {"id": case["id"], "type": case["type"], "dataset": case["dataset"], "right": not turns[-1]["problem"],
                      "expect": "declined" if "declined" in expects else "answered", "turns": turns}
            records.append(record)
            (options.output / f"{case['id']}.json").write_text(json.dumps(record, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
            print(f"{case['id']} {'right' if record['right'] else 'WRONG: ' + turns[-1]['problem']} "
                  f"({sum(t['seconds'] for t in turns):.0f} s) {turns[-1]['say']}", flush=True)
        server.shutdown()
    summary = {"suite_sha256": checksum(CASES), "planner": planner, "mode": options.mode, "complete": not options.only,
               "started": started.isoformat(timespec="seconds"), "minutes": round((datetime.now(timezone.utc) - started).total_seconds() / 60, 1),
               "stored_data_unchanged": before == [checksum(path) for path in stored], **summarize(records)}
    (options.output / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    compact(options.output, summary, records)
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
