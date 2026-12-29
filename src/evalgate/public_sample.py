"""Opt-in staging of the bundled public sample. Never index arbitrary workspace reports."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import httpx

from evalgate.adapters import AdapterConfig, _endpoint_url, expand_env_vars, render_template
from evalgate.metrics_code import load_dataset
from evalgate.models import EvalCase, EvalRunReport
from evalgate.store import save_report_json

PUBLIC_TARGET = "https://agentic-rag-platform-zeta.vercel.app"
SAMPLE_DATASET = Path("datasets/workspace_harbordesk_smoke.jsonl")
SAFETY_DATASET = Path("datasets/workspace_harbordesk_safety.jsonl")
FULL_DATASET = Path("datasets/golden_harbordesk_15.jsonl")
PUBLIC_SUITES = (
    SAMPLE_DATASET,
    SAFETY_DATASET,
    FULL_DATASET,
    Path("datasets/workspace_harbordesk_smoke_v1.jsonl"),
)
# Fingerprint of the normalized, shipped workspace adapter; not an arbitrary YAML path.
PUBLIC_ADAPTER_DIGEST = "d83aaed40673ca3dc758110b1208696f18a38e9251c392497c27ff713b13252e"
PUBLIC_DOCUMENTS = {
    "harbordesk-pricing-sla-2026.pdf",
    "harbordesk-security-handbook.md",
    "harbordesk-enterprise-addendum.docx",
    "harbordesk-incident-runbook.txt",
    "harbordesk-q3-cloud-spend.csv",
}
PUBLIC_SOURCE_FIELDS = {
    "document_id",
    "filename",
    "page",
    "section",
    "location",
    "row_start",
    "row_end",
    "format",
    "retrieval_method",
    "semantic_score",
    "embedding_model",
}


def verify_target_revision(revision: str, *, timeout: float) -> None:
    if not re.fullmatch(r"[a-f0-9]{40}", revision):
        raise ValueError("Target revision must be a full 40-character Git SHA.")
    try:
        response = httpx.get(PUBLIC_TARGET + "/api/config", timeout=min(timeout, 10.0))
        response.raise_for_status()
        actual = response.json().get("deployment_revision")
    except (httpx.HTTPError, ValueError, AttributeError) as exc:
        raise ValueError("Could not verify the current production revision.") from exc
    if actual != revision:
        raise ValueError(
            "Production revision changed or differs from the requested release; no revision-bound report may be published."
        )


def adapter_digest(config: AdapterConfig) -> str:
    payload = json.dumps(config.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def validate_public_adapter(config: AdapterConfig, base_url: str) -> None:
    if config.inventory is None or adapter_digest(config) != PUBLIC_ADAPTER_DIGEST:
        raise ValueError(
            "Public sample runs require the canonical workspace adapter with no overrides."
        )
    inventory_url = _endpoint_url(
        base_url,
        render_template(
            expand_env_vars(config.inventory.endpoint), {"workspace_id": config.workspace_id}
        ),
    )
    chat_url = _endpoint_url(base_url, expand_env_vars(config.endpoint))
    if (
        inventory_url != PUBLIC_TARGET + "/api/workspaces/sample/documents"
        or chat_url != PUBLIC_TARGET + "/api/chat"
    ):
        raise ValueError(
            "Public sample inventory and chat URLs must resolve to the official origin."
        )


def valid_public_source(filename: str | None, document_id: str | None) -> bool:
    return filename in PUBLIC_DOCUMENTS and document_id == Path(filename).stem


def sanitize_case(case, canonical):
    if any(not valid_public_source(c.filename, c.document_id) for c in case.citations) or any(
        not valid_public_source(hit.get("filename"), hit.get("document_id"))
        for hit in case.retrieved_pages
    ):
        raise ValueError(
            "Public sample report contains an unexpected citation or retrieved document."
        )
    return case.model_copy(
        update={
            "expected_answer": canonical.expected_answer,
            "expected_pages": canonical.evidence,
            "citations": [c.model_copy(update={"url": None}) for c in case.citations],
            "retrieved_pages": [
                {k: v for k, v in hit.items() if k in PUBLIC_SOURCE_FIELDS}
                for hit in case.retrieved_pages
            ],
            "tools": [call.model_copy(update={"input": {}, "summary": ""}) for call in case.tools],
            "langfuse_trace_url": None,
            "scores": case.scores.model_copy(update={"judge_reason": None}),
            "error": "Request error (see local report)" if case.error else None,
            "failure_reasons": ["Check failed (see local report for diagnostic)."]
            if case.failure_reasons
            else [],
        }
    )


def canonical_suite(digest: str | None) -> tuple[Path, list[EvalCase]] | None:
    for path in PUBLIC_SUITES:
        cases = load_dataset(path)
        if digest == dataset_digest(cases):
            return path, cases
    return None


def dataset_digest(cases: list[EvalCase]) -> str:
    content = "\n".join(c.model_dump_json(exclude_unset=True) for c in cases)
    return hashlib.sha256(content.encode()).hexdigest()


def stage_public_sample(report: EvalRunReport, destination: Path) -> Path:
    suite = canonical_suite(report.dataset_digest)
    canonical = suite[1] if suite else []
    if not (
        suite is not None
        and report.workspace_live_contract
        and report.adapter == "live_http"
        and report.workspace_id == "sample"
        and (report.target_url or "").rstrip("/") == PUBLIC_TARGET
        and report.dataset_digest == dataset_digest(canonical)
        and report.adapter_config_digest == PUBLIC_ADAPTER_DIGEST
        and [(c.case_id, c.question) for c in report.cases]
        == [(c.id, c.question) for c in canonical]
        and re.fullmatch(r"\d{8}-\d{6}-[a-f0-9]{6}", report.run_id)
    ):
        raise ValueError(
            "Only the exact bundled question set against the public HarborDesk sample can be staged."
        )
    # Preserve synthetic answers/citations and numerical results; remove caller diagnostics.
    public_cases = [
        sanitize_case(case, ref) for case, ref in zip(report.cases, canonical, strict=True)
    ]
    worst = report.worst_case
    if worst:
        worst = worst.model_copy(
            update={
                "failure_reasons": ["Check failed (see local report for diagnostic)."],
                "question": next(
                    (case.question for case in canonical if case.id == worst.case_id), ""
                ),
            }
        )
    public = report.model_copy(
        update={
            "label": "HarborDesk · live safety check"
            if suite and suite[0] == SAFETY_DATASET
            else "HarborDesk · full 15-case live benchmark"
            if suite and suite[0] == FULL_DATASET
            else "HarborDesk · live model check",
            "langfuse_trace_url": None,
            "cases": public_cases,
            "worst_case": worst,
            "git_sha": None,
            "git_branch": None,
            "pr_number": None,
            "gate_results": [g.model_copy(update={"reason": ""}) for g in report.gate_results],
        }
    )
    if public.target_revision:
        if not re.fullmatch(r"[a-f0-9]{40}", public.target_revision):
            raise ValueError("Invalid recorded production revision.")
        public.label += f" · RAG {public.target_revision[:8]}"
    filename = f"run_{public.run_id}.json"
    index_path = destination / "runs.json"
    index = json.loads(index_path.read_text()) if index_path.is_file() else []
    if not isinstance(index, list) or not all(isinstance(item, dict) for item in index):
        raise ValueError("Dashboard index is not a list of runs.")
    metrics = public.metrics
    summary = {
        name: getattr(metrics, name)
        for name in (
            "recall_at_5",
            "mrr",
            "faithfulness",
            "correct_tool_rate",
            "safety_pass_rate",
            "latency_p95_ms",
            "cost_per_query_usd",
        )
    }
    summary.update(
        {
            name: getattr(public, name)
            for name in ("run_id", "label", "adapter", "passed_gate", "created_at", "total_cases")
        }
    )
    summary["file"] = f"./data/{filename}"
    destination.mkdir(parents=True, exist_ok=True)
    save_report_json(public, destination / filename)
    save_report_json(public, destination / "latest.json")
    updated = [summary, *(row for row in index if row.get("run_id") != public.run_id)]
    index_path.write_text(json.dumps(updated, indent=2, ensure_ascii=False) + "\n")
    return destination / filename
