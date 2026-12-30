"""Configurable HTTP/SSE adapter so EvalGate can target any RAG or agent endpoint."""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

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
    answer_provider: str | None = "answer_provider"
    abstained: str | None = "abstained"
    citations: str | None = "citations"
    tools: str | None = "tools"
    retrieved_pages: str | None = "retrieved_pages"
    tokens_input: str | None = "usage.prompt_tokens"
    tokens_output: str | None = "usage.completion_tokens"
    cost_usd: str | None = "cost_usd"
    error: str | None = "error"


class InventoryConfig(BaseModel):
    endpoint: str
    items: str = "documents"
    filename: str = "filename"
    document_id: str = "id"
    status: str | None = "status"
    ready_status: str = "ready"


class AdapterConfig(BaseModel):
    """Declarative YAML specification for any HTTP JSON or SSE agent endpoint."""

    model_config = ConfigDict(extra="ignore")

    name: str = "custom"
    protocol: Literal["sse", "json"] = "json"
    endpoint: str = "/api/chat"
    workspace_id: str | None = None
    inventory: InventoryConfig | None = None
    require_ranked_retrieval: bool = False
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


def _request_headers(config: AdapterConfig) -> dict[str, str]:
    headers = {key: expand_env_vars(value) for key, value in config.headers.items()}
    return {key: value for key, value in headers.items() if value.strip() not in ("", "Bearer")}


def _endpoint_url(base_url: str, endpoint: str) -> str:
    if endpoint.startswith(("http://", "https://")):
        return endpoint
    return f"{base_url.rstrip('/')}/{endpoint.lstrip('/')}"


def _has_binding(value: Any, name: str) -> bool:
    if isinstance(value, Mapping):
        return any(_has_binding(item, name) for item in value.values())
    if isinstance(value, list):
        return any(_has_binding(item, name) for item in value)
    match = _EXACT_VAR_RE.fullmatch(value) if isinstance(value, str) else None
    return match is not None and match.group(1) == name


def resolve_inventory(
    base_url: str,
    cases: list[EvalCase],
    config: AdapterConfig,
    *,
    timeout: float,
    include_all: bool = False,
) -> dict[str, str]:
    """Resolve ready document names to unambiguous IDs before sending chat requests."""
    scoped = any(case.document_scope for case in cases)
    inventory = config.inventory
    if inventory is None:
        if scoped:
            raise ValueError("Document-scoped cases require an adapter inventory configuration.")
        return {}
    if scoped and not _has_binding(config.request_template, "document_ids"):
        raise ValueError("The adapter request template must bind scoped document IDs.")
    workspace_id = config.workspace_id
    if not workspace_id:
        raise ValueError("The adapter inventory requires a workspace ID.")
    required = {filename for case in cases for filename in case.document_scope}
    required.update(spec.filename for case in cases for spec in case.evidence if spec.filename)
    endpoint = render_template(
        expand_env_vars(inventory.endpoint), {"workspace_id": quote(workspace_id, safe="")}
    )
    try:
        response = httpx.get(
            _endpoint_url(base_url, endpoint),
            headers={**_request_headers(config), "Accept": "application/json"},
            timeout=timeout,
        )
        response.raise_for_status()
        entries = get_by_path(response.json(), inventory.items)
    except (httpx.HTTPError, ValueError) as exc:
        raise ValueError(f"Workspace {workspace_id!r} inventory could not be read: {exc}") from exc
    if not isinstance(entries, list):
        raise ValueError(f"Workspace {workspace_id!r} inventory did not return a document list.")
    found: dict[str, list[str | None]] = {}
    for entry in entries:
        filename = get_by_path(entry, inventory.filename)
        if not isinstance(filename, str) or (not include_all and filename not in required):
            continue
        identifier = get_by_path(entry, inventory.document_id)
        ready = (
            not inventory.status or get_by_path(entry, inventory.status) == inventory.ready_status
        )
        found.setdefault(filename, []).append(
            identifier if ready and isinstance(identifier, str) and identifier.strip() else None
        )
    verified: dict[str, str] = {}
    invalid: list[str] = []
    for filename in sorted(required):
        matches = found.get(filename, [])
        if len(matches) != 1 or not matches[0]:
            invalid.append(filename)
        else:
            verified[filename] = matches[0]
    if include_all:
        # Optional files can coexist with duplicates or pending uploads. Only uniquely
        # identifiable, ready entries may be cited; required ambiguous names still fail.
        for filename, matches in found.items():
            if len(matches) == 1 and matches[0]:
                verified[filename] = matches[0]
    if invalid:
        raise ValueError(
            f"Workspace {workspace_id!r} is missing a unique ready document ID for: "
            + ", ".join(invalid)
        )
    if len(set(verified.values())) != len(verified):
        raise ValueError(f"Workspace {workspace_id!r} returned IDs shared by distinct documents.")
    return verified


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

    raw_citations = get_by_path(payload, rmap.citations)
    citations = _parse_citations(raw_citations)
    tools = _parse_tools(get_by_path(payload, rmap.tools))
    raw_pages = get_by_path(payload, rmap.retrieved_pages)
    retrieved_pages = (
        [dict(item) for item in raw_pages if isinstance(item, Mapping)]
        if isinstance(raw_pages, list)
        else []
    )

    # Legacy adapters can coerce inputs; keep the strict workspace gate aware of malformed records.
    protocol_errors: list[str] = []
    if not isinstance(raw_answer, str):
        protocol_errors.append("Answer must be a string.")
    if not isinstance(raw_model, str):
        protocol_errors.append("Answer model must be a string.")
    if not isinstance(raw_citations, list) or len(citations) != len(raw_citations):
        protocol_errors.append("Citations must be a list of valid citation records.")
    if isinstance(raw_pages, list) and len(raw_pages) != len(retrieved_pages):
        protocol_errors.append("Ranked retrieval contains an invalid record.")
    abstained = get_by_path(payload, rmap.abstained)
    if abstained is not None and not isinstance(abstained, bool):
        protocol_errors.append("Explicit abstention flag must be boolean.")

    def token_count(mapping_path: str | None, *aliases: str) -> int | None:
        raw = get_by_path(payload, mapping_path)
        if raw is None:
            raw = next((payload[key] for key in aliases if payload.get(key) is not None), None)
        parsed = _to_int(raw)
        if raw is not None and parsed is None:
            protocol_errors.append("Reported token usage must be a finite nonnegative integer.")
        return parsed

    tokens_in = token_count(rmap.tokens_input, "tokens_input", "input_tokens")
    tokens_out = token_count(rmap.tokens_output, "tokens_output", "output_tokens")
    raw_cost = get_by_path(payload, rmap.cost_usd)
    cost_usd = _to_float(raw_cost)
    if raw_cost is not None and cost_usd is None:
        protocol_errors.append("Reported cost must be finite and nonnegative.")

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
        answer_provider=get_by_path(payload, rmap.answer_provider),
        declared_abstention=abstained,
        protocol_errors=protocol_errors,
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
        retrieval_observed=isinstance(raw_pages, list),
    )


