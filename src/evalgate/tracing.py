"""Langfuse v5 OpenTelemetry tracing following Langfuse observability best practices.

Uses the observations-first model (`propagate_attributes`) so session_id, trace_name,
tags, and metadata propagate to every observation. Cleanly no-ops when credentials
are unset or the optional SDK is absent.
"""

from __future__ import annotations

import hashlib
import os
import re
import sys
import time
from typing import Any

from evalgate import __version__
from evalgate.models import CaseRunResult, EvalRunReport

_SECRET_RE = re.compile(
    r"(?:sk-lf-[A-Za-z0-9_-]{8,}|pk-lf-[A-Za-z0-9_-]{8,}|gsk_[A-Za-z0-9_-]{8,}|"
    r"AIza[A-Za-z0-9_-]{8,}|AQ\.Ab8[A-Za-z0-9_-]{8,}|sk-or-v1-[A-Za-z0-9_-]{8,}|nvapi-[A-Za-z0-9_-]{8,}|Bearer\s+[A-Za-z0-9._-]{12,})"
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
        self.verified = False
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
                timeout=10,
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
            print(
                f"[evalgate] Warning: Langfuse init failed ({type(exc).__name__})", file=sys.stderr
            )
            self._client = None

    @property
    def enabled(self) -> bool:
        return self._client is not None

    @staticmethod
    def trace_identity(run_id: str, case_id: str) -> str:
        return hashlib.sha256(f"evalgate:{run_id}:{case_id}".encode()).hexdigest()[:32]

    @staticmethod
    def score_identity(run_id: str, case_id: str, metric: str) -> str:
        return hashlib.sha256(f"evalgate:{run_id}:{case_id}:{metric}".encode()).hexdigest()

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
                trace_context={"trace_id": self.trace_identity(report.run_id, item.case_id)},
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
                        input={
                            "question": item.question,
                            "expected_pages": expected_pages,
                            "expected_sources": [
                                s.model_dump(exclude_none=True) for s in item.expected_pages
                            ],
                        },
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

                # A failed or offline answer is not a successful LLM generation.
                metadata = {
                    "usage_estimated": item.usage_estimated,
                    "latency_ms": round(item.latency_ms, 2),
                    "abstained": item.scores.abstained,
                    "citation_count": len(item.citations),
                    "answer_provider": item.answer_provider,
                    "answer_model": item.answer_model,
                }
                live_generation = bool(
                    item.answer_model
                    and item.answer_provider
                    and not item.error
                    and item.answer_provider.casefold() in {"gemini", "groq", "openrouter"}
                )
                generation_args = {}
                if live_generation:
                    generation_args = {
                        "model": item.answer_model,
                        "usage_details": {"input": item.tokens_input, "output": item.tokens_output}
                        if not item.usage_estimated
                        and item.tokens_input is not None
                        and item.tokens_output is not None
                        else None,
                        "cost_details": {"total": item.cost_usd} if item.cost_reported else None,
                    }
                with lf.start_as_current_observation(
                    name="generate-answer"
                    if live_generation
                    else ("provider-error" if item.error else "offline-response"),
                    as_type="generation" if live_generation else "span",
                    input=[{"role": "user", "content": item.question}],
                    output=[{"role": "assistant", "content": item.answer}],
                    metadata=metadata,
                    level="ERROR" if item.error else "DEFAULT",
                    status_message=item.error,
                    **generation_args,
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
                        metadata={
                            "judge_model": item.scores.judge_model,
                            "judge_provider": item.scores.judge_provider,
                        },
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
                        score_id=self.score_identity(report.run_id, item.case_id, name),
                        value=val,
                        data_type=dtype,
                        comment=comment if name in ("case_passed", "judge_correctness") else None,
                    )

                trace_id = getattr(root, "trace_id", None)
                if trace_id:
                    item.langfuse_trace_url = lf.get_trace_url(trace_id=trace_id)
                return item.langfuse_trace_url

    def _confirm_summary(self, trace_id: str, name: str) -> bool:
        """Query the actual v5 Observations API, bounded for eventual consistency."""
        # Ingestion is asynchronous. Read only the exact trace/name, once per
        # bounded attempt; never re-submit generations or duplicate the span.
        delays = (1, 2, 4, 8)
        for attempt in range(len(delays) + 1):
            try:
                found = self._client.api.observations.get_many(
                    trace_id=trace_id,
                    name=name,
                    limit=1,
                    # v5 'core' excludes observation.name; the name belongs
                    # to 'basic', which must be requested to verify it.
                    fields="core,basic",
                    request_options={"timeout_in_seconds": 5, "max_retries": 0},
                )
            except Exception as exc:
                # Do not print service error bodies or credentials. Permanent
                # client/auth errors must not trigger repeated requests.
                if isinstance(exc, (AttributeError, TypeError)) or getattr(
                    exc, "status_code", None
                ) in {400, 401, 403, 404}:
                    print(
                        f"[evalgate] Langfuse readback rejected ({type(exc).__name__}).",
                        file=sys.stderr,
                    )
                    return False
                if attempt == len(delays):
                    print(
                        f"[evalgate] Langfuse readback failed ({type(exc).__name__}).",
                        file=sys.stderr,
                    )
                    return False
            else:
                if any(
                    getattr(row, "name", None) == name
                    and getattr(row, "trace_id", None) == trace_id
                    for row in found.data
                ):
                    return True
            if attempt < len(delays):
                time.sleep(delays[attempt])
        return False

    def record_replay(self, report: EvalRunReport) -> str | None:
        """Verify observability using one explicitly historical summary, no generation."""
        if not self._client or not report.observability_replay or not report.source_run_id:
            return None
        lf = self._client
        trace_id = self.trace_identity(report.run_id, "verification")
        try:
            with self._propagate(
                trace_name="verify-observability",
                session_id=report.run_id,
                tags=["evalgate", "historical-replay", "no-new-inference"],
                metadata={"source_run_id": report.source_run_id},
            ):
                with lf.start_as_current_observation(
                    name="verify-observability",
                    as_type="span",
                    trace_context={"trace_id": trace_id},
                    input={
                        "source_run_id": report.source_run_id,
                        "source_revision": report.target_revision,
                    },
                    output={
                        "historical_case_count": report.total_cases,
                        "historical_gate_passed": report.passed_gate,
                        "new_model_calls": 0,
                    },
                ) as observation:
                    actual_id = getattr(observation, "trace_id", None)
                    url = lf.get_trace_url(trace_id=actual_id) if actual_id else None
            lf.flush()
            self.verified = self._confirm_summary(trace_id, "verify-observability")
            report.langfuse_trace_url = url
            return url
        except Exception as exc:
            print(
                f"[evalgate] Historical observation verification failed ({type(exc).__name__}).",
                file=sys.stderr,
            )
            return None

    def record_run(self, report: EvalRunReport, cases: list[CaseRunResult]) -> str | None:
        """Emit one trace per case (grouped by session_id=run_id) plus a run-summary trace."""
        if not self._client:
            return None
        lf = self._client
        if report.langfuse_trace_url:
            return report.langfuse_trace_url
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
                    trace_context={"trace_id": self.trace_identity(report.run_id, "summary")},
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
                        lf.score_current_trace(
                            name=name,
                            value=val,
                            data_type=dtype,
                            score_id=self.score_identity(report.run_id, "summary", name),
                        )
                    trace_id = getattr(summary_obs, "trace_id", None)
                    trace_url = lf.get_trace_url(trace_id=trace_id) if trace_id else None

            lf.flush()
            # Flush means submitted, not persisted. One bounded read-back through
            # the installed v5 Observations API proves the summary is queryable.
            report.langfuse_trace_url = trace_url
            self.verified = self._confirm_summary(
                self.trace_identity(report.run_id, "summary"), "evaluate-run"
            )
            return trace_url
        except Exception as exc:
            print(
                f"[evalgate] Warning: Langfuse tracing failed ({type(exc).__name__})",
                file=sys.stderr,
            )
            return None
