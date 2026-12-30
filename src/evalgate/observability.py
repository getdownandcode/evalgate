"""Explicit public-only observability; failures are separate from the answer verdict."""

from __future__ import annotations

import os
import sys

from evalgate.models import EvalRunReport
from evalgate.public_sample import sanitized_public_report
from evalgate.store import read_report_from_postgres, save_to_postgres
from evalgate.tracing import EvalTracer


def record_public_observability(report: EvalRunReport) -> None:
    # Enforce the same corpus/adapter/route guard as the public dashboard; don't
    # send raw adapter diagnostics, trace URLs or arbitrary private tool inputs.
    report.observability = {"postgres": "not_configured", "langfuse": "not_configured"}
    try:
        safe = sanitized_public_report(
            report, allow_observability_replay=report.observability_replay
        )
    except ValueError:
        report.observability = {
            "postgres": "blocked_by_public_guard",
            "langfuse": "blocked_by_public_guard",
        }
        print("[evalgate] External observability blocked by public report guard.", file=sys.stderr)
        return
    if os.getenv("LANGFUSE_PUBLIC_KEY") and os.getenv("LANGFUSE_SECRET_KEY"):
        try:
            tracer = EvalTracer()
            url = (
                tracer.record_replay(safe)
                if report.observability_replay
                else tracer.record_run(safe, safe.cases)
            )
            report.observability["langfuse"] = (
                ("verified" if tracer.verified else "submitted_unconfirmed") if url else "failed"
            )
            if url:
                report.langfuse_trace_url = url
                safe.langfuse_trace_url = url
                for original, sent in zip(report.cases, safe.cases, strict=True):
                    original.langfuse_trace_url = sent.langfuse_trace_url
        except Exception:
            report.observability["langfuse"] = "failed"
            print("[evalgate] Langfuse submission failed.", file=sys.stderr)
    if os.getenv("DATABASE_URL", "").strip():
        try:
            safe.observability = dict(report.observability, postgres="stored")
            if save_to_postgres(safe):
                report.observability["postgres"] = "stored"
                stored = read_report_from_postgres(safe.run_id)
                if stored is not None and stored.model_dump(mode="json") == safe.model_dump(
                    mode="json"
                ):
                    report.observability["postgres"] = "verified"
            else:
                report.observability["postgres"] = "failed"
        except Exception:
            if report.observability["postgres"] != "stored":
                report.observability["postgres"] = "failed"
            print(
                "[evalgate] PostgreSQL persistence failed; check database connectivity and schema.",
                file=sys.stderr,
            )
