"""Command line: ``python3 -m datapilot`` with ``ask "..."``, ``web``, ``import``, ``datasets`` or ``evaluate``."""

from __future__ import annotations

import argparse
import json
import platform
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any, NoReturn, Sequence

from datapilot.agent import ModelError, Turn, analyze
from datapilot.conversation import MAX_REPLIES, MAX_REPLY_CHARS
from datapilot.display import field
from datapilot.evaluation import SPLITS, SuiteError, evaluate, load_cases, run_references
from datapilot.evidence import SYMBOLS
from datapilot.export import csv_files
from datapilot.history import History
from datapilot.importing import DATE_ORDERS, HEADERS, available, import_csv
from datapilot.llm import HttpChatModel, LlmPlanner
from datapilot.local_model import DEADLINE_SECONDS, DEFAULT_MODEL, LocalModel
from datapilot.local_planner import LocalPlanner
from datapilot.offline import OfflinePlanner
from datapilot.plan import MODES, Planner
from datapilot.report import render_html, render_text
from datapilot.web import DEFAULT_PORT, local_page, serve


class _Parser(argparse.ArgumentParser):
    """Reports bad arguments without letting their text control the terminal."""

    def error(self, message: str) -> NoReturn:
        self.exit(2, f"{self.format_usage()}{self.prog}: error: {field(message, 300)}\n")

    def _check_value(self, action: argparse.Action, value: Any) -> None:
        # The standard message escapes the value itself, and error() would do so again.
        if action.choices is not None and value not in action.choices:
            raise argparse.ArgumentError(
                action, f"invalid choice: {value} (choose from {', '.join(action.choices)})"
            )


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="datapilot", description="Evidence-grounded analytics.")
    commands = parser.add_subparsers(dest="command", required=True)

    which = ("a language model on this computer (default), or the model set by DATAPILOT_BASE_URL and "
             "DATAPILOT_MODEL, which may cost money")
    local = argparse.ArgumentParser(add_help=False)
    local.add_argument(
        "--local-model", default=DEFAULT_MODEL, metavar="NAME",
        help=f"the model on this computer (default {DEFAULT_MODEL}); see scripts/local_model.sh",
    )

    ask = commands.add_parser("ask", parents=[local], help="answer one question")
    ask.add_argument("--planner", choices=("local", "llm"), default="local", help=which)
    ask.add_argument("question")
    ask.add_argument("--dataset", choices=tuple(available()), default="retail-demo")
    ask.add_argument("--mode", choices=MODES, default="agent")
    ask.add_argument("--show-sql", action="store_true", help="print the SQL of each query")
    ask.add_argument("--save", type=Path, metavar="FOLDER",
                     help="also write an HTML report, a JSON trace and the results as CSV here")

    web = commands.add_parser("web", parents=[local], help="open a local web page to ask questions")
    web.add_argument("--port", type=_port, default=DEFAULT_PORT,
                     help=f"a port from 1024 to 65535, or 0 for any free one (default {DEFAULT_PORT})")

    web.add_argument("--no-history", action="store_true", help="do not save answers on this computer")

    load = commands.add_parser("import", help="load your own sales from a CSV file")
    load.add_argument("file", type=Path)
    load.add_argument("--name", required=True, help="the name of the new dataset, such as my-shop")
    load.add_argument("--currency", choices=tuple(SYMBOLS), default="USD")
    load.add_argument("--column", action="append", default=[], metavar="PART=HEADER",
                      help=f"which column holds a part, if it is not recognized. Parts: {', '.join(HEADERS)}")
    load.add_argument("--dates", choices=DATE_ORDERS, default="", help="the order of day, month and year")
    load.add_argument("--encoding", default="utf-8-sig", help="the text encoding, such as cp1252 (default UTF-8)")
    load.add_argument("--replace", action="store_true", help="replace an imported dataset of the same name")

    commands.add_parser("datasets", help="list the datasets")

    score = commands.add_parser("evaluate", parents=[local], help="score both modes")
    score.add_argument("--planner", choices=("local", "llm", "offline"), default="local",
                       help=f"{which}. \"offline\" tests the program itself, without a model")
    score.add_argument("--cases", type=Path, default=Path("eval/cases.json"))
    score.add_argument("--split", choices=SPLITS, default="dev")
    score.add_argument("--output", type=Path, required=True, metavar="FOLDER")
    return parser


def _port(text: str) -> int:
    # Plain digits without leading zeros. The pattern also limits the length before int().
    if text == "0" or (re.fullmatch("[1-9][0-9]{3,4}", text) and 1024 <= int(text) <= 65535):
        return int(text)
    raise argparse.ArgumentTypeError(
        "must be 0 or a number from 1024 to 65535, without leading zeros"
    )


