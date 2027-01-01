"""Keeps the answers of the web page on this computer, so that they survive a restart.

Each answer has its own folder with the files that could be downloaded. Nothing is calculated
again: an earlier answer shows what was found then, also if the dataset has changed since.
Only answers are kept, not questions that led to none.
"""

from __future__ import annotations

import json
import re
import shutil
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from datapilot.agent import Run
from datapilot.storage import home, private_folder

MAX_ANSWERS = 500  # the oldest are deleted after that
MAX_BYTES = 500_000_000
_ID = re.compile(r"\d{8}T\d{12}-[0-9a-f]{12}")
_FILE = re.compile(r"report\.html|trace\.json|Q[1-9]\d?\.csv")


@dataclass(frozen=True)
class Kept:
    """One earlier answer, as the page shows it."""

    about: dict[str, Any]
    fragment: str
    files: tuple[str, ...]


class History:
    def __init__(self, folder: Path | None = None) -> None:
        self.folder = folder or home() / "history"
        self._lock = threading.Lock()

    def add(self, run: Run, fragment: str, files: Mapping[str, bytes]) -> str:
        """Save one answer and return its id. Raises ``OSError`` if the disk does not allow it."""
        now = datetime.now(timezone.utc)
        answer_id = f"{now:%Y%m%dT%H%M%S%f}-{run.run_id}"
        about = {
            "id": answer_id, "question": run.question, "saved": now.isoformat(timespec="seconds"),
            "follow_up": run.conversation[-1].reply if run.conversation else "", "dataset": run.dataset_id,
            "bytes": sum(map(len, files.values())) + len(fragment),
        }
        with self._lock:
            private_folder(self.folder)
            draft = self.folder / f"new-{run.run_id}"  # a stopped program leaves no half answer
            draft.mkdir(mode=0o700)
            try:
                for name, data in {**files, "answer.html": fragment.encode(), "about.json": json.dumps(about).encode()}.items():
                    (draft / name).write_bytes(data)
                draft.rename(self.folder / answer_id)
            except OSError:
                shutil.rmtree(draft, ignore_errors=True)
                raise
            self._prune()
        return answer_id

    def list(self) -> list[dict[str, Any]]:
        """What every kept answer is about, the newest first."""
        found = []
        for folder in self._folders():
            try:
                about = json.loads((folder / "about.json").read_text(encoding="utf-8"))
                found.append({key: str(about[key]) for key in ("id", "question", "follow_up", "saved", "dataset")})
            except (OSError, ValueError, KeyError, TypeError):
                continue  # damaged, or deleted in the meantime
        return [about for about in found if _ID.fullmatch(about["id"])]

    def get(self, answer_id: str) -> Kept | None:
        folder = self._folder(answer_id)
        try:
            return folder and Kept(
                json.loads((folder / "about.json").read_text(encoding="utf-8")),
                (folder / "answer.html").read_text(encoding="utf-8"),
                tuple(sorted(path.name for path in folder.iterdir() if _FILE.fullmatch(path.name))))
        except (OSError, ValueError):
            return None

    def file(self, answer_id: str, name: str) -> bytes | None:
        folder = self._folder(answer_id)
        try:
            return (folder / name).read_bytes() if folder and _FILE.fullmatch(name) else None
        except OSError:
            return None

    def delete(self, answer_id: str) -> bool:
        with self._lock:
            folder = self._folder(answer_id)
            if folder:
                shutil.rmtree(folder)
            return bool(folder)

    def clear(self) -> None:
        with self._lock:
            for folder in self._folders():
                shutil.rmtree(folder)

    def _folder(self, answer_id: str) -> Path | None:
        folder = self.folder / answer_id
        return folder if _ID.fullmatch(answer_id) and folder.is_dir() else None

    def _folders(self) -> list[Path]:
        try:
            return sorted((path for path in self.folder.iterdir() if _ID.fullmatch(path.name)), reverse=True)
        except OSError:
            return []

    def _prune(self) -> None:
        total = 0
        for number, folder in enumerate(self._folders(), 1):
            total += sum(path.stat().st_size for path in folder.iterdir())
            if number > 1 and (number > MAX_ANSWERS or total > MAX_BYTES):
                shutil.rmtree(folder)
