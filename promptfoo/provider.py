"""Custom promptfoo Python provider targeting Project 1 POST /api/chat SSE endpoint."""

from __future__ import annotations

import json
import os
import urllib.request


def _parse_sse_answer(raw_text: str) -> str:
    event_name = ""
    data_lines: list[str] = []
    answer = ""
    for line in raw_text.splitlines() + [""]:
        if not line.strip():
            if data_lines:
                payload = json.loads("\n".join(data_lines))
                if event_name == "answer":
                    answer = str(payload.get("answer", ""))
                elif event_name == "error":
                    return f"ERROR: {payload.get('message', 'unknown error')}"
            event_name = ""
            data_lines = []
            continue
        if line.startswith("event:"):
            event_name = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            data_lines.append(line.split(":", 1)[1].strip())
    return answer


def call_api(prompt: str, options: dict, context: dict) -> dict:
    config = options.get("config", {})
    base_url = os.getenv("EVAL_TARGET_URL") or config.get(
        "base_url", "https://agentic-rag-platform-zeta.vercel.app"
    )
    # promptfoo interprets config.timeout in milliseconds.
    raw_timeout = float(config.get("timeout", 45000))
    timeout = raw_timeout / 1000.0 if raw_timeout > 300 else raw_timeout
    vars_dict = context.get("vars", {})

    body = {"question": prompt}
    if vars_dict.get("company"):
        body["company"] = vars_dict["company"]
    if vars_dict.get("year") is not None:
        body["year"] = int(vars_dict["year"])

    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/api/chat",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "text/event-stream"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        return {"output": _parse_sse_answer(raw)}
    except Exception as exc:
        return {"error": str(exc)}
