"""Unit tests for response processing in surgeon.py."""

from __future__ import annotations

import pytest

from triage.surgeon import SurgeonError, build_unified_diff, extract_code


def test_extract_code_strips_markdown_fences() -> None:
    response = "Here is the fix:\n```python\ndef add(a, b):\n    return a + b\n```\n"
    assert extract_code(response) == "def add(a, b):\n    return a + b\n"


def test_extract_code_rejects_invalid_python() -> None:
    with pytest.raises(SurgeonError, match="not valid Python code"):
        extract_code("Here is my explanation without any code")


def test_extract_code_rejects_empty_response() -> None:
    with pytest.raises(SurgeonError, match="empty response"):
        extract_code("   \n")


def test_build_unified_diff_is_git_style() -> None:
    original = "def add(a, b):\n    return a - b\n"
    fixed = "def add(a, b):\n    return a + b\n"
    diff = build_unified_diff(original, fixed, filename="calculator.py")
    assert diff == (
        "--- a/calculator.py\n"
        "+++ b/calculator.py\n"
        "@@ -1,2 +1,2 @@\n"
        " def add(a, b):\n"
        "-    return a - b\n"
        "+    return a + b\n"
    )
