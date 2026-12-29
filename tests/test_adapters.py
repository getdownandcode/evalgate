"""Unit tests for EvalGate's pluggable YAML HTTP/SSE adapter system."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from evalgate.adapters import (
    call_adapter_api,
    expand_env_vars,
    get_by_path,
    load_adapter_config,
    render_template,
)
from evalgate.models import EvalCase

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