def _parse_sse_with_config(
    case: EvalCase,
    raw_text: str,
    config: AdapterConfig,
    *,
    latency_ms: float,
    pricing: Mapping[str, Any] | None,
) -> AgentResponse:
    final_payload: dict[str, Any] | None = None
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
            if get_by_path(payload, config.response_map.answer) is not None:
                # Each final answer is a complete snapshot. Never carry provider,
                # citations or retrieval metadata from an older answer forward.
                final_payload = dict(payload)
            elif isinstance(payload.get("delta"), str):
                delta_parts.append(payload["delta"])
            elif event_name == config.sse_event:
                # A malformed final answer must not silently reuse a previous one.
                final_payload = dict(payload)
    if final_payload is None and delta_parts:
        # Preserve legacy generic text-only streaming adapters. Dotted mappings
        # require a properly structured final payload.
        if "." not in config.response_map.answer:
            final_payload = {config.response_map.answer: "".join(delta_parts)}
    if final_payload is None and error_msg is None:
        error_msg = "SSE stream ended without a matching answer event."

    return _extract_response(
        case,
        final_payload or {},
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
    document_ids_by_filename: Mapping[str, str] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> AgentResponse:
    """Invoke any HTTP JSON or SSE agent described by AdapterConfig."""
    url = _endpoint_url(base_url, expand_env_vars(config.endpoint))
    if case.document_scope and not document_ids_by_filename:
        raise ValueError(f"{case.id}: scoped chat requires a verified document inventory.")
    document_ids = (
        [document_ids_by_filename[filename] for filename in case.document_scope]
        if document_ids_by_filename and case.document_scope
        else None
    )
    variables = {
        "case_id": case.id,
        "category": case.category,
        "question": case.question,
        "company": case.company,
        "year": case.year,
        "workspace_id": config.workspace_id,
        "document_ids": document_ids,
    }
    body = render_template(config.request_template, variables, omit_null=config.omit_null)
    headers = _request_headers(config)
    if document_ids and not _has_binding(config.request_template, "document_ids"):
        raise ValueError(
            f"{case.id}: adapter request template did not include scoped document IDs."
        )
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
            try:
                if config.method == "GET":
                    resp = http.get(url, params=body, headers=headers, timeout=req_timeout)
                else:
                    resp = http.post(url, json=body, headers=headers, timeout=req_timeout)
                if not 200 <= resp.status_code < 300:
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
