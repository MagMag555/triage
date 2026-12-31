"""Requests a fix via litellm and turns it into a unified diff."""

from __future__ import annotations

import ast
import difflib
import os
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from triage.context import collect_context

CompletionFn = Callable[..., Any]

_DEFAULT_MODEL = "gpt-4o-mini"
_FENCE_RE = re.compile(r"```[^\n]*\n(.*?)```", re.DOTALL)

SYSTEM_PROMPT = """You are a senior Python developer in the emergency room for failing tests.
You receive the source code of a Python file and the traceback of a failed test.
Fix the error in the source code with the smallest correct change.

STRICT OUTPUT RULES:
1. Return only valid, complete Python code – the entire corrected file.
2. No Markdown, no code fences (```), no explanations, no text before or after the code.
3. The code must be syntactically valid (Python 3.9+).
4. Keep all existing names, signatures, imports, and the formatting style.
5. Change only what is necessary to fix the failure; do not invent new dependencies.
"""


class SurgeonError(RuntimeError):
    """Error during the LLM request or while processing the response."""


@dataclass(frozen=True)
class TreatmentPlan:
    """A "treatment plan": corrected code plus a unified diff against the original."""

    diff: str
    fixed_code: str


def build_unified_diff(original: str, fixed: str, filename: str = "source.py") -> str:
    """Builds a unified diff between the original code and the fix (git-compatible)."""
    diff_lines = difflib.unified_diff(
        _split_lines(original),
        _split_lines(fixed),
        fromfile=f"a/{filename}",
        tofile=f"b/{filename}",
        lineterm="\n",
    )
    return "".join(diff_lines)


def _split_lines(code: str) -> list[str]:
    lines = code.replace("\r\n", "\n").replace("\r", "\n").splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    return lines


def extract_code(response_text: str) -> str:
    """Extracts the Python code from the LLM response and validates its syntax.

    Strips optional Markdown code fences (models don't always follow the strict
    instructions) and normalizes line endings and the trailing newline.
    """
    if not response_text or not response_text.strip():
        raise SurgeonError("The LLM returned an empty response.")
    fenced = _FENCE_RE.search(response_text)
    text = fenced.group(1) if fenced else response_text
    code = text.replace("\r\n", "\n").replace("\r", "\n").strip("\n").rstrip() + "\n"
    try:
        ast.parse(code)
    except SyntaxError as exc:
        raise SurgeonError(f"The LLM response is not valid Python code: {exc}") from exc
    return code


def _message_content(response: Any) -> str:
    """Reads the text content robustly from a litellm response (object or dict)."""
    try:
        message = response.choices[0].message
    except (AttributeError, IndexError, KeyError, TypeError):
        try:
            message = response["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise SurgeonError("Unexpected LLM response format.") from exc
    content = (
        message.get("content")
        if isinstance(message, Mapping)
        else getattr(message, "content", None)
    )
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            value = part.get("text", "") if isinstance(part, Mapping) else getattr(part, "text", "")
            if isinstance(value, str):
                parts.append(value)
        return "".join(parts)
    return ""


def _build_messages(
    code: str,
    traceback: str,
    *,
    source_path: str | Path | None = None,
    test_code: str | None = None,
    test_path: str | Path | None = None,
    project_root: str | Path | None = None,
) -> list[dict[str, str]]:
    root = Path(project_root).resolve() if project_root is not None else Path.cwd().resolve()
    report = collect_context(
        root,
        [
            ("source", source_path, code),
            ("test", test_path, test_code),
        ],
    )
    source = next((item for item in report.files if item.role == "source"), None)
    if source is None:
        reasons = "; ".join(f"{item.path}: {item.reason}" for item in report.excluded)
        detail = f" ({reasons})" if reasons else ""
        raise SurgeonError(f"Refusing to send source context{detail}.")
    test = next((item for item in report.files if item.role == "test"), None)
    parts = [
        f"File: {source.relative_path}",
        "",
        "=== ORIGINAL CODE ===",
        source.content.rstrip("\n"),
        "=== END ORIGINAL CODE ===",
        "",
        "=== FAILED TEST TRACEBACK ===",
        traceback.rstrip("\n"),
        "=== END TRACEBACK ===",
    ]
    if test is not None:
        parts += [
            "",
            f"=== TEST FILE: {test.relative_path} ===",
            test.content.rstrip("\n"),
            "=== END TEST FILE ===",
        ]
    parts += [
        "",
        "Now return the complete corrected file – Python code only, nothing else.",
    ]
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": "\n".join(parts)},
    ]


def _resolve_model(model: str | None) -> str:
    return model or os.environ.get("TRIAGE_MODEL") or _DEFAULT_MODEL


def _litellm_completion(**kwargs: Any) -> Any:
    try:
        import litellm
    except ImportError as exc:  # pragma: no cover - litellm is a required dependency
        raise SurgeonError("litellm is not installed. Please run `pip install litellm`.") from exc
    return litellm.completion(**kwargs)


def request_fix(
    code: str,
    traceback: str,
    *,
    source_path: str | Path | None = None,
    test_code: str | None = None,
    test_path: str | Path | None = None,
    project_root: str | Path | None = None,
    model: str | None = None,
    completion: CompletionFn | None = None,
) -> str:
    """Requests corrected source code via litellm and returns it.

    The model is selected via ``model`` or ``TRIAGE_MODEL`` (litellm names,
    e.g. ``gpt-4o-mini``, ``anthropic/claude-3-5-sonnet-20241022``, or
    ``ollama/llama3.1``). ``completion`` allows injecting a custom
    litellm-compatible function (e.g., for tests).
    """
    resolved_model = _resolve_model(model)
    messages = _build_messages(
        code,
        traceback,
        source_path=source_path,
        test_code=test_code,
        test_path=test_path,
        project_root=project_root,
    )
    complete = completion or _litellm_completion
    try:
        response = complete(model=resolved_model, messages=messages, temperature=0)
    except SurgeonError:
        raise
    except Exception as exc:
        raise SurgeonError(f"LLM call failed (model: {resolved_model}): {exc}") from exc
    return extract_code(_message_content(response))


def generate_treatment_plan(
    code: str,
    traceback: str,
    *,
    source_path: str | Path | None = None,
    test_code: str | None = None,
    test_path: str | Path | None = None,
    project_root: str | Path | None = None,
    model: str | None = None,
    completion: CompletionFn | None = None,
) -> TreatmentPlan:
    """Generates a treatment plan (unified diff) for the captured failure."""
    fixed_code = request_fix(
        code,
        traceback,
        source_path=source_path,
        test_code=test_code,
        test_path=test_path,
        project_root=project_root,
        model=model,
        completion=completion,
    )
    filename = Path(source_path).name if source_path else "source.py"
    diff = build_unified_diff(code, fixed_code, filename=filename)
    return TreatmentPlan(diff=diff, fixed_code=fixed_code)
