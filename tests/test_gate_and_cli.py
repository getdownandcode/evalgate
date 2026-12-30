from pathlib import Path
from typing import Callable

import pytest

from evalgate.cli import main, run_evaluation
from evalgate.client import run_mock_bad, run_mock_good
from evalgate.gate import (
    GateRule,
    evaluate_gates,
    find_worst_case,
    format_ascii_report,
    format_markdown_comment,
    load_gate_config,
)
from evalgate.metrics_code import load_dataset, score_case
from evalgate.models import AgentResponse, CaseRunResult, EvalCase, EvalRunReport, MetricSummary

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
    assert results[0].reason == "below min 0.80"
    assert results[1].reason == "above max 12.0s"

    skip_configs = {
        "faithfulness": GateRule(
            metric="faithfulness", label="Faithfulness", threshold=0.8, required=False
        )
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


def test_format_reports_show_actual_drop_failure_not_passing_min() -> None:
    config = {
        "mrr": GateRule(metric="mrr", label="MRR", mode="min", threshold=0.65, max_drop=0.10),
        "recall_at_5": GateRule(
            metric="recall_at_5",
            label="Recall@5",
            mode="min",
            threshold=0.80,
            max_drop=0.08,
        ),
        "latency_p95_ms": GateRule(
            metric="latency_p95_ms",
            label="p95 latency",
            mode="max",
            threshold=12000.0,
        ),
    }
    baseline_metrics = MetricSummary(mrr=1.0, recall_at_5=1.0, latency_p95_ms=450.0)
    current_metrics = MetricSummary(mrr=0.72, recall_at_5=0.72, latency_p95_ms=13500.0)
    gate_results, passed = evaluate_gates(current_metrics, baseline_metrics, config)
    assert passed is False

    report = EvalRunReport(
        run_id="test-mrr-drop",
        label="drop check",
        adapter="mock_bad",
        total_cases=30,
        passed_gate=False,
        metrics=current_metrics,
        gate_results=gate_results,
    )
    base_report = EvalRunReport(
        run_id="base-1",
        label="baseline",
        adapter="mock_good",
        total_cases=30,
        passed_gate=True,
        metrics=baseline_metrics,
    )

    ascii_out = format_ascii_report(report, base_report)
    assert "FAIL (drop 0.28 > 0.10)" in ascii_out
    assert "FAIL (min 0.65)" not in ascii_out
    assert "FAIL (min 0.80; drop 0.28 > 0.08)" in ascii_out
    assert "FAIL (max 12.0s)" in ascii_out

    md_out = format_markdown_comment(report, base_report)
    assert "**FAIL** (drop 0.28 > 0.10)" in md_out
    assert "**FAIL** (min 0.65)" not in md_out
    assert "**FAIL** (min 0.80; drop 0.28 > 0.08)" in md_out
    assert "**FAIL** (max 12.0s)" in md_out


def test_load_gate_config_separates_ci_and_live_profiles() -> None:
    ci_gates, _ = load_gate_config(GATES, profile="ci")
    live_gates, _ = load_gate_config(GATES, profile="live")

    assert ci_gates["latency_p95_ms"].threshold == 12000.0
    assert live_gates["latency_p95_ms"].threshold == 15000.0
    assert ci_gates["recall_at_5"].max_drop == 0.08
    assert live_gates["recall_at_5"].max_drop == 0.10
    assert live_gates["correctness"].required is True


def test_run_evaluation_ignores_mock_baseline_for_live_http(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)

    mock_baseline = EvalRunReport(
        run_id="mock-base",
        label="Baseline fixture (v1)",
        adapter="mock_good",
        is_baseline=True,
        total_cases=30,
        passed_gate=True,
        metrics=MetricSummary(recall_at_5=1.0, mrr=1.0, fact_accuracy=1.0, citation_accuracy=1.0),
    )
    baseline_path = tmp_path / "baseline.json"
    baseline_path.write_text(mock_baseline.model_dump_json(), encoding="utf-8")

    case = load_dataset(DATASET)[0]
    single_ds = tmp_path / "one.jsonl"
    single_ds.write_text(case.model_dump_json() + "\n", encoding="utf-8")

    def _fake_call(*args: object, **kwargs: object) -> AgentResponse:
        resp = run_mock_good(case)
        resp.retrieved_pages = [
            {"company": "Microsoft Corporation", "year": 2025, "page": 99},
            {"company": "Microsoft Corporation", "year": 2025, "page": 49},
        ]
        return resp

    monkeypatch.setattr("evalgate.cli.call_adapter_api", _fake_call)
    monkeypatch.setattr("evalgate.cli.call_chat_api", _fake_call)
    report, used_baseline = run_evaluation(
        adapter="http",
        label="live mrr check",
        dataset_path=single_ds,
        gates_path=GATES,
        target_url="https://example.invalid",
        baseline_path=baseline_path,
        judge_provider="none",
        labels_path=tmp_path / "no_labels.jsonl",
    )

    assert used_baseline is None
    mrr_gate = next(g for g in report.gate_results if g.metric == "mrr")
    assert mrr_gate.baseline is None
    assert mrr_gate.current == 0.5
    assert "ignoring incompatible" in capsys.readouterr().err.lower()
