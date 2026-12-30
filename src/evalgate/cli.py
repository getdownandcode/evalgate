"""Command-line interface for EvalGate."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path
from typing import Any

from evalgate.adapters import call_adapter_api, resolve_inventory
from evalgate.calibrate import compute_calibration, load_human_labels_with_run_id
from evalgate.client import call_chat_api
from evalgate.gate import format_ascii_report, format_markdown_comment
from evalgate.models import EvalRunReport
from evalgate.public_sample import (
    FULL_DATASET,
    FULL_V2_DATASET,
    FULL_V3_DATASET,
    FULL_V4_DATASET,
    SAFETY_DATASET,
    sanitized_public_report,
    stage_public_sample,
)
from evalgate.public_sample import PUBLIC_DOCUMENTS as PUBLIC_DOCUMENTS
from evalgate.review import review_result, review_template
from evalgate.runner import DEFAULT_LABELS, EvaluationTransport
from evalgate.runner import run_evaluation as _run_evaluation
from evalgate.store import (
    export_runs_from_postgres,
    load_report_json,
    save_report_json,
    update_dashboard_index,
)

DEFAULT_DATASET = FULL_DATASET
DEFAULT_GATES = Path("configs/harbordesk_gates.yaml")
DEFAULT_ADAPTER_CONFIG = Path("configs/adapters/workspace.yaml")
DEFAULT_TARGET = "http://127.0.0.1:8000"
ARCHIVE_DATASET = "golden_30.jsonl"
ARCHIVE_GATES = Path("configs/gates.yaml")
ARCHIVE_LABELS = Path("datasets/human_labels_30.jsonl")
ARCHIVE_ADAPTER_CONFIG = Path("configs/adapters/project1.yaml")


def _dataset_defaults(dataset: Path) -> tuple[Path, Path, Path]:
    if dataset.name == FULL_V4_DATASET.name:
        return (
            Path("configs/harbordesk_v2_gates.yaml"),
            Path("datasets/human_labels_harbordesk_v4_30.jsonl"),
            DEFAULT_ADAPTER_CONFIG,
        )
    if dataset.name == FULL_V3_DATASET.name:
        return (
            Path("configs/harbordesk_v2_gates.yaml"),
            Path("datasets/human_labels_harbordesk_v3_30.jsonl"),
            DEFAULT_ADAPTER_CONFIG,
        )
    if dataset.name == FULL_V2_DATASET.name:
        return (
            Path("configs/harbordesk_v2_gates.yaml"),
            Path("datasets/human_labels_harbordesk_v2_30.jsonl"),
            DEFAULT_ADAPTER_CONFIG,
        )
    if dataset.name == ARCHIVE_DATASET:
        return ARCHIVE_GATES, ARCHIVE_LABELS, ARCHIVE_ADAPTER_CONFIG
    if dataset.name == "golden_harbordesk_10.jsonl":
        return (
            DEFAULT_GATES,
            Path("datasets/human_labels_harbordesk_10.jsonl"),
            DEFAULT_ADAPTER_CONFIG,
        )
    return DEFAULT_GATES, DEFAULT_LABELS, DEFAULT_ADAPTER_CONFIG


def _load_dotenv(path: Path = Path(".env")) -> None:
    """Populate unset env vars from a local .env file before initializing clients."""
    if os.getenv("PYTEST_CURRENT_TEST") or not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key:
            os.environ.setdefault(key, value.strip().strip('"').strip("'"))


@wraps(_run_evaluation)
def run_evaluation(**kwargs: Any) -> tuple[EvalRunReport, EvalRunReport | None]:
    """Compatibility entrypoint using the existing replaceable CLI transport hooks."""
    kwargs.setdefault(
        "transport",
        EvaluationTransport(call_adapter_api, call_chat_api, resolve_inventory, time.sleep),
    )
    return _run_evaluation(**kwargs)


def _cmd_run(args: argparse.Namespace) -> int:
    target_url = args.target_url or os.getenv("EVAL_TARGET_URL", DEFAULT_TARGET)
    baseline_path = Path(args.baseline) if args.baseline else None
    if args.adapter == "http":
        public = Path("web/public").resolve()
        if any(
            p and Path(p).resolve().is_relative_to(public) for p in (args.output, args.comment_out)
        ):
            raise ValueError(
                "HTTP evaluation reports are private by default. Stage only the public sample with stage-public-sample."
            )
    if args.workspace_live and (not (args.dataset or args.question) or not args.workspace_id):
        raise ValueError(
            "--workspace-live needs --workspace-id and either --dataset or --question."
        )
    if args.question and (args.dataset or not args.workspace_live):
        raise ValueError("--question needs --workspace-live and cannot be combined with --dataset.")
    dataset_path = Path(
        "inline-questions.jsonl" if args.question else (args.dataset or DEFAULT_DATASET)
    )
    default_gates, default_labels, default_config = _dataset_defaults(dataset_path)
    if args.workspace_live:
        default_gates = Path(
            "configs/workspace_safety_gates.yaml"
            if dataset_path.name == SAFETY_DATASET.name
            else "configs/harbordesk_v2_gates.yaml"
            if dataset_path.name
            in {FULL_V2_DATASET.name, FULL_V3_DATASET.name, FULL_V4_DATASET.name}
            else "configs/harbordesk_gates.yaml"
            if dataset_path.name == FULL_DATASET.name
            else "configs/workspace_live_gates.yaml"
        )
        default_labels = dataset_path.with_suffix(".labels.jsonl")
        default_config = DEFAULT_ADAPTER_CONFIG
    adapter_cfg_path = (
        Path(args.adapter_config)
        if args.adapter_config
        else (default_config if args.adapter == "http" else None)
    )
    report, baseline = run_evaluation(
        adapter=args.adapter,
        label=args.label,
        dataset_path=dataset_path,
        gates_path=Path(args.gates) if args.gates else default_gates,
        target_url=target_url,
        baseline_path=baseline_path,
        judge_provider=args.judge_provider,
        labels_path=Path(args.labels) if args.labels else default_labels,
        adapter_config_path=adapter_cfg_path,
        workspace_id=args.workspace_id or os.getenv("EVAL_WORKSPACE_ID"),
        workspace_live=args.workspace_live,
        inline_questions=args.question,
        judge_limit=args.judge_limit,
        target_revision=args.target_revision or None,
        observe_public_sample=args.observe_public_sample,
        public_artifact=args.public_artifact,
        gate_profile=args.gate_profile,
        is_baseline=args.is_baseline,
        timeout=args.timeout,
    )
    if args.public_artifact:
        report = sanitized_public_report(report)
    if args.output:
        save_report_json(report, Path(args.output))
    if args.comment_out:
        comment_path = Path(args.comment_out)
        comment_path.parent.mkdir(parents=True, exist_ok=True)
        comment_path.write_text(format_markdown_comment(report, baseline), encoding="utf-8")

    print(format_ascii_report(report, baseline))
    return 0 if report.passed_gate else 1


def _cmd_calibrate(args: argparse.Namespace) -> int:
    report = load_report_json(Path(args.report))
    if report is None:
        print(f"Report not found: {args.report}", file=sys.stderr)
        return 2
    if report.workspace_live_contract or args.review_labels:
        if not args.labels:
            raise ValueError("Run-bound calibration requires --labels from review-template.")
        print(json.dumps(review_result(report, Path(args.labels)), indent=2))
        return 0
    _, default_labels, _ = _dataset_defaults(Path(report.dataset_name))
    labels, calibrated_run_id = load_human_labels_with_run_id(
        Path(args.labels) if args.labels else default_labels
    )
    result = compute_calibration(
        report.cases,
        labels,
        report.judge_enabled,
        run_id=report.run_id,
        calibrated_run_id=calibrated_run_id,
    )
    payload = result.model_dump()
    source = Path(args.labels) if args.labels else default_labels
    if source.is_file():
        provenance = {
            json.loads(line).get("reviewed_by")
            for line in source.read_text().splitlines()
            if line.strip() and type(json.loads(line).get("human_pass")) is bool
        }
        payload["review_provenance"] = sorted(str(value or "unspecified") for value in provenance)
        if provenance - {"human"}:
            payload["warning"] = (
                "Historical rubric-assisted or unspecified reviews are not independent human calibration."
            )
    print(json.dumps(payload, indent=2))
    return 0


def _cmd_review_template(args: argparse.Namespace) -> int:
    report = load_report_json(Path(args.report))
    if report is None:
        raise ValueError("Report file does not exist.")
    output = Path(args.output)
    if output.resolve().is_relative_to(Path("web/public").resolve()):
        raise ValueError("Review templates are private; choose a local reports directory.")
    if output.exists():
        raise ValueError("Review template already exists; refusing to overwrite reviews.")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        "".join(json.dumps(row) + "\n" for row in review_template(report)), encoding="utf-8"
    )
    print(f"Wrote {len(report.cases)} pending review rows to {output}")
    return 0


def _cmd_build_snapshots(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir)
    if args.include_live and data_dir.resolve().is_relative_to(Path("web/public").resolve()):
        raise ValueError(
            "Live snapshots are private by default. Choose a local reports directory "
            "and stage only the canonical public sample with stage-public-sample."
        )
    dataset = Path(args.dataset)
    default_gates, default_labels, default_config = _dataset_defaults(dataset)
    gates = Path(args.gates) if args.gates else default_gates
    target = args.target_url or os.getenv("EVAL_TARGET_URL", DEFAULT_TARGET)

    baseline, _ = run_evaluation(
        adapter="mock_good",
        label="Baseline fixture",
        dataset_path=dataset,
        gates_path=gates,
        target_url=target,
        judge_provider="none",
        labels_path=default_labels,
        is_baseline=True,
    )
    save_report_json(baseline, data_dir / "baseline.json")

    entries: list[tuple[str, EvalRunReport]] = []
    if args.include_live:
        live_baseline = data_dir / "live_baseline.json"
        live, _ = run_evaluation(
            adapter="http",
            label="Live evaluation",
            dataset_path=dataset,
            gates_path=gates,
            target_url=target,
            baseline_path=live_baseline if live_baseline.is_file() else None,
            judge_provider=args.judge_provider,
            adapter_config_path=default_config,
            workspace_id=os.getenv("EVAL_WORKSPACE_ID"),
            labels_path=default_labels,
            gate_profile="live",
            timeout=args.timeout,
        )
        entries.append(("live.json", live))

    regression, _ = run_evaluation(
        adapter="mock_bad",
        label='PR "smaller chunk size"',
        dataset_path=dataset,
        gates_path=gates,
        target_url=target,
        baseline_path=data_dir / "baseline.json",
        judge_provider="none",
        labels_path=default_labels,
    )
    entries.append(("regression.json", regression))
    entries.append(("baseline.json", baseline))

    latest_report = entries[0][1]
    save_report_json(latest_report, data_dir / "latest.json")
    update_dashboard_index(data_dir, entries)
    print(f"Wrote {len(entries)} snapshots to {data_dir}")
    return 0


def _cmd_export_postgres(args: argparse.Namespace) -> int:
    if Path(args.data_dir).resolve().is_relative_to(Path("web/public").resolve()):
        raise ValueError(
            "Database exports are private by default; choose a local reports destination."
        )
    dataset = Path(args.dataset)
    _, default_labels, _ = _dataset_defaults(dataset)
    reports = export_runs_from_postgres(
        Path(args.data_dir),
        dataset_path=dataset,
        labels_path=Path(args.labels) if args.labels else default_labels,
        limit=args.limit,
    )
    if not reports:
        print("No PostgreSQL runs exported (DATABASE_URL unset or empty).", file=sys.stderr)
        return 0
    print(f"Exported {len(reports)} run(s) from PostgreSQL to {args.data_dir}")
    return 0


def _cmd_verify_observability(args: argparse.Namespace) -> int:
    from evalgate.observability import record_public_observability
    from evalgate.store import migrate_public_observability_schema

    if args.output and Path(args.output).resolve().is_relative_to(Path("web/public").resolve()):
        raise ValueError(
            "Historical verification artifacts must stay outside published dashboard assets."
        )
    source = load_report_json(Path(args.report))
    if (
        source is None
        or source.adapter != "live_http"
        or source.observability_replay
        or not source.passed_gate
        or not any(c.answer_provider and c.answer_model and not c.error for c in source.cases)
    ):
        raise ValueError(
            "Verification requires a previously captured genuine, passing public live report."
        )
    sanitized_public_report(source)  # Validate exact known public corpus before any credential use.
    print(f"Historical replay of {source.run_id}; no new LLM requests.")
    migration = "not_requested"
    if args.migrate_schema:
        try:
            migration = (
                "applied"
                if migrate_public_observability_schema(Path("sql/schema.sql"))
                else "not_configured"
            )
        except Exception:
            migration = "failed"
            print("[evalgate] Additive PostgreSQL schema migration failed.", file=sys.stderr)
    now = datetime.now(timezone.utc)
    report = source.model_copy(
        deep=True,
        update={
            "run_id": f"{now.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}",
            "created_at": now.isoformat(),
            "observability_replay": True,
            "source_run_id": source.run_id,
            "label": "Historical public smoke observability replay (no new inference)",
            "langfuse_trace_url": None,
            "observability": {},
        },
    )
    record_public_observability(report)
    safe = sanitized_public_report(report, allow_observability_replay=True)
    if args.output:
        save_report_json(safe, Path(args.output))
    print(
        json.dumps(
            {
                "verification_id": report.run_id,
                "source_run_id": source.run_id,
                "postgres_schema": migration,
                "observability": report.observability,
                "new_inference_calls": 0,
            },
            indent=2,
        )
    )
    return (
        0
        if all(report.observability.get(key) == "verified" for key in ("postgres", "langfuse"))
        else 1
    )


def _cmd_stage_public(args: argparse.Namespace) -> int:
    report = load_report_json(Path(args.report))
    if report is None:
        raise ValueError("Report file does not exist.")
    path = stage_public_sample(report, Path(args.data_dir))
    print(f"Staged public sample report: {path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    _load_dotenv()
    parser = argparse.ArgumentParser(prog="evalgate", description="LLM agent eval & PR gate")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="Run evaluation suite and enforce quality gates")
    p_run.add_argument("--adapter", choices=["http", "mock_good", "mock_bad"], default="http")
    p_run.add_argument(
        "--adapter-config",
        default="",
        help="Path to YAML adapter spec (e.g. configs/adapters/openai_chat.yaml)",
    )
    p_run.add_argument("--label", default="eval run")
    p_run.add_argument("--dataset", default="")
    p_run.add_argument(
        "--question",
        action="append",
        help="One custom contract-only question; repeat to check several without a dataset.",
    )
    p_run.add_argument(
        "--workspace-live",
        action="store_true",
        help="Require per-answer model provenance and workspace citations; supply your own dataset and workspace ID.",
    )
    p_run.add_argument("--gates", default="")
    p_run.add_argument("--workspace-id", default="")
    p_run.add_argument("--target-url", default="")
    p_run.add_argument(
        "--public-artifact",
        action="store_true",
        help="Sanitize output for public CI artifacts; only canonical public target/suite.",
    )
    p_run.add_argument(
        "--observe-public-sample",
        action="store_true",
        help="Opt into configured external tracing/storage only for the exact public fictional sample.",
    )
    p_run.add_argument(
        "--target-revision",
        default="",
        help="Verify exact deployed public Git SHA before and after the run.",
    )
    p_run.add_argument("--baseline", default="")
    p_run.add_argument(
        "--gate-profile",
        choices=["auto", "ci", "live"],
        default="auto",
        help="Gate threshold profile (auto uses 'live' for http, 'ci' for mock adapters)",
    )
    p_run.add_argument(
        "--judge-provider",
        default="none",
        choices=["none", "auto", "gemini", "groq", "openrouter", "openai_compat"],
    )
    p_run.add_argument(
        "--judge-limit",
        type=int,
        default=None,
        help="Maximum cases sent to optional judge; 1 limits a quick live smoke.",
    )
    p_run.add_argument("--labels", default="")
    p_run.add_argument("--output", default="")
    p_run.add_argument("--comment-out", default="")
    p_run.add_argument("--is-baseline", action="store_true")
    p_run.add_argument("--timeout", type=float, default=45.0)
    p_run.set_defaults(func=_cmd_run)

    p_verify = sub.add_parser(
        "verify-public-observability",
        help="Verify configured services with one historical public report, no fresh inference",
    )
    p_verify.add_argument("--report", required=True)
    p_verify.add_argument("--output", default="reports/observability-verification.json")
    p_verify.add_argument(
        "--migrate-schema",
        action="store_true",
        help="Apply bundled additive PostgreSQL schema only, when configured.",
    )
    p_verify.set_defaults(func=_cmd_verify_observability)

    p_stage = sub.add_parser(
        "stage-public-sample",
        help="Stage the canonical public sample, never user uploads, for a dashboard build",
    )
    p_stage.add_argument("--report", required=True)
    p_stage.add_argument("--data-dir", default="web/public/data")
    p_stage.set_defaults(func=_cmd_stage_public)

    p_cal = sub.add_parser("calibrate", help="Measure LLM judge agreement against human labels")
    p_cal.add_argument("--report", required=True)
    p_cal.add_argument("--labels", default="")
    p_cal.add_argument(
        "--review-labels",
        action="store_true",
        help="Use strict run-bound review format for older reports too.",
    )
    p_cal.set_defaults(func=_cmd_calibrate)

    p_review = sub.add_parser(
        "review-template", help="Export a private per-run unreviewed JSONL queue"
    )
    p_review.add_argument("--report", required=True)
    p_review.add_argument("--output", required=True)
    p_review.set_defaults(func=_cmd_review_template)

    p_snap = sub.add_parser("build-snapshots", help="Generate JSON snapshots for the dashboard")
    p_snap.add_argument("--data-dir", default="web/public/data")
    p_snap.add_argument("--dataset", default=str(DEFAULT_DATASET))
    p_snap.add_argument("--gates", default="")
    p_snap.add_argument("--target-url", default="")
    p_snap.add_argument("--judge-provider", default="none")
    p_snap.add_argument("--include-live", action="store_true")
    p_snap.add_argument("--timeout", type=float, default=45.0)
    p_snap.set_defaults(func=_cmd_build_snapshots)

    p_exp = sub.add_parser("export-postgres", help="Export real runs from Postgres to web JSON")
    p_exp.add_argument("--data-dir", default="reports/postgres-export")
    p_exp.add_argument("--dataset", default=str(DEFAULT_DATASET))
    p_exp.add_argument("--labels", default="")
    p_exp.add_argument("--limit", type=int, default=12)
    p_exp.set_defaults(func=_cmd_export_postgres)

    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (OSError, ValueError) as exc:
        print(f"[evalgate] {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
