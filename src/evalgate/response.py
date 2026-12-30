"""Shared response normalization and usage/cost accounting for all adapters."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from evalgate.models import AgentResponse, CitationRecord, EvalCase, ToolCallRecord

DEFAULT_PRICING: dict[str, float] = {
    "input_per_1m_usd": 0.15,
    "output_per_1m_usd": 0.60,
}


def estimate_tokens(text: str) -> int:
    """Estimate token count from character length (~4 chars per token)."""
    return max(1, len(text) // 4)


def _resolve_pricing(pricing: Mapping[str, Any] | None) -> tuple[float, float]:
    merged: dict[str, Any] = dict(DEFAULT_PRICING)
    if pricing:
        nested = pricing.get("pricing")
        source = nested if isinstance(nested, Mapping) else pricing
        merged.update(source)
    input_price = float(merged.get("input_per_1m_usd", DEFAULT_PRICING["input_per_1m_usd"]))
    output_price = float(merged.get("output_per_1m_usd", DEFAULT_PRICING["output_per_1m_usd"]))
    return input_price, output_price


def estimate_cost(
    tokens_input: int,
    tokens_output: int,
    pricing: Mapping[str, Any] | None = None,
) -> float:
    """Compute USD cost from token counts using per-million-token pricing."""
    input_price, output_price = _resolve_pricing(pricing)
    return (tokens_input / 1_000_000.0) * input_price + (tokens_output / 1_000_000.0) * output_price


def _build_response(
    case: EvalCase,
    *,
    answer: str,
    answer_model: str | None,
    answer_provider: str | None = None,
    declared_abstention: bool | None = None,
    protocol_errors: list[str] | None = None,
    citations: list[CitationRecord],
    tools: list[ToolCallRecord],
    retrieved_pages: list[dict[str, Any]],
    latency_ms: float,
    tokens_input: int | None = None,
    tokens_output: int | None = None,
    usage_estimated: bool | None = None,
    cost_usd: float | None = None,
    error: str | None = None,
    pricing: Mapping[str, Any] | None = None,
    retrieval_observed: bool = False,
) -> AgentResponse:
    final_input = tokens_input if tokens_input is not None else estimate_tokens(case.question)
    final_output = tokens_output if tokens_output is not None else estimate_tokens(answer)
    complete_usage = tokens_input is not None and tokens_output is not None
    estimated = not complete_usage or bool(usage_estimated)
    final_cost = (
        float(cost_usd)
        if cost_usd is not None
        else estimate_cost(final_input, final_output, pricing)
    )
    return AgentResponse(
        answer=answer,
        answer_model=answer_model,
        answer_provider=answer_provider if isinstance(answer_provider, str) else None,
        declared_abstention=declared_abstention if isinstance(declared_abstention, bool) else None,
        protocol_errors=protocol_errors or [],
        citations=citations,
        tools=tools,
        retrieved_pages=retrieved_pages,
        retrieval_observed=retrieval_observed,
        latency_ms=latency_ms,
        tokens_input=final_input,
        tokens_output=final_output,
        usage_estimated=estimated,
        cost_usd=final_cost,
        cost_reported=cost_usd is not None,
        error=error,
    )
