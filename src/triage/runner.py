"""Runs pytest programmatically and extracts failure details."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from triage._pytest_plugin import REPORT_ENV_VAR
from triage.context import context_path_reason

_TIMEOUT_EXIT_CODE = 124


@dataclass(frozen=True)
class TestFailure:
    """A captured test failure including traceback and involved files."""

    node_id: str
    traceback: str
    test_file: str | None = None
    test_code: str | None = None
    source_file: str | None = None
    source_code: str | None = None


@dataclass(frozen=True)
class RunResult:
    """Result of a pytest run."""

    exit_code: int
    failures: tuple[TestFailure, ...]
    output: str

    @property
    def passed(self) -> bool:
        """True if pytest exited with code 0."""
        return self.exit_code == 0


def _read_text(path: str | None, root: Path) -> str | None:
    if not path:
        return None
    candidate = Path(path)
    if context_path_reason(candidate, root) is not None:
        return None
    try:
        return candidate.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _load_failures(report_file: Path, root: Path) -> tuple[TestFailure, ...]:
    """Reads the JSON report written by the pytest plugin."""
    try:
        raw = json.loads(report_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ()
    failures: list[TestFailure] = []
    for entry in raw.get("failures", []):
        if not isinstance(entry, dict):
            continue
        test_file = entry.get("test_file") or None
        source_file = entry.get("source_file") or None
        test_code = _read_text(test_file, root)
        source_code = _read_text(source_file, root)
        if test_code is None:
            test_file = None
        if source_code is None:
            source_file = None
        failures.append(
            TestFailure(
                node_id=str(entry.get("node_id", "")),
                traceback=str(entry.get("traceback", "")),
                test_file=test_file,
                test_code=test_code,
                source_file=source_file,
                source_code=source_code,
            )
        )
    return tuple(failures)


def run_pytest(
    paths: Sequence[str] | None = None,
    *,
    rootdir: str | Path | None = None,
    timeout: float | None = 300.0,
) -> RunResult:
    """Runs pytest in a subprocess and returns failure details.

    Args:
        paths: Test paths relative to ``rootdir`` (default: whatever pytest discovers).
        rootdir: Working directory for pytest (default: current directory).
        timeout: Maximum runtime in seconds (``None`` = unlimited).

    Returns:
        ``RunResult`` with exit code, collected failures, and raw pytest output.
        When the exit code is 0, ``failures`` is empty.
    """
    cwd = Path(rootdir).resolve() if rootdir is not None else Path.cwd()
    with tempfile.TemporaryDirectory(prefix="triage-pytest-") as tmp:
        report_file = Path(tmp) / "report.json"
        env = os.environ.copy()
        env[REPORT_ENV_VAR] = str(report_file)
        # triage must be importable in the subprocess (plugin), even without installation.
        plugin_root = str(Path(__file__).resolve().parent.parent)
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [plugin_root, env.get("PYTHONPATH")]))
        command = [
            sys.executable,
            "-m",
            "pytest",
            "--tb=long",
            "--color=no",
            "-p",
            "no:cacheprovider",
            "-p",
            "triage._pytest_plugin",
            *(str(path) for path in (paths or ())),
        ]
        try:
            process = subprocess.run(
                command,
                check=False,
                cwd=str(cwd),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            return RunResult(
                exit_code=_TIMEOUT_EXIT_CODE,
                failures=(),
                output=f"pytest exceeded the timeout of {timeout} seconds.",
            )
        output = (process.stdout or "") + (process.stderr or "")
        if process.returncode == 0:
            return RunResult(exit_code=0, failures=(), output=output)
        return RunResult(
            exit_code=process.returncode,
            failures=_load_failures(report_file, cwd),
            output=output,
        )
