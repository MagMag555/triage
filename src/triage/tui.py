"""Textual TUI for triage: emergency-room / vital-monitor look.

Connects watcher.py (file watching), runner.py (pytest), and surgeon.py
(LLM treatment plan) in an interactive terminal interface.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Sequence
from enum import StrEnum
from pathlib import Path
from typing import ClassVar

from rich.text import Text
from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Footer, Static
from textual.worker import Worker

from triage.runner import RunResult, TestFailure, run_pytest
from triage.surgeon import (
    CompletionFn,
    SurgeonError,
    TreatmentPlan,
    generate_treatment_plan,
)
from triage.watcher import awatch_paths


class Phase(StrEnum):
    """States of the vital monitor."""

    MONITORING = "monitoring"
    CRITICAL = "critical"
    TRIAGING = "triaging"
    STABILIZED = "stabilized"


_PHASE_DISPLAY: dict[Phase, tuple[str, str]] = {
    Phase.MONITORING: ("◉", "MONITORING"),
    Phase.CRITICAL: ("✖", "CRITICAL: TEST FAILED"),
    Phase.TRIAGING: ("⟳", "TRIAGING"),
    Phase.STABILIZED: ("✔", "STABILIZED"),
}

_APPLY_FALLBACK_SECONDS = 1.5


def render_traceback(traceback: str) -> Text:
    """Colorizes a pytest traceback in the red emergency-room style."""
    text = Text()
    lines = traceback.rstrip("\n").splitlines() or ["(no traceback)"]
    for index, line in enumerate(lines):
        if index:
            text.append("\n")
        stripped = line.lstrip()
        if stripped.startswith("E "):
            style = "bold #f87171"
        elif line.startswith(">"):
            style = "bold #fecaca"
        elif stripped.startswith(("FAILED ", "ERROR ", "FAILURES", "ERRORS")):
            style = "bold #ef4444"
        else:
            style = "#fca5a5"
        text.append(line, style=style)
    return text


def render_diff(diff: str) -> Text:
    """Colors a unified diff: + emerald, - red, @@ amber."""
    text = Text()
    lines = diff.rstrip("\n").splitlines()
    for index, line in enumerate(lines):
        if index:
            text.append("\n")
        if line.startswith(("+++", "---")):
            style = "bold #f8fafc"
        elif line.startswith("@@"):
            style = "bold #fbbf24"
        elif line.startswith("+"):
            style = "bold #34d399 on #052e16"
        elif line.startswith("-"):
            style = "bold #f87171 on #2a0b0b"
        elif line.startswith("\\"):
            style = "#64748b"
        else:
            style = "#94a3b8"
        text.append(line, style=style)
    return text


def _output_summary(output: str) -> str:
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    if not lines:
        return "pytest produced no output"
    return lines[-1].strip("= ").strip()


class TriageApp(App[None]):
    """TUI emergency room for failing tests."""

    TITLE = "TRIAGE"
    ENABLE_COMMAND_PALETTE = False

    CSS = """
    Screen {
        background: #0b1220;
        color: #e2e8f0;
        layout: vertical;
    }

    #brand {
        height: 3;
        padding: 0 2;
        background: #0f172a;
        color: #f8fafc;
        content-align: left middle;
    }

    #banner {
        height: 3;
        margin: 0 1;
        padding: 0 1;
        content-align: left middle;
        text-style: bold;
        border: round #334155;
    }
    #banner.monitoring { background: #0c4a6e; color: #e0f2fe; border: round #38bdf8; }
    #banner.critical   { background: #7f1d1d; color: #fee2e2; border: round #ef4444; }
    #banner.triaging   { background: #78350f; color: #fef3c7; border: round #f59e0b; }
    #banner.stabilized { background: #065f46; color: #d1fae5; border: round #10b981; }

    #workspace {
        height: 1fr;
        margin: 0 1;
        layout: horizontal;
    }

    #chart {
        width: 38;
        height: 1fr;
        margin-right: 1;
        padding: 0 1;
        background: #111c2e;
        border: round #334155;
    }
    .panel-title {
        height: 1;
        text-style: bold;
    }
    #chart-title { color: #93c5fd; }
    .section-title {
        height: 1;
        margin-top: 1;
        color: #64748b;
        text-style: bold;
    }
    #history-scroll { height: 1fr; }
    #files-scroll { height: auto; max-height: 7; }
    #history, #files { width: 100%; }

    #right {
        width: 1fr;
        height: 1fr;
    }

    #traceback-panel {
        height: 1fr;
        margin-bottom: 1;
        padding: 0 1;
        background: #111c2e;
        border: round #7f1d1d;
    }
    #traceback-title { color: #f87171; }

    #diff-panel {
        height: 1fr;
        padding: 0 1;
        background: #111c2e;
        border: round #92400e;
    }
    #diff-title { color: #fbbf24; }

    .scroll { height: 1fr; width: 100%; }

    Footer {
        background: #0f172a;
        color: #94a3b8;
    }
    """

    BINDINGS: ClassVar[list[Binding]] = [
        Binding("a", "apply_fix", "Apply", show=True),
        Binding("r", "reject_fix", "Reject", show=True),
        Binding("q", "quit", "Quit", show=True),
    ]

    def __init__(
        self,
        root: str | Path = ".",
        *,
        test_paths: Sequence[str] | None = None,
        model: str | None = None,
        completion: CompletionFn | None = None,
        watch_debounce_ms: int = 300,
    ) -> None:
        super().__init__()
        self.project_root = Path(root).resolve()
        if not self.project_root.is_dir():
            raise FileNotFoundError(f"Project directory does not exist: {self.project_root}")
        self.test_paths: list[str] | None = list(test_paths) if test_paths else None
        self.model = model
        self._completion = completion
        self._watch_debounce_ms = watch_debounce_ms
        self._phase = Phase.MONITORING
        self._run_seq = 0
        self._dismissed_run: int | None = None
        self._failure: TestFailure | None = None
        self._plan: TreatmentPlan | None = None
        self._history: list[Text] = []
        self._watch_worker: Worker[None] | None = None
        self._test_worker: Worker[None] | None = None
        self._triage_worker: Worker[None] | None = None
        self._awaiting_watcher_apply = False

    # ------------------------------------------------------------------ State

    @property
    def phase(self) -> Phase:
        """Current monitor state."""
        return self._phase

    @property
    def failure(self) -> TestFailure | None:
        """Currently displayed test failure."""
        return self._failure

    @property
    def plan(self) -> TreatmentPlan | None:
        """Currently applicable treatment plan."""
        return self._plan

    # ------------------------------------------------------------------ Layout

    def compose(self) -> ComposeResult:
        yield Static(id="brand")
        yield Static(id="banner", classes="monitoring")
        with Horizontal(id="workspace"):
            with Vertical(id="chart"):
                yield Static("✚ PATIENT CHART", id="chart-title", classes="panel-title")
                yield Static("TEST RUNS", classes="section-title")
                with VerticalScroll(id="history-scroll", classes="scroll"):
                    yield Static(id="history")
                yield Static("AFFECTED FILES", classes="section-title")
                with VerticalScroll(id="files-scroll", classes="scroll"):
                    yield Static(id="files")
            with Vertical(id="right"):
                with Vertical(id="traceback-panel"):
                    yield Static("PYTEST TRACEBACK", id="traceback-title", classes="panel-title")
                    with VerticalScroll(id="traceback-scroll", classes="scroll"):
                        yield Static(id="traceback")
                with Vertical(id="diff-panel"):
                    yield Static(
                        "TREATMENT PLAN · PROPOSED DIFF", id="diff-title", classes="panel-title"
                    )
                    with VerticalScroll(id="diff-scroll", classes="scroll"):
                        yield Static(id="diff")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#brand", Static).update(self._brand_text())
        self._render_placeholder_traceback("⟳ Initial test run …")
        self._render_files(None)
        self._render_diff(Text("⟳ Initial test run …", style="#94a3b8"))
        self._set_phase(Phase.MONITORING, "watching for file changes …")
        self._watch_worker = self._watch_files()
        self._start_test_run("initial test run")

    # ------------------------------------------------------------------ Branding

    def _brand_text(self) -> Text:
        text = Text()
        text.append("✚ TRIAGE", style="bold #f8fafc")
        text.append("   EMERGENCY ROOM FOR FAILING TESTS", style="bold #ef4444")
        text.append("\n")
        text.append(
            "  EMERGENCY TEST UNIT · VITAL MONITOR · [A] APPLY  [R] REJECT  [Q] QUIT",
            style="#64748b",
        )
        return text

    def _set_phase(self, phase: Phase, detail: str = "") -> None:
        self._phase = phase
        icon, title = _PHASE_DISPLAY[phase]
        banner = self.query_one("#banner", Static)
        for css_class in ("monitoring", "critical", "triaging", "stabilized"):
            banner.remove_class(css_class)
        banner.add_class(phase.value)
        text = Text()
        text.append(f" {icon} ", style="bold")
        text.append(title, style="bold")
        if detail:
            text.append(f"   ·   {detail}", style="")
        banner.update(text)

    # ------------------------------------------------------------------ Rendering

    def _display_path(self, raw_path: str) -> str:
        try:
            return Path(raw_path).resolve().relative_to(self.project_root).as_posix()
        except (OSError, ValueError):
            return raw_path

    def _add_history(self, icon: str, headline: str, detail: str, color: str) -> None:
        entry = Text()
        entry.append(time.strftime("%H:%M:%S"), style="#64748b")
        entry.append("  ")
        entry.append(f"{icon} ", style=color)
        entry.append(headline, style=f"bold {color}")
        if detail:
            entry.append(f"\n            {detail}", style="#94a3b8")
        self._history.append(entry)
        del self._history[:-20]
        combined = Text()
        for index, item in enumerate(self._history):
            if index:
                combined.append("\n")
            combined.append_text(item)
        self.query_one("#history", Static).update(combined)
        self.query_one("#history-scroll", VerticalScroll).scroll_end(animate=False)

    def _render_files(self, failure: TestFailure | None, placeholder: str | None = None) -> None:
        widget = self.query_one("#files", Static)
        if failure is None:
            widget.update(Text(placeholder or "— no active findings —", style="#64748b"))
            return
        rows: list[tuple[str, str, str]] = []
        if failure.source_file:
            rows.append(("SOURCE", failure.source_file, "#f87171"))
        if failure.test_file:
            rows.append(("TEST", failure.test_file, "#fbbf24"))
        if not rows:
            widget.update(Text("— no file to attribute —", style="#64748b"))
            return
        text = Text()
        for index, (kind, raw_path, color) in enumerate(rows):
            if index:
                text.append("\n")
            text.append("● ", style=color)
            text.append(self._display_path(raw_path), style="bold #e2e8f0")
            text.append(f"\n   {kind}", style=color)
        widget.update(text)

    def _render_placeholder_traceback(self, message: str) -> None:
        self.query_one("#traceback", Static).update(Text(message, style="#94a3b8"))

    def _render_failure(self, failure: TestFailure) -> None:
        text = Text()
        text.append("PATIENT  ", style="bold #64748b")
        text.append(failure.node_id, style="bold #fca5a5")
        text.append("\n\n")
        text.append_text(render_traceback(failure.traceback))
        self.query_one("#traceback", Static).update(text)

    def _render_raw_traceback(self, raw: str) -> None:
        self.query_one("#traceback", Static).update(render_traceback(raw or "(no output)"))

    def _render_stable(self, summary: str) -> None:
        text = Text()
        text.append("✔ No failures – all tests green.\n", style="bold #34d399")
        text.append(summary, style="#94a3b8")
        self.query_one("#traceback", Static).update(text)

    def _render_diff(self, content: Text) -> None:
        self.query_one("#diff", Static).update(content)

    def _render_plan(self, plan: TreatmentPlan, source_file: str | None) -> None:
        text = Text()
        target = self._display_path(source_file) if source_file else "?"
        text.append("PROPOSAL FOR ", style="#64748b")
        text.append(target, style="bold #e2e8f0")
        text.append("\n\n")
        text.append_text(render_diff(plan.diff))
        text.append("\n\n")
        text.append(
            "[A] Apply · write fix & re-run tests     [R] Reject · discard proposal",
            style="bold #94a3b8",
        )
        self._render_diff(text)

    def _render_diff_error(self, message: str) -> None:
        text = Text()
        text.append("✖ ", style="bold #f87171")
        text.append(message, style="#fca5a5")
        text.append("\n\n[R] Reject · discard proposal     [Q] Quit", style="#94a3b8")
        self._render_diff(text)

    # ------------------------------------------------------------------ Test run

    def _start_test_run(self, trigger: str) -> None:
        self._run_seq += 1
        self._awaiting_watcher_apply = False
        self._dismissed_run = None
        self._cancel_triage()
        self._failure = None
        self._plan = None
        self._render_placeholder_traceback("⟳ Test run in progress – analyzing …")
        self._render_files(None, placeholder="— determining —")
        self._render_diff(
            Text("⟳ Test run in progress – treatment plan follows on failure …", style="#94a3b8")
        )
        self._set_phase(Phase.MONITORING, f"Test run in progress … ({trigger})")
        self._add_history("⟳", "TEST RUN", trigger, "#38bdf8")
        self._test_worker = self._run_tests(self._run_seq, trigger)

    @work(exclusive=True, group="tests", exit_on_error=False)
    async def _run_tests(self, run_seq: int, trigger: str) -> None:
        try:
            result = await asyncio.to_thread(run_pytest, self.test_paths, rootdir=self.project_root)
        except Exception as exc:  # noqa: BLE001 - show UI errors instead of crashing
            if run_seq == self._run_seq:
                self._handle_pytest_error(run_seq, trigger, exc)
            return
        if run_seq != self._run_seq:
            return
        if result.passed:
            self._handle_passed(result, trigger)
        else:
            self._handle_failed(result, trigger, run_seq)

    @staticmethod
    def _pick_failure(result: RunResult) -> TestFailure | None:
        candidates = [f for f in result.failures if f.source_code and f.source_file]
        if candidates:
            return candidates[0]
        return result.failures[0] if result.failures else None

    def _handle_passed(self, result: RunResult, trigger: str) -> None:
        self._cancel_triage()
        self._failure = None
        self._plan = None
        self._render_files(None)
        self._render_stable(_output_summary(result.output))
        text = Text()
        text.append("✔ STABILIZED", style="bold #34d399")
        text.append("\n\nPatient stable – all tests green.\n", style="#a7f3d0")
        text.append("No treatment needed; monitoring continues.\n", style="#a7f3d0")
        text.append(f"Trigger: {trigger}", style="#64748b")
        self._render_diff(text)
        self._set_phase(Phase.STABILIZED, "all tests green · monitoring active")
        self._add_history(
            "✔", "STABILIZED", f"{trigger} · {_output_summary(result.output)}", "#34d399"
        )

    def _handle_failed(self, result: RunResult, trigger: str, run_seq: int) -> None:
        failure = self._pick_failure(result)
        self._failure = failure
        self._plan = None
        if failure is None:
            self._render_raw_traceback(result.output)
            self._render_files(None)
            self._render_diff(
                Text(
                    "No treatment plan available: pytest reported no analyzable test failure.",
                    style="#fbbf24",
                )
            )
            self._set_phase(Phase.CRITICAL, f"pytest exit code {result.exit_code}")
            self._add_history("✖", f"PYTEST ERROR (Exit {result.exit_code})", trigger, "#f87171")
            return
        self._render_files(failure)
        self._render_failure(failure)
        self._set_phase(Phase.CRITICAL, f"Test failed · {trigger}")
        self._add_history("✖", "TEST FAILED", f"{failure.node_id} · {trigger}", "#f87171")
        if failure.source_code and failure.source_file:
            self._start_triage(run_seq, failure)
        else:
            self._render_diff(
                Text(
                    "No treatment plan available – no matching source file.\n"
                    "[R] Reject · discard proposal     [Q] Quit",
                    style="#fbbf24",
                )
            )

    def _handle_pytest_error(self, run_seq: int, trigger: str, exc: Exception) -> None:
        if run_seq != self._run_seq:
            return
        message = f"pytest could not be run: {type(exc).__name__}: {exc}"
        self._failure = None
        self._plan = None
        self._render_raw_traceback(message)
        self._render_files(None)
        self._render_diff_error(message)
        self._set_phase(Phase.CRITICAL, "pytest failed to run")
        self._add_history("✖", "PYTEST ERROR", f"{trigger} · {exc}", "#f87171")

    # ------------------------------------------------------------------ Triage

    def _cancel_triage(self) -> None:
        if self._triage_worker is not None and not self._triage_worker.is_finished:
            self._triage_worker.cancel()
        self._triage_worker = None

    def _start_triage(self, run_seq: int, failure: TestFailure) -> None:
        self._set_phase(Phase.TRIAGING, f"LLM analyzing {Path(failure.source_file or '?').name} …")
        self._render_diff(Text("⟳ TRIAGING – generating treatment plan …", style="#fbbf24"))
        self._triage_worker = self._run_triage(run_seq, failure)

    @work(exclusive=True, group="triage", exit_on_error=False)
    async def _run_triage(self, run_seq: int, failure: TestFailure) -> None:
        try:
            plan = await asyncio.to_thread(
                generate_treatment_plan,
                failure.source_code or "",
                failure.traceback,
                source_path=failure.source_file,
                test_code=failure.test_code,
                test_path=failure.test_file,
                project_root=self.project_root,
                model=self.model,
                completion=self._completion,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - show triage errors in the diff panel
            if run_seq != self._run_seq or self._dismissed_run == run_seq:
                return
            message = str(exc) if isinstance(exc, SurgeonError) else f"{type(exc).__name__}: {exc}"
            self._plan = None
            self._render_diff_error(f"Triage failed: {message}")
            self._set_phase(Phase.CRITICAL, "Test failed · triage failed")
            self._add_history("!", "TRIAGE FAILED", message, "#f59e0b")
            return
        if run_seq != self._run_seq or self._dismissed_run == run_seq:
            return
        self._handle_plan(failure, plan)

    def _handle_plan(self, failure: TestFailure, plan: TreatmentPlan) -> None:
        if not plan.diff or plan.fixed_code == failure.source_code:
            self._plan = None
            self._render_diff(
                Text(
                    "LLM returned no change – no treatment plan available.\n"
                    "[R] Reject · discard proposal     [Q] Quit",
                    style="#fbbf24",
                )
            )
            self._set_phase(Phase.CRITICAL, "Test failed · no fix proposed")
            self._add_history("!", "NO FIX PROPOSED", failure.node_id, "#f59e0b")
            return
        self._plan = plan
        self._render_plan(plan, failure.source_file)
        self._set_phase(Phase.CRITICAL, "Treatment plan ready · [A] Apply / [R] Reject")
        added = sum(
            1
            for line in plan.diff.splitlines()
            if line.startswith("+") and not line.startswith("+++")
        )
        removed = sum(
            1
            for line in plan.diff.splitlines()
            if line.startswith("-") and not line.startswith("---")
        )
        detail = f"{self._display_path(failure.source_file or '?')} · +{added} / -{removed}"
        self._add_history("✚", "TREATMENT PLAN READY", detail, "#fbbf24")

    # ------------------------------------------------------------------ Watcher

    @work(exclusive=True, group="watcher", exit_on_error=False)
    async def _watch_files(self) -> None:
        try:
            await awatch_paths(
                [self.project_root],
                self._on_file_changes,
                debounce_ms=self._watch_debounce_ms,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - show watcher errors in the chart
            self._add_history("!", "WATCHER ERROR", str(exc), "#f87171")
            self.notify(f"Watcher error: {exc}", severity="error")

    async def _on_file_changes(self, changed: set[Path]) -> None:
        names = ", ".join(sorted(self._display_path(str(path)) for path in changed))
        if self._awaiting_watcher_apply:
            self._awaiting_watcher_apply = False
        self._add_history("⟳", "FILE CHANGE", names, "#38bdf8")
        self._start_test_run(f"Change: {names}")

    def _fallback_after_apply(self) -> None:
        if not self._awaiting_watcher_apply:
            return
        self._awaiting_watcher_apply = False
        self._add_history(
            "!", "WATCHER FALLBACK", "no file change received – running tests directly", "#f59e0b"
        )
        self._start_test_run("Apply (watcher fallback)")

    # ------------------------------------------------------------------ Actions

    def action_apply_fix(self) -> None:
        """[A] Write the fix; watcher.py triggers a fresh test run."""
        plan = self._plan
        failure = self._failure
        if plan is None or failure is None or not failure.source_file:
            self.notify("No treatment plan to apply.", severity="warning", timeout=3)
            return
        target = Path(failure.source_file)
        try:
            target.write_text(plan.fixed_code, encoding="utf-8")
        except OSError as exc:
            self._render_diff_error(f"Could not write fix: {exc}")
            self.notify(f"Write failed: {exc}", severity="error")
            return
        self._plan = None
        self._awaiting_watcher_apply = True
        self._render_diff(
            Text("✔ Fix applied – waiting for file change (watcher) …", style="bold #34d399")
        )
        self._set_phase(Phase.MONITORING, "Fix written – waiting for watcher …")
        self._add_history(
            "✚",
            "FIX APPLIED",
            f"{self._display_path(str(target))} · waiting for watcher",
            "#34d399",
        )
        self.set_timer(_APPLY_FALLBACK_SECONDS, self._fallback_after_apply)

    def action_reject_fix(self) -> None:
        """[R] Discard the proposal (the file stays unchanged)."""
        if self._failure is None:
            self.notify("Nothing to discard.", timeout=2)
            return
        self._dismissed_run = self._run_seq
        self._cancel_triage()
        had_plan = self._plan is not None
        self._plan = None
        self._render_diff(
            Text(
                "✖ Proposal discarded – file unchanged.\n"
                "Waiting for a file change or press [Q] to quit.",
                style="#f87171",
            )
        )
        self._set_phase(Phase.CRITICAL, "Test failed · proposal discarded")
        if had_plan:
            self._add_history("✖", "PROPOSAL DISCARDED", self._failure.node_id, "#f87171")

    def action_quit(self) -> None:
        """[Q] Quit triage."""
        self.workers.cancel_all()
        self.exit()


def run_tui(
    root: str | Path = ".",
    *,
    test_paths: Sequence[str] | None = None,
    model: str | None = None,
    completion: CompletionFn | None = None,
) -> None:
    """Starts the Textual TUI for the project at ``root``."""
    TriageApp(root, test_paths=test_paths, model=model, completion=completion).run()
