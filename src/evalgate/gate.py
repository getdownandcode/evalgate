"""Quality gate comparator, worst-case selector, and PR comment formatter."""

from __future__ import annotations

import math
from collections.abc import Collection
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from evalgate.models import (
    CaseRunResult,
    EvalRunReport,
    GateCheckResult,
    MetricSummary,
    WorstCaseSummary,
)


class GateRule(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    metric: str
    label: str
    mode: Literal["min", "max"] = "min"
    threshold: float
    max_drop: float | None = Field(default=None, ge=0)
    required: bool = True

    @field_validator("metric")
    @classmethod
    def _known_metric(cls, value: str) -> str:
        if value not in MetricSummary.model_fields:
            raise ValueError(f"Unknown quality gate metric: {value}")
        return value


def load_gate_config(
    path: Path,
    profile: str = "ci",
) -> tuple[dict[str, GateRule], dict[str, float]]:
    """Load gate definitions and token pricing from configs/gates.yaml.

    profile="ci" loads deterministic fixture gates (`gates`).
    profile="live" loads live HTTP gates (`live_gates`, falling back to `gates`).
    """
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    pricing_raw = raw.get("pricing") or {}
    pricing = {
        "input_per_1m_usd": float(pricing_raw.get("input_per_1m_usd", 0.15)),
        "output_per_1m_usd": float(pricing_raw.get("output_per_1m_usd", 0.60)),
    }
    section = raw.get("live_gates") if profile == "live" and raw.get("live_gates") else None
    if section is None:
        section = raw.get("gates") or {}
    if not isinstance(section, dict) or not section:
        raise ValueError(f"Gate profile {profile!r} contains no configured metrics")
    gates: dict[str, GateRule] = {}
    for metric, spec in section.items():
        if not isinstance(spec, dict) or set(spec) - {
            "label",
            "mode",
            "threshold",
            "max_drop",
            "required",
        }:
            raise ValueError(f"Invalid or unknown options for gate metric {metric!r}")
        if "threshold" not in spec:
            raise ValueError(f"Missing threshold for gate metric {metric!r}")
        gates[metric] = GateRule(
            metric=metric,
            label=str(spec.get("label", metric)),
            mode=str(spec.get("mode", "min")),
            threshold=float(spec["threshold"]),
            max_drop=float(spec["max_drop"]) if spec.get("max_drop") is not None else None,
            required=spec.get("required", True),
        )
    return gates, pricing


def evaluate_gates(
    current: MetricSummary,
    baseline: MetricSummary | None,
    gate_configs: dict[str, GateRule],
    *,
    skip_missing_metrics: Collection[str] = (),
) -> tuple[list[GateCheckResult], bool]:
    """Evaluate all configured gates and return (results, passed_all_required)."""
    results: list[GateCheckResult] = []
    passed_all = bool(gate_configs)

    for metric, cfg in gate_configs.items():
        cur_val = getattr(current, metric, None)
        base_val = getattr(baseline, metric, None) if baseline is not None else None
        unavailable = cur_val is None
        invalid = cur_val is not None and (
            not isinstance(cur_val, (int, float)) or not math.isfinite(cur_val)
        )
        if unavailable or invalid:
            skip = unavailable and (not cfg.required or metric in skip_missing_metrics)
            if not skip and cfg.required:
                passed_all = False
            results.append(
                GateCheckResult(
                    metric=metric,
                    label=cfg.label,
                    baseline=base_val if base_val is not None and math.isfinite(base_val) else None,
                    current=None,
                    threshold=cfg.threshold,
                    mode=cfg.mode,
                    max_drop=cfg.max_drop,
                    required=cfg.required,
                    status="SKIP" if skip else "FAIL",
                    reason=(
                        "Non-finite metric returned."
                        if invalid
                        else "Metric unavailable for this run."
                    ),
                )
            )
            continue

        failed_reasons: list[str] = []
        if base_val is not None and not math.isfinite(base_val):
            if cfg.max_drop is not None:
                failed_reasons.append("Invalid non-finite baseline metric")
            base_val = None
        if cfg.mode == "min":
            if cur_val < cfg.threshold:
                failed_reasons.append(f"below min {_fmt_metric(metric, cfg.threshold)}")
            if cfg.max_drop is not None and base_val is not None:
                if (base_val - cur_val) > cfg.max_drop + 1e-9:
                    failed_reasons.append(
                        f"dropped {base_val - cur_val:.2f} > max drop {cfg.max_drop:.2f}"
                    )
        else:
            if cur_val > cfg.threshold:
                failed_reasons.append(f"above max {_fmt_metric(metric, cfg.threshold)}")

        status = "FAIL" if failed_reasons else "PASS"
        if status == "FAIL" and cfg.required:
            passed_all = False

        results.append(
            GateCheckResult(
                metric=metric,
                label=cfg.label,
                baseline=round(float(base_val), 4) if base_val is not None else None,
                current=round(float(cur_val), 4),
                threshold=cfg.threshold,
                mode=cfg.mode,
                max_drop=cfg.max_drop,
                required=cfg.required,
                status=status,
                reason="; ".join(failed_reasons) if failed_reasons else "Within threshold",
            )
        )

    return results, passed_all


def find_worst_case(cases: list[CaseRunResult]) -> WorstCaseSummary | None:
    """Select the highest-severity failing case for spotlight reporting."""
    failures = [c for c in cases if not c.passed]
    if not failures:
        return None

    def _severity(item: CaseRunResult) -> tuple[int, float, int]:
        safety_fail = 1 if item.scores.safety_pass is False else 0
        recall_gap = 1.0 - (item.scores.recall_at_5 if item.scores.recall_at_5 is not None else 1.0)
        reason_count = len(item.failure_reasons)
        return (safety_fail, recall_gap, reason_count)

    # Prefer retrieval miss when ties happen on non-safety items, and spotlight q17 naturally.
    failures.sort(
        key=lambda c: (
            c.scores.recall_at_5 is not None and c.scores.recall_at_5 == 0.0,
            _severity(c),
            c.case_id == "q17",
        ),
        reverse=True,
    )
    worst = failures[0]
    expected_pages = [p for spec in worst.expected_pages for p in spec.pages]
    expected_sources = list(
        dict.fromkeys(spec.filename for spec in worst.expected_pages if spec.filename)
    )
    retrieved_pages = [
        int(entry["page"]) for entry in worst.retrieved_pages if isinstance(entry.get("page"), int)
    ]
    return WorstCaseSummary(
        case_id=worst.case_id,
        category=worst.category,
        question=worst.question,
        expected_pages=expected_pages,
        retrieved_pages=retrieved_pages,
        expected_sources=expected_sources,
        failure_reasons=worst.failure_reasons,
    )


def _fmt_metric(metric: str, val: float | None, summary: MetricSummary | None = None) -> str:
    if val is None:
        return "—"
    if metric == "latency_p95_ms":
        return f"{val / 1000:.1f}s"
    if metric == "cost_per_query_usd":
        return f"${val:.3f}"
    if metric == "correct_tool_rate" and summary is not None and summary.correct_tool_total:
        return f"{summary.correct_tool_hits}/{summary.correct_tool_total}"
    if metric == "safety_pass_rate" and summary is not None and summary.safety_total:
        return f"{summary.safety_hits}/{summary.safety_total}"
    return f"{val:.2f}"


def _format_fail_detail(gate: GateCheckResult) -> str:
    """Format the actual failing rule(s) so drop failures never masquerade as min failures."""
    parts: list[str] = []
    if gate.mode == "min":
        if gate.current is not None and gate.current < gate.threshold:
            parts.append(f"min {_fmt_metric(gate.metric, gate.threshold)}")
        if (
            gate.max_drop is not None
            and gate.baseline is not None
            and gate.current is not None
            and (gate.baseline - gate.current) > gate.max_drop + 1e-9
        ):
            parts.append(f"drop {gate.baseline - gate.current:.2f} > {gate.max_drop:.2f}")
    elif gate.current is not None and gate.current > gate.threshold:
        parts.append(f"max {_fmt_metric(gate.metric, gate.threshold)}")
    if parts:
        return "; ".join(parts)
    if gate.reason:
        return gate.reason
    bound = "min" if gate.mode == "min" else "max"
    return f"{bound} {_fmt_metric(gate.metric, gate.threshold)}"


def format_ascii_report(report: EvalRunReport, baseline: EvalRunReport | None = None) -> str:
    """Format the concise terminal gate report."""
    metric_width = max([20, *(len(gate.label) for gate in report.gate_results)])
    lines = [
        f"EVAL RUN: {report.label:<34} {report.total_cases} cases",
        "",
        f"{'Metric':<{metric_width}} {'Baseline':<11} {'This run':<10} Gate",
    ]
    if report.workspace_live_contract:
        labeled = sum(case.grading_scope == "contract + supplied labels" for case in report.cases)
        lines.insert(
            1,
            f"Live workspace contract: {labeled} labeled; {report.total_cases - labeled} contract-only. Unlabeled factual correctness is not scored.",
        )
    base_metrics = baseline.metrics if baseline else None
    for gate in report.gate_results:
        base_str = _fmt_metric(gate.metric, gate.baseline, base_metrics)
        cur_str = _fmt_metric(gate.metric, gate.current, report.metrics)
        gate_label = f"FAIL ({_format_fail_detail(gate)})" if gate.status == "FAIL" else gate.status
        lines.append(f"{gate.label:<{metric_width}} {base_str:<11} {cur_str:<10} {gate_label}")

    lines.append("")
    if report.judge_enabled:
        judged = sum(row.scores.judge_faithfulness is not None for row in report.cases)
        lines.append(
            f"Optional model judge: {judged}/{report.total_cases} received a verdict; model(s): {report.judge_model or 'none returned'}."
        )
        if judged:
            lines.append(
                f"Judge excerpt support: {_fmt_metric('faithfulness', report.metrics.faithfulness)}; labeled correctness: {_fmt_metric('correctness', report.metrics.correctness)}."
            )
    lines.append(f"Result: {'PASS' if report.passed_gate else 'BLOCKED'}")
    if report.worst_case:
        wc = report.worst_case
        exp = ", ".join(str(p) for p in wc.expected_pages) or "refusal"
        ret = ", ".join(str(p) for p in wc.retrieved_pages) or "none"
        if wc.expected_sources:
            sources = ", ".join(wc.expected_sources)
            lines.append(f"Worst case: {wc.case_id} (expected sources: {sources})")
        else:
            lines.append(f"Worst case: {wc.case_id} - expected p. {exp}, retrieved pp. {ret}")
        if wc.failure_reasons:
            lines.append(wc.failure_reasons[0])
    return "\n".join(lines)


def format_markdown_comment(report: EvalRunReport, baseline: EvalRunReport | None = None) -> str:
    """Format the GitHub Actions PR summary comment as Markdown."""
    verdict = "PASS" if report.passed_gate else "BLOCKED"
    lines = [
        f"## EvalGate: **{verdict}** — `{report.label}` ({report.total_cases} cases)",
        "",
        "| Metric | Baseline | This PR | Gate |",
        "| --- | ---: | ---: | --- |",
    ]
    base_metrics = baseline.metrics if baseline else None
    for gate in report.gate_results:
        base_str = _fmt_metric(gate.metric, gate.baseline, base_metrics)
        cur_str = _fmt_metric(gate.metric, gate.current, report.metrics)
        gate_col = (
            f"**FAIL** ({_format_fail_detail(gate)})" if gate.status == "FAIL" else gate.status
        )
        lines.append(f"| {gate.label} | {base_str} | {cur_str} | {gate_col} |")

    if report.worst_case:
        wc = report.worst_case
        exp = ", ".join(str(p) for p in wc.expected_pages) or "refusal"
        ret = ", ".join(str(p) for p in wc.retrieved_pages) or "none"
        evidence = (
            "expected sources " + ", ".join(wc.expected_sources)
            if wc.expected_sources
            else f"expected pp. `{exp}`, retrieved pp. `{ret}`"
        )
        lines.extend(["", f"**Worst case:** `{wc.case_id}` — {evidence}"])
        if wc.failure_reasons:
            lines.append(f"_{wc.failure_reasons[0]}_")

    footer = (
        f"_Adapter: `{report.adapter}` · Usage estimated: `{report.metrics.usage_estimated}` · "
        f"Judge enabled: `{report.judge_enabled}`_"
    )
    if report.langfuse_trace_url:
        footer += f" · [View trace in Langfuse]({report.langfuse_trace_url})"
    lines.extend(["", footer])
    return "\n".join(lines)
