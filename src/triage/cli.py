"""Entry point of the triage CLI (Typer)."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Annotated

import typer

from triage.context import collect_context
from triage.runner import RunResult, TestFailure, run_pytest

app = typer.Typer(
    name="triage",
    help="The AI emergency room for your failing tests.",
    no_args_is_help=True,
    add_completion=False,
)


@app.callback()
def main() -> None:
    """Watch a project, run pytest on every change, and let an LLM propose a diff fix."""


def _pick_failure(result: RunResult) -> TestFailure | None:
    failures = result.failures
    candidates = [failure for failure in failures if failure.source_code and failure.source_file]
    return candidates[0] if candidates else (failures[0] if failures else None)


def _print_dry_run(path: str, tests: list[str] | None) -> None:
    """Run tests, then print the exact safe context without calling a model."""
    root = Path(path).resolve()
    result = run_pytest(tests, rootdir=root)
    typer.echo("DRY RUN — no model call will be made.")
    if result.passed:
        typer.echo("Pytest passed; no model context would be sent.")
        return

    failure = _pick_failure(result)
    if failure is None:
        typer.echo("No analyzable failure was found; no model context would be sent.")
        typer.echo(result.output.rstrip())
        return

    report = collect_context(
        root,
        [
            ("source", failure.source_file, failure.source_code),
            ("test", failure.test_file, failure.test_code),
        ],
    )
    typer.echo("")
    typer.echo("Files that would be sent:")
    for item in report.files:
        typer.echo(f"  {item.role:6} {item.relative_path} ({item.byte_count} bytes)")
    for item in report.excluded:
        typer.echo(f"  EXCLUDED {item.role:6} {item.path} — {item.reason}")
    typer.echo(f"Total payload bytes: {report.total_bytes}")
    if not any(item.role == "source" for item in report.files):
        typer.echo("No safe source file remains; the model will not be called.")


@app.command()
def run(
    path: Annotated[str, typer.Argument(help="Project directory to watch and test.")] = ".",
    model: Annotated[
        str | None,
        typer.Option(
            "--model",
            "-m",
            envvar="TRIAGE_MODEL",
            help=(
                "litellm model name, e.g. gpt-4o-mini, "
                "anthropic/claude-3-5-sonnet-20241022 or ollama/qwen2.5-coder:7b."
            ),
        ),
    ] = None,
    tests: Annotated[
        list[str] | None,
        typer.Option(
            "--tests",
            "-t",
            help="Test path relative to PATH (repeatable; default: pytest discovery).",
        ),
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run",
            help="Run pytest and list the exact files and byte count without calling an LLM.",
        ),
    ] = False,
    allow_cloud: Annotated[
        bool,
        typer.Option(
            "--allow-cloud",
            help="Skip the confirmation before sending selected context to a cloud model.",
        ),
    ] = False,
) -> None:
    """Start the TUI emergency room for the given project."""
    from triage.tui import run_tui

    try:
        if not Path(path).is_dir():
            raise FileNotFoundError(f"Project directory does not exist: {Path(path).resolve()}")
        if dry_run:
            _print_dry_run(path, tests)
            return

        selected_model = model or os.environ.get("TRIAGE_MODEL") or "gpt-4o-mini"
        if not selected_model.lower().startswith("ollama/") and not allow_cloud:
            if not sys.stdin.isatty():
                typer.echo(
                    "A cloud model was selected. Re-run with --allow-cloud or use "
                    "an ollama/... model.",
                    err=True,
                )
                raise typer.Exit(code=2)
            typer.confirm(
                f"Triage may send the selected source/test context and traceback to "
                f"the cloud model {selected_model}. Continue?",
                abort=True,
            )
        run_tui(path, test_paths=tests, model=model)
    except FileNotFoundError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc


if __name__ == "__main__":
    app()
