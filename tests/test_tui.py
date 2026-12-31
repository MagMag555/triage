"""Tests for the Textual TUI (headless via run_test/Pilot)."""

from __future__ import annotations

import asyncio
import shutil
import time
from collections.abc import Callable
from pathlib import Path

from textual.pilot import Pilot

from triage.tui import Phase, TriageApp, render_diff, render_traceback

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEMO_APP = PROJECT_ROOT / "demo_app"

FIXED_CALCULATOR = '''"""An intentionally broken module for trying out triage right away."""


def add(a: int, b: int) -> int:
    """Adds two numbers."""
    return a + b


def divide(a: int, b: int) -> float:
    """Divides a by b – raises ZeroDivisionError when b == 0."""
    return a / b
'''


def _fake_completion(
    content: str,
) -> tuple[Callable[..., dict[str, object]], list[dict[str, object]]]:
    calls: list[dict[str, object]] = []

    def completion(**kwargs: object) -> dict[str, object]:
        calls.append(kwargs)
        return {"choices": [{"message": {"content": content}}]}

    return completion, calls


def _widget_text(app: TriageApp, selector: str) -> str:
    return str(app.query_one(selector).content)


def _banner_text(app: TriageApp) -> str:
    return _widget_text(app, "#banner")


async def _wait_until(pilot: Pilot, predicate: Callable[[], bool], timeout: float = 25.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        await pilot.pause(0.05)
    raise AssertionError("Condition was not met within the timeout")


def _copy_demo_app(tmp_path: Path) -> Path:
    target = tmp_path / "demo_app"
    shutil.copytree(
        DEMO_APP,
        target,
        ignore=shutil.ignore_patterns(".pytest_cache", "__pycache__", "*.pyc"),
    )
    return target


def _make_app(root: Path, completion: Callable[..., object]) -> TriageApp:
    return TriageApp(
        root,
        test_paths=["tests"],
        model="fake-model",
        completion=completion,
        watch_debounce_ms=100,
    )


def test_tui_apply_fix_watcher_retest_stabilized(tmp_path: Path) -> None:
    root = _copy_demo_app(tmp_path)
    completion, calls = _fake_completion(FIXED_CALCULATOR)
    app = _make_app(root, completion)

    async def scenario() -> None:
        async with app.run_test(size=(140, 44)) as pilot:
            await _wait_until(pilot, lambda: app.plan is not None)

            assert app.phase is Phase.CRITICAL
            assert len(calls) == 1
            assert "CRITICAL: TEST FAILED" in _banner_text(app)

            traceback_text = _widget_text(app, "#traceback")
            assert "assert add(2, 3) == 5" in traceback_text
            assert "assert -1 == 5" in traceback_text

            diff_text = _widget_text(app, "#diff")
            assert "-    return a - b" in diff_text
            assert "+    return a + b" in diff_text

            files_text = _widget_text(app, "#files")
            assert "src/demo_app/calculator.py" in files_text
            assert "tests/test_calculator.py" in files_text
            assert "TEST FAILED" in _widget_text(app, "#history")

            # Layout: panels visible, left/right and top/bottom cleanly separated
            chart = app.query_one("#chart").region
            right = app.query_one("#right").region
            traceback_panel = app.query_one("#traceback-panel").region
            diff_panel = app.query_one("#diff-panel").region
            assert chart.width > 20 and chart.height > 10
            assert right.width > 40 and right.height > 10
            assert chart.x + chart.width <= right.x
            assert traceback_panel.y + traceback_panel.height <= diff_panel.y
            assert diff_panel.y + diff_panel.height <= app.screen.size.height

            # [A] Apply -> file written -> watcher -> fresh test run -> green
            await pilot.press("a")
            await _wait_until(pilot, lambda: app.phase is Phase.STABILIZED)

            assert (root / "src" / "demo_app" / "calculator.py").read_text(
                encoding="utf-8"
            ) == FIXED_CALCULATOR
            assert "STABILIZED" in _banner_text(app)
            assert "all tests green" in _widget_text(app, "#traceback")
            assert "Patient stable" in _widget_text(app, "#diff")
            history = _widget_text(app, "#history")
            assert "FIX APPLIED" in history
            assert "FILE CHANGE" in history  # the watcher triggered the test run
            assert "STABILIZED" in history
            assert len(calls) == 1  # no further LLM call because the test passes

            await pilot.press("q")

    asyncio.run(scenario())


def test_tui_reject_discards_plan_and_keeps_file(tmp_path: Path) -> None:
    root = _copy_demo_app(tmp_path)
    completion, calls = _fake_completion(FIXED_CALCULATOR)
    app = _make_app(root, completion)
    source = root / "src" / "demo_app" / "calculator.py"
    original = source.read_text(encoding="utf-8")

    async def scenario() -> None:
        async with app.run_test(size=(120, 40)) as pilot:
            await _wait_until(pilot, lambda: app.plan is not None)

            await pilot.press("r")
            await pilot.pause()

            assert app.plan is None
            assert app.phase is Phase.CRITICAL
            assert "discarded" in _widget_text(app, "#diff")
            assert "proposal discarded" in _banner_text(app)
            assert source.read_text(encoding="utf-8") == original
            assert "PROPOSAL DISCARDED" in _widget_text(app, "#history")
            assert len(calls) == 1

            # [A] without a plan must not write anything; [R] again is harmless
            await pilot.press("a")
            await pilot.press("r")
            await pilot.pause()
            assert source.read_text(encoding="utf-8") == original
            assert app.plan is None

            await pilot.press("q")

    asyncio.run(scenario())


def test_tui_layout_against_real_demo_app() -> None:
    """Start the TUI against the real demo_app/ (without Apply) and check the layout."""
    completion, calls = _fake_completion(FIXED_CALCULATOR)
    app = _make_app(DEMO_APP, completion)

    async def scenario() -> None:
        async with app.run_test(size=(140, 44)) as pilot:
            await _wait_until(pilot, lambda: app.plan is not None)

            assert app.phase is Phase.CRITICAL
            assert app.plan is not None
            assert len(calls) == 1
            assert "+    return a + b" in _widget_text(app, "#diff")

            regions = {
                selector: app.query_one(selector).region
                for selector in (
                    "#brand",
                    "#banner",
                    "#chart",
                    "#traceback-panel",
                    "#diff-panel",
                    "Footer",
                )
            }
            for selector, region in regions.items():
                assert region.width > 0 and region.height > 0, selector
            assert regions["#brand"].bottom <= regions["#banner"].y
            assert regions["#banner"].bottom <= regions["#chart"].y
            assert regions["#chart"].x + regions["#chart"].width <= regions["#traceback-panel"].x
            assert regions["#traceback-panel"].bottom <= regions["#diff-panel"].y
            assert regions["#diff-panel"].bottom <= regions["Footer"].y

            # demo_app stays untouched (no Apply)
            calculator = DEMO_APP / "src" / "demo_app" / "calculator.py"
            assert "return a - b" in calculator.read_text(encoding="utf-8")

            await pilot.press("r")
            await pilot.pause()
            await pilot.press("q")

    asyncio.run(scenario())


def test_diff_and_traceback_renderers_use_monitor_colors() -> None:
    diff = render_diff("--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-old\n+new\n")
    diff_styles = {span.style for span in diff.spans}
    assert "bold #34d399 on #052e16" in diff_styles  # + emerald
    assert "bold #f87171 on #2a0b0b" in diff_styles  # - red
    assert "bold #fbbf24" in diff_styles  # @@ amber

    tb = render_traceback(">       assert add(2, 3) == 5\nE       assert -1 == 5\n")
    tb_styles = {span.style for span in tb.spans}
    assert "bold #f87171" in tb_styles
    assert "bold #fecaca" in tb_styles
