"""Tests for the Typer entry point (`triage run ...`)."""

from __future__ import annotations

from typing import Any

import pytest
from typer.testing import CliRunner

from triage.cli import app

runner = CliRunner()


def test_run_is_a_registered_subcommand() -> None:
    result = runner.invoke(app, ["run", "--help"])

    assert result.exit_code == 0, result.output
    assert "--model" in result.output
    assert "--tests" in result.output
    assert "--help" in result.output


def test_run_passes_path_model_and_tests_to_tui(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: dict[str, Any] = {}

    def fake_run_tui(
        path: str,
        *,
        test_paths: list[str] | None = None,
        model: str | None = None,
    ) -> None:
        calls.update(path=path, test_paths=test_paths, model=model)

    monkeypatch.setattr("triage.tui.run_tui", fake_run_tui)

    result = runner.invoke(
        app,
        [
            "run",
            "demo_app",
            "--model",
            "ollama/qwen2.5-coder:7b",
            "--tests",
            "tests",
            "--tests",
            "tests/unit",
        ],
    )

    assert result.exit_code == 0, result.output
    assert calls == {
        "path": "demo_app",
        "test_paths": ["tests", "tests/unit"],
        "model": "ollama/qwen2.5-coder:7b",
    }


def test_run_defaults_to_current_directory_and_environment_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: dict[str, Any] = {}

    def fake_run_tui(
        path: str,
        *,
        test_paths: list[str] | None = None,
        model: str | None = None,
    ) -> None:
        calls.update(path=path, test_paths=test_paths, model=model)

    monkeypatch.setattr("triage.tui.run_tui", fake_run_tui)
    monkeypatch.setenv("TRIAGE_MODEL", "openrouter/openai/gpt-4o-mini")

    result = runner.invoke(app, ["run", "--allow-cloud"])

    assert result.exit_code == 0, result.output
    assert calls == {
        "path": ".",
        "test_paths": None,
        "model": "openrouter/openai/gpt-4o-mini",
    }


def test_run_reports_missing_project_directory() -> None:
    result = runner.invoke(app, ["run", "definitely-not-a-real-directory"])

    assert result.exit_code == 1
    assert "Error:" in result.output
    assert "definitely-not-a-real-directory" in result.output
