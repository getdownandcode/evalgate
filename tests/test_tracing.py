"""Unit tests for Langfuse v3 tracing wrapper and secret masking."""

from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path

from evalgate.metrics_code import load_dataset, score_case, summarize_metrics
from evalgate.models import CaseRunResult, EvalRunReport
from evalgate.tracing import EvalTracer, mask_sensitive_data


class _FakeObs:
    def __init__(self, trace_id: str) -> None:
        self.trace_id = trace_id


class _FakeLangfuse:
    def __init__(self) -> None:
        self.observations: list[tuple[str, str]] = []
        self.scores: list[tuple[str, float, str]] = []
        self.traces: list[dict[str, object]] = []
        self.flushed = False
        self._counter = 0

    def start_as_current_observation(self, *, name: str, as_type: str = "span", **_: object):
        self._counter += 1
        return nullcontext(_FakeObs(f"trace-{self._counter}"))

    def update_current_trace(self, **kwargs: object) -> None:
        self.traces.append(kwargs)

    def score_current_trace(
        self, *, name: str, value: float, data_type: str = "NUMERIC", **_: object
    ) -> None:
        self.scores.append((name, value, data_type))

    def get_trace_url(self, *, trace_id: str | None = None) -> str:
        return f"https://jp.cloud.langfuse.com/trace/{trace_id}"

    def flush(self) -> None:
        self.flushed = True


def test_mask_sensitive_data_redacts_tokens() -> None:
    payload = {
        "msg": "key sk-lf-1234567890abcdef and gsk_abcdefghijkl and AQ.Ab8secret123456",
        "nested": ["AIzaSyD1234567890abcdef", "safe text"],
    }
    masked = mask_sensitive_data(data=payload)
    assert "sk-lf-" not in masked["msg"]
    assert "gsk_" not in masked["msg"]
    assert "AQ.Ab8" not in masked["msg"]
    assert "AIza" not in masked["nested"][0]
    assert masked["nested"][1] == "safe text"


def test_tracer_emits_case_and_summary_traces_and_flushes() -> None:
    from evalgate.client import run_mock_good

    case = load_dataset(Path("datasets/golden_30.jsonl"))[0]
    resp = run_mock_good(case)
    scores, passed, reasons = score_case(case, resp)
    result = CaseRunResult(
        case_id=case.id,
        category=case.category,
        question=case.question,
        expected_answer=case.expected_answer,
        answerable=case.answerable,
        passed=passed,
        answer=resp.answer,
        answer_model=resp.answer_model,
        expected_pages=case.evidence,
        retrieved_pages=resp.retrieved_pages,
        citations=resp.citations,
        tools=resp.tools,
        scores=scores,
        failure_reasons=reasons,
        latency_ms=resp.latency_ms,
        tokens_total=resp.tokens_input + resp.tokens_output,
        cost_usd=resp.cost_usd,
    )
    report = EvalRunReport(
        run_id="run-test-1",
        label="unit trace test",
        adapter="mock_good",
        total_cases=1,
        passed_gate=True,
        metrics=summarize_metrics([result]),
        cases=[result],
    )
    fake = _FakeLangfuse()
    propagated: list[dict[str, object]] = []

    def _fake_propagate(**kwargs: object):
        propagated.append(kwargs)
        return nullcontext()

    tracer = EvalTracer(client=fake, propagate_fn=_fake_propagate)
    url = tracer.record_run(report, [result])

    assert tracer.enabled is True
    assert fake.flushed is True
    assert url is not None and url.startswith("https://jp.cloud.langfuse.com/trace/")
    assert result.langfuse_trace_url is not None
    assert all(p.get("session_id") == "run-test-1" for p in propagated)
    score_names = {name for name, _, _ in fake.scores}
    assert {"case_passed", "recall_at_5", "mrr", "gate_passed"}.issubset(score_names)
