"""Build and validate the exact file context sent to an LLM."""

from __future__ import annotations

import re
import subprocess
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

IGNORED_DIR_NAMES = frozenset(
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
GENERATED_DIR_NAMES = frozenset({"build", "dist", "coverage", "htmlcov", "generated", "gen"})
SENSITIVE_NAMES = frozenset(
    {
        ".env",
        ".env.local",
        ".env.production",
        ".env.development",
        ".envrc",
        "credentials",
        "credentials.json",
        "secrets.json",
    }
)
SECRET_PATTERNS = (
    re.compile(r"\b(?:sk|ghp|github_pat|AKIA)[_-][A-Za-z0-9_-]{16,}\b"),
    re.compile(r'(?i)\b(?:api[_-]?key|secret[_-]?key|password|token)\s*=\s*["\'][^"\']{16,}["\']'),
)
SENSITIVE_SUFFIXES = frozenset(
    {".pem", ".key", ".p12", ".pfx", ".jks", ".keystore", ".crt", ".cer"}
)


@dataclass(frozen=True)
class ContextFile:
    """A file that will be included in the model prompt."""

    role: str
    path: Path
    content: str
    root: Path

    @property
    def relative_path(self) -> str:
        return self.path.relative_to(self.root).as_posix()

    @property
    def byte_count(self) -> int:
        return len(self.content.encode("utf-8"))


@dataclass(frozen=True)
class ExcludedFile:
    """A candidate file rejected before it can reach the model."""

    role: str
    path: str
    reason: str


@dataclass(frozen=True)
class ContextReport:
    """The selected and rejected files for one potential LLM request."""

    files: tuple[ContextFile, ...]
    excluded: tuple[ExcludedFile, ...]

    @property
    def total_bytes(self) -> int:
        return sum(item.byte_count for item in self.files)


def _relative_path(path: Path, root: Path) -> Path | None:
    try:
        return path.resolve(strict=False).relative_to(root.resolve(strict=False))
    except ValueError:
        return None


def _is_gitignored(path: Path, root: Path) -> bool:
    relative = _relative_path(path, root)
    if relative is None:
        return False
    try:
        result = subprocess.run(
            [
                "git",
                "-C",
                str(root),
                "check-ignore",
                "--no-index",
                "--quiet",
                "--",
                relative.as_posix(),
            ],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        return False
    return result.returncode == 0


def _contains_secret_pattern(content: str) -> bool:
    return any(pattern.search(content) for pattern in SECRET_PATTERNS)


def context_path_reason(path: Path, root: Path) -> str | None:
    """Returns why a candidate must be excluded, or None when it is safe."""

    resolved = path.resolve(strict=False)
    relative = _relative_path(resolved, root)
    if relative is None:
        return "outside the project directory"

    parts = {part.lower() for part in relative.parts[:-1]}
    name = relative.name.lower()
    if parts & IGNORED_DIR_NAMES:
        return "ignored dependency/cache directory"
    if parts & GENERATED_DIR_NAMES:
        return "generated directory"
    if name.startswith(("generated_", "gen_")) or name.endswith(
        ("_generated.py", ".generated.py", "_pb2.py")
    ):
        return "generated source file"
    if name in SENSITIVE_NAMES or name.startswith(".env."):
        return "environment or secret file"
    if resolved.suffix.lower() in SENSITIVE_SUFFIXES:
        return "private key or certificate file"
    if resolved.suffix.lower() != ".py":
        return "not a Python source/test file"
    if _is_gitignored(resolved, root):
        return "matched .gitignore"
    if not resolved.is_file():
        return "file does not exist"
    return None


def collect_context(
    root: str | Path,
    candidates: Iterable[tuple[str, str | Path | None, str | None]],
) -> ContextReport:
    """Collects the exact safe context that may be sent to a model.

    Each candidate is (role, path, already_read_content). If content is
    provided, it is used after the path has passed all safety checks.
    """

    project_root = Path(root).resolve()
    files: list[ContextFile] = []
    excluded: list[ExcludedFile] = []
    seen: set[Path] = set()

    for role, raw_path, provided_content in candidates:
        if raw_path is None:
            if provided_content is None:
                continue
            path = project_root / f"{role}.py"
        else:
            path = Path(raw_path).resolve(strict=False)

        reason = context_path_reason(path, project_root)
        display_path = _relative_path(path, project_root)
        display = display_path.as_posix() if display_path is not None else str(path)
        if reason == "file does not exist" and provided_content is not None:
            reason = None
        if reason is not None:
            excluded.append(ExcludedFile(role, display, reason))
            continue
        if path in seen:
            continue
        try:
            content = (
                provided_content
                if provided_content is not None
                else path.read_text(encoding="utf-8", errors="replace")
            )
        except OSError as exc:
            excluded.append(ExcludedFile(role, display, f"could not read file: {exc}"))
            continue
        if _contains_secret_pattern(content):
            excluded.append(ExcludedFile(role, display, "possible hard-coded secret"))
            continue
        files.append(ContextFile(role, path, content, project_root))
        seen.add(path)

    return ContextReport(tuple(files), tuple(excluded))
