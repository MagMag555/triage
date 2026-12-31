<!--
  Demo GIF placeholder — record it with `vhs demo.tape` (see "Record the demo")
  and commit the generated `demo.gif` next to this README.
  Repository links point to MagMag555/triage.
-->
<p align="center">
  <img src="demo.gif" alt="triage demo – a failing test, an AI-proposed diff, and [A] to stabilize it" width="900">
</p>

<h1 align="center">✚ triage</h1>

<p align="center">
  <strong>The AI emergency room for your failing test suite.</strong><br>
  Watches your repo, runs pytest on every save, turns each failure into a surgical LLM-proposed diff,
  and lets you apply it with a single keypress – all from a vital-monitor TUI.
</p>

<p align="center">
  <a href="https://pypi.org/project/triage/"><img alt="PyPI" src="https://img.shields.io/pypi/v/triage.svg"></a>
  <a href="https://github.com/MagMag555/triage/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/MagMag555/triage/actions/workflows/ci.yml/badge.svg"></a>
  <a href="https://pypi.org/project/triage/"><img alt="Python versions" src="https://img.shields.io/pypi/pyversions/triage.svg"></a>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-10b981.svg"></a>
</p>

## Why triage?

You know the drill: a test turns red, you scroll through the traceback, hunt down the file and the line, open a chat window, paste code, copy a patch back… repeat.

`triage` collapses that loop into one terminal window:

- 🩺 **Watches** your project and re-runs pytest automatically whenever files change.
- 🔥 **Shows** the failing traceback plus the affected source and test files in a patient chart.
- 🧠 **Asks** your LLM for a minimal fix and renders it as a syntax-colored unified diff.
- ⚡ **Heals** on `[A]`: it writes the fix, the watcher re-tests, and the monitor turns emerald – `STABILIZED`.

Works with OpenAI, Anthropic, OpenRouter, or a free local model via Ollama.

## Install

```bash
pipx install triage
```

From source (for development):

```bash
git clone https://github.com/MagMag555/triage.git
cd triage
pip install -e ".[dev]"
```

Requires Python 3.11+.

## Quickstart

