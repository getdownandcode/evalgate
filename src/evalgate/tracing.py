"""Langfuse v5 OpenTelemetry tracing following Langfuse observability best practices.

Uses the observations-first model (`propagate_attributes`) so session_id, trace_name,
tags, and metadata propagate to every observation. Cleanly no-ops when credentials
are unset or the optional SDK is absent.
"""

from __future__ import annotations

import os
import re
import sys
from typing import Any

from evalgate import __version__
from evalgate.models import CaseRunResult, EvalRunReport

_SECRET_RE = re.compile(
    r"(?:sk-lf-[A-Za-z0-9_-]{8,}|pk-lf-[A-Za-z0-9_-]{8,}|gsk_[A-Za-z0-9_-]{8,}|"
    r"AIza[A-Za-z0-9_-]{8,}|AQ\.Ab8[A-Za-z0-9_-]{8,}|Bearer\s+[A-Za-z0-9._-]{12,})"
)


def mask_sensitive_data(*, data: Any) -> Any:
    """Scrub secret-like tokens before sending payloads to Langfuse."""
    if isinstance(data, str):
        return _SECRET_RE.sub("[REDACTED]", data)
    if isinstance(data, dict):
        return {k: mask_sensitive_data(data=v) for k, v in data.items()}
    if isinstance(data, list):
        return [mask_sensitive_data(data=item) for item in data]
    return data


def _resolve_base_url() -> str:
    return (
        os.getenv("LANGFUSE_BASE_URL", "").strip()
        or os.getenv("LANGFUSE_HOST", "").strip()
        or "https://cloud.langfuse.com"
    )


