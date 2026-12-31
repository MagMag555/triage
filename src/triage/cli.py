"""Entry point of the triage CLI (Typer)."""

from __future__ import annotations

from typing import Annotated

import typer

app = typer.Typer(
    name="triage",
    help="The AI emergency room for your failing tests.",
    no_args_is_help=True,
    add_completion=False,
)


@app.callback()
def main() -> None:
    """Watch a project, run pytest on every change, and let an LLM propose a diff fix."""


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
) -> None:
    """Start the TUI emergency room for the given project."""
    from triage.tui import run_tui

    try:
        run_tui(path, test_paths=tests, model=model)
    except FileNotFoundError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc


if __name__ == "__main__":
    app()