Pick a provider first (see [Configuration](#configuration)), then open the emergency room in your project:

```bash
cd your-project
triage run .
```

By default `triage` uses OpenAI's `gpt-4o-mini`, so export `OPENAI_API_KEY` first. No API key? Use a local model:

```bash
export TRIAGE_MODEL=ollama/qwen2.5-coder:7b
triage run .
```

Or try the bundled demo project, which ships with an intentionally broken function and a failing test:

```bash
git clone https://github.com/MagMag555/triage.git
cd triage
pipx install triage   # skip if you already ran the install step
triage run demo_app
```

`triage` never edits your code on its own: the diff is only a proposal until you press `[A]`.

### The monitor

| Status banner | Meaning |
| --- | --- |
| `◉ MONITORING` | Watching for file changes and running tests |
| `✖ CRITICAL: TEST FAILED` | Red traceback, affected files, or a ready treatment plan |
| `⟳ TRIAGING` | Your LLM is drafting a fix |
| `✔ STABILIZED` | All tests pass – patient stable |

| Key | Action |
| --- | --- |
| `A` | **Apply** – write the proposed fix; `watcher.py` triggers a fresh test run |
| `R` | **Reject** – discard the proposal and leave the file untouched |
| `Q` | **Quit** triage |

The screen is split into the **patient chart** on the left (test-run history and affected files) and a **split-screen** on the right: the red pytest traceback on top, the colored diff proposal below.

## Configuration

`triage` talks to LLMs through [litellm](https://github.com/BerriAI/litellm). Pick a model with `--model` or the `TRIAGE_MODEL` environment variable (default: `gpt-4o-mini`).

### Use your own model

triage supports any model name understood by [LiteLLM](https://docs.litellm.ai/docs/providers).

You can select a model in three ways:

1. Pass it directly with `--model`
2. Set the `TRIAGE_MODEL` environment variable
3. Use the default model: `gpt-4o-mini`

The priority is:

```text
--model > TRIAGE_MODEL > gpt-4o-mini
```

#### Ollama

```bash
ollama pull qwen2.5-coder:7b
export TRIAGE_MODEL=ollama/qwen2.5-coder:7b
triage run .
```

On Windows PowerShell:

```powershell
ollama pull qwen2.5-coder:7b
$env:TRIAGE_MODEL = "ollama/qwen2.5-coder:7b"
triage run .
```

#### Other LiteLLM models

```bash
triage run . --model gpt-4o-mini
triage run . --model anthropic/claude-3-5-sonnet-20241022
triage run . --model openrouter/openai/gpt-4o-mini
triage run . --model ollama/qwen2.5-coder:7b
```

For cloud providers, configure the corresponding API key first. With Ollama, the model can run locally without sending code to a cloud provider.

### Ollama (local, free, no API key)

```bash
ollama pull qwen2.5-coder:7b
export TRIAGE_MODEL=ollama/qwen2.5-coder:7b
triage run .
```

Ollama listens on `http://localhost:11434` by default; point elsewhere with `OLLAMA_API_BASE`.

### OpenAI

```bash
export OPENAI_API_KEY=sk-...
export TRIAGE_MODEL=gpt-4o-mini
triage run .
```

### OpenRouter

```bash
export OPENROUTER_API_KEY=sk-or-...
export TRIAGE_MODEL=openrouter/openai/gpt-4o-mini
triage run .
```

Any OpenRouter model slug works, e.g. `openrouter/anthropic/claude-3.5-sonnet`.

### Anthropic

```bash
export ANTHROPIC_API_KEY=sk-ant-...
export TRIAGE_MODEL=anthropic/claude-3-5-sonnet-20241022
triage run .
```

Everything can also be passed inline:

```bash
triage run demo_app --model ollama/qwen2.5-coder:7b --tests tests
```

`--tests` sets pytest paths relative to the project root and can be repeated; without it, pytest's normal discovery is used.

Preview the exact safe context without calling an LLM:

```bash
triage run . --dry-run
```

The dry run executes pytest, then lists every file that would be sent and its UTF-8 byte count. It never calls a model. Triage excludes files outside the project, `.env` and other secret files, private keys/certificates, generated directories, ignored dependency/cache directories, files matched by `.gitignore`, non-Python files, and files containing obvious hard-coded secret patterns.

Cloud models require an interactive confirmation before the first request. Use `--allow-cloud` only when that is intentional. Ollama models (`ollama/...`) stay local.

> **Privacy:** `triage` sends only the selected source file, test file, and pytest traceback to your chosen model provider. With Ollama, nothing leaves your machine.

```

## How it works

| Stage | Module | Responsibility |
| --- | --- | --- |
| 1. Watch | `watcher.py` | Watches the project with `watchfiles` and debounces changes |
| 2. Diagnose | `runner.py` | Runs pytest in a subprocess, captures the exact traceback, and resolves the affected source and test files |
| 3. Treat | `surgeon.py` | Asks the LLM (via `litellm`) for a fix, validates the returned Python, and builds a git-style unified diff with `difflib` |
| 4. Operate | `tui.py` | Textual interface, state machine, key bindings, and colored vitals |
| Entry | `cli.py` | Typer CLI (`triage run …`) |

## CLI

```text
triage run [PATH] [--model/-m MODEL] [--tests/-t PATH]... [--dry-run] [--allow-cloud]
```

## Record the demo

`demo.tape` is a [VHS](https://github.com/charmbracelet/vhs) script that renders the ~15 second demo to `demo.gif` (the file referenced at the top of this README): a test fails, `triage` proposes a diff, `[A]` applies it, the watcher re-runs pytest, and the monitor stabilizes. It records in PowerShell, so it works natively on Windows.

Prerequisites:

- Windows with PowerShell, plus `vhs`, `ffmpeg`, and `python` on your `PATH` (on other platforms, install PowerShell and adjust `Set Shell` in `demo.tape`)
- a clean checkout of this repository, with `pip install -e ".[dev]"` so both `triage` and `pytest` are on your `PATH`
- Ollama running with `qwen2.5-coder:7b` pulled (the tape sets `TRIAGE_MODEL` to `ollama/qwen2.5-coder:7b`; comment that line out to use your own provider). If no local Ollama is reachable, the tape starts a deterministic local stand-in via `scripts/demo_ollama.py` so the demo still records offline
- the tape adds `scripts/demo_llm` to `PYTHONPATH`, which provides a tiny litellm-compatible Ollama client so recording does not wait for litellm's slow import on Windows
- `demo_app/src/demo_app/calculator.py` in its intentional broken state — hidden setup and cleanup commands back up, reset, and restore it via `scripts/demo_ollama.py`

From the repository root in PowerShell:

```powershell
vhs demo.tape
```

Then commit the fresh `demo.gif` alongside the README.

## Development

```bash
pip install -e ".[dev]"
ruff check .           # lint (same command as CI)
ruff format --check .  # formatting (same command as CI)
pytest -v              # tests incl. headless Textual TUI + litellm mock (no API key needed)
```

## Project layout

```text
src/triage/
  cli.py       # Typer entry point: triage run
  watcher.py   # watchfiles wrapper
  runner.py    # pytest subprocess + failure extraction
  surgeon.py   # litellm fix request + unified diff
  tui.py       # Textual app (vital-monitor look)
demo_app/      # intentionally broken demo project
scripts/       # demo recording helpers (fixture reset, offline Ollama stand-in, fast litellm shim)
tests/         # unit + integration + headless TUI tests
demo.tape      # VHS recording script (PowerShell)
```

## License

MIT – see [LICENSE](LICENSE).
