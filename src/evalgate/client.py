"""HTTP/SSE transport for the legacy target agent API."""

from __future__ import annotations

import json
import math
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

import httpx
from pydantic import ValidationError

# Stable imports for callers of the original client API.
from evalgate.mock_fixtures import run_mock_bad as run_mock_bad
from evalgate.mock_fixtures import run_mock_good as run_mock_good
from evalgate.models import AgentResponse, CitationRecord, EvalCase, ToolCallRecord
from evalgate.response import DEFAULT_PRICING as DEFAULT_PRICING
from evalgate.response import _build_response as _build_response
from evalgate.response import _resolve_pricing as _resolve_pricing
from evalgate.response import estimate_cost as estimate_cost
from evalgate.response import estimate_tokens as estimate_tokens


def parse_sse_frames(raw_text: str) -> list[tuple[str, str]]:
    """Parse raw SSE text into (event, data) frames, skipping comments and empty frames."""
    frames: list[tuple[str, str]] = []
    event = "message"
    data_lines: list[str] = []

    def flush() -> None:
        nonlocal event, data_lines
        if data_lines:
            frames.append((event, "\n".join(data_lines)))
        event = "message"
        data_lines = []

    for raw_line in raw_text.splitlines():
        line = raw_line.rstrip("\r")
        if not line:
            flush()
            continue
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            event = line[len("event:") :].strip() or "message"
        elif line.startswith("data:"):
            value = line[len("data:") :]
            if value.startswith(" "):
                value = value[1:]
            data_lines.append(value)
    flush()
    return frames


def _to_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    try:
        parsed = float(value)
    except (ValueError, OverflowError):
        return None
    return int(parsed) if math.isfinite(parsed) and parsed >= 0 and parsed.is_integer() else None


def _first_int(mapping: Mapping[str, Any], keys: Sequence[str]) -> int | None:
    for key in keys:
        parsed = _to_int(mapping.get(key))
        if parsed is not None:
            return parsed
    return None


def _parse_citations(raw: Any) -> list[CitationRecord]:
    if not isinstance(raw, list):
        return []
    parsed: list[CitationRecord] = []
    for item in raw:
        if isinstance(item, CitationRecord):
            parsed.append(item)
        elif isinstance(item, Mapping):
            try:
                parsed.append(CitationRecord.model_validate(dict(item)))
            except ValidationError:
                continue
    return parsed


def _parse_tools(raw: Any) -> list[ToolCallRecord]:
    if not isinstance(raw, list):
        return []
    parsed: list[ToolCallRecord] = []
    for item in raw:
        if isinstance(item, ToolCallRecord):
            parsed.append(item)
        elif isinstance(item, Mapping):
            try:
                parsed.append(ToolCallRecord.model_validate(dict(item)))
            except ValidationError:
                continue
    return parsed


def _error_message(payload: Mapping[str, Any]) -> str:
    for key in ("message", "error", "detail"):
        value = payload.get(key)
        if isinstance(value, Mapping):
            nested = value.get("message")
            if nested:
                return str(nested)
        if value:
            return str(value)
    return json.dumps(dict(payload), ensure_ascii=False)


def _parse_sse_response(
    case: EvalCase,
    raw_text: str,
    latency_ms: float,
    pricing: Mapping[str, Any] | None,
) -> AgentResponse:
    answer = ""
    answer_model: str | None = None
    citations: list[CitationRecord] = []
    tools: list[ToolCallRecord] = []
    retrieved_pages: list[dict[str, Any]] = []
    usage: dict[str, Any] = {}
    cost_usd: float | None = None
    error: str | None = None

    for event_name, data in parse_sse_frames(raw_text):
        payload_text = data.strip()
        if not payload_text or payload_text == "[DONE]":
            continue
        try:
            payload = json.loads(payload_text)
        except json.JSONDecodeError:
            if event_name == "error":
                error = payload_text
            elif event_name == "answer" and not answer:
                answer = payload_text
            continue
        if not isinstance(payload, dict):
            continue

        kind = event_name
        if kind == "message":
            raw_kind = payload.get("type") or payload.get("event")
            if isinstance(raw_kind, str) and raw_kind:
                kind = raw_kind
            elif "answer" in payload:
                kind = "answer"
            elif "error" in payload:
                kind = "error"

        if kind == "answer" or (kind == "message" and "answer" in payload):
            if payload.get("answer") is not None:
                answer = str(payload["answer"])
            elif isinstance(payload.get("delta"), str):
                answer += payload["delta"]
            if payload.get("answer_model"):
                answer_model = str(payload["answer_model"])
            if "citations" in payload:
                citations = _parse_citations(payload["citations"])
            if "tools" in payload:
                tools = _parse_tools(payload["tools"])
            if isinstance(payload.get("retrieved_pages"), list):
                retrieved_pages = [
                    dict(item) for item in payload["retrieved_pages"] if isinstance(item, Mapping)
                ]
            for key in (
                "tokens_input",
                "tokens_output",
                "input_tokens",
                "output_tokens",
                "prompt_tokens",
                "completion_tokens",
                "usage_estimated",
            ):
                if key in payload:
                    usage[key] = payload[key]
            if isinstance(payload.get("usage"), Mapping):
                usage.update(payload["usage"])
            if payload.get("cost_usd") is not None:
                parsed_cost = _to_float(payload["cost_usd"])
                if parsed_cost is not None:
                    cost_usd = parsed_cost
        elif kind == "error":
            error = _error_message(payload)

    if not error and not answer.strip():
        error = "No answer event received in SSE stream"

    tokens_input = _first_int(usage, ("tokens_input", "input_tokens", "prompt_tokens"))
    tokens_output = _first_int(usage, ("tokens_output", "output_tokens", "completion_tokens"))
    estimated_flag = usage.get("usage_estimated")
    usage_estimated = estimated_flag if isinstance(estimated_flag, bool) else None
    return _build_response(
        case,
        answer=answer,
        answer_model=answer_model,
        citations=citations,
        tools=tools,
        retrieved_pages=retrieved_pages,
        latency_ms=latency_ms,
        tokens_input=tokens_input,
        tokens_output=tokens_output,
        usage_estimated=usage_estimated,
        cost_usd=cost_usd,
        error=error,
        pricing=pricing,
    )