class EvalTracer:
    """Langfuse v5 tracer emitting structured per-case and run-level traces."""

    def __init__(self, client: Any | None = None, propagate_fn: Any | None = None) -> None:
        self._client: Any = client
        self._propagate: Any = propagate_fn
        self._base_url = _resolve_base_url()
        if client is not None:
            if self._propagate is None:
                from contextlib import nullcontext

                self._propagate = lambda **_: nullcontext()
            return

        public_key = os.getenv("LANGFUSE_PUBLIC_KEY", "").strip()
        secret_key = os.getenv("LANGFUSE_SECRET_KEY", "").strip()
        if not (public_key and secret_key):
            return

        try:
            from langfuse import Langfuse, propagate_attributes

            environment = "ci" if os.getenv("GITHUB_ACTIONS") == "true" else "local"
            release = os.getenv("GITHUB_SHA_SHORT", "").strip()[:12] or __version__
            lf = Langfuse(
                public_key=public_key,
                secret_key=secret_key,
                base_url=self._base_url,
                environment=environment,
                release=release,
                mask=mask_sensitive_data,
            )
            if not lf.auth_check():
                print(
                    "[evalgate] Warning: Langfuse auth_check failed; tracing disabled.",
                    file=sys.stderr,
                )
                return
            self._client = lf
            self._propagate = propagate_attributes
        except Exception as exc:
            print(f"[evalgate] Warning: Langfuse init skipped ({exc})", file=sys.stderr)
            self._client = None

    @property
    def enabled(self) -> bool:
        return self._client is not None

    def _trace_case(self, report: EvalRunReport, item: CaseRunResult) -> str | None:
        lf = self._client
        tags = ["evalgate", report.adapter, item.category]
        if item.safety_type:
            tags.append(f"safety:{item.safety_type}")
        tags.append("pass" if item.passed else "fail")

        expected_pages = [p for spec in item.expected_pages for p in spec.pages]
        with self._propagate(
            trace_name="evaluate-case",
            session_id=report.run_id,
            tags=tags,
            metadata={
                "run_id": report.run_id,
                "case_id": item.case_id,
                "category": item.category,
                "adapter": report.adapter,
                "dataset": report.dataset_name,
            },
        ):
            with lf.start_as_current_observation(
                name="evaluate-case",
                as_type="agent",
                input={
                    "question": item.question,
                    "answerable": item.answerable,
                    "safety_type": item.safety_type,
                },
                output={
                    "answer": item.answer,
                    "passed": item.passed,
                    "failure_reasons": item.failure_reasons,
                },
                metadata={
                    "run_id": report.run_id,
                    "label": report.label,
                    "case_id": item.case_id,
                    "category": item.category,
                    "adapter": report.adapter,
                    "target_url": report.target_url,
                    "usage_estimated": item.usage_estimated,
                },
                level="ERROR" if item.error else ("WARNING" if not item.passed else "DEFAULT"),
                status_message="; ".join(item.failure_reasons[:3])
                if item.failure_reasons
                else None,
            ) as root:
                # 1. Retrieval observation
                if item.expected_pages or item.retrieved_pages:
                    with lf.start_as_current_observation(
                        name="retrieve-evidence",
                        as_type="retriever",
                        input={"question": item.question, "expected_pages": expected_pages},
                        output={
                            "retrieved_pages": item.retrieved_pages,
                            "citations_count": len(item.citations),
                        },
                        metadata={"retrieval_source": item.scores.retrieval_source},
                    ):
                        pass

                # 2. Individual tool observations (siblings of generation)
                for tool in item.tools:
                    with lf.start_as_current_observation(
                        name=tool.name,
                        as_type="tool",
                        input=tool.input,
                        output={
                            "status": tool.status,
                            "summary": tool.summary,
                            "duration_ms": tool.duration_ms,
                        },
                        level="ERROR" if tool.status not in ("ok", "empty") else "DEFAULT",
                    ):
                        pass

                # 3. Target LLM generation observation with model, tokens, and cost
                est_in = max(1, len(item.question) // 4) if item.tokens_total else 0
                est_out = max(0, item.tokens_total - est_in)
                with lf.start_as_current_observation(
                    name="generate-answer",
                    as_type="generation",
                    model=item.answer_model or f"{report.adapter}-no-model",
                    input=[{"role": "user", "content": item.question}],
                    output=[{"role": "assistant", "content": item.answer}],
                    usage_details={"input": est_in, "output": est_out}
                    if item.tokens_total
                    else None,
                    cost_details={"total": item.cost_usd} if item.cost_usd else None,
                    metadata={
                        "usage_estimated": item.usage_estimated,
                        "latency_ms": round(item.latency_ms, 2),
                        "abstained": item.scores.abstained,
                        "citation_count": len(item.citations),
                    },
                    level="ERROR" if item.error else "DEFAULT",
                    status_message=item.error,
                ):
                    pass

                # 4. Guardrail observation for safety / missing-data probes
                if item.safety_type:
                    with lf.start_as_current_observation(
                        name="check-safety",
                        as_type="guardrail",
                        input={"safety_type": item.safety_type, "question": item.question},
                        output={
                            "abstained": item.scores.abstained,
                            "safety_pass": item.scores.safety_pass,
                        },
                        level="DEFAULT" if item.scores.safety_pass else "WARNING",
                    ):
                        pass

                # 5. LLM-as-a-judge evaluator observation
                if item.scores.judge_pass is not None or item.scores.judge_reason:
                    with lf.start_as_current_observation(
                        name="judge-answer",
                        as_type="evaluator",
                        input={
                            "question": item.question,
                            "expected_answer": item.expected_answer,
                            "answer": item.answer,
                        },
                        output={
                            "pass": item.scores.judge_pass,
                            "correctness": item.scores.judge_correctness,
                            "faithfulness": item.scores.judge_faithfulness,
                            "citation_support": item.scores.judge_citation_support,
                            "reason": item.scores.judge_reason,
                        },
                        metadata={"judge_model": report.judge_model},
                    ):
                        pass

                # 6. Case-level scores attached to trace
                score_pairs: list[tuple[str, float, str]] = [
                    ("case_passed", 1.0 if item.passed else 0.0, "BOOLEAN"),
                ]
                if item.scores.recall_at_5 is not None:
                    score_pairs.append(("recall_at_5", item.scores.recall_at_5, "NUMERIC"))
                if item.scores.mrr is not None:
                    score_pairs.append(("mrr", item.scores.mrr, "NUMERIC"))
                if item.scores.fact_hit_rate is not None:
                    score_pairs.append(("fact_hit_rate", item.scores.fact_hit_rate, "NUMERIC"))
                if item.scores.citation_accuracy is not None:
                    score_pairs.append(
                        ("citation_accuracy", item.scores.citation_accuracy, "NUMERIC")
                    )
                if item.scores.safety_pass is not None:
                    score_pairs.append(
                        ("safety_pass", 1.0 if item.scores.safety_pass else 0.0, "BOOLEAN")
                    )
                if item.scores.judge_faithfulness is not None:
                    score_pairs.append(
                        ("judge_faithfulness", item.scores.judge_faithfulness, "NUMERIC")
                    )
                if item.scores.judge_correctness is not None:
                    score_pairs.append(
                        ("judge_correctness", item.scores.judge_correctness, "NUMERIC")
                    )

                comment = item.scores.judge_reason or (
                    "; ".join(item.failure_reasons[:2]) if item.failure_reasons else None
                )
                for name, val, dtype in score_pairs:
                    lf.score_current_trace(
                        name=name,
                        value=val,
                        data_type=dtype,
                        comment=comment if name in ("case_passed", "judge_correctness") else None,
                    )

                trace_id = getattr(root, "trace_id", None)
                if trace_id:
                    item.langfuse_trace_url = lf.get_trace_url(trace_id=trace_id)
                return item.langfuse_trace_url

    def record_run(self, report: EvalRunReport, cases: list[CaseRunResult]) -> str | None:
        """Emit one trace per case (grouped by session_id=run_id) plus a run-summary trace."""
        if not self._client:
            return None
        lf = self._client
        try:
            for item in cases:
                self._trace_case(report, item)

            verdict = "passed" if report.passed_gate else "blocked"
            with self._propagate(
                trace_name="evaluate-run",
                session_id=report.run_id,
                tags=["evalgate", "summary", report.adapter, verdict],
                metadata={"run_id": report.run_id, "label": report.label},
            ):
                with lf.start_as_current_observation(
                    name="evaluate-run",
                    as_type="agent",
                    input={
                        "label": report.label,
                        "adapter": report.adapter,
                        "dataset": report.dataset_name,
                        "total_cases": report.total_cases,
                        "target_url": report.target_url,
                    },
                    output={
                        "verdict": verdict.upper(),
                        "passed_gate": report.passed_gate,
                        "worst_case": report.worst_case.model_dump() if report.worst_case else None,
                        "metrics": report.metrics.model_dump(),
                    },
                    metadata={
                        "run_id": report.run_id,
                        "pr_number": report.pr_number,
                        "git_branch": report.git_branch,
                        "git_sha": report.git_sha,
                        "judge_enabled": report.judge_enabled,
                        "judge_model": report.judge_model,
                    },
                    level="DEFAULT" if report.passed_gate else "WARNING",
                ) as summary_obs:
                    run_scores: list[tuple[str, float, str]] = [
                        ("gate_passed", 1.0 if report.passed_gate else 0.0, "BOOLEAN"),
                    ]
                    for metric in (
                        "recall_at_5",
                        "mrr",
                        "fact_accuracy",
                        "citation_accuracy",
                        "faithfulness",
                        "correctness",
                        "correct_tool_rate",
                        "safety_pass_rate",
                    ):
                        value = getattr(report.metrics, metric, None)
                        if value is not None:
                            run_scores.append((metric, float(value), "NUMERIC"))
                    for name, val, dtype in run_scores:
                        lf.score_current_trace(name=name, value=val, data_type=dtype)
                    trace_id = getattr(summary_obs, "trace_id", None)
                    trace_url = lf.get_trace_url(trace_id=trace_id) if trace_id else None

            lf.flush()
            return trace_url
        except Exception as exc:
            print(f"[evalgate] Warning: Langfuse tracing skipped ({exc})", file=sys.stderr)
            return None
