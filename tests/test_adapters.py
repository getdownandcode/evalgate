"""Unit tests for EvalGate's pluggable YAML HTTP/SSE adapter system."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path

import httpx
import pytest

from evalgate.adapters import (
    AdapterConfig,
    call_adapter_api,
    expand_env_vars,
    get_by_path,
    load_adapter_config,
    render_template,
)
from evalgate.cli import run_evaluation
from evalgate.models import AgentResponse, EvalCase

ADAPTERS_DIR = Path(__file__).resolve().parents[1] / "configs" / "adapters"


def _sample_case() -> EvalCase:
    return EvalCase(
        id="q01",
        category="financial_math",
        question="What was Microsoft's FY25 operating margin?",
        company="Microsoft Corporation",
        year=2025,
    )


def test_get_by_path_handles_dicts_and_lists() -> None:
    payload = {
        "choices": [{"message": {"content": "45.62%"}}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 6},
    }
    assert get_by_path(payload, "choices.0.message.content") == "45.62%"
    assert get_by_path(payload, "usage.prompt_tokens") == 12
    assert get_by_path(payload, "choices.9.message") is None
    assert get_by_path(payload, "missing.path") is None


def test_render_template_preserves_types_and_omits_null() -> None:
    tpl = {
        "query": "{{question}}",
        "year": "{{year}}",
        "prompt": "Company={{company}}",
        "optional": "{{missing}}",
    }
    rendered = render_template(
        tpl,
        {"question": "FY25 margin?", "year": 2025, "company": "Microsoft", "missing": None},
        omit_null=True,
    )
    assert rendered == {"query": "FY25 margin?", "year": 2025, "prompt": "Company=Microsoft"}


def test_expand_env_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVAL_TEST_TOKEN", "tok-123")
    assert expand_env_vars("Bearer ${EVAL_TEST_TOKEN}") == "Bearer tok-123"
    assert expand_env_vars("${UNSET_VAR_XYZ}") == ""


@pytest.mark.parametrize("name", ["project1.yaml", "generic_json.yaml", "openai_chat.yaml"])
def test_builtin_adapter_presets_load(name: str) -> None:
    cfg = load_adapter_config(ADAPTERS_DIR / name)
    assert cfg.name
    assert cfg.endpoint.startswith("/")


def test_call_adapter_api_openai_chat_exact_usage(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TARGET_API_KEY", "secret-test-key")
    cfg = load_adapter_config(ADAPTERS_DIR / "openai_chat.yaml")
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("authorization")
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "model": "openai/gpt-oss-120b",
                "choices": [{"message": {"content": "45.62%"}}],
                "usage": {"prompt_tokens": 18, "completion_tokens": 7},
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        resp = call_adapter_api("https://api.example.com", _sample_case(), cfg, client=client)

    assert captured["url"] == "https://api.example.com/v1/chat/completions"
    assert captured["auth"] == "Bearer secret-test-key"
    assert captured["body"]["messages"][0]["content"] == _sample_case().question
    assert resp.answer == "45.62%"
    assert resp.answer_model == "openai/gpt-oss-120b"
    assert resp.tokens_input == 18
    assert resp.tokens_output == 7
    assert resp.usage_estimated is False
    assert resp.error is None


def test_call_adapter_api_generic_json_drops_empty_auth(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TARGET_API_KEY", raising=False)
    cfg = load_adapter_config(ADAPTERS_DIR / "generic_json.yaml")

    def handler(request: httpx.Request) -> httpx.Response:
        assert "authorization" not in request.headers
        body = json.loads(request.content)
        assert body["query"] == _sample_case().question
        assert body["year"] == 2025
        return httpx.Response(
            200,
            json={
                "answer": "Margin was 45.62% [1]",
                "model": "custom-rag-v2",
                "citations": [{"id": "1", "page": 49, "year": 2025, "title": "10-K"}],
                "tools": [{"name": "search_docs", "input": {"q": "margin"}, "summary": "1 hit"}],
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        resp = call_adapter_api("https://rag.example.com", _sample_case(), cfg, client=client)

    assert resp.answer == "Margin was 45.62% [1]"
    assert resp.answer_model == "custom-rag-v2"
    assert resp.citations[0].page == 49
    assert resp.tools[0].name == "search_docs"
    assert resp.usage_estimated is True


def test_call_adapter_api_sse_project1() -> None:
    cfg = load_adapter_config(ADAPTERS_DIR / "project1.yaml")
    sse_body = (
        'event: status\ndata: {"message": "Searching..."}\n\n'
        "event: answer\n"
        'data: {"answer": "45.62% [1]", "answer_model": "openai/gpt-oss-120b", '
        '"citations": [{"id": "1", "page": 49, "year": 2025}], '
        '"tools": [{"name": "compute_margin", "input": {"company": "Microsoft"}}]}\n\n'
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/chat"
        return httpx.Response(200, text=sse_body, headers={"content-type": "text/event-stream"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        resp = call_adapter_api("https://agent.example.com", _sample_case(), cfg, client=client)

    assert resp.answer == "45.62% [1]"
    assert resp.citations[0].page == 49
    assert resp.tools[0].name == "compute_margin"
    assert resp.error is None


def test_project1_adapter_has_pacing_and_retry_defaults() -> None:
    cfg = load_adapter_config(ADAPTERS_DIR / "project1.yaml")
    assert cfg.retries >= 3
    assert cfg.delay_seconds > 0
    assert cfg.backoff_seconds > 0
    assert cfg.max_retry_delay_seconds >= cfg.backoff_seconds


def test_call_adapter_api_retries_429_with_retry_after_seconds() -> None:
    cfg = AdapterConfig(
        name="retry-test",
        protocol="json",
        endpoint="/ask",
        retries=2,
        backoff_seconds=1.5,
        max_retry_delay_seconds=10.0,
    )
    calls = 0
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(429, headers={"Retry-After": "5"}, text="rate limited")
        return httpx.Response(200, json={"answer": "45.62%"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        resp = call_adapter_api(
            "https://agent.example.com",
            _sample_case(),
            cfg,
            client=client,
            sleep_fn=sleeps.append,
        )

    assert calls == 2
    assert sleeps == [5.0]
    assert resp.error is None
    assert resp.answer == "45.62%"


def test_call_adapter_api_retries_429_with_http_date_retry_after() -> None:
    cfg = AdapterConfig(
        name="date-retry",
        protocol="json",
        endpoint="/ask",
        retries=1,
        max_retry_delay_seconds=30.0,
    )
    future_date = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=8), usegmt=True)
    calls = 0
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(429, headers={"Retry-After": future_date}, text="slow down")
        return httpx.Response(200, json={"answer": "ok"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        resp = call_adapter_api(
            "https://agent.example.com",
            _sample_case(),
            cfg,
            client=client,
            sleep_fn=sleeps.append,
        )

    assert calls == 2
    assert len(sleeps) == 1
    assert 0.0 < sleeps[0] <= 30.0
    assert resp.error is None


def test_call_adapter_api_retries_503_exponential_backoff_and_caps() -> None:
    cfg = AdapterConfig(
        name="backoff-test",
        protocol="json",
        endpoint="/ask",
        retries=3,
        backoff_seconds=2.0,
        max_retry_delay_seconds=3.0,
    )
    calls = 0
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls < 3:
            return httpx.Response(503, text="temporarily unavailable")
        return httpx.Response(200, json={"answer": "recovered"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        resp = call_adapter_api(
            "https://agent.example.com",
            _sample_case(),
            cfg,
            client=client,
            sleep_fn=sleeps.append,
        )

    assert calls == 3
    assert sleeps == [2.0, 3.0]
    assert resp.error is None
    assert resp.answer == "recovered"


def test_call_adapter_api_does_not_retry_404() -> None:
    cfg = AdapterConfig(name="no-retry-404", protocol="json", endpoint="/ask", retries=3)
    calls = 0
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(404, text="not found")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        resp = call_adapter_api(
            "https://agent.example.com",
            _sample_case(),
            cfg,
            client=client,
            sleep_fn=sleeps.append,
        )

    assert calls == 1
    assert sleeps == []
    assert resp.error is not None and "404" in resp.error


def test_call_adapter_api_fails_fast_when_retry_after_exceeds_max_delay() -> None:
    cfg = AdapterConfig(
        name="exhaust-429",
        protocol="json",
        endpoint="/ask",
        retries=3,
        backoff_seconds=1.0,
        max_retry_delay_seconds=5.0,
    )
    calls = 0
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(429, headers={"Retry-After": "840"}, text="Chat rate limit exceeded.")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        resp = call_adapter_api(
            "https://agent.example.com",
            _sample_case(),
            cfg,
            client=client,
            sleep_fn=sleeps.append,
        )

    assert calls == 1
    assert sleeps == []
    assert resp.error is not None
    assert "429" in resp.error
    assert "Retry-After: 840" in resp.error


def test_run_evaluation_paces_http_requests_with_delay_seconds(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)

    ds = tmp_path / "three.jsonl"
    cases = [
        EvalCase(id="q01", category="narrative", question="Q1"),
        EvalCase(id="q02", category="narrative", question="Q2"),
        EvalCase(id="q03", category="narrative", question="Q3"),
    ]
    ds.write_text("\n".join(c.model_dump_json() for c in cases) + "\n", encoding="utf-8")

    cfg_path = tmp_path / "adapter.yaml"
    cfg_path.write_text(
        "name: paced\nprotocol: json\nendpoint: /ask\ndelay_seconds: 1.5\n",
        encoding="utf-8",
    )
    sleeps: list[float] = []
    monkeypatch.setattr("evalgate.cli.time.sleep", sleeps.append)
    monkeypatch.setattr(
        "evalgate.cli.call_adapter_api",
        lambda *args, **kwargs: AgentResponse(answer="ok"),
    )

    run_evaluation(
        adapter="http",
        label="paced test",
        dataset_path=ds,
        gates_path=Path(__file__).resolve().parents[1] / "configs" / "gates.yaml",
        target_url="https://example.invalid",
        judge_provider="none",
        labels_path=tmp_path / "none.jsonl",
        adapter_config_path=cfg_path,
    )

    assert sleeps == [1.5, 1.5]