def _to_float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    try:
        parsed = float(value)
    except (ValueError, OverflowError):
        return None
    return parsed if math.isfinite(parsed) and parsed >= 0 else None


def _parse_retry_after(header_value: str | None) -> float | None:
    """Parse HTTP Retry-After header (seconds or HTTP-date) into non-negative seconds."""
    if not header_value:
        return None
    raw = header_value.strip()
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    try:
        target = parsedate_to_datetime(raw)
        if target.tzinfo is None:
            target = target.replace(tzinfo=timezone.utc)
        return max(0.0, (target - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError):
        return None


def _retry_delay_seconds(
    attempt: int,
    retry_after_header: str | None,
    *,
    backoff_seconds: float,
    max_retry_delay_seconds: float,
) -> float | None:
    """Return sleep delay before retrying, or None to fail fast on long Retry-After windows."""
    max_delay = max(0.0, max_retry_delay_seconds)
    parsed = _parse_retry_after(retry_after_header)
    if parsed is not None:
        if parsed > max_delay:
            return None
        return parsed
    return min(max_delay, max(0.0, backoff_seconds * (2**attempt)))


def call_chat_api(
    base_url: str,
    case: EvalCase,
    timeout: float = 45.0,
    retries: int = 2,
    pricing: Mapping[str, Any] | None = None,
    *,
    backoff_seconds: float = 2.0,
    max_retry_delay_seconds: float = 30.0,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> AgentResponse:
    """POST the case to {base_url}/api/chat and parse its SSE answer/error events."""
    url = f"{base_url.rstrip('/')}/api/chat"
    payload = {"question": case.question, "company": case.company, "year": case.year}
    headers = {"Accept": "text/event-stream", "Content-Type": "application/json"}
    attempts = max(0, int(retries)) + 1
    started = time.perf_counter()
    last_error = "Request failed"
    retryable_statuses = {429, 502, 503, 504}

    for attempt in range(attempts):
        try:
            response = httpx.post(url, json=payload, headers=headers, timeout=timeout)
        except httpx.HTTPError as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            if attempt + 1 < attempts:
                delay = _retry_delay_seconds(
                    attempt,
                    None,
                    backoff_seconds=backoff_seconds,
                    max_retry_delay_seconds=max_retry_delay_seconds,
                )
                if delay is not None:
                    sleep_fn(delay)
                    continue
            break
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        if response.status_code >= 400:
            snippet = " ".join(response.text.strip().split())[:200]
            retry_after = response.headers.get("Retry-After")
            retry_note = f" (Retry-After: {retry_after.strip()})" if retry_after else ""
            last_error = f"HTTP {response.status_code}{retry_note}: {snippet}"
            if response.status_code in retryable_statuses and attempt + 1 < attempts:
                delay = _retry_delay_seconds(
                    attempt,
                    retry_after,
                    backoff_seconds=backoff_seconds,
                    max_retry_delay_seconds=max_retry_delay_seconds,
                )
                if delay is not None:
                    sleep_fn(delay)
                    continue
            break
        return _parse_sse_response(case, response.text, elapsed_ms, pricing)

    elapsed_ms = (time.perf_counter() - started) * 1000.0
    return _build_response(
        case,
        answer="",
        answer_model=None,
        citations=[],
        tools=[],
        retrieved_pages=[],
        latency_ms=elapsed_ms,
        tokens_input=None,
        tokens_output=None,
        usage_estimated=None,
        cost_usd=None,
        error=last_error,
        pricing=pricing,
    )
