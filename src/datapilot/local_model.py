"""Connection to a language model that runs on this computer, through Ollama.

The address is fixed to 127.0.0.1, so no setting, question or reply can send a request
anywhere else. Proxies and redirects are not used, and no key is read or sent. Ollama can
itself pass requests on to its cloud service, so a model is used only if Ollama reports
that its cloud features are switched off and the model has no remote address.
``scripts/local_model.sh`` starts it that way.
"""

from __future__ import annotations

import http.client
import json
import re
import socket
import threading
import time
from dataclasses import dataclass
from typing import Any, Mapping

from datapilot.agent import ModelError
from datapilot.llm import Reply

HOST, PORT = "127.0.0.1", 11434
DEFAULT_MODEL = "qwen3:4b"
DEADLINE_SECONDS = 120.0  # for one question, with any corrections of its SQL
CHECK_SECONDS = 5.0
CONTEXT_TOKENS = 9216
OUTPUT_TOKENS = 1024
MAX_PROMPT_BYTES = 27_000
MAX_REPLY_BYTES = 1_000_000
# Temperature 0 and a fixed seed make answers more repeatable, though not guaranteed.
OPTIONS = {"num_ctx": CONTEXT_TOKENS, "num_predict": OUTPUT_TOKENS, "temperature": 0, "seed": 1}

_NAME = re.compile(r"[a-z0-9][a-z0-9._-]{0,60}(?::[a-z0-9][a-z0-9._-]{0,60})?")
_SETUP = "In the project folder, run: bash scripts/local_model.sh"


class LocalModelUnavailable(ModelError):
    """The model cannot be used at all. The message says what to do."""


@dataclass(frozen=True)
class InstalledModel:
    name: str
    digest: str
    quantization: str
    runtime: str

    @property
    def label(self) -> str:
        return f"{self.name}@{self.digest[:12]}"


class LocalModel:
    """One question's access to the model. Make a new one, or call ``start``, per question."""

    def __init__(self, name: str = DEFAULT_MODEL, port: int = PORT,
                 deadline_seconds: float = DEADLINE_SECONDS) -> None:
        if not _NAME.fullmatch(name) or "cloud" in name:
            raise LocalModelUnavailable("the local model needs a plain name such as qwen3:4b")
        self.name = name if ":" in name else f"{name}:latest"
        self._port = port  # only tests use another one
        self._seconds = deadline_seconds
        self.start()

    def start(self) -> None:
        """Begin the time limit that all requests for one question share."""
        self._deadline = time.monotonic() + self._seconds

    def check(self) -> InstalledModel:
        """Confirm that the model is installed and that nothing can leave this computer."""
        limit = time.monotonic() + CHECK_SECONDS
        status = self._request("GET", "/api/status", None, limit)
        cloud = status.get("cloud")
        if not isinstance(cloud, dict) or cloud.get("disabled") is not True:
            raise LocalModelUnavailable(
                "the local model server could forward questions to a cloud service. Stop it. "
                f"{_SETUP} serve"
            )
        models = self._request("GET", "/api/tags", None, limit).get("models")
        found = [m for m in models if isinstance(m, dict) and m.get("name") == self.name] \
            if isinstance(models, list) else []
        if len(found) != 1:
            raise LocalModelUnavailable(
                f"the model {self.name} is not installed. {_SETUP} setup"
            )
        digest, details = found[0].get("digest"), found[0].get("details")
        if any(str(key).startswith("remote") and value for key, value in found[0].items()):
            raise LocalModelUnavailable(f"{self.name} runs on another computer, so it is not used")
        if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
            raise LocalModelUnavailable(f"the installed model {self.name} cannot be identified")
        version = self._request("GET", "/api/version", None, limit).get("version")
        quantization = details.get("quantization_level") if isinstance(details, dict) else None
        return InstalledModel(self.name, digest, str(quantization)[:20], str(version)[:20])

    def complete(self, system: str, user: str, schema: Mapping[str, Any]) -> Reply:
        """Ask once. The runtime lets the model write only text that fits ``schema``."""
        body = json.dumps({
            "model": self.name,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "format": schema,
            "stream": False,
            "think": False,
            "truncate": False,  # refuse a question that does not fit, instead of cutting it
            "shift": False,
            "options": OPTIONS,
        }).encode()
        if len(body) > MAX_PROMPT_BYTES:
            raise ModelError("the question is too long for the local model")
        return self._read(self._request("POST", "/api/chat", body, self._deadline))

    def _read(self, data: dict[str, Any]) -> Reply:
        if any(key.startswith("remote") and value for key, value in data.items()):
            raise ModelError("the reply came from another computer")
        message = data.get("message")
        if data.get("done") is not True or data.get("model") != self.name or not isinstance(
            message, dict
        ):
            raise ModelError("the local model gave an incomplete reply")
        text = message.get("content")
        if data.get("done_reason") != "stop":
            raise ModelError("the local model's reply was cut off", str(text))
        if not isinstance(text, str) or not text.strip():
            raise ModelError("the local model's reply contained no text")
        counts = [data.get(key) for key in ("prompt_eval_count", "eval_count")]
        return Reply(text, *(n if type(n) is int and n >= 0 else 0 for n in counts))

    def _request(self, method: str, path: str, body: bytes | None, limit: float) -> dict[str, Any]:
        """Send one request, never repeated, that ends by ``limit`` whatever the server does."""
        remaining = limit - time.monotonic()
        if remaining <= 0:
            raise self._too_slow()
        connection = http.client.HTTPConnection(HOST, self._port, timeout=remaining)
        expired = threading.Event()

        def stop() -> None:  # a server that sends one byte at a time never reaches a timeout
            expired.set()
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:  # it has already ended
                pass

        try:
            connection.connect()
            sock = connection.sock  # the connection forgets it while a reply is still being read
            timer = threading.Timer(max(0.0, limit - time.monotonic()), stop)
            timer.daemon = True
            timer.start()
            try:
                connection.request(method, path, body, {"Content-Type": "application/json"})
                with connection.getresponse() as response:
                    raw = response.read(MAX_REPLY_BYTES + 1)
            finally:
                timer.cancel()
        except (OSError, ValueError, http.client.HTTPException) as error:
            if expired.is_set() or isinstance(error, TimeoutError):
                raise self._too_slow() from None
            if isinstance(error, ConnectionRefusedError):
                raise LocalModelUnavailable(
                    f"the local model is not running. {_SETUP} serve"
                ) from None
            raise ModelError(
                f"the local model could not be used ({type(error).__name__})"
            ) from None
        finally:
            connection.close()
        if expired.is_set():
            raise self._too_slow()
        if response.status != 200:
            raise ModelError(f"the local model answered with HTTP status {response.status}")
        if len(raw) > MAX_REPLY_BYTES:
            raise ModelError("the local model's reply was too long")
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError):
            data = None
        if not isinstance(data, dict):
            raise ModelError("the local model's reply was not readable")
        return data

    def _too_slow(self) -> ModelError:
        return ModelError(f"the local model did not finish within {self._seconds:.0f} seconds")
