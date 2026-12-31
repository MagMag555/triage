"""Recording helper for ``demo.tape``.

Subcommands:
    start  Back up the demo fixture and start a deterministic Ollama stand-in
           if no local Ollama server is reachable on port 11434.
    stop   Restore the demo fixture and stop the stand-in started by ``start``.
    serve  Run the Ollama-compatible stand-in server in the foreground.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CALCULATOR = ROOT / "demo_app" / "src" / "demo_app" / "calculator.py"
STATE_DIR = Path(tempfile.gettempdir()) / "triage-demo"
BACKUP = STATE_DIR / "calculator.py.bak"
PID_FILE = STATE_DIR / "ollama_stub.pid"
HOST = "127.0.0.1"
PORT = 11434

FIXED_CALCULATOR = '''"""An intentionally broken module for trying out triage right away."""


def add(a: int, b: int) -> int:
    """Adds two numbers."""
    return a + b


def divide(a: int, b: int) -> float:
    """Divides a by b – raises ZeroDivisionError when b == 0."""
    return a / b
'''


class _Handler(BaseHTTPRequestHandler):
    """Minimal subset of the Ollama API used by litellm's ollama/ provider."""

    def do_GET(self) -> None:  # noqa: N802 - stdlib handler API
        if self.path.rstrip("/") in ("", "/api/tags"):
            self._send_json(
                {
                    "models": [
                        {"name": "qwen2.5-coder:7b", "model": "qwen2.5-coder:7b"},
                    ]
                }
            )
        else:
            self.send_error(404)

    def do_POST(self) -> None:  # noqa: N802 - stdlib handler API
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length:
            self.rfile.read(length)
        if self.path.rstrip("/") == "/api/chat":
            self._send_json(
                {
                    "model": "qwen2.5-coder:7b",
                    "created_at": "2026-01-01T00:00:00Z",
                    "message": {"role": "assistant", "content": FIXED_CALCULATOR},
                    "done": True,
                    "done_reason": "stop",
                    "prompt_eval_count": 128,
                    "eval_count": 64,
                }
            )
        elif self.path.rstrip("/") == "/api/generate":
            self._send_json(
                {
                    "model": "qwen2.5-coder:7b",
                    "created_at": "2026-01-01T00:00:00Z",
                    "response": FIXED_CALCULATOR,
                    "done": True,
                    "done_reason": "stop",
                    "prompt_eval_count": 128,
                    "eval_count": 64,
                }
            )
        else:
            self.send_error(404)

    def _send_json(self, payload: dict[str, object]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return


class _Server(ThreadingHTTPServer):
    """Dual-stack server so both ``localhost`` (::1) and 127.0.0.1 connect fast."""

    address_family = socket.AF_INET6

    def server_bind(self) -> None:
        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        super().server_bind()


def _ollama_running() -> bool:
    try:
        with urllib.request.urlopen(f"http://{HOST}:{PORT}/api/tags", timeout=1.5) as response:
            return response.status == 200
    except (OSError, urllib.error.URLError):
        return False


def serve() -> None:
    server = _Server(("::", PORT), _Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def start() -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    if not BACKUP.exists():
        shutil.copy2(CALCULATOR, BACKUP)
    shutil.copy2(BACKUP, CALCULATOR)
    if _ollama_running():
        print("Ollama is reachable; using the real local model.")
        return
    kwargs: dict[str, object] = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    process = subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve()), "serve"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        **kwargs,
    )
    PID_FILE.write_text(str(process.pid), encoding="utf-8")
    for _ in range(50):
        if _ollama_running():
            print("Ollama not found; started the deterministic local stand-in.")
            return
        time.sleep(0.1)
    raise SystemExit("Ollama stand-in did not start in time.")


def stop() -> None:
    if PID_FILE.exists():
        pid_text = PID_FILE.read_text(encoding="utf-8").strip()
        PID_FILE.unlink(missing_ok=True)
        if pid_text.isdigit():
            pid = int(pid_text)
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/F"],
                    check=False,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            else:
                with contextlib.suppress(OSError):
                    os.kill(pid, signal.SIGTERM)
    if BACKUP.exists():
        shutil.copy2(BACKUP, CALCULATOR)
        BACKUP.unlink(missing_ok=True)


def main() -> None:
    commands = {"start": start, "stop": stop, "serve": serve}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        raise SystemExit("Usage: python scripts/demo_ollama.py {start|stop|serve}")
    commands[sys.argv[1]]()


if __name__ == "__main__":
    main()
