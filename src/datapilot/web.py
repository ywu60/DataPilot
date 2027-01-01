"""A local web page, served to this computer only.

``App`` decides every response and opens no socket, so its rules can be tested alone.
``Server`` adds the network part. There are a few fixed addresses; no request can name
a file, a SQL statement, a planner or a model. The planner is chosen when the server starts.
"""

from __future__ import annotations

import html
import json
import re
import secrets
import socket
import sys
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field, replace
from email.message import Message
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import TCPServer
from typing import Any, Callable

from datapilot import display, insights
from datapilot.agent import MAX_QUESTION_CHARS, ModelError, Run, analyze
from datapilot.conversation import MAX_MODEL_CALLS, MAX_REPLY_CHARS, Conversation, add_usage
from datapilot.datasets import Dataset
from datapilot.export import csv_files
from datapilot.history import History
from datapilot.importing import available
from datapilot.offline import two_quarters
from datapilot.plan import MODES, Planner
from datapilot.report import render_fragment, render_html

HOST = "127.0.0.1"
DEFAULT_PORT = 8765
MAX_BODY_BYTES = 16_000  # enough for the longest question with every character escaped
READ_SECONDS = 10.0  # to receive one whole request
MAX_CONNECTIONS = 16
MAX_SESSIONS = 20
SESSION_SECONDS = 4 * 3600.0  # since the last use
MAX_RESULTS = 50  # for all sessions together
MAX_RESULT_BYTES = 20_000_000
RESULT_SECONDS = 3600.0
MAX_CONVERSATIONS = 5  # waiting for a reply, in one session; a second browser tab has its own
CONVERSATION_SECONDS = 1800.0  # since the last reply

_STATIC = Path(__file__).with_name("static")
_PAGE_POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
_REPORT_POLICY = "default-src 'none'; style-src 'unsafe-inline'; sandbox; frame-ancestors 'none'"
_HTML, _JSON = "text/html; charset=utf-8", "application/json; charset=utf-8"
_FILE = r"(report\.html|trace\.json|Q[1-9]\d?\.csv)"
_RESULT_PATH = re.compile(rf"/results/([A-Za-z0-9_-]{{22}})/{_FILE}")
_KEPT_PATH = re.compile(rf"/history/([0-9]{{8}}T[0-9]{{12}}-[0-9a-f]{{12}})(?:/{_FILE})?")
_CSV = "text/csv; charset=utf-8"
_NEXT_STEP = {
    "clarify": "Change the question and run it again, or start from one of the examples.",
    "refused": "Try a question about recorded sales, orders, units or customers.",
    "rejected": "No answer was given. Try one of the examples.",
    "failed": "No answer was given. Try again, or ask about a shorter period.",
}
_NOTHING_FOUND = "There may be no matching sales. Check the period and the names in your question."
_REPLY = "Reply below in your own words. The model reads your whole conversation again."
_FOLLOW_UP = "The answer above still stands. Try another follow-up, or start a new question."
_NO_MORE = (
    "This conversation has reached its limit. Start a new question that has every detail in it."
)
_AGAIN = "This conversation has ended. Start a new question that has every detail in one sentence."
_OVER = "This conversation has ended or has moved on. Start a new question."
_EXPIRED = "This page is no longer connected to the server. Reload it and try again."


@dataclass(frozen=True)
class PlannerChoice:
    """The planner behind the page. ``make`` returns a new one for each question."""

    label: str
    make: Callable[[], Planner]
    wait_seconds: int = 30  # how long the page waits for a reply
    reader: str = ""  # who reads the question, shown before anything is asked
    about: str = ""
    examples: tuple[tuple[str, str], ...] = ()  # (button, question)


def local_page(name: str, make: Callable[[], Planner], wait_seconds: int) -> PlannerChoice:
    """The page for a model on this computer. It does not know yet whether the model is running."""
    return PlannerChoice(
        f"Local LLM: {name}",
        make,
        wait_seconds,
        reader=f"Local LLM: this page is set up to use {name}.",
        about="This language model on your computer reads your question and each of your replies. If "
        "something is unclear, it asks you. DataPilot then checks its plan against your own words and "
        "calculates the figures itself. Whether the model is running is checked "
        "when you ask. “Recent quarter” means the latest complete quarter in the dataset, "
        "and “recent year” the calendar year in which the data ends.",
        examples=(
            ("Recent quarter", "Show gross sales of the most recent quarter"),
            ("Recent year", "Show gross sales of the most recent year"),
        ),
    )