def _planner(args: argparse.Namespace) -> Planner:
    if args.planner == "local":
        return LocalPlanner.ready(args.local_model)
    return LlmPlanner(HttpChatModel.from_env()) if args.planner == "llm" else OfflinePlanner()


def _web(args: argparse.Namespace) -> int:
    history = None if args.no_history else History()
    name = LocalModel(args.local_model).name  # refuses a name that cannot be used
    return serve(args.port, local_page(
        name, lambda: LocalPlanner.ready(name), int(DEADLINE_SECONDS) + 15), history)


def _ask(args: argparse.Namespace) -> int:
    dataset, planner, turns = available()[args.dataset], _planner(args), ()
    run = analyze(args.question, dataset, planner, args.mode)
    print(render_text(run, args.show_sql))
    # In a terminal, a question of the model can be answered. A script gets only the question.
    while run.outcome == "clarify" and getattr(planner, "converses", False) and len(turns) < MAX_REPLIES and sys.stdin.isatty():
        try:
            reply = input("\nYour reply (empty to stop): ").strip()[:MAX_REPLY_CHARS]
        except EOFError:
            break
        if not reply:
            break
        turns = (*turns, Turn(run.planner_message, reply, run.decided_by, run.understood))
        run = analyze(args.question, dataset, planner, args.mode, turns=turns)
        print(render_text(run, args.show_sql))
    if args.save:
        args.save.mkdir(parents=True, exist_ok=True)
        page = args.save / f"{run.run_id}.html"
        page.write_text(render_html(run), encoding="utf-8", errors="backslashreplace")
        page.with_suffix(".json").write_text(
            json.dumps(run.to_dict(), indent=2) + "\n", encoding="utf-8"
        )
        for name, data in csv_files(run.queries).items():
            page.with_name(f"{run.run_id}-{name}").write_bytes(data)
        print(f"\nReport: {field(page.resolve())}")
    return 1 if run.outcome in ("failed", "rejected") else 0


def _import(args: argparse.Namespace) -> int:
    columns = {}
    for text in args.column:
        part, sign, header = text.partition("=")
        if not sign or part in columns:
            raise ValueError("write each --column once, as PART=HEADER")
        columns[part] = header
    done = import_csv(args.file, args.name, args.currency, columns, args.dates, args.encoding, args.replace)
    data = done.dataset
    print(f"Imported {done.kept:,} of {done.lines:,} lines as {data.dataset_id}, {data.first_date} to {data.last_date}.")
    print("Columns: " + ", ".join(f"{part} = {field(header, 80)}" for part, header in done.columns.items()))
    for note in data.notes:
        print(f"- {field(note)}")
    print(f'\nAsk: python3 -m datapilot ask "Show gross sales by region" --dataset {data.dataset_id}')
    return 0


def _datasets() -> int:
    for data in available().values():
        kind = "synthetic" if data.synthetic else f"imported, {data.currency}"
        print(f"{data.dataset_id}  {data.first_date} to {data.last_date}  ({kind})")
    return 0


def _evaluate(args: argparse.Namespace) -> int:
    info, cases = load_cases(args.cases, args.split)
    # Reject an unusable suite before contacting a planner or writing any result.
    run_references(cases, info["dataset_id"])
    planner = _planner(args)
    scored = [evaluate(cases, info["dataset_id"], planner, mode) for mode in MODES]
    args.output.mkdir(parents=True, exist_ok=True)
    for mode, (records, summary) in zip(MODES, scored):
        lines = "".join(json.dumps(record) + "\n" for record in records)
        (args.output / f"{args.split}-{mode}.jsonl").write_text(lines, encoding="utf-8")
        print(f"{mode:7} {summary['succeeded']}/{summary['cases']} cases succeeded")
        for case_id, failure in summary["failures"].items():
            print(f"        {field(case_id)}: {field(failure)}")
    report = {
        **info,
        "python": platform.python_version(),
        "sqlite": sqlite3.sqlite_version,
        "configurations": [summary for _, summary in scored],
    }
    summary_path = args.output / f"{args.split}-summary.json"
    summary_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Saved to {field(args.output.resolve())}")
    return 0


def _describe(error: Exception) -> str:
    """One printable line, with each untrusted part escaped exactly once."""
    if isinstance(error, SuiteError):
        return str(error)  # already safe
    if isinstance(error, OSError) and error.strerror:
        path = "" if error.filename is None else f": {field(error.filename, 300)}"
        return f"{field(error.strerror)}{path}"
    return field(error, 500)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "web":
            return _web(args)
        if args.command == "import":
            return _import(args)
        if args.command == "datasets":
            return _datasets()
        return _ask(args) if args.command == "ask" else _evaluate(args)
    except (ModelError, ValueError, OSError) as error:
        print(f"datapilot: {_describe(error)}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
