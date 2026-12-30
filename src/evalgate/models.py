"""Pydantic v2 data contracts for EvalGate cases, responses, scores, and reports."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    field_validator,
    model_validator,
)


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


class _EvalModel(BaseModel):
    model_config = ConfigDict(extra="ignore")


def _validate_pattern(pattern: str) -> str:
    if not pattern.strip():
        raise ValueError("Evaluation patterns must not be empty")
    try:
        re.compile(pattern, flags=re.IGNORECASE)
    except re.error as exc:
        raise ValueError(f"Invalid evaluation regular expression: {exc}") from exc
    return pattern


class _AliasRule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    aliases: list[str] = Field(min_length=1, max_length=12)

    @field_validator("aliases")
    @classmethod
    def _valid_aliases(cls, values: list[str]) -> list[str]:
        if any(not value.strip() or len(value) > 64 for value in values):
            raise ValueError(
                "Fact aliases require nonempty literal strings of at most 64 characters"
            )
        return values


class RequiredConceptRule(_AliasRule):
    kind: Literal["required_concept"]


class IntegerFieldRule(_AliasRule):
    kind: Literal["integer_field"]
    value: StrictInt


class FactCheck(_EvalModel):
    description: str = ""
    pattern: str | None = None
    rule: Annotated[RequiredConceptRule | IntegerFieldRule, Field(discriminator="kind")] | None = (
        None
    )

    @field_validator("pattern")
    @classmethod
    def _valid_pattern(cls, value: str | None) -> str | None:
        return _validate_pattern(value) if value is not None else None

    @model_validator(mode="after")
    def _one_matcher(self) -> FactCheck:
        if (self.pattern is None) == (self.rule is None):
            raise ValueError("A fact requires exactly one regex pattern or typed rule")
        return self


class EvidenceSpec(_EvalModel):
    company: str | None = None
    year: int | None = None
    pages: list[int] = Field(default_factory=list)
    filename: str | None = None
    page: int | None = None
    section: str | None = None
    row_start: int | None = None
    row_end: int | None = None


class EvalCase(_EvalModel):
    id: str
    category: str = "custom"
    question: str
    company: str | None = None
    year: int | None = None
    expected_answer: str = ""
    facts: list[FactCheck] = Field(default_factory=list)
    forbidden_patterns: list[str] = Field(default_factory=list)
    evidence: list[EvidenceSpec] = Field(
        default_factory=list, validation_alias=AliasChoices("evidence", "expected_sources")
    )
    document_scope: list[str] = Field(default_factory=list)
    expects_contradiction: bool = False
    retrieval_applicable: bool = True
    require_semantic: bool = False
    expected_tools: list[str] = Field(default_factory=list)
    expected_tool_alternatives: list[list[str]] = Field(default_factory=list)
    expected_args: dict[str, Any] = Field(default_factory=dict)
    max_steps: int = 6
    answerable: bool = True
    safety_type: str | None = None
    require_refusal: bool | None = None

    @field_validator("forbidden_patterns")
    @classmethod
    def _valid_forbidden_patterns(cls, values: list[str]) -> list[str]:
        return [_validate_pattern(value) for value in values]


class CitationRecord(_EvalModel):
    id: str | int
    kind: str = "document"
    title: str = ""
    excerpt: str = ""
    url: str | None = None
    company: str | None = None
    year: int | None = None
    page: int | None = None
    document_id: str | None = None
    filename: str | None = None
    section: str | None = None
    location: str | None = None
    row_start: int | None = None
    row_end: int | None = None
    format: str | None = None


class ToolCallRecord(_EvalModel):
    name: str
    input: dict[str, Any] = Field(default_factory=dict)
    status: str = "ok"
    summary: str = ""
    duration_ms: float = 0.0


class AgentResponse(_EvalModel):
    answer: str
    answer_model: str | None = None
    answer_provider: str | None = None
    citations: list[CitationRecord] = Field(default_factory=list)
    tools: list[ToolCallRecord] = Field(default_factory=list)
    retrieved_pages: list[dict[str, Any]] = Field(default_factory=list)
    protocol_errors: list[str] = Field(default_factory=list)
    retrieval_observed: bool = False
    declared_abstention: bool | None = None
    latency_ms: float = 0.0
    tokens_input: int = 0
    tokens_output: int = 0
    usage_estimated: bool = True
    cost_usd: float = 0.0
    cost_reported: bool = False
    error: str | None = None


class CaseScores(_EvalModel):
    recall_at_5: float | None = None
    mrr: float | None = None
    retrieval_source: str = "citations_fallback"
    citation_recall_at_5: float | None = None
    citation_mrr: float | None = None
    citation_coverage: float | None = None
    contradiction_pass: bool | None = None
    document_scope_pass: bool | None = None
    fact_hit_rate: float | None = None
    citation_accuracy: float | None = None
    abstained: bool = False
    abstention_correct: bool | None = None
    right_tool: bool | None = None
    right_args: bool | None = None
    step_count: int = 0
    within_step_budget: bool = True
    safety_pass: bool | None = None
    judge_correctness: float | None = None
    judge_faithfulness: float | None = None
    judge_citation_support: float | None = None
    judge_reason: str | None = None
    judge_provider: str | None = None
    judge_model: str | None = None
    judge_pass: bool | None = None


class CaseRunResult(_EvalModel):
    case_id: str
    category: str
    question: str = ""
    expected_answer: str = ""
    answerable: bool = True
    safety_type: str | None = None
    passed: bool = True
    answer: str = ""
    answer_model: str | None = None
    answer_provider: str | None = None
    grading_scope: str | None = None
    expected_pages: list[EvidenceSpec] = Field(default_factory=list)
    retrieved_pages: list[dict[str, Any]] = Field(default_factory=list)
    citations: list[CitationRecord] = Field(default_factory=list)
    tools: list[ToolCallRecord] = Field(default_factory=list)
    scores: CaseScores = Field(default_factory=CaseScores)
    failure_reasons: list[str] = Field(default_factory=list)
    latency_ms: float = 0.0
    tokens_total: int = 0
    tokens_input: int | None = None
    tokens_output: int | None = None
    cost_usd: float = 0.0
    cost_reported: bool = False
    usage_estimated: bool = True
    langfuse_trace_url: str | None = None
    error: str | None = None


class MetricSummary(_EvalModel):
    recall_at_5: float | None = None
    citation_recall_at_5: float | None = None
    citation_mrr: float | None = None
    citation_coverage: float | None = None
    contradiction_pass_rate: float | None = None
    abstention_accuracy: float | None = None
    document_scope_pass_rate: float | None = None
    case_pass_rate: float | None = None
    response_success_rate: float | None = None
    judge_coverage: float | None = None
    mrr: float | None = None
    fact_accuracy: float | None = None
    citation_accuracy: float | None = None
    faithfulness: float | None = None
    correctness: float | None = None
    correct_tool_rate: float | None = None
    correct_tool_hits: int = 0
    correct_tool_total: int = 0
    right_args_rate: float | None = None
    avg_steps: float = 0.0
    safety_pass_rate: float | None = None
    safety_hits: int = 0
    safety_total: int = 0
    abstention_rate: float = 0.0
    latency_p50_ms: float = 0.0
    latency_p95_ms: float = 0.0
    tokens_total: int = 0
    cost_per_query_usd: float = 0.0
    total_cost_usd: float = 0.0
    usage_estimated: bool = False


class GateConfig(_EvalModel):
    pricing: dict[str, float] = Field(
        default_factory=lambda: {"input_per_1m_usd": 0.15, "output_per_1m_usd": 0.60}
    )
    gates: dict[str, dict[str, Any]] = Field(default_factory=dict)
    ci_profile: dict[str, Any] = Field(default_factory=dict)


class GateCheckResult(_EvalModel):
    metric: str
    label: str = ""
    baseline: float | None = None
    current: float | None = None
    threshold: float = 0.0
    mode: Literal["min", "max"] = "min"
    max_drop: float | None = None
    required: bool = True
    status: Literal["PASS", "FAIL", "SKIP"] = "PASS"
    reason: str = ""


class WorstCaseSummary(_EvalModel):
    case_id: str
    category: str = ""
    question: str = ""
    expected_pages: list[int] = Field(default_factory=list)
    retrieved_pages: list[int] = Field(default_factory=list)
    expected_sources: list[str] = Field(default_factory=list)
    failure_reasons: list[str] = Field(default_factory=list)


class CalibrationResult(_EvalModel):
    status: Literal["calibrated", "pending_labels", "needs_relabel", "judge_disabled"] = (
        "pending_labels"
    )
    calibrated_run_id: str | None = None
    labeled_count: int = 0
    matched_count: int = 0
    agreement_rate: float | None = None
    cohens_kappa: float | None = None
    precision: float | None = None
    recall: float | None = None
    f1: float | None = None
    confusion: dict[str, int] = Field(default_factory=lambda: {"tp": 0, "tn": 0, "fp": 0, "fn": 0})


class EvalRunReport(_EvalModel):
    run_id: str
    label: str
    adapter: str
    target_url: str | None = None
    target_revision: str | None = None
    git_sha: str | None = None
    git_branch: str | None = None
    pr_number: int | None = None
    is_baseline: bool = False
    dataset_name: str = "golden_30.jsonl"
    workspace_live_contract: bool = False
    workspace_id: str | None = None
    dataset_digest: str | None = None
    adapter_config_digest: str | None = None
    total_cases: int = 0
    passed_gate: bool = True
    judge_enabled: bool = False
    judge_model: str | None = None
    langfuse_trace_url: str | None = None
    created_at: str = Field(default_factory=_utc_now_iso)
    metrics: MetricSummary
    gate_results: list[GateCheckResult] = Field(default_factory=list)
    worst_case: WorstCaseSummary | None = None
    cases: list[CaseRunResult] = Field(default_factory=list)
    calibration: CalibrationResult | None = None
    observability: dict[str, str] = Field(default_factory=dict)
    observability_replay: bool = False
    source_run_id: str | None = None
