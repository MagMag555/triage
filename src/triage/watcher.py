"""Watches for file changes via watchfiles."""

from __future__ import annotations

import asyncio
import inspect
import threading
from collections.abc import Awaitable, Callable, Iterable, Sequence
from pathlib import Path

from watchfiles import Change, awatch
from watchfiles import watch as _sync_watch

AsyncChangeCallback = Callable[[set[Path]], Awaitable[None] | None]
SyncChangeCallback = Callable[[set[Path]], None]

IGNORED_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".idea",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        ".venv",
        ".vscode",
        "__pycache__",
        "node_modules",
        "venv",
    }
)
IGNORED_SUFFIXES = frozenset({".pyc", ".pyo", ".pyd"})


def is_relevant_change(change: Change, path: str) -> bool:
    """watchfiles filter: ignores VCS/cache directories and editor temp files."""
    candidate = Path(path)
    if any(part in IGNORED_DIRS for part in candidate.parts):
        return False
    if candidate.suffix in IGNORED_SUFFIXES:
        return False
    return not candidate.name.endswith(("~", ".swp", ".swx"))


def _changed_paths(changes: Iterable[tuple[Change, str]]) -> set[Path]:
    return {Path(raw).resolve() for _, raw in changes}


def _resolve_roots(paths: Sequence[str | Path]) -> list[Path]:
    roots = [Path(path).resolve() for path in paths]
    missing = [str(root) for root in roots if not root.exists()]
    if missing:
        raise FileNotFoundError(f"Watch path does not exist: {', '.join(missing)}")
    return roots


async def awatch_paths(
    paths: Sequence[str | Path],
    on_change: AsyncChangeCallback,
    *,
    debounce_ms: int = 300,
    stop_event: asyncio.Event | None = None,
) -> None:
    """Watches ``paths`` asynchronously and calls ``on_change`` on changes.

    ``on_change`` receives the set of changed files and may be sync or async.
    Runs until ``stop_event`` is set or the task is cancelled.
    """
    roots = _resolve_roots(paths)
    async for changes in awatch(
        *roots,
        watch_filter=is_relevant_change,
        debounce=debounce_ms,
        stop_event=stop_event,
    ):
        result = on_change(_changed_paths(changes))
        if inspect.isawaitable(result):
            await result


def watch_paths(
    paths: Sequence[str | Path],
    on_change: SyncChangeCallback,
    *,
    debounce_ms: int = 300,
    stop_event: threading.Event | None = None,
) -> None:
    """Synchronous variant of :func:`awatch_paths` (blocks until ``stop_event``)."""
    roots = _resolve_roots(paths)
    for changes in _sync_watch(
        *roots,
        watch_filter=is_relevant_change,
        debounce=debounce_ms,
        stop_event=stop_event,
    ):
        on_change(_changed_paths(changes))
