"""Lightweight litellm-compatible shim used only while recording ``demo.tape``.

Importing the real ``litellm`` package takes 15+ seconds on some Windows
machines, which makes the ~15 second demo recording impractical. The tape puts
this directory on ``PYTHONPATH`` so ``triage``'s ``import litellm`` resolves to
this tiny Ollama chat client instead. Normal installs and tests keep using the
real package.
"""

from __future__ import annotations

import json
import os
import urllib.request


def completion(
    *,
    model: str,
    messages: list[dict[str, str]],
    temperature: float = 0,
    **_: object,
) -> dict[str, object]:
    """Call Ollama's ``/api/chat`` endpoint and return a litellm-style response."""
    base = os.environ.get("OLLAMA_API_BASE", "http://127.0.0.1:11434").rstrip("/")
    model_name = model.split("/", 1)[-1]
    payload = {
        "model": model_name,
        "messages": messages,
        "stream": False,
        "options": {"temperature": temperature},
    }
    request = urllib.request.Request(
        f"{base}/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        data = json.loads(response.read().decode("utf-8"))
    content = data.get("message", {}).get("content", "")
    return {"choices": [{"message": {"role": "assistant", "content": content}}]}
