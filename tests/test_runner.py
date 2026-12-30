"""The reusable evaluation runner accepts injected transport without CLI globals."""

from pathlib import Path

from evalgate.models import AgentResponse
from evalgate.runner import EvaluationTransport, run_evaluation

ROOT = Path(__file__).resolve().parents[1]


def test_runner_accepts_transport_and_propagates_rate_limit():
    calls = []

    def inventory(target, cases, config, **kwargs):
        assert config.workspace_id == "test-workspace"
        calls.append(("inventory", len(cases)))
        return {"guide.md": "guide"}

    def chat(target, case, config, **kwargs):
        assert kwargs["document_ids_by_filename"] == {"guide.md": "guide"}
        calls.append(("chat", case.id))
        return AgentResponse(answer="", error="HTTP 429 fixture limit")

    def unexpected(*args, **kwargs):
        raise AssertionError("Unexpected legacy transport or extra request")

    report, baseline = run_evaluation(
        adapter="http",
        label="Reusable runner transport",
        dataset_path=Path("inline-questions.jsonl"),
        gates_path=ROOT / "configs/workspace_live_gates.yaml",
        target_url="http://fixture.invalid",
        adapter_config_path=ROOT / "configs/adapters/workspace.yaml",
        workspace_id="test-workspace",
        workspace_live=True,
        inline_questions=["Question one?", "Question two?"],
        judge_provider="none",
        transport=EvaluationTransport(chat, unexpected, inventory, unexpected),
    )
    assert calls == [("inventory", 2), ("chat", "q1")]
    assert report.workspace_id == "test-workspace"
    assert baseline is None and not report.passed_gate
    assert report.cases[1].error.startswith("Skipped after target rate limit")
