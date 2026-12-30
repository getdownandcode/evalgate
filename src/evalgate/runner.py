"""Run evaluation cases, score responses, and assemble run reports.

The CLI handles argument parsing, filesystem presentation and exit codes. Target
transport is injectable so offline and HTTP callers exercise the same evaluator.
"""

from __future__ import annotations

import os
import sys
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from evalgate.adapters import (
    AdapterConfig,
    call_adapter_api,
    load_adapter_config,
    resolve_inventory,
)
from evalgate.calibrate import compute_calibration, load_human_labels_with_run_id
from evalgate.client import call_chat_api
from evalgate.gate import evaluate_gates, find_worst_case, load_gate_config
from evalgate.metrics_code import load_dataset, score_case, summarize_metrics
from evalgate.metrics_judge import JudgeConfig, score_with_judge
from evalgate.mock_fixtures import run_mock_bad, run_mock_good
from evalgate.models import AgentResponse, CaseRunResult, CaseScores, EvalCase, EvalRunReport
from evalgate.public_sample import (
    PUBLIC_DOCUMENTS,
    PUBLIC_TARGET,
    adapter_digest,
    canonical_suite,
    dataset_digest,
    validate_public_adapter,
    verify_target_revision,
)
from evalgate.store import load_report_json
from evalgate.workspace_checks import score_live_contract

DEFAULT_LABELS = Path("datasets/human_labels_harbordesk_15.jsonl")


@dataclass(frozen=True)
class EvaluationTransport:
    """Replace target I/O only; scoring and gates remain identical."""

    call_adapter: Callable[..., AgentResponse]
    call_chat: Callable[..., AgentResponse]
    resolve_inventory: Callable[..., dict[str, str]]
    sleep: Callable[[float], None]


@dataclass(frozen=True)
class _PreparedTarget:
    config: AdapterConfig | None
    inventory: dict[str, str]
    digest: str | None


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


def _prepare_target(
    *,
    adapter: str,
    adapter_config_path: Path | None,
    workspace_id: str | None,
    target_url: str,
    cases: list[EvalCase],
    workspace_live: bool,
    suite_digest: str | None,
    observe_public_sample: bool,
    public_artifact: bool,
    target_revision: str | None,
    timeout: float,
    transport: EvaluationTransport,
) -> _PreparedTarget:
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
            inventory = transport.resolve_inventory(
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
    return _PreparedTarget(adapter_cfg, inventory, config_digest)


def _case_result(
    case: EvalCase,
    resp: AgentResponse,
    scores: CaseScores,
    passed: bool,
    failure_reasons: list[str],
    workspace_live: bool,
    labeled: bool,
) -> CaseRunResult:
    retrieved_pages = (
        resp.retrieved_pages
        if scores.retrieval_source != "citations_fallback"
        else [
            {"company": c.company, "year": c.year, "page": c.page}
            for c in resp.citations
            if c.page is not None
        ]
    )

    return CaseRunResult(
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


def _evaluate_cases(
    cases: list[EvalCase],
    *,
    adapter: str,
    target_url: str,
    target: _PreparedTarget,
    pricing: Mapping[str, Any] | None,
    timeout: float,
    workspace_live: bool,
    public_artifact: bool,
    judge_cfg: JudgeConfig,
    judge_limit: int | None,
    transport: EvaluationTransport,
) -> list[CaseRunResult]:
    adapter_cfg = target.config
    inventory = target.inventory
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
                    transport.sleep(adapter_cfg.delay_seconds)
                resp = transport.call_adapter(
                    target_url,
                    case,
                    adapter_cfg,
                    timeout=timeout,
                    pricing=pricing,
                    document_ids_by_filename=inventory,
                )
            else:
                resp = transport.call_chat(target_url, case, timeout=timeout, pricing=pricing)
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

        has_answer_labels = bool(
            case.facts
            or case.evidence
            or case.expected_answer
            or "answerable" in case.model_fields_set
            or case.require_refusal is not None
        )
        labeled = bool(
            has_answer_labels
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
            check_answerability=not workspace_live or has_answer_labels,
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

        results.append(
            _case_result(case, resp, scores, passed, failure_reasons, workspace_live, labeled)
        )
    return results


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
    transport: EvaluationTransport | None = None,
) -> tuple[EvalRunReport, EvalRunReport | None]:
    """Evaluate an adapter against a dataset or explicit live questions."""
    if transport is None:
        transport = EvaluationTransport(
            call_adapter_api, call_chat_api, resolve_inventory, time.sleep
        )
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
    target = _prepare_target(
        adapter=adapter,
        adapter_config_path=adapter_config_path,
        workspace_id=workspace_id,
        target_url=target_url,
        cases=cases,
        workspace_live=workspace_live,
        suite_digest=suite_digest,
        observe_public_sample=observe_public_sample,
        public_artifact=public_artifact,
        target_revision=target_revision,
        timeout=timeout,
        transport=transport,
    )
    results = _evaluate_cases(
        cases,
        adapter=adapter,
        target_url=target_url,
        target=target,
        pricing=pricing,
        timeout=timeout,
        workspace_live=workspace_live,
        public_artifact=public_artifact,
        judge_cfg=judge_cfg,
        judge_limit=judge_limit,
        transport=transport,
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
        adapter_config_digest=target.digest,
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
