"""Configurable HTTP/SSE adapter so EvalGate can target any RAG or agent endpoint."""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Literal

import httpx
import yaml
from pydantic import BaseModel, ConfigDict, Field

from evalgate.client import (
    _build_response,
    _error_message,
    _parse_citations,
    _parse_tools,
    _retry_delay_seconds,
    _to_float,
    _to_int,
    parse_sse_frames,
)
from evalgate.models import AgentResponse, EvalCase

_ENV_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_EXACT_VAR_RE = re.compile(r"^\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}$")
_INLINE_VAR_RE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")


class ResponseMap(BaseModel):
    """Dot-paths mapping an upstream JSON or SSE payload onto EvalGate fields."""

    model_config = ConfigDict(extra="ignore")

    answer: str = "answer"
    answer_model: str | None = "answer_model"
    citations: str | None = "citations"
    tools: str | None = "tools"
    retrieved_pages: str | None = "retrieved_pages"
    tokens_input: str | None = "usage.prompt_tokens"
    tokens_output: str | None = "usage.completion_tokens"
    cost_usd: str | None = "cost_usd"
    error: str | None = "error"


class AdapterConfig(BaseModel):
    """Declarative YAML specification for any HTTP JSON or SSE agent endpoint."""

    model_config = ConfigDict(extra="ignore")

    name: str = "custom"
    protocol: Literal["sse", "json"] = "json"
    endpoint: str = "/api/chat"
    method: Literal["POST", "GET"] = "POST"
    timeout: float = 45.0
    retries: int = 1
    delay_seconds: float = 0.0
    backoff_seconds: float = 2.0
    max_retry_delay_seconds: float = 30.0
    omit_null: bool = True
    headers: dict[str, str] = Field(default_factory=dict)
    request_template: dict[str, Any] = Field(default_factory=lambda: {"question": "{{question}}"})
    sse_event: str = "answer"
    sse_error_event: str = "error"
    response_map: ResponseMap = Field(default_factory=ResponseMap)


