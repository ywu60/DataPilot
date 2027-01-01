"""The pipeline stops at the first failure, and every step exists."""

from __future__ import annotations

import importlib.util
import subprocess
from types import SimpleNamespace

import pytest

from analytics import pipeline


def test_every_step_is_a_module():
    assert all(importlib.util.find_spec(f"analytics.{step[0]}") for step in pipeline.STEPS)


def test_it_stops_at_the_first_failure(monkeypatch, capsys):
    ran = []

    def fake(command, cwd):
        ran.append(command[2])
        return SimpleNamespace(returncode=3 if command[2] == "analytics.reconcile" else 0)

    monkeypatch.setattr(pipeline.subprocess, "run", fake)
    assert pipeline.main(["--from", "run_sql"]) == 3
    assert ran == ["analytics.run_sql", "analytics.reconcile"]
    assert "reconcile failed" in capsys.readouterr().err


def test_git_hides_no_source_file():
    """A rule for the folder of the AI model once hid all dbt models, so a fresh copy had no warehouse."""
    folders = ["analytics", "artifacts", "docs", "eval", "infra", "scripts", "src", "tests"]
    found = subprocess.run(["git", "ls-files", "-oi", "--exclude-standard", *folders], cwd=pipeline.ROOT, capture_output=True, text=True)
    if found.returncode:
        pytest.skip("not a Git folder")
    hidden = [name for name in found.stdout.splitlines() if "__pycache__" not in name and not name.endswith((".env", ".DS_Store", ".user.yml"))]
    assert hidden == []
