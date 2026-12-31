from pathlib import Path

from triage.context import collect_context


def test_collect_context_excludes_env_and_counts_utf8_bytes(tmp_path: Path) -> None:
    source = tmp_path / "app.py"
    secret = tmp_path / ".env"
    source.write_text("print('héllo')\n", encoding="utf-8")
    secret.write_text("API_KEY=not-for-the-model\n", encoding="utf-8")

    report = collect_context(
        tmp_path,
        [
            ("source", source, None),
            ("secret", secret, None),
        ],
    )

    assert [item.relative_path for item in report.files] == ["app.py"]
    assert report.total_bytes == len("print('héllo')\n".encode("utf-8"))
    assert report.excluded[0].reason == "environment or secret file"


def test_collect_context_excludes_generated_python(tmp_path: Path) -> None:
    generated = tmp_path / "generated"
    generated.mkdir()
    source = generated / "client.py"
    source.write_text("print('generated')\n", encoding="utf-8")

    report = collect_context(tmp_path, [("source", source, None)])

    assert not report.files
    assert report.excluded[0].reason == "generated directory"


def test_collect_context_excludes_hard_coded_tokens(tmp_path: Path) -> None:
    source = tmp_path / "config.py"
    source.write_text("token = 'ghp_12345678901234567890'\n", encoding="utf-8")

    report = collect_context(tmp_path, [("source", source, None)])

    assert not report.files
    assert report.excluded[0].reason == "possible hard-coded secret"
