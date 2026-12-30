"""Regression tests for report transport, budget cutoff and trusted publication."""

from __future__ import annotations

import importlib.util
import io
import json
import subprocess
import zipfile
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from evalgate.adapters import call_adapter_api, load_adapter_config
from evalgate.cli import main
from evalgate.models import AgentResponse, EvalCase
from evalgate.public_sample import stage_public_sample
from evalgate.store import load_report_json

ROOT = Path(__file__).resolve().parents[1]
ADAPTER = load_adapter_config(ROOT / "configs/adapters/workspace.yaml")
CASE = EvalCase(id="q", question="What is the fictional amount?")


def answer_payload(**updates):
    return {
        "answer": "18 euros [1]",
        "answer_provider": "gemini",
        "answer_model": "test-model",
        "citations": [],
        "retrieved_sources": [],
        **updates,
    }


def sse(*payloads):
    return "".join("event: answer\ndata: " + json.dumps(p) + "\n\n" for p in payloads)


def test_final_snapshot_cannot_inherit_previous_llm_metadata():
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, text=sse(answer_payload(), {"answer": "Old excerpts"}))
        )
    ) as client:
        result = call_adapter_api("http://test.invalid", CASE, ADAPTER, client=client)
    assert result.answer == "Old excerpts"
    assert result.answer_provider is None
    assert not result.retrieval_observed
    assert result.protocol_errors


def test_non_success_redirect_is_not_accepted_as_chat_answer():
    with httpx.Client(
        transport=httpx.MockTransport(lambda _: httpx.Response(302, text=sse(answer_payload())))
    ) as client:
        result = call_adapter_api("http://test.invalid", CASE, ADAPTER, client=client)
    assert result.error and result.error.startswith("HTTP 302")


@pytest.mark.parametrize("value", [-1, 1.5, float("nan"), float("inf"), True])
def test_invalid_reported_usage_is_not_silently_accepted(value):
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(
                200,
                text=sse(
                    answer_payload(
                        usage={"prompt_tokens": value, "completion_tokens": 0}, cost_usd=-0.25
                    )
                ),
            )
        )
    ) as client:
        result = call_adapter_api("http://test.invalid", CASE, ADAPTER, client=client)
    assert result.protocol_errors
    assert result.usage_estimated
    assert result.cost_usd >= 0
    assert not result.cost_reported


def test_reported_zero_tokens_and_cost_are_exact():
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(
                200, text=sse(answer_payload(tokens_input=0, tokens_output=0, cost_usd=0))
            )
        )
    ) as client:
        result = call_adapter_api("http://test.invalid", CASE, ADAPTER, client=client)
    assert result.tokens_input == result.tokens_output == result.cost_usd == 0
    assert not result.usage_estimated and result.cost_reported


