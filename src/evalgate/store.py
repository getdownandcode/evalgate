"""Persistence helpers for PostgreSQL (optional) and static dashboard JSON snapshots."""

from __future__ import annotations

import json
import os
from pathlib import Path

from evalgate.models import EvalRunReport


def save_report_json(report: EvalRunReport, path: Path) -> None:
    """Write an EvalRunReport JSON file, creating parent directories if needed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(report.model_dump_json(indent=2), encoding="utf-8")


def load_report_json(path: Path) -> EvalRunReport | None:
    """Load an EvalRunReport JSON file if it exists."""
    if not path.is_file():
        return None
    return EvalRunReport.model_validate_json(path.read_text(encoding="utf-8"))


def save_to_postgres(report: EvalRunReport, database_url: str | None = None) -> bool:
    """Insert an eval run and its case rows into PostgreSQL when DATABASE_URL is configured."""
    url = (database_url or os.getenv("DATABASE_URL", "")).strip()
    if not url:
        return False
    import psycopg

    with psycopg.connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO eval_runs (
                    run_id, label, adapter, target_url, git_sha, git_branch, pr_number,
                    is_baseline, dataset_name, total_cases, passed_gate, judge_enabled,
                    judge_model, langfuse_trace_url, metrics_json, gate_results_json,
                    worst_case_json, created_at
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, %s,
                    %s, %s, %s, %s, %s,
                    %s, %s, %s::jsonb, %s::jsonb,
                    %s::jsonb, %s
                )
                ON CONFLICT (run_id) DO NOTHING
                """,
                (
                    report.run_id,
                    report.label,
                    report.adapter,
                    report.target_url,
                    report.git_sha,
                    report.git_branch,
                    report.pr_number,
                    report.is_baseline,
                    report.dataset_name,
                    report.total_cases,
                    report.passed_gate,
                    report.judge_enabled,
                    report.judge_model,
                    report.langfuse_trace_url,
                    report.metrics.model_dump_json(),
                    json.dumps([g.model_dump() for g in report.gate_results]),
                    report.worst_case.model_dump_json() if report.worst_case else None,
                    report.created_at,
                ),
            )
            for case in report.cases:
                cur.execute(
                    """
                    INSERT INTO eval_case_results (
                        run_id, case_id, category, answerable, safety_type, passed,
                        answer, answer_model, abstained, expected_pages_json,
                        retrieved_pages_json, citations_json, tools_json, scores_json,
                        failure_reasons_json, latency_ms, tokens_total, cost_usd,
                        usage_estimated, langfuse_trace_url, error
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s::jsonb,
                        %s::jsonb, %s::jsonb, %s::jsonb, %s::jsonb,
                        %s::jsonb, %s, %s, %s,
                        %s, %s, %s
                    )
                    """,
                    (
                        report.run_id,
                        case.case_id,
                        case.category,
                        case.answerable,
                        case.safety_type,
                        case.passed,
                        case.answer,
                        case.answer_model,
                        case.scores.abstained,
                        json.dumps([e.model_dump() for e in case.expected_pages]),
                        json.dumps(case.retrieved_pages),
                        json.dumps([c.model_dump() for c in case.citations]),
                        json.dumps([t.model_dump() for t in case.tools]),
                        case.scores.model_dump_json(),
                        json.dumps(case.failure_reasons),
                        case.latency_ms,
                        case.tokens_total,
                        case.cost_usd,
                        case.usage_estimated,
                        case.langfuse_trace_url,
                        case.error,
                    ),
                )
        conn.commit()
    return True


def update_dashboard_index(
    data_dir: Path,
    entries: list[tuple[str, EvalRunReport]],
) -> None:
    """Write web/public/data/runs.json referencing individual snapshot files."""
    data_dir.mkdir(parents=True, exist_ok=True)
    index = []
    for filename, report in entries:
        save_report_json(report, data_dir / filename)
        index.append(
            {
                "run_id": report.run_id,
                "label": report.label,
                "adapter": report.adapter,
                "passed_gate": report.passed_gate,
                "created_at": report.created_at,
                "total_cases": report.total_cases,
                "recall_at_5": report.metrics.recall_at_5,
                "mrr": report.metrics.mrr,
                "faithfulness": report.metrics.faithfulness,
                "correct_tool_rate": report.metrics.correct_tool_rate,
                "safety_pass_rate": report.metrics.safety_pass_rate,
                "latency_p95_ms": report.metrics.latency_p95_ms,
                "cost_per_query_usd": report.metrics.cost_per_query_usd,
                "file": f"./data/{filename}",
            }
        )
    (data_dir / "runs.json").write_text(json.dumps(index, indent=2), encoding="utf-8")
