from pathlib import Path
from typing import Callable

import pytest

from evalgate.cli import main
from evalgate.client import run_mock_bad, run_mock_good
from evalgate.gate import GateRule, evaluate_gates, find_worst_case
from evalgate.metrics_code import load_dataset, score_case
from evalgate.models import AgentResponse, CaseRunResult, EvalCase, MetricSummary

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "datasets" / "golden_30.jsonl"
GATES = ROOT / "configs" / "gates.yaml"
LABELS = ROOT / "datasets" / "human_labels_30.jsonl"


def _evaluate(adapter: Callable[[EvalCase], AgentResponse]) -> list[CaseRunResult]:
    results: list[CaseRunResult] = []
    for case in load_dataset(DATASET):
        response = adapter(case)
        scores, passed, failures = score_case(case, response)
        results.append(
            CaseRunResult(
                case_id=case.id,
                category=case.category,
                question=case.question,
                passed=passed,
                expected_pages=case.evidence,
                retrieved_pages=response.retrieved_pages,
                scores=scores,
                failure_reasons=failures,
            )
        )
    return results


def test_evaluate_gates_pass() -> None:
    configs = {
        "recall_at_5": GateRule(
            metric="recall_at_5",
            label="Recall@5",
            mode="min",
            threshold=0.8,
            max_drop=0.05,
        ),
        "latency_p95_ms": GateRule(
            metric="latency_p95_ms",
            label="p95 latency",
            mode="max",
            threshold=12000.0,
        ),
    }
    current = MetricSummary(recall_at_5=0.9, latency_p95_ms=5000.0)
    baseline = MetricSummary(recall_at_5=0.92, latency_p95_ms=4000.0)
    results, passed_all = evaluate_gates(current, baseline, configs)

    assert passed_all is True
    assert [result.status for result in results] == ["PASS", "PASS"]
    assert results[0].baseline == 0.92
    assert results[0].current == 0.9
    assert results[0].reason == "Within threshold"


def test_evaluate_gates_fail() -> None:
    configs = {
        "recall_at_5": GateRule(metric="recall_at_5", label="Recall@5", threshold=0.8),
        "latency_p95_ms": GateRule(
            metric="latency_p95_ms",
            label="p95 latency",
            mode="max",
            threshold=12000.0,
        ),
    }
    current = MetricSummary(recall_at_5=0.7, latency_p95_ms=15000.0)
    results, passed_all = evaluate_gates(current, None, configs)

    assert passed_all is False
    assert [result.status for result in results] == ["FAIL", "FAIL"]
    assert results[0].reason == "below min 0.8"
    assert results[1].reason == "above max 12000.0"

    skip_configs = {
        "faithfulness": GateRule(metric="faithfulness", label="Faithfulness", threshold=0.8)
    }
    skip_results, skip_passed = evaluate_gates(MetricSummary(), None, skip_configs)
    assert skip_passed is True
    assert skip_results[0].status == "SKIP"
    assert skip_results[0].reason == "Metric unavailable for this run."


def test_evaluate_gates_max_drop() -> None:
    config = {
        "recall_at_5": GateRule(
            metric="recall_at_5",
            label="Recall@5",
            mode="min",
            threshold=0.8,
            max_drop=0.05,
        )
    }
    baseline = MetricSummary(recall_at_5=1.0)

    results, passed_all = evaluate_gates(MetricSummary(recall_at_5=0.9), baseline, config)
    assert passed_all is False
    assert results[0].status == "FAIL"
    assert results[0].reason == "dropped 0.10 > max drop 0.05"

    boundary_results, boundary_passed = evaluate_gates(
        MetricSummary(recall_at_5=0.95), baseline, config
    )
    assert boundary_passed is True
    assert boundary_results[0].status == "PASS"


def test_find_worst_case_returns_q17_for_mock_bad() -> None:
    worst = find_worst_case(_evaluate(run_mock_bad))
    assert worst is not None
    assert worst.case_id == "q17"
    assert worst.category == "cross_year"
    assert worst.expected_pages == [76, 68]
    assert worst.retrieved_pages == [7, 9, 88]
    assert find_worst_case(_evaluate(run_mock_good)) is None


@pytest.mark.parametrize(
    ("adapter", "expected_rc", "verdict"),
    [("mock_good", 0, "PASS"), ("mock_bad", 1, "BLOCKED")],
)
def test_cli_main_returns_gate_exit_code(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    adapter: str,
    expected_rc: int,
    verdict: str,
) -> None:
    monkeypatch.setattr("evalgate.cli._load_dotenv", lambda *_: None)
    for key in (
        "DATABASE_URL",
        "LANGFUSE_PUBLIC_KEY",
        "LANGFUSE_SECRET_KEY",
        "EVAL_JUDGE_PROVIDER",
        "GEMINI_API_KEY",
        "EVAL_JUDGE_API_KEY",
    ):
        monkeypatch.delenv(key, raising=False)

    rc = main(
        [
            "run",
            "--adapter",
            adapter,
            "--judge-provider",
            "none",
            "--dataset",
            str(DATASET),
            "--gates",
            str(GATES),
            "--labels",
            str(LABELS),
        ]
    )
    assert rc == expected_rc
    assert f"Result: {verdict}" in capsys.readouterr().out