def load_adapter_config(path: Path) -> AdapterConfig:
    """Load an AdapterConfig from a YAML file."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"Adapter config must be a YAML mapping: {path}")
    return AdapterConfig.model_validate(raw)


def expand_env_vars(text: str) -> str:
    """Expand ${ENV_VAR} placeholders using current environment (empty string if unset)."""
    return _ENV_RE.sub(lambda m: os.getenv(m.group(1), ""), text)


def get_by_path(data: Any, path: str | None) -> Any:
    """Resolve a dot-delimited path supporting dict keys and list indices."""
    if not path or data is None:
        return None
    current = data
    for segment in path.split("."):
        if isinstance(current, Mapping):
            if segment not in current:
                return None
            current = current[segment]
        elif isinstance(current, list) and segment.isdigit():
            idx = int(segment)
            if idx < 0 or idx >= len(current):
                return None
            current = current[idx]
        else:
            return None
    return current


def render_template(value: Any, variables: Mapping[str, Any], *, omit_null: bool = True) -> Any:
    """Render {{var}} placeholders inside dicts, lists, and strings."""
    if isinstance(value, str):
        exact = _EXACT_VAR_RE.match(value)
        if exact:
            return variables.get(exact.group(1))
        return _INLINE_VAR_RE.sub(
            lambda m: "" if variables.get(m.group(1)) is None else str(variables.get(m.group(1))),
            value,
        )
    if isinstance(value, list):
        return [render_template(item, variables, omit_null=omit_null) for item in value]
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        for key, item in value.items():
            rendered = render_template(item, variables, omit_null=omit_null)
            if omit_null and rendered is None:
                continue
            out[str(key)] = rendered
        return out
    return value


def _extract_response(
    case: EvalCase,
    payload: Mapping[str, Any],
    rmap: ResponseMap,
    *,
    latency_ms: float,
    pricing: Mapping[str, Any] | None,
    fallback_error: str | None = None,
) -> AgentResponse:
    raw_answer = get_by_path(payload, rmap.answer)
    answer = "" if raw_answer is None else str(raw_answer)
    raw_model = get_by_path(payload, rmap.answer_model)
    answer_model = str(raw_model) if raw_model else None

    citations = _parse_citations(get_by_path(payload, rmap.citations))
    tools = _parse_tools(get_by_path(payload, rmap.tools))
    raw_pages = get_by_path(payload, rmap.retrieved_pages)
    retrieved_pages = (
        [dict(item) for item in raw_pages if isinstance(item, Mapping)]
        if isinstance(raw_pages, list)
        else []
    )

    tokens_in = _to_int(get_by_path(payload, rmap.tokens_input))
    tokens_out = _to_int(get_by_path(payload, rmap.tokens_output))
    if tokens_in is None:
        tokens_in = _to_int(payload.get("tokens_input")) or _to_int(payload.get("input_tokens"))
    if tokens_out is None:
        tokens_out = _to_int(payload.get("tokens_output")) or _to_int(payload.get("output_tokens"))
    cost_usd = _to_float(get_by_path(payload, rmap.cost_usd))

    raw_error = get_by_path(payload, rmap.error)
    error = fallback_error or (
        _error_message(raw_error)
        if isinstance(raw_error, Mapping)
        else (str(raw_error) if raw_error else None)
    )
    return _build_response(
        case,
        answer=answer,
        answer_model=answer_model,
        citations=citations,
        tools=tools,
        retrieved_pages=retrieved_pages,
        latency_ms=latency_ms,
        tokens_input=tokens_in,
        tokens_output=tokens_out,
        usage_estimated=None,
        cost_usd=cost_usd,
        error=error,
        pricing=pricing,
    )


def _parse_sse_with_config(
    case: EvalCase,
    raw_text: str,
    config: AdapterConfig,
    *,
    latency_ms: float,
    pricing: Mapping[str, Any] | None,
) -> AgentResponse:
    merged: dict[str, Any] = {}
    error_msg: str | None = None
    delta_parts: list[str] = []

    for event_name, data in parse_sse_frames(raw_text):
        text = data.strip()
        if not text or text == "[DONE]":
            continue
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            if event_name == config.sse_error_event:
                error_msg = text
            elif event_name == config.sse_event:
                delta_parts.append(text)
            continue
        if not isinstance(payload, dict):
            continue
        if event_name == config.sse_error_event:
            error_msg = _error_message(payload)
        elif event_name == config.sse_event or (
            event_name == "message" and get_by_path(payload, config.response_map.answer) is not None
        ):
            merged.update(payload)
            if isinstance(payload.get("delta"), str):
                delta_parts.append(payload["delta"])

    if not merged and delta_parts:
        merged[config.response_map.answer] = "".join(delta_parts)
    if not merged and error_msg is None:
        error_msg = "SSE stream ended without a matching answer event."

    return _extract_response(
        case,
        merged,
        config.response_map,
        latency_ms=latency_ms,
        pricing=pricing,
        fallback_error=error_msg,
    )


def call_adapter_api(
    base_url: str,
    case: EvalCase,
    config: AdapterConfig,
    *,
    timeout: float | None = None,
    pricing: Mapping[str, Any] | None = None,
    client: httpx.Client | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> AgentResponse:
    """Invoke any HTTP JSON or SSE agent described by AdapterConfig."""
    endpoint = expand_env_vars(config.endpoint)
    if endpoint.startswith(("http://", "https://")):
        url = endpoint
    else:
        url = f"{base_url.rstrip('/')}/{endpoint.lstrip('/')}"

    variables = {
        "case_id": case.id,
        "category": case.category,
        "question": case.question,
        "company": case.company,
        "year": case.year,
    }
    body = render_template(config.request_template, variables, omit_null=config.omit_null)
    headers = {k: expand_env_vars(v) for k, v in config.headers.items()}
    # Drop empty auth headers when optional env vars are unset.
    headers = {k: v for k, v in headers.items() if v.strip() and v.strip() != "Bearer"}
    if config.protocol == "sse":
        headers.setdefault("Accept", "text/event-stream")
    else:
        headers.setdefault("Accept", "application/json")

    req_timeout = timeout if timeout is not None else config.timeout
    owns_client = client is None
    http = client or httpx.Client(timeout=req_timeout)
    attempts = max(1, config.retries + 1)
    retryable_statuses = {429, 502, 503, 504}
    last_error = ""
    start = time.perf_counter()

    try:
        for attempt in range(attempts):
            start = time.perf_counter()
            try:
                if config.method == "GET":
                    resp = http.get(url, params=body, headers=headers, timeout=req_timeout)
                else:
                    resp = http.post(url, json=body, headers=headers, timeout=req_timeout)
                if resp.status_code >= 400:
                    retry_after = resp.headers.get("Retry-After")
                    retry_note = f" (Retry-After: {retry_after.strip()})" if retry_after else ""
                    snippet = " ".join(resp.text.strip().split())[:200]
                    last_error = (
                        f"HTTP {resp.status_code} {resp.reason_phrase}{retry_note}: {snippet}"
                        if snippet
                        else f"HTTP {resp.status_code} {resp.reason_phrase}{retry_note}"
                    )
                    if resp.status_code in retryable_statuses and attempt + 1 < attempts:
                        delay = _retry_delay_seconds(
                            attempt,
                            retry_after,
                            backoff_seconds=config.backoff_seconds,
                            max_retry_delay_seconds=config.max_retry_delay_seconds,
                        )
                        if delay is not None:
                            sleep_fn(delay)
                            continue
                    break
                latency_ms = (time.perf_counter() - start) * 1000.0
                if config.protocol == "sse":
                    return _parse_sse_with_config(
                        case, resp.text, config, latency_ms=latency_ms, pricing=pricing
                    )
                payload = resp.json()
                if not isinstance(payload, Mapping):
                    return _build_response(
                        case,
                        answer="",
                        answer_model=None,
                        citations=[],
                        tools=[],
                        retrieved_pages=[],
                        latency_ms=latency_ms,
                        tokens_input=None,
                        tokens_output=None,
                        usage_estimated=True,
                        cost_usd=None,
                        error="Target returned non-object JSON payload.",
                        pricing=pricing,
                    )
                return _extract_response(
                    case,
                    payload,
                    config.response_map,
                    latency_ms=latency_ms,
                    pricing=pricing,
                )
            except (httpx.TransportError, ValueError) as exc:
                last_error = f"{exc.__class__.__name__}: {exc}"
                if isinstance(exc, httpx.TransportError) and attempt + 1 < attempts:
                    delay = _retry_delay_seconds(
                        attempt,
                        None,
                        backoff_seconds=config.backoff_seconds,
                        max_retry_delay_seconds=config.max_retry_delay_seconds,
                    )
                    if delay is not None:
                        sleep_fn(delay)
                        continue
                break
        elapsed = (time.perf_counter() - start) * 1000.0
        return _build_response(
            case,
            answer="",
            answer_model=None,
            citations=[],
            tools=[],
            retrieved_pages=[],
            latency_ms=elapsed,
            tokens_input=0,
            tokens_output=0,
            usage_estimated=True,
            cost_usd=0.0,
            error=last_error or "Target request failed.",
            pricing=pricing,
        )
    finally:
        if owns_client:
            http.close()
