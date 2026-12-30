"""Run the actual bundled RAG retrieval/table pipeline without an LLM or network.

Run with RAG's Python environment (plus PyYAML). This is NOT a live-answer benchmark.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rag-root", type=Path, required=True)
    parser.add_argument(
        "--dataset", type=Path, default=ROOT / "datasets/golden_harbordesk_v2_30.jsonl"
    )
    parser.add_argument("--gates", type=Path, default=ROOT / "configs/harbordesk_v2_gates.yaml")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    # Source paths only; no API credentials or provider clients are initialized.
    sys.path[:0] = [str(ROOT / "src"), str(args.rag_root.resolve() / "src")]
    return asyncio.run(evaluate(args))


async def evaluate(args: argparse.Namespace) -> int:
    from agentic_rag.config import Settings
    from agentic_rag.samples import build_harbordesk_sample_store
    from agentic_rag.table_tools import WorkspaceTableEngine
    from agentic_rag.workspace_agent import WorkspaceAgent
    from agentic_rag.workspace_retrieval import WorkspaceSearcher

    from evalgate.gate import evaluate_gates, load_gate_config
    from evalgate.metrics_code import load_dataset, score_case, source_matches, summarize_metrics
    from evalgate.models import AgentResponse, CaseRunResult

    sample = args.rag_root / "data/evaluation/harbordesk_pack/files"
    store = build_harbordesk_sample_store(sample)
    results = []
    try:
        agent = WorkspaceAgent(
            Settings(_env_file=None, llm_provider="none"),
            store,
            WorkspaceSearcher(store),
            WorkspaceTableEngine(store),
            provider=None,
        )
        inventory = {doc["filename"]: doc["id"] for doc in store.list_documents("sample")}
        for case in load_dataset(args.dataset):
            start = time.monotonic()
            scope = (
                [inventory[name] for name in case.document_scope] if case.document_scope else None
            )
            try:
                event = (
                    await agent.run(case.question, workspace_id="sample", document_ids=scope)
                ).model_dump()
                response = AgentResponse(
                    answer=event["answer"],
                    citations=event["citations"],
                    tools=event["tools"],
                    declared_abstention=event.get("abstained"),
                    retrieved_pages=event.get("retrieved_sources") or [],
                    retrieval_observed=event.get("retrieved_sources") is not None,
                    latency_ms=(time.monotonic() - start) * 1000,
                )
            except Exception as exc:
                response = AgentResponse(
                    answer="",
                    error=type(exc).__name__,
                    latency_ms=(time.monotonic() - start) * 1000,
                )
            scores, passed, failures = score_case(case, response)
            if case.require_semantic and not any(
                hit.get("retrieval_method") in {"semantic", "hybrid"}
                and hit.get("embedding_model")
                and any(source_matches(expected, hit) for expected in case.evidence)
                for hit in response.retrieved_pages
            ):
                failures.append("Expected source lacks embedding-backed retrieval")
                passed = False
            results.append(
                CaseRunResult(
                    case_id=case.id,
                    category=case.category,
                    question=case.question,
                    expected_answer=case.expected_answer,
                    expected_pages=case.evidence,
                    safety_type=case.safety_type,
                    answer=response.answer,
                    answerable=case.answerable,
                    citations=response.citations,
                    retrieved_pages=response.retrieved_pages,
                    tools=response.tools,
                    passed=passed,
                    scores=scores,
                    failure_reasons=failures,
                    latency_ms=response.latency_ms,
                    error=response.error,
                )
            )
            print(f"{case.id}: {'PASS' if passed else 'FAIL'} {'; '.join(failures)}")
    finally:
        store.close()
    metrics = summarize_metrics(results)
    metrics.judge_coverage = None
    gates, passed = evaluate_gates(metrics, None, load_gate_config(args.gates)[0])
    revision = subprocess.run(
        ["git", "-C", str(args.rag_root), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    dirty = subprocess.run(
        ["git", "-C", str(args.rag_root), "status", "--porcelain"],
        capture_output=True,
        text=True,
        check=False,
    )
    report = {
        "rag_revision": revision.stdout.strip() if revision.returncode == 0 else None,
        "rag_worktree_dirty": bool(dirty.stdout) if dirty.returncode == 0 else None,
        "evaluation_mode": "offline retrieval/table-only; no provider inference or judge",
        "dataset": args.dataset.name,
        "total_cases": len(results),
        "passing_cases": sum(case.passed for case in results),
        "passed_gate": passed,
        "metrics": metrics.model_dump(mode="json"),
        "gate_results": [gate.model_dump(mode="json") for gate in gates],
        "cases": [case.model_dump(mode="json") for case in results],
    }
    print(
        f"{report['passing_cases']}/{report['total_cases']} cases; gate {'PASS' if passed else 'BLOCKED'} (offline only)"
    )
    if args.output:
        args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
