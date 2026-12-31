"""Integration tests: runner + surgeon against the demo_app/ example project."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from triage.runner import run_pytest
from triage.surgeon import generate_treatment_plan

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEMO_APP = PROJECT_ROOT / "demo_app"

# This is the code an LLM would return as the fix for `return a - b`.
FIXED_CALCULATOR = '''"""An intentionally broken module for trying out triage right away."""


def add(a: int, b: int) -> int:
    """Adds two numbers."""
    return a + b


def divide(a: int, b: int) -> float:
    """Divides a by b – raises ZeroDivisionError when b == 0."""
    return a / b
'''


def test_runner_extracts_failure_details_from_demo_app() -> None:
    result = run_pytest(["tests"], rootdir=DEMO_APP)

    assert result.exit_code == 1
    assert not result.passed
    assert len(result.failures) == 1

    failure = result.failures[0]
    assert failure.node_id.endswith("tests/test_calculator.py::test_add_returns_sum")
    # Exact stack trace from pytest
    assert "assert add(2, 3) == 5" in failure.traceback
    assert "-1 == 5" in failure.traceback
    # Test file including its content
    assert failure.test_file is not None
    assert Path(failure.test_file).name == "test_calculator.py"
    assert failure.test_code is not None
    assert "def test_add_returns_sum() -> None:" in failure.test_code
    # Affected source file including its content
    assert failure.source_file is not None
    assert Path(failure.source_file).name == "calculator.py"
    assert failure.source_code is not None
    assert "return a - b" in failure.source_code


def test_surgeon_generates_valid_diff_for_demo_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Detect the failure with the runner and extract context
    result = run_pytest(["tests"], rootdir=DEMO_APP)
    assert result.exit_code == 1
    failure = result.failures[0]
    assert failure.source_code is not None

    # 2. Test the litellm call path with a deterministic mock response instead of an API key
    litellm = pytest.importorskip("litellm")
    real_completion = litellm.completion

    def fake_completion(**kwargs: object) -> object:
        return real_completion(mock_response=FIXED_CALCULATOR, **kwargs)

    monkeypatch.setattr(litellm, "completion", fake_completion)

    # 3. Generate the treatment plan (unified diff)
    plan = generate_treatment_plan(
        failure.source_code,
        failure.traceback,
        source_path=failure.source_file,
        test_code=failure.test_code,
        test_path=failure.test_file,
        model="gpt-4o-mini",
    )

    print("\n=== Generated treatment plan (unified diff) ===")
    print(plan.diff)

    assert plan.diff.startswith("--- a/calculator.py\n+++ b/calculator.py\n@@")
    assert "-    return a - b" in plan.diff
    assert "+    return a + b" in plan.diff
    assert plan.fixed_code != failure.source_code

    # 4. Proof: apply the fix to a copy -> pytest passes
    repaired = tmp_path / "demo_app"
    shutil.copytree(
        DEMO_APP,
        repaired,
        ignore=shutil.ignore_patterns(".pytest_cache", "__pycache__", "*.pyc"),
    )
    (repaired / "src" / "demo_app" / "calculator.py").write_text(plan.fixed_code, encoding="utf-8")
    after = run_pytest(["tests"], rootdir=repaired)
    assert after.passed, after.output
