"""Persistence helpers for PostgreSQL (optional) and static dashboard JSON snapshots."""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

from evalgate.calibrate import compute_calibration, load_human_labels_with_run_id
from evalgate.models import (
    CaseRunResult,
    CaseScores,
    CitationRecord,
    EvalRunReport,
    EvidenceSpec,
    GateCheckResult,
    MetricSummary,
    ToolCallRecord,
    WorstCaseSummary,
)


def save_report_json(report: EvalRunReport, path: Path) -> None:
    """Write an EvalRunReport JSON file, creating parent directories if needed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    # An interrupted write must not corrupt an already published report.
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as handle:
            temp_path = Path(handle.name)
            handle.write(report.model_dump_json(indent=2))
        os.replace(temp_path, path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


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

    with psycopg.connect(url, connect_timeout=8) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO eval_runs (
                    run_id, label, adapter, target_url, git_sha, git_branch, pr_number,
                    is_baseline, dataset_name, total_cases, passed_gate, judge_enabled,
                    judge_model, langfuse_trace_url, metrics_json, gate_results_json,
                    worst_case_json, created_at, report_json
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, %s,
                    %s, %s, %s, %s, %s,
                    %s, %s, %s::jsonb, %s::jsonb,
                    %s::jsonb, %s, %s::jsonb
                )
                ON CONFLICT (run_id) DO NOTHING
                RETURNING run_id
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
                    report.model_dump_json(),
                ),
            )
            if cur.fetchone() is None:
                # The run row is the transaction's idempotency key. If another
                # writer won it, don't append a second set of case rows.
                cur.execute("SELECT report_json FROM eval_runs WHERE run_id = %s", (report.run_id,))
                existing = cur.fetchone()
                if not existing or existing[0] is None:
                    raise ValueError("Cannot overwrite an existing legacy report ID.")
                if EvalRunReport.model_validate(existing[0]).model_dump(
                    mode="json"
                ) != report.model_dump(mode="json"):
                    raise ValueError("Existing run ID has a different report.")
                return True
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


def read_report_from_postgres(run_id: str, database_url: str | None = None) -> EvalRunReport | None:
    url = (database_url or os.getenv("DATABASE_URL", "")).strip()
    if not url:
        return None
    import psycopg

    with psycopg.connect(url, connect_timeout=8) as conn:
        row = conn.execute(
            "SELECT report_json FROM eval_runs WHERE run_id=%s", (run_id,)
        ).fetchone()
        if not row or row[0] is None:
            return None
        report = EvalRunReport.model_validate(row[0])
        if report.run_id != run_id:
            raise ValueError("Database read-back returned an inconsistent run ID.")
        return report


def migrate_public_observability_schema(schema_path: Path) -> bool:
    """Opt-in, additive-only bundled schema migration on a configured EvalGate DB."""
    url = os.getenv("DATABASE_URL", "").strip()
    if not url:
        return False
    import psycopg

    with psycopg.connect(url, connect_timeout=8) as conn:
        conn.execute(schema_path.read_text(encoding="utf-8"))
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
                "dataset_name": report.dataset_name,
                "target_revision": report.target_revision,
                "dataset_digest": report.dataset_digest,
                "workspace_live_contract": report.workspace_live_contract,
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


def export_runs_from_postgres(
    data_dir: Path,
    database_url: str | None = None,
    limit: int = 12,
    dataset_path: Path | None = None,
    labels_path: Path | None = None,
) -> list[EvalRunReport]:
    """Export real evaluation runs and cases straight from PostgreSQL into dashboard JSON."""
    url = (database_url or os.getenv("DATABASE_URL", "")).strip()
    if not url:
        return []
    import psycopg

    human_labels, calibrated_run_id = (
        load_human_labels_with_run_id(labels_path) if labels_path else ({}, None)
    )

    question_map: dict[str, tuple[str, str]] = {}
    if dataset_path and dataset_path.is_file():
        for raw_line in dataset_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            item = json.loads(line)
            question_map[str(item.get("id", ""))] = (
                str(item.get("question", "")),
                str(item.get("expected_answer", "")),
            )

    reports: list[EvalRunReport] = []
    with psycopg.connect(url, connect_timeout=8) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT run_id, label, adapter, target_url, git_sha, git_branch, pr_number,
                       is_baseline, dataset_name, total_cases, passed_gate, judge_enabled,
                       judge_model, langfuse_trace_url, metrics_json, gate_results_json,
                       worst_case_json, created_at, report_json
                FROM eval_runs
                WHERE (%s::text IS NULL OR dataset_name = %s)
                ORDER BY (CASE WHEN adapter = 'live_http' THEN 0 ELSE 1 END), created_at DESC
                LIMIT %s
                """,
                (
                    dataset_path.name if dataset_path else None,
                    dataset_path.name if dataset_path else None,
                    limit,
                ),
            )
            run_rows = cur.fetchall()
            for row in run_rows:
                run_id = row[0]
                if len(row) > 18 and row[18] is not None:
                    stored = EvalRunReport.model_validate(row[18])
                    if stored.run_id != run_id or len(stored.cases) != stored.total_cases:
                        raise ValueError("Stored report identity or case count is inconsistent.")
                    reports.append(stored)
                    continue
                cur.execute(
                    """
                    SELECT DISTINCT ON (case_id) case_id, category, answerable, safety_type, passed, answer,
                           answer_model, expected_pages_json, retrieved_pages_json,
                           citations_json, tools_json, scores_json, failure_reasons_json,
                           latency_ms, tokens_total, cost_usd, usage_estimated,
                           langfuse_trace_url, error
                    FROM eval_case_results
                    WHERE run_id = %s
                    ORDER BY case_id ASC, id ASC
                    """,
                    (run_id,),
                )
                case_rows = cur.fetchall()
                cases: list[CaseRunResult] = []
                for c in case_rows:
                    q_text, exp_text = question_map.get(c[0], ("", ""))
                    cases.append(
                        CaseRunResult(
                            case_id=c[0],
                            category=c[1],
                            question=q_text,
                            expected_answer=exp_text,
                            answerable=c[2],
                            safety_type=c[3],
                            passed=c[4],
                            answer=c[5],
                            answer_model=c[6],
                            expected_pages=[EvidenceSpec.model_validate(e) for e in (c[7] or [])],
                            retrieved_pages=list(c[8] or []),
                            citations=[CitationRecord.model_validate(x) for x in (c[9] or [])],
                            tools=[ToolCallRecord.model_validate(t) for t in (c[10] or [])],
                            scores=CaseScores.model_validate(c[11] or {}),
                            failure_reasons=list(c[12] or []),
                            latency_ms=float(c[13] or 0.0),
                            tokens_total=int(c[14] or 0),
                            cost_usd=float(c[15] or 0.0),
                            usage_estimated=bool(c[16]),
                            langfuse_trace_url=c[17],
                            error=c[18],
                        )
                    )
                reports.append(
                    EvalRunReport(
                        run_id=run_id,
                        label=row[1],
                        adapter=row[2],
                        target_url=row[3],
                        git_sha=row[4],
                        git_branch=row[5],
                        pr_number=row[6],
                        is_baseline=bool(row[7]),
                        dataset_name=row[8],
                        total_cases=int(row[9]),
                        passed_gate=bool(row[10]),
                        judge_enabled=bool(row[11]),
                        judge_model=row[12],
                        langfuse_trace_url=row[13],
                        metrics=MetricSummary.model_validate(row[14] or {}),
                        gate_results=[GateCheckResult.model_validate(g) for g in (row[15] or [])],
                        worst_case=(WorstCaseSummary.model_validate(row[16]) if row[16] else None),
                        created_at=row[17].isoformat()
                        if hasattr(row[17], "isoformat")
                        else str(row[17]),
                        cases=cases,
                        calibration=compute_calibration(
                            cases,
                            human_labels,
                            bool(row[11]),
                            run_id=run_id,
                            calibrated_run_id=calibrated_run_id,
                        ),
                    )
                )

    if reports:
        if any(not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", r.run_id) for r in reports):
            raise ValueError("Unsafe run ID in database export.")
        entries = [(f"run_{r.run_id}.json", r) for r in reports]
        save_report_json(reports[0], data_dir / "latest.json")
        update_dashboard_index(data_dir, entries)
    return reports
