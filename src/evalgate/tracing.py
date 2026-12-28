"""Optional Langfuse Cloud tracer that cleanly no-ops when credentials are unset."""

from __future__ import annotations

import os
from typing import Any

from evalgate.models import CaseRunResult, EvalRunReport


class EvalTracer:
    """Thin wrapper around the optional langfuse SDK."""

    def __init__(self) -> None:
        self._public_key = os.getenv("LANGFUSE_PUBLIC_KEY", "").strip()
        self._secret_key = os.getenv("LANGFUSE_SECRET_KEY", "").strip()
        self._host = os.getenv("LANGFUSE_HOST", "https://cloud.langfuse.com").strip()
        self._client: Any = None
        if self._public_key and self._secret_key:
            try:
                from langfuse import Langfuse

                self._client = Langfuse(
                    public_key=self._public_key,
                    secret_key=self._secret_key,
                    host=self._host,
                )
            except Exception:
                self._client = None

    @property
    def enabled(self) -> bool:
        return self._client is not None

    def record_run(self, report: EvalRunReport, cases: list[CaseRunResult]) -> str | None:
        """Send an eval run trace and per-case scores to Langfuse Cloud if configured."""
        if not self._client:
            return None
        try:
            trace = self._client.trace(
                name=f"evalgate:{report.label}",
                metadata={
                    "run_id": report.run_id,
                    "adapter": report.adapter,
                    "passed_gate": report.passed_gate,
                    "total_cases": report.total_cases,
                },
            )
            for item in cases:
                trace.span(
                    name=f"case:{item.case_id}",
                    input={"question": item.question, "category": item.category},
                    output={"answer": item.answer[:1000], "passed": item.passed},
                    metadata={
                        "recall_at_5": item.scores.recall_at_5,
                        "mrr": item.scores.mrr,
                        "latency_ms": item.latency_ms,
                        "cost_usd": item.cost_usd,
                    },
                )
            if report.metrics.recall_at_5 is not None:
                trace.score(name="recall_at_5", value=report.metrics.recall_at_5)
            if report.metrics.mrr is not None:
                trace.score(name="mrr", value=report.metrics.mrr)
            if report.metrics.faithfulness is not None:
                trace.score(name="faithfulness", value=report.metrics.faithfulness)
            if report.metrics.safety_pass_rate is not None:
                trace.score(name="safety_pass_rate", value=report.metrics.safety_pass_rate)
            self._client.flush()
            return getattr(trace, "get_trace_url", lambda: None)()
        except Exception:
            return None