@dataclass(frozen=True)
class Response:
    status: int
    body: bytes
    content_type: str = _JSON
    headers: tuple[tuple[str, str], ...] = ()


def _problem(status: int, message: str) -> Response:
    return Response(status, json.dumps({"error": message}).encode())


class _Refused(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.response = _problem(status, message)


@dataclass(frozen=True)
class _Question:
    question: str
    dataset_id: str
    mode: str


@dataclass(frozen=True)
class _Reply:
    """An answer to our question. The browser sends no other part of the conversation."""

    conversation_id: str
    turn: int
    text: str
    dataset_id: str
    mode: str


@dataclass
class _Session:
    token: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    used: float = 0.0
    waiting: OrderedDict[str, Conversation] = field(default_factory=OrderedDict)  # oldest first


@dataclass(frozen=True)
class _Result:
    session_id: str
    created: float
    run_id: str
    files: dict[str, bytes]

    @property
    def size(self) -> int:
        return sum(map(len, self.files.values()))


class App:
    """Sessions, stored results and the rules for each address."""

    def __init__(
        self,
        port: int,
        run_question: Callable[..., Run] = analyze,
        clock: Callable[[], float] = time.monotonic,
        history: History | None = None,
        *,
        planner: PlannerChoice,
        datasets: Callable[[], dict[str, Dataset]] = available,
    ) -> None:
        self._planner = planner
        self._history, self._datasets = history, datasets
        self._hosts = {f"{HOST}:{port}", f"localhost:{port}"}
        self._cookie = f"datapilot_{port}"  # browsers share cookies between ports
        self._run_question, self._clock = run_question, clock
        self._sessions: OrderedDict[str, _Session] = OrderedDict()  # least recently used first
        self._results: OrderedDict[str, _Result] = OrderedDict()  # oldest first
        self._state = threading.Lock()
        self._analyzing = threading.Lock()
        self._page = (_STATIC / "index.html").read_text(encoding="utf-8")
        self._insights = (_STATIC / "insights.html").read_text(encoding="utf-8")
        self._assets = {
            "/app.css": ((_STATIC / "app.css").read_bytes(), "text/css; charset=utf-8"),
            "/app.js": ((_STATIC / "app.js").read_bytes(), "text/javascript; charset=utf-8"),
        }

    def respond(
        self, method: str, path: str, headers: Message, read: Callable[[int], bytes]
    ) -> Response:
        """Answer one request. ``read`` returns that many bytes of its body."""
        try:
            return self._route(method, path, headers, read)
        except _Refused as refusal:
            return refusal.response

    def _route(
        self, method: str, path: str, headers: Message, read: Callable[[int], bytes]
    ) -> Response:
        # A page on another site may point its own name at this computer, so the name counts.
        if _only(headers, "Host") not in self._hosts:
            raise _Refused(403, "Open DataPilot at the address shown in the terminal.")
        result = _RESULT_PATH.fullmatch(path)
        kept = _KEPT_PATH.fullmatch(path) if self._history else None
        listed = self._history is not None and path in ("/history", "/history/delete")
        expected = "POST" if path in ("/analyze", "/history/delete") else "GET"
        offered = path.removeprefix("/files/") if path.startswith("/files/") else ""
        if path not in ("/", "/insights", "/analyze", *self._assets) and offered not in insights.FILES and not (result or kept or listed):
            raise _Refused(404, "There is nothing at this address.")
        if method != expected:
            raise _Refused(405, "This address does not accept that kind of request.")
        site = headers.get("Sec-Fetch-Site", "none")
        opened = path in ("/", "/insights") and headers.get("Sec-Fetch-Mode") == "navigate"  # an ordinary link
        if site not in ("none", "same-origin") and not opened:
            raise _Refused(403, "Requests from other websites are not accepted.")
        if path == "/analyze":
            return self._analyze(headers, _read_body(headers, read))
        if path == "/":
            return self._index(headers)
        if path == "/insights":  # the same for everyone, so it needs no session
            page = self._insights.replace("{{content}}", insights.content())
            return Response(200, page.encode(), _HTML, (("Content-Security-Policy", _PAGE_POLICY),))
        if offered:  # also the same for everyone; the names are a fixed list
            found = insights.file(offered)
            if found is None:
                raise _Refused(404, "This file is not finished yet.")
            return Response(200, *found, (("Content-Security-Policy", _REPORT_POLICY),))
        if kept or listed:
            return self._earlier(path, kept, headers, read)
        if result:
            return self._download(headers, *result.groups())
        body, content_type = self._assets[path]
        return Response(200, body, content_type)

    # Sessions

    def _index(self, headers: Message) -> Response:
        with self._state:
            session_id, session = self._session(headers) or (secrets.token_urlsafe(32), _Session())
            session.used = self._clock()
            self._sessions[session_id] = session
            while len(self._sessions) > MAX_SESSIONS:
                self._forget(next(iter(self._sessions)))
        options = "".join(
            f'<option value="{html.escape(d.dataset_id)}" data-dates="{d.first_date} to {d.last_date}" '
            f'data-kind="{"Synthetic" if d.synthetic else "Imported"}" data-year="{d.last_date.year}" '
            f'data-quarters="{"|".join(two_quarters(d.last_date))}">{html.escape(d.dataset_id)}</option>'
            for d in self._datasets().values()
        )
        page = (
            self._page.replace("{{token}}", session.token)
            .replace("{{datasets}}", options)
            .replace("{{max_chars}}", str(MAX_QUESTION_CHARS))
            .replace("{{max_reply}}", str(MAX_REPLY_CHARS))
            .replace("{{planner}}", html.escape(self._planner.label))
            .replace("{{reader}}", html.escape(self._planner.reader or self._planner.label))
            .replace("{{about}}", html.escape(self._planner.about))
            .replace("{{history}}", "on" if self._history else "off")
            .replace("{{wait}}", str(self._planner.wait_seconds))
            .replace("{{examples}}", "".join(
                f'<button type="button" data-question="{html.escape(question)}">'
                f"{html.escape(name)}</button>"
                for name, question in self._planner.examples
            ))
        )
        cookie = f"{self._cookie}={session_id}; HttpOnly; SameSite=Strict; Path=/"
        return Response(200, page.encode(), _HTML,
                        (("Set-Cookie", cookie), ("Content-Security-Policy", _PAGE_POLICY)))

    def _session(self, headers: Message) -> tuple[str, _Session] | None:
        """The caller's live session. Call while holding the state lock."""
        now = self._clock()
        for session_id in [i for i, s in self._sessions.items() if now - s.used > SESSION_SECONDS]:
            self._forget(session_id)
        for part in "; ".join(headers.get_all("Cookie", [])).split(";"):
            name, _, value = part.strip().partition("=")
            if name == self._cookie and value in self._sessions:
                self._sessions.move_to_end(value)
                self._sessions[value].used = now
                return value, self._sessions[value]
        return None

    def _forget(self, session_id: str) -> None:
        del self._sessions[session_id]
        for result_id in [i for i, r in self._results.items() if r.session_id == session_id]:
            del self._results[result_id]

    # Analysis

    def _writer(self, headers: Message) -> tuple[str, _Session]:
        """The session of a request from our own page, which alone knows the token."""
        if _only(headers, "Origin") != f"http://{headers['Host']}":
            raise _Refused(403, "Requests from other websites are not accepted.")
        with self._state:
            found = self._session(headers)
        token = headers.get("X-DataPilot-Token", "")
        if not found or not secrets.compare_digest(token.encode(), found[1].token.encode()):
            raise _Refused(403, _EXPIRED)
        return found

    def _analyze(self, headers: Message, body: bytes) -> Response:
        found = self._writer(headers)
        request = _parse_request(headers, body, self._datasets())
        if not self._analyzing.acquire(blocking=False):
            raise _Refused(503, "Another question is still being analyzed. Try again in a moment.")
        talk, planner = None, None
        try:
            if isinstance(request, _Reply):
                talk = self._claim(found[0], request)
            try:
                planner = self._planner.make()
            except ModelError as error:  # its messages are ours and say what to do
                if talk:
                    self._keep(found[0], talk)  # the same reply can be sent again
                raise _Refused(503, f"There is no answer, because {error}.") from None
            run, waiting = self._converse(talk, request, planner)
            files = {
                "report.html": render_html(run).encode("utf-8"),
                "trace.json": (json.dumps(run.to_dict(), indent=2) + "\n").encode("utf-8"),
                **csv_files(run.queries),
            }
            fragment = render_fragment(run)
            if waiting:
                self._keep(found[0], waiting)
        except _Refused:
            raise
        except Exception as error:  # the page must recover from any failure
            if talk:  # what was already sent counts
                used = planner.usage() if planner else {}
                spent = replace(talk, usage=tuple(add_usage(talk.usage, used).items()))
                self._keep(found[0], spent if spent.open else None)
            _log(f"analysis failed: {type(error).__name__}")
            raise _Refused(500, "Something went wrong, so there is no answer. "
                                "Try again, or restart DataPilot if it keeps happening.") from None
        finally:
            self._analyzing.release()
        if self._history and run.outcome == "answered":
            try:
                self._history.add(run, fragment, files)
            except OSError as error:  # the answer itself is fine
                _log(f"the answer could not be saved: {type(error).__name__}")
        result_id = self._store(_Result(found[0], self._clock(), run.run_id, files))
        answered = run.outcome == "answered"
        next_step = ("" if run.claims else _NOTHING_FOUND) if answered else _NEXT_STEP[run.outcome]
        if waiting and waiting.follows:
            next_step = next_step if answered else _FOLLOW_UP
        elif waiting:
            next_step = _REPLY if run.outcome == "clarify" else (
                "There is no answer yet, and your conversation is kept. Send your reply again, or start a new question.")
        elif talk and run.outcome in ("clarify", "failed"):
            next_step = _NO_MORE
        elif run.outcome == "refused" and run.decided_by == "check" and talk:
            next_step = _AGAIN
        reply: dict[str, Any] = {
            "outcome": run.outcome, "html": fragment, "next_step": next_step,
            "downloads": {name: f"/results/{result_id}/{name}" for name in files} if result_id else {},
            "conversation": waiting and {
                "id": waiting.conversation_id, "turn": waiting.turn, "choices": waiting.choices,
                "replies_left": waiting.replies_left, "follows": waiting.follows,
            },
        }
        return Response(200, json.dumps(reply).encode())

    # Conversations

    def _claim(self, session_id: str, reply: _Reply) -> Conversation:
        """Take the conversation that a reply belongs to, so that no reply is used twice."""
        with self._state:
            session = self._sessions.get(session_id)
            now = self._clock()
            waiting = session.waiting if session else OrderedDict()
            for key in [k for k, c in waiting.items() if now - c.used > CONVERSATION_SECONDS]:
                del waiting[key]
            talk = waiting.get(reply.conversation_id)
            if not talk or talk.turn != reply.turn:
                raise _Refused(409, _OVER)
            del waiting[reply.conversation_id]
            if (talk.dataset_id, talk.mode) != (reply.dataset_id, reply.mode):
                raise _Refused(409, "The dataset or the analysis style has changed. Start a new question.")
            return talk

    def _keep(self, session_id: str, talk: Conversation | None) -> None:
        with self._state:
            session = self._sessions.get(session_id)
            if session and talk:
                session.waiting[talk.conversation_id] = replace(talk, used=self._clock())
                while len(session.waiting) > MAX_CONVERSATIONS:
                    session.waiting.popitem(last=False)

    def _converse(
        self, talk: Conversation | None, request: _Question | _Reply, planner: Planner
    ) -> tuple[Run, Conversation | None]:
        """Analyze a question, or a reply with its whole conversation. Return what still waits, if anything."""
        dataset = self._datasets()[request.dataset_id]
        converses = getattr(planner, "converses", False)
        if isinstance(request, _Question):
            run = self._run_question(request.question, dataset, planner, request.mode)
            if converses:
                run.conversation_usage = dict(run.usage)
            if run.outcome != "answered" and not (converses and run.outcome == "clarify"):
                return run, None
            talk = Conversation(
                secrets.token_urlsafe(16), request.dataset_id, request.mode, run.question, run.planner_message,
                run.decided_by, run.understood, run.ask.choices if run.ask else (), usage=tuple(run.usage.items()))
            return run, talk.answered(run, converses) if run.outcome == "answered" else talk
        if converses:
            planner.requests_allowed = MAX_MODEL_CALLS - talk.model_calls
        run = self._run_question(talk.question, dataset, planner, talk.mode, turns=talk.with_reply(request.text),
                                 **({} if converses else {"earlier": talk.earlier}))
        run.conversation_usage = add_usage(talk.usage, run.usage)
        return run, talk.after(run, run.conversation_usage, converses)

    # Earlier answers

    def _earlier(self, path: str, kept: re.Match[str] | None, headers: Message, read: Callable[[int], bytes]) -> Response:
        """List, show or delete saved answers. They belong to everyone who can open this page."""
        if path == "/history/delete":
            body = _read_body(headers, read)
            self._writer(headers)
            answer_id = _parse_deletion(headers, body)
            try:
                self._history.clear() if answer_id == "all" else self._history.delete(answer_id)
            except OSError:
                raise _Refused(500, "It could not be deleted. Check the folder that the terminal shows.") from None
            return Response(200, json.dumps({"answers": self._history.list()}).encode())
        with self._state:
            if not self._session(headers):
                raise _Refused(403, _EXPIRED)
        if kept is None:
            return Response(200, json.dumps({"answers": self._history.list()}).encode())
        answer_id, name = kept.groups()
        gone = _Refused(404, "This answer is no longer there.")
        if name:
            data = self._history.file(answer_id, name)
            if data is None:
                raise gone
            return _attachment(data, name, answer_id.partition("-")[2])
        answer = self._history.get(answer_id)
        if answer is None:
            raise gone
        return Response(200, json.dumps({
            "outcome": "answered", "html": answer.fragment, "next_step": "", "conversation": None,
            "downloads": {name: f"/history/{answer_id}/{name}" for name in answer.files},
        }).encode())

    def _store(self, result: _Result) -> str:
        """Keep the exact files of this run, dropping the oldest results to make room."""
        if result.size > MAX_RESULT_BYTES:
            return ""
        result_id = secrets.token_urlsafe(16)
        with self._state:
            if result.session_id not in self._sessions:
                return ""
            self._expire_results()
            self._results[result_id] = result
            while (len(self._results) > MAX_RESULTS
                   or sum(r.size for r in self._results.values()) > MAX_RESULT_BYTES):
                self._results.popitem(last=False)
        return result_id

    def _expire_results(self) -> None:
        now = self._clock()
        for result_id in [i for i, r in self._results.items() if now - r.created > RESULT_SECONDS]:
            del self._results[result_id]

    def _download(self, headers: Message, result_id: str, name: str) -> Response:
        with self._state:
            found = self._session(headers)
            self._expire_results()
            result = self._results.get(result_id)
        # The same reply for "unknown" and "not yours" gives nothing away.
        if not found or not result or result.session_id != found[0]:
            raise _Refused(404, "This result is no longer available. Run the question again.")
        return _attachment(result.files[name], name, result.run_id)


def _attachment(data: bytes, name: str, run_id: str) -> Response:
    stem, _, kind = name.rpartition(".")
    part = f"-{stem}" if kind == "csv" else ""
    return Response(
        200, data, {"html": _HTML, "csv": _CSV}.get(kind, _JSON),
        (("Content-Disposition", f'attachment; filename="datapilot-{run_id}{part}.{kind}"'),
         ("Content-Security-Policy", _REPORT_POLICY)),
    )


def _only(headers: Message, name: str) -> str | None:
    """The header's value, or None if it is missing or repeated."""
    values = headers.get_all(name, [])
    return values[0] if len(values) == 1 else None


def _read_body(headers: Message, read: Callable[[int], bytes]) -> bytes:
    length = _only(headers, "Content-Length") or ""
    if headers.get("Transfer-Encoding") is not None or not re.fullmatch("[0-9]{1,9}", length):
        raise _Refused(411, "The request must state its length.")
    if int(length) > MAX_BODY_BYTES:
        raise _Refused(413, "The request is too large.")
    body = read(int(length))
    if len(body) != int(length):
        raise _Refused(400, "The request is incomplete.")
    return body


def _parse_json(headers: Message, body: bytes) -> Any:
    if headers.get_content_type() != "application/json" or _only(headers, "Content-Type") is None:
        raise _Refused(415, "The request must be JSON.")

    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        if len(dict(pairs)) != len(pairs):
            raise ValueError("repeated field")
        return dict(pairs)

    try:
        return json.loads(body.decode("utf-8"), object_pairs_hook=unique)
    except (ValueError, RecursionError):
        raise _Refused(400, "The request is not valid JSON.") from None


def _parse_deletion(headers: Message, body: bytes) -> str:
    """The id of a saved answer, or "all"."""
    data = _parse_json(headers, body)
    answer_id = data.get("delete") if isinstance(data, dict) and len(data) == 1 else None
    if not isinstance(answer_id, str) or answer_id != "all" and not _KEPT_PATH.fullmatch(f"/history/{answer_id}"):
        raise _Refused(400, "The request does not say what to delete.")
    return answer_id


def _parse_request(headers: Message, body: bytes, datasets: dict[str, Dataset]) -> _Question | _Reply:
    """Read a new question or a reply, and refuse anything else."""
    data = _parse_json(headers, body)
    is_reply = isinstance(data, dict) and data.keys() == {"conversation", "turn", "reply", "dataset", "mode"}
    if not is_reply and (not isinstance(data, dict) or not {"question", "dataset"} <= data.keys() <= {
        "question", "dataset", "mode"
    }):
        raise _Refused(400, "The request must have a question, a dataset and nothing else but a mode.")
    dataset_id, mode = data["dataset"], data.get("mode", "agent")
    text, limit = (data["reply"], MAX_REPLY_CHARS) if is_reply else (data["question"], MAX_QUESTION_CHARS)
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= limit:
        raise _Refused(400, f"Enter a {'reply' if is_reply else 'question'} of 1 to {limit} characters.")
    if not isinstance(dataset_id, str) or dataset_id not in datasets:
        raise _Refused(400, "Choose one of the listed datasets.")
    if not isinstance(mode, str) or mode not in MODES:
        raise _Refused(400, "Choose one of the listed modes.")
    if not is_reply:
        return _Question(text, dataset_id, mode)
    conversation_id, turn = data["conversation"], data["turn"]
    if not isinstance(conversation_id, str) or type(turn) is not int:
        raise _Refused(400, "The reply does not say what it belongs to.")
    return _Reply(conversation_id, turn, text, dataset_id, mode)


def _log(message: str) -> None:
    print(f"datapilot web: {display.field(message, 300)}", file=sys.stderr, flush=True)


class _Handler(BaseHTTPRequestHandler):
    server: "Server"
    server_version, sys_version = "DataPilot", ""

    def setup(self) -> None:
        self.timeout = READ_SECONDS
        super().setup()
        # The socket timeout restarts with every byte; this limits the whole request.
        self._deadline = threading.Timer(READ_SECONDS, self._give_up)
        self._deadline.daemon = True
        self._deadline.start()

    def finish(self) -> None:
        self._deadline.cancel()
        super().finish()

    def _give_up(self) -> None:
        try:
            self.connection.shutdown(socket.SHUT_RD)
        except OSError:
            pass  # already closed

    def _answer(self) -> None:
        def read(size: int) -> bytes:
            body = self.rfile.read(size)
            self._deadline.cancel()  # the request has arrived; the rest is our own work
            return body

        self._send(self.server.app.respond(self.command, self.path, self.headers, read))

    do_GET = do_POST = do_HEAD = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = _answer

    def _send(self, response: Response) -> None:
        self.send_response(response.status)
        self.send_header("Content-Type", response.content_type)
        self.send_header("Content-Length", str(len(response.body)))
        for name, value in (
            *response.headers,
            ("Cache-Control", "no-store"),
            ("X-Content-Type-Options", "nosniff"),
            ("Referrer-Policy", "same-origin"),
            ("Cross-Origin-Resource-Policy", "same-origin"),
        ):
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(response.body)

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        """Replace the standard error page, which repeats parts of the request."""
        self._send(_problem(code, HTTPStatus(code).phrase))

    def log_message(self, format: str, *args: Any) -> None:
        """Keep questions and addresses out of the terminal."""


class Server(ThreadingHTTPServer):
    """Listens on this computer only, with a limited number of connections."""

    daemon_threads = True

    def __init__(self, port: int, run_question: Callable[..., Run] = analyze,
                 history: History | None = None, *, planner: PlannerChoice) -> None:
        self._free = threading.BoundedSemaphore(MAX_CONNECTIONS)
        super().__init__((HOST, port), _Handler)
        self.app = App(self.server_port, run_question, planner=planner, history=history)

    def server_bind(self) -> None:
        TCPServer.server_bind(self)  # the usual version looks up this computer's network name
        self.server_name, self.server_port = self.server_address[:2]

    def process_request(self, request: Any, client_address: Any) -> None:
        if not self._free.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._free.release()
            raise

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._free.release()

    def handle_error(self, request: Any, client_address: Any) -> None:
        error = sys.exc_info()[1]
        if not isinstance(error, OSError):  # a browser that closes early is not a problem
            _log(f"request failed: {type(error).__name__}")


def serve(port: int, planner: PlannerChoice, history: History | None = None) -> int:
    """Run until interrupted."""
    with Server(port, planner=planner, history=history) as server:
        print(f"DataPilot is running at http://{HOST}:{server.server_port}/ ({planner.label})")
        kept = f"Answers are saved in {display.field(history.folder)}." if history else "Answers are not saved."
        print(f"{kept}\nOnly this computer can open the page. Press Ctrl+C to stop.", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nStopped.")
    return 0