def test_retry_latency_includes_first_attempt_and_backoff(monkeypatch):
    import evalgate.adapters as adapters

    clock = iter((1.0, 4.5))
    monkeypatch.setattr(adapters, "time", SimpleNamespace(perf_counter=lambda: next(clock)))
    calls = []

    def handler(_):
        calls.append(1)
        return (
            httpx.Response(503, headers={"Retry-After": "0"})
            if len(calls) == 1
            else httpx.Response(200, text=sse(answer_payload()))
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = call_adapter_api(
            "http://test.invalid",
            CASE,
            ADAPTER.model_copy(update={"retries": 1}),
            client=client,
            sleep_fn=lambda _: None,
        )
    assert len(calls) == 2 and result.latency_ms == 3500


def test_explicit_sse_demo_budget_halts_remaining_chat_calls(monkeypatch, tmp_path):
    import evalgate.cli as cli

    calls = []
    monkeypatch.setattr(cli, "resolve_inventory", lambda *_a, **_k: {})

    def cap(*args, **kwargs):
        calls.append(1)
        return AgentResponse(
            answer="", error="The public demo model budget is exhausted. Please try again later."
        )

    monkeypatch.setattr(cli, "call_adapter_api", cap)
    path = tmp_path / "report.json"
    assert (
        main(
            [
                "run",
                "--workspace-live",
                "--workspace-id",
                "private",
                "--question",
                "One?",
                "--question",
                "Two?",
                "--question",
                "Three?",
                "--output",
                str(path),
            ]
        )
        == 1
    )
    assert calls == [1]
    report = load_report_json(path)
    assert len(report.cases) == 3 and not report.passed_gate
    assert "Skipped" in report.cases[-1].error


def test_private_observability_optin_denied_before_any_chat(monkeypatch):
    import evalgate.cli as cli

    monkeypatch.setattr(cli, "resolve_inventory", lambda *_a, **_k: {})
    monkeypatch.setattr(
        cli, "call_adapter_api", lambda *a, **k: pytest.fail("private chat should not be called")
    )
    assert (
        main(
            [
                "run",
                "--workspace-live",
                "--workspace-id",
                "private",
                "--question",
                "Anything?",
                "--observe-public-sample",
            ]
        )
        == 2
    )


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def trusted_metadata(**updates):
    return {
        "repository": {"full_name": "getdownandcode/evalgate"},
        "head_repository": {"full_name": "getdownandcode/evalgate"},
        "head_branch": "main",
        "event": "workflow_dispatch",
        "path": ".github/workflows/eval-gate.yml",
        "status": "completed",
        "conclusion": "failure",
        "id": 12,
        "run_attempt": 2,
        **updates,
    }


@pytest.mark.parametrize(
    "change",
    [
        {"event": "pull_request"},
        {"head_branch": "preview"},
        {"path": ".github/workflows/other.yml"},
        {"head_repository": {"full_name": "fork/evalgate"}},
        {"status": "in_progress"},
    ],
)
def test_only_completed_trusted_main_live_ci_is_eligible(change):
    publisher = load_script("publish_ci_reports")
    assert publisher.trusted_run(trusted_metadata())
    assert not publisher.trusted_run(trusted_metadata(**change))


def zip_report(report, name="eval-report.json"):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as out:
        out.writestr(name, report.model_dump_json())
    return stream.getvalue()


def test_public_artifact_and_history_replay_guard(tmp_path):
    publisher = load_script("publish_ci_reports")
    latest = load_report_json(ROOT / "web/public/data/run_20261229-232816-603cda.json")
    earlier = load_report_json(ROOT / "web/public/data/run_20261229-232750-641e0e.json")
    assert publisher.read_public_zip(zip_report(latest)).run_id == latest.run_id
    with pytest.raises(ValueError):
        publisher.read_public_zip(zip_report(latest, "../eval-report.json"))
    with pytest.raises(ValueError):
        publisher.read_public_zip(
            zip_report(latest.model_copy(update={"observability_replay": True}))
        )
    stage_public_sample(latest, tmp_path)
    stage_public_sample(earlier, tmp_path)
    stage_public_sample(latest, tmp_path)
    assert load_report_json(tmp_path / "latest.json").run_id == latest.run_id
    assert len(json.loads((tmp_path / "runs.json").read_text())) == 2
    different = latest.model_copy(deep=True)
    different.cases[0].answer = "Different response"
    with pytest.raises(ValueError, match="immutable"):
        stage_public_sample(different, tmp_path)


def test_exact_local_revision_rejects_dirty_checkout(tmp_path):
    runner = load_script("evaluate_local_rag")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "sample.txt").write_text("fixture")
    subprocess.run(["git", "-C", str(tmp_path), "add", "sample.txt"], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(tmp_path),
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "commit",
            "-qm",
            "fixture",
        ],
        check=True,
    )
    sha = runner.checked_rag_revision(tmp_path)
    assert len(sha) == 40
    (tmp_path / "sample.txt").write_text("modified")
    with pytest.raises(ValueError, match="dirty checkout"):
        runner.checked_rag_revision(tmp_path)
