"""Command-line interface for EvalGate."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from evalgate.adapters import call_adapter_api, load_adapter_config, resolve_inventory
from evalgate.calibrate import compute_calibration, load_human_labels_with_run_id
from evalgate.client import call_chat_api, run_mock_bad, run_mock_good
from evalgate.gate import (
    evaluate_gates,
    find_worst_case,
    format_ascii_report,
    format_markdown_comment,
    load_gate_config,
)
from evalgate.metrics_code import load_dataset, score_case, summarize_metrics
from evalgate.metrics_judge import JudgeConfig, score_with_judge
from evalgate.models import AgentResponse, CaseRunResult, EvalCase, EvalRunReport
from evalgate.public_sample import (
    FULL_DATASET,
    FULL_V2_DATASET,
    PUBLIC_DOCUMENTS,
    PUBLIC_TARGET,
    SAFETY_DATASET,
    adapter_digest,
    canonical_suite,
    dataset_digest,
    sanitized_public_report,
    stage_public_sample,
    validate_public_adapter,
    verify_target_revision,
)
from evalgate.review import review_result, review_template
from evalgate.store import (
    export_runs_from_postgres,
    load_report_json,
    save_report_json,
    update_dashboard_index,
)
from evalgate.workspace_checks import score_live_contract

DEFAULT_DATASET = FULL_DATASET
DEFAULT_GATES = Path("configs/harbordesk_gates.yaml")
DEFAULT_LABELS = Path("datasets/human_labels_harbordesk_15.jsonl")
DEFAULT_ADAPTER_CONFIG = Path("configs/adapters/workspace.yaml")
DEFAULT_TARGET = "http://127.0.0.1:8000"
ARCHIVE_DATASET = "golden_30.jsonl"
ARCHIVE_GATES = Path("configs/gates.yaml")
ARCHIVE_LABELS = Path("datasets/human_labels_30.jsonl")
ARCHIVE_ADAPTER_CONFIG = Path("configs/adapters/project1.yaml")


def _dataset_defaults(dataset: Path) -> tuple[Path, Path, Path]:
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


def _is_compatible_baseline(
    run_adapter: str,
    baseline: EvalRunReport,
    dataset_path: Path,
    target_url: str,
    case_ids: list[str],
    *,
    workspace_live: bool = False,
    workspace_id: str | None = None,
    dataset_digest: str | None = None,
) -> bool:
    run_is_live = run_adapter == "live_http"
    return (
        run_is_live == (baseline.adapter == "live_http")
        and workspace_live == baseline.workspace_live_contract
        and (
            not workspace_live
            or (workspace_id == baseline.workspace_id and dataset_digest == baseline.dataset_digest)
        )
        and baseline.dataset_name == dataset_path.name
        and [case.case_id for case in baseline.cases] == case_ids
        and (not run_is_live or (baseline.target_url or "").rstrip("/") == target_url.rstrip("/"))
    )


def run_evaluation(
    *,
    adapter: str,
    label: str,
    dataset_path: Path,
    gates_path: Path,
    target_url: str,
    baseline_path: Path | None = None,
    judge_provider: str | None = None,
    labels_path: Path = DEFAULT_LABELS,
    adapter_config_path: Path | None = None,
    gate_profile: str = "auto",
    workspace_id: str | None = None,
    is_baseline: bool = False,
    workspace_live: bool = False,
    inline_questions: list[str] | None = None,
    judge_limit: int | None = None,
    target_revision: str | None = None,
    observe_public_sample: bool = False,
    public_artifact: bool = False,
    timeout: float = 45.0,
) -> tuple[EvalRunReport, EvalRunReport | None]:
    if judge_limit is not None and judge_limit < 0:
        raise ValueError("Judge limit must be non-negative.")
    if inline_questions:
        if not workspace_live or any(not q.strip() for q in inline_questions):
            raise ValueError("Inline questions must be non-empty and use --workspace-live.")
        cases = [
            EvalCase(id=f"q{index}", question=question.strip())
            for index, question in enumerate(inline_questions, 1)
        ]
    else:
        cases = load_dataset(dataset_path)
    suite_digest = dataset_digest(cases) if workspace_live else None
    normalized_adapter = "live_http" if adapter == "http" else adapter
    resolved_profile = (
        ("live" if normalized_adapter == "live_http" else "ci")
        if gate_profile == "auto"
        else gate_profile
    )
    gate_configs, pricing = load_gate_config(gates_path, profile=resolved_profile)
    judge_cfg = JudgeConfig.from_env(
        (judge_provider or "none") if workspace_live else judge_provider
    )
    if workspace_live and judge_provider not in (None, "none") and not judge_cfg.enabled:
        raise ValueError("Requested model judge has no configured provider key.")
    raw_baseline = load_report_json(baseline_path) if baseline_path else None
    if raw_baseline is not None and not _is_compatible_baseline(
        normalized_adapter,
        raw_baseline,
        dataset_path,
        target_url,
        [case.id for case in cases],
        workspace_live=workspace_live,
        workspace_id=workspace_id,
        dataset_digest=suite_digest,
    ):
        print(
            f"[evalgate] Ignoring incompatible baseline '{raw_baseline.run_id}' "
            f"(adapter={raw_baseline.adapter}) for {normalized_adapter} run.",
            file=sys.stderr,
        )
        baseline: EvalRunReport | None = None
    else:
        baseline = raw_baseline
    adapter_cfg = load_adapter_config(adapter_config_path) if adapter_config_path else None

    if workspace_live and (adapter != "http" or not adapter_cfg or not adapter_cfg.inventory):
        raise ValueError(
            "Live workspace checks require an HTTP workspace adapter with an inventory."
        )
    config_digest = None
    canonical_public = False
    inventory: dict[str, str] = {}
    if adapter == "http":
        if adapter_cfg is not None:
            if workspace_id:
                adapter_cfg = adapter_cfg.model_copy(update={"workspace_id": workspace_id})
            config_digest = adapter_digest(adapter_cfg)
            if (
                workspace_live
                and target_url.rstrip("/") == PUBLIC_TARGET
                and adapter_cfg.workspace_id == "sample"
                and canonical_suite(suite_digest) is not None
            ):
                validate_public_adapter(adapter_cfg, target_url)
                canonical_public = True
            inventory = resolve_inventory(
                target_url, cases, adapter_cfg, timeout=timeout, include_all=workspace_live
            )
            if canonical_public and inventory != {f: Path(f).stem for f in PUBLIC_DOCUMENTS}:
                raise ValueError(
                    "Public sample inventory differs from the bundled fictional corpus."
                )
        elif any(case.document_scope for case in cases):
            raise ValueError("Document-scoped cases require a workspace adapter.")

    if (observe_public_sample or public_artifact) and not canonical_public:
        raise ValueError("External observability requires the exact canonical public sample.")
    if target_revision:
        if not canonical_public:
            raise ValueError(
                "Revision-bound runs require an exact canonical public suite and workspace adapter."
            )
        verify_target_revision(target_revision, timeout=timeout)

    results: list[CaseRunResult] = []
    rate_limit_error: str | None = None
    judge_attempts = 0
    for idx, case in enumerate(cases):
        if adapter == "http":
            if rate_limit_error:
                resp = AgentResponse(
                    answer="", error=f"Skipped after target rate limit: {rate_limit_error}"
                )
            elif adapter_cfg is not None:
                if idx > 0 and adapter_cfg.delay_seconds > 0:
                    time.sleep(adapter_cfg.delay_seconds)
                resp = call_adapter_api(
                    target_url,
                    case,
                    adapter_cfg,
                    timeout=timeout,
                    pricing=pricing,
                    document_ids_by_filename=inventory,
                )
            else:
                resp = call_chat_api(target_url, case, timeout=timeout, pricing=pricing)
            if resp.error and (
                resp.error.startswith("HTTP 429")
                or "public demo model budget is exhausted" in resp.error.lower()
            ):
                rate_limit_error = resp.error
        elif adapter == "mock_good":
            resp = run_mock_good(case, pricing=pricing)
        elif adapter == "mock_bad":
            resp = run_mock_bad(case, pricing=pricing)
        else:
            raise ValueError(f"Unknown adapter: {adapter!r}")

        labeled = bool(
            case.facts
            or case.evidence
            or case.expected_answer
            or "answerable" in case.model_fields_set
            or case.require_refusal is not None
            or case.forbidden_patterns
            or case.document_scope
            or case.expects_contradiction
            or case.expected_tools
            or case.expected_tool_alternatives
            or case.expected_args
            or case.safety_type
        )
        scores, passed, failure_reasons = score_case(
            case,
            resp,
            check_answerability=not workspace_live
            or bool(
                case.facts
                or case.evidence
                or case.expected_answer
                or "answerable" in case.model_fields_set
                or case.require_refusal is not None
            ),
        )
        if workspace_live:
            failure_reasons.extend(
                score_live_contract(case, resp, inventory, abstained=scores.abstained)
            )
            passed = not failure_reasons
        if (
            adapter == "http"
            and adapter_cfg is not None
            and adapter_cfg.require_ranked_retrieval
            and case.retrieval_applicable
            and case.evidence
            and not resp.error
            and not resp.retrieval_observed
        ):
            passed = False
            failure_reasons.append("Target omitted ranked retrieval metadata.")
        if (
            judge_cfg.enabled
            and not resp.error
            and resp.answer.strip()
            and (judge_limit is None or judge_attempts < judge_limit)
        ):
            judge_attempts += 1
            scores = score_with_judge(case, resp, scores, judge_cfg)
        if adapter == "http":
            status_tag = (
                ("ERR (request failed)" if public_artifact else f"ERR ({resp.error})")
                if resp.error
                else ("PASS" if passed else "FAIL")
            )
            print(
                f"[evalgate] [{idx + 1}/{len(cases)}] {case.id} {status_tag} "
                f"({resp.latency_ms / 1000:.1f}s)",
                file=sys.stderr,
                flush=True,
            )

        retrieved_pages = (
            resp.retrieved_pages
            if scores.retrieval_source != "citations_fallback"
            else [
                {"company": c.company, "year": c.year, "page": c.page}
                for c in resp.citations
                if c.page is not None
            ]
        )

        results.append(
            CaseRunResult(
                case_id=case.id,
                category=case.category,
                question=case.question,
                expected_answer=case.expected_answer,
                answerable=case.answerable,
                safety_type=case.safety_type,
                passed=passed,
                answer=resp.answer,
                answer_model=resp.answer_model,
                answer_provider=resp.answer_provider,
                grading_scope=("contract + supplied labels" if labeled else "contract only")
                if workspace_live
                else None,
                expected_pages=case.evidence,
                retrieved_pages=retrieved_pages,
                citations=resp.citations,
                tools=resp.tools,
                scores=scores,
                failure_reasons=failure_reasons,
                latency_ms=resp.latency_ms,
                tokens_total=resp.tokens_input + resp.tokens_output,
                tokens_input=resp.tokens_input,
                tokens_output=resp.tokens_output,
                cost_usd=resp.cost_usd,
                cost_reported=resp.cost_reported,
                usage_estimated=resp.usage_estimated,
                error=resp.error,
            )
        )

    if target_revision:
        verify_target_revision(target_revision, timeout=timeout)
    metrics = summarize_metrics(results)
    if not judge_cfg.enabled:
        metrics.judge_coverage = None
    gate_results, passed_gate = evaluate_gates(
        metrics,
        baseline.metrics if baseline else None,
        gate_configs,
        skip_missing_metrics=("correctness", "faithfulness", "judge_coverage")
        if not judge_cfg.enabled
        else (),
    )
    worst_case = find_worst_case(results)
    run_id = f"{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    # A new live run has a new ID; older reviews cannot certify it. Review after export.
    human_labels, calibrated_run_id = (
        ({}, None) if workspace_live else load_human_labels_with_run_id(labels_path)
    )
    calibration = compute_calibration(
        results,
        human_labels,
        judge_cfg.enabled,
        run_id=run_id,
        calibrated_run_id=calibrated_run_id,
    )

    pr_raw = os.getenv("GITHUB_PR_NUMBER", "").strip()
    pr_number = int(pr_raw) if pr_raw.isdigit() else None
    git_sha = os.getenv("GITHUB_SHA_SHORT", "").strip()[:12] or None
    git_branch = os.getenv("GITHUB_BRANCH", "").strip() or None

    report = EvalRunReport(
        run_id=run_id,
        label=label,
        adapter="live_http" if adapter == "http" else adapter,
        target_url=target_url if adapter == "http" else None,
        target_revision=target_revision,
        git_sha=git_sha,
        git_branch=git_branch,
        pr_number=pr_number,
        is_baseline=is_baseline,
        dataset_name=dataset_path.name,
        workspace_live_contract=workspace_live,
        workspace_id=workspace_id if workspace_live else None,
        dataset_digest=suite_digest,
        adapter_config_digest=config_digest,
        total_cases=len(results),
        passed_gate=passed_gate,
        judge_enabled=judge_cfg.enabled,
        judge_model=", ".join(
            sorted({row.scores.judge_model for row in results if row.scores.judge_model})
        )
        or None,
        created_at=datetime.now(timezone.utc).isoformat(),
        metrics=metrics,
        gate_results=gate_results,
        worst_case=worst_case,
        cases=results,
        calibration=calibration,
    )

    if observe_public_sample:
        from evalgate.observability import record_public_observability

        record_public_observability(report)
    else:
        report.observability = {"postgres": "not_requested", "langfuse": "not_requested"}
    return report, baseline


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
            if dataset_path.name == FULL_V2_DATASET.name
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
