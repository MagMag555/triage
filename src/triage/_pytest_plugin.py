"""Internal pytest plugin for triage.

Loaded into the pytest subprocess by :func:`triage.runner.run_pytest` via
``-p triage._pytest_plugin`` and writes failure details as JSON to the path
from the ``TRIAGE_PYTEST_REPORT`` environment variable.
"""

from __future__ import annotations

import ast
import inspect
import json
import os
import textwrap
from pathlib import Path
from typing import Any

import pytest

from triage.context import context_path_reason

REPORT_ENV_VAR = "TRIAGE_PYTEST_REPORT"

_TRIAGE_PACKAGE = Path(__file__).resolve().parent


def _is_test_file(path: Path) -> bool:
    name = path.name.lower()
    return name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py"


def _is_project_source(path: Path | None, root: Path) -> bool:
    """True if ``path`` is a .py source file of the project (not a test)."""
    if path is None or path.suffix != ".py" or not path.is_file() or _is_test_file(path):
        return False
    if context_path_reason(path, root) is not None:
        return False
    resolved = path.resolve()
    try:
        resolved.relative_to(_TRIAGE_PACKAGE)
        return False  # triage internals are not user source files
    except ValueError:
        pass
    try:
        resolved.relative_to(root.resolve())
    except ValueError:
        return False  # outside the project
    return True


def _item_path(item: Any) -> Path | None:
    raw = getattr(item, "path", None)
    if raw is None:
        raw = getattr(item, "fspath", None)
    if raw is None:
        return None
    try:
        return Path(raw).resolve()
    except OSError:
        return Path(raw)


def _traceback_frames(report: Any, root: Path) -> list[Path]:
    """Returns the file paths of all traceback frames in order."""
    longrepr = getattr(report, "longrepr", None)
    reprtraceback = getattr(longrepr, "reprtraceback", None)
    entries = getattr(reprtraceback, "reprentries", None) or []
    frames: list[Path] = []
    for entry in entries:
        loc = getattr(entry, "reprfileloc", None)
        raw = getattr(loc, "path", None)
        if not raw:
            continue
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = root / candidate
        try:
            frames.append(candidate.resolve())
        except OSError:
            continue
    return frames


def _object_source_file(obj: Any) -> Path | None:
    """Determines the source file of an imported module/function/class."""
    try:
        if inspect.ismodule(obj):
            file = getattr(obj, "__file__", None)
            return Path(file) if file else None
        if inspect.isfunction(obj) or inspect.isclass(obj) or inspect.ismethod(obj):
            file = inspect.getsourcefile(inspect.unwrap(obj)) or inspect.getfile(obj)
            return Path(file) if file else None
    except (TypeError, OSError):
        return None
    return None


def _referenced_names(item: Any) -> list[str]:
    """Names used in the failing test function."""
    func = getattr(item, "function", None)
    if func is None:
        return []
    try:
        source = textwrap.dedent(inspect.getsource(func))
        tree = ast.parse(source)
    except (OSError, TypeError, SyntaxError):
        return []
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id not in names:
            names.append(node.id)
    return names


def _resolve_source_file(item: Any, report: Any, root: Path) -> str | None:
    """Finds the affected source file (e.g. ``calculator.py``).

    1. Prefers the last traceback frame that lies in a project source file
       (e.g., when the error is raised inside the function itself).
    2. Otherwise (e.g., ``AssertionError`` in the test): via the imported objects
       referenced in the test (``from demo_app.calculator import add``).
    """
    for frame in reversed(_traceback_frames(report, root)):
        if _is_project_source(frame, root):
            return str(frame)

    module = getattr(item, "module", None)
    if module is None:
        return None
    for name in _referenced_names(item):
        path = _object_source_file(getattr(module, name, None))
        if path is not None:
            resolved = path.resolve()
            if _is_project_source(resolved, root):
                return str(resolved)
    return None


class _Collector:
    """Collects failure details during a pytest run."""

    def __init__(self, report_path: Path, root: Path) -> None:
        self.report_path = report_path
        self.root = root.resolve()
        self.failures: list[dict[str, Any]] = []

    def record_item_failure(self, item: Any, report: Any) -> None:
        if any(entry["node_id"] == report.nodeid for entry in self.failures):
            return  # first failure per test is enough (e.g., no teardown duplicate)
        test_file = _item_path(item)
        if test_file is not None and context_path_reason(test_file, self.root) is not None:
            test_file = None
        self.failures.append(
            {
                "node_id": report.nodeid,
                "when": getattr(report, "when", ""),
                "traceback": getattr(report, "longreprtext", None) or str(report.longrepr),
                "test_file": str(test_file) if test_file else None,
                "source_file": _resolve_source_file(item, report, self.root),
            }
        )

    def record_collect_failure(self, report: Any) -> None:
        nodeid = getattr(report, "nodeid", "") or ""
        head = nodeid.split("::", 1)[0]
        candidate = (self.root / head).resolve() if head else None
        test_file = str(candidate) if candidate is not None and candidate.is_file() else None
        self.failures.append(
            {
                "node_id": nodeid,
                "when": "collect",
                "traceback": getattr(report, "longreprtext", None) or str(report.longrepr),
                "test_file": test_file,
                "source_file": None,
            }
        )

    def write(self) -> None:
        self.report_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"failures": self.failures}
        self.report_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


_collector: _Collector | None = None


def pytest_configure(config: Any) -> None:
    global _collector
    report = os.environ.get(REPORT_ENV_VAR)
    if report:
        _collector = _Collector(Path(report), Path(str(config.rootpath)))


def pytest_unconfigure(config: Any) -> None:
    global _collector
    _collector = None


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: Any, call: Any) -> Any:
    outcome = yield
    report = outcome.get_result()
    if _collector is not None and report.failed:
        _collector.record_item_failure(item, report)


def pytest_collectreport(report: Any) -> None:
    if _collector is not None and report.failed:
        _collector.record_collect_failure(report)


def pytest_sessionfinish(session: Any, exitstatus: int) -> None:
    if _collector is not None:
        _collector.write()
