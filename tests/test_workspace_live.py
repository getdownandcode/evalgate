"""Fixture HTTP targets exercise the real CLI and adapter; no provider quota is used."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import httpx
import pytest

from evalgate.cli import main
from evalgate.models import AgentResponse, CitationRecord, EvalCase
from evalgate.workspace_checks import score_live_contract


@pytest.mark.parametrize(
    "workspace,filename,question,claim,provider,model",
    [
        ("freight", "rail.txt", "What is one crate's cost?", "18 euros", "gemini", "gemini-test"),
        (
            "garden",
            "orchard.pdf",
            "When does the pear harvest start?",
            "October",
            "groq",
            "fallback-test",
        ),
    ],
)
def test_independent_corpora_through_http(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    workspace: str,
    filename: str,
    question: str,
    claim: str,
    provider: str,
    model: str,
) -> None:
    for name in (
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "NO_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
        "no_proxy",
    ):
        monkeypatch.delenv(name, raising=False)
    calls: list[str] = []

    class Target(BaseHTTPRequestHandler):
        def log_message(self, *_: object) -> None:
            pass

        def reply(self, body: str, mime: str) -> None:
            data = body.encode()
            self.send_response(200)
            self.send_header("Content-type", mime)
            self.send_header("Content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            calls.append(self.path)
            assert self.path == f"/api/workspaces/{workspace}/documents"
            self.reply(
                json.dumps(
                    {"documents": [{"id": "source-1", "filename": filename, "status": "ready"}]}
                ),
                "application/json",
            )

        def do_POST(self) -> None:
            calls.append(self.path)
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert payload["question"] == question
            assert payload["workspace_id"] == workspace
            source = dict(document_id="source-1", filename=filename, page=1)
            result = dict(
                answer=f"{claim} [1]",
                answer_provider=provider,
                answer_model=model,
                citations=[dict(id="1", excerpt=claim, **source)],
                retrieved_sources=[
                    dict(
                        **source,
                        retrieval_method="hybrid",
                        embedding_model="fixture-vector",
                        semantic_score=0.5,
                    )
                ],
            )
            self.reply(f"event: answer\ndata: {json.dumps(result)}\n\n", "text/event-stream")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Target)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        dataset = tmp_path / "questions.jsonl"
        dataset.write_text(
            json.dumps(
                dict(
                    id="q1",
                    question=question,
                    expected_answer=claim,
                    expected_sources=[dict(filename=filename, page=1)],
                    require_semantic=True,
                )
            )
        )
        output = tmp_path / "report.json"
        assert (
            main(
                [
                    "run",
                    "--workspace-live",
                    "--workspace-id",
                    workspace,
                    "--dataset",
                    str(dataset),
                    "--target-url",
                    f"http://127.0.0.1:{server.server_port}",
                    "--output",
                    str(output),
                ]
            )
            == 0
        )
        saved = json.loads(output.read_text())
        assert saved["workspace_live_contract"]
        row = saved["cases"][0]
        assert row["passed"] and row["grading_scope"] == "contract + supplied labels"
        assert (row["answer_provider"], row["answer_model"]) == (provider, model)
        assert row["scores"]["recall_at_5"] == 1
        assert calls == [f"/api/workspaces/{workspace}/documents", "/api/chat"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def answer() -> AgentResponse:
    return AgentResponse(
        answer="18 euros [1]",
        answer_provider="gemini",
        answer_model="test",
        citations=[CitationRecord(id=1, document_id="d", filename="rail", excerpt="18 euros")],
        retrieved_pages=[
            {
                "retrieval_method": "semantic",
                "semantic_score": 0.5,
                "embedding_model": "test",
                "document_id": "d",
                "filename": "rail",
            }
        ],
        retrieval_observed=True,
    )


@pytest.mark.parametrize(
    "field,value,expected",
    [
        ("answer_provider", None, "provider/model"),
        ("answer_model", "extractive", "provider/model"),
        ("retrieval_observed", False, "ranked retrieval list"),
        ("answer", "18 euros [2]", "missing record"),
        ("answer", "18 euros", "inline evidence citation"),
        ("retrieved_pages", [{"retrieval_method": "lexical"}], "embedding-backed"),
        (
            "retrieved_pages",
            [
                {
                    "retrieval_method": "semantic",
                    "embedding_model": "x",
                    "semantic_score": float("nan"),
                }
            ],
            "embedding-backed",
        ),
    ],
)
def test_rejects_corrupt_or_static_metadata(field: str, value: object, expected: str) -> None:
    response = answer().model_copy(update={field: value})
    case = EvalCase(id="q", question="Expense?", require_semantic=True)
    errors = score_live_contract(case, response, {"rail": "d"}, abstained=False)
    assert any(expected in message for message in errors)


def test_cross_document_citation_and_per_corpus_answer_failures() -> None:
    case = EvalCase(id="q", question="What price?", expected_answer="180 euros")
    response = answer()
    response.citations.append(CitationRecord(id=1, filename="other", document_id="d", excerpt=""))
    failures = score_live_contract(
        case, response, {"rail": "d", "other": "different-id"}, abstained=False
    )
    assert all(
        any(kind in error for error in failures)
        for kind in [
            "Duplicate citation",
            "does not resolve",
            "no evidence excerpt",
            "expected answer phrase",
        ]
    )


def test_abstention_still_requires_an_actual_provider() -> None:
    case = EvalCase(id="q", question="What is the address?", answerable=False)
    response = AgentResponse(answer="Not in the documents.", retrieval_observed=True)
    assert "provider/model" in score_live_contract(case, response, {}, abstained=True)[0]
    response.answer_model = "test"
    response.answer_provider = "groq"
    assert not score_live_contract(case, response, {}, abstained=True)


def test_live_mode_requires_explicit_corpus() -> None:
    assert main(["run", "--workspace-live"]) == 2


def test_semantic_hit_must_be_the_labeled_evidence() -> None:
    from evalgate.models import EvidenceSpec

    case = EvalCase(
        id="q",
        question="Cost?",
        require_semantic=True,
        evidence=[EvidenceSpec(filename="correct.pdf", page=2)],
    )
    response = answer()
    response.retrieved_pages[0].update(filename="distractor.pdf", page=2, document_id="distractor")
    response.retrieved_pages.append(
        {
            "filename": "correct.pdf",
            "document_id": "right",
            "page": 2,
            "retrieval_method": "lexical",
        }
    )
    response.retrieved_pages.append({"filename": "rail", "document_id": "d"})
    inventory = {"rail": "d", "correct.pdf": "right", "distractor.pdf": "distractor"}
    assert any(
        "embedding-backed" in err
        for err in score_live_contract(case, response, inventory, abstained=False)
    )
    response.retrieved_pages[0].update(filename="correct.pdf", document_id="right")
    assert not score_live_contract(case, response, inventory, abstained=False)


def test_abstention_fails_if_retrieval_escapes_workspace():
    case = EvalCase(id="q", question="Missing?", answerable=False)
    response = AgentResponse(
        answer="Not in the documents.",
        answer_model="test",
        answer_provider="groq",
        retrieval_observed=True,
        retrieved_pages=[{"filename": "other.pdf", "document_id": "other"}],
    )
    assert any(
        "Ranked evidence" in err
        for err in score_live_contract(case, response, {"rail": "d"}, abstained=True)
    )


def test_inline_question_abstention_ungraded(tmp_path, monkeypatch) -> None:
    import evalgate.cli as cli

    monkeypatch.setattr(cli, "resolve_inventory", lambda *a, **k: {"notes": "id"})
    monkeypatch.setattr(
        cli,
        "call_adapter_api",
        lambda *a, **k: AgentResponse(
            answer="Not in the documents.",
            answer_model="gpt-test",
            answer_provider="groq",
            retrieval_observed=True,
        ),
    )
    out = tmp_path / "run.json"
    assert (
        main(
            [
                "run",
                "--workspace-live",
                "--workspace-id",
                "stockroom",
                "--question",
                "Who owns this?",
                "--output",
                str(out),
            ]
        )
        == 0
    )
    report = json.loads(out.read_text())
    case = report["cases"][0]
    assert case["grading_scope"] == "contract only"
    assert case["scores"]["abstention_correct"] is None
    assert report["metrics"]["fact_accuracy"] is None
    assert report["workspace_id"] == "stockroom"


def test_error_is_not_a_successful_abstention(tmp_path, monkeypatch) -> None:
    import evalgate.cli as cli

    monkeypatch.setattr(cli, "resolve_inventory", lambda *a, **k: {})
    monkeypatch.setattr(
        cli,
        "call_adapter_api",
        lambda *a, **k: AgentResponse(answer="", error="All providers unavailable"),
    )
    out = tmp_path / "run.json"
    assert (
        main(
            [
                "run",
                "--workspace-live",
                "--workspace-id",
                "stockroom",
                "--question",
                "Who owns this?",
                "--output",
                str(out),
            ]
        )
        == 1
    )
    report = json.loads(out.read_text())
    assert not report["cases"][0]["passed"] and report["metrics"]["response_success_rate"] == 0


def test_explicit_structured_abstention_is_used_over_phrase_match() -> None:
    from evalgate.metrics_code import score_case

    response = AgentResponse(answer="This calls for another source.", declared_abstention=True)
    case = EvalCase(id="q", question="Unknown?", answerable=False)
    scores, passed, _ = score_case(case, response)
    assert passed and scores.abstained and scores.abstention_correct


def public_sample_report():
    from evalgate.metrics_code import load_dataset
    from evalgate.models import CaseRunResult, EvalRunReport, MetricSummary
    from evalgate.public_sample import (
        PUBLIC_ADAPTER_DIGEST,
        PUBLIC_TARGET,
        SAMPLE_DATASET,
        dataset_digest,
    )

    cases = load_dataset(SAMPLE_DATASET)
    return EvalRunReport(
        run_id="20261230-000001-a1b2c3",
        label="custom label",
        adapter="live_http",
        target_url=PUBLIC_TARGET,
        workspace_live_contract=True,
        workspace_id="sample",
        dataset_digest=dataset_digest(cases),
        adapter_config_digest=PUBLIC_ADAPTER_DIGEST,
        dataset_name=SAMPLE_DATASET.name,
        total_cases=len(cases),
        metrics=MetricSummary(),
        gate_results=[],
        cases=[
            CaseRunResult(case_id=c.id, category=c.category, question=c.question) for c in cases
        ],
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("workspace_id", "our-private-upload"),
        ("target_url", "https://another.invalid"),
        ("dataset_digest", "different"),
        ("adapter_config_digest", "spoofed"),
        ("workspace_live_contract", False),
        ("run_id", "../elsewhere"),
    ],
)
def test_rejects_private_or_noncanonical_dashboard_report(tmp_path, field, value):
    from evalgate.public_sample import stage_public_sample

    with pytest.raises(ValueError, match="Only the exact bundled"):
        stage_public_sample(public_sample_report().model_copy(update={field: value}), tmp_path)
    assert not list(tmp_path.iterdir())


def test_stage_preserves_history_and_is_idempotent(tmp_path):
    from evalgate.public_sample import stage_public_sample

    (tmp_path / "runs.json").write_text('[{"run_id":"yesterday","file":"./data/older.json"}]')
    (tmp_path / "older.json").write_text("unchanged")
    report = public_sample_report()
    stage_public_sample(report, tmp_path)
    stage_public_sample(report, tmp_path)
    entries = json.loads((tmp_path / "runs.json").read_text())
    assert [i["run_id"] for i in entries] == [report.run_id, "yesterday"]
    assert "custom label" not in (tmp_path / "latest.json").read_text()
    assert (tmp_path / "older.json").read_text() == "unchanged"


def test_arbitrary_workspace_cannot_write_directly_to_public_assets():
    assert (
        main(
            [
                "run",
                "--workspace-live",
                "--workspace-id",
                "private",
                "--question",
                "Anything?",
                "--output",
                "web/public/data/unapproved.json",
            ]
        )
        == 2
    )


def test_adapter_coercion_cannot_hide_malformed_live_response() -> None:
    from evalgate.adapters import ResponseMap, _extract_response

    case = EvalCase(id="q", question="What?")
    malformed = {
        "answer": {"note": "18 euros [1]"},
        "answer_model": 3,
        "answer_provider": "test",
        "abstained": "false",
        "citations": [None],
        "retrieved_pages": [123],
    }
    parsed = _extract_response(case, malformed, ResponseMap(), latency_ms=1, pricing=None)
    errors = score_live_contract(case, parsed, {}, abstained=False)
    assert len(parsed.protocol_errors) == 5
    assert set(parsed.protocol_errors).issubset(errors)


def test_public_config_cannot_point_at_private_absolute_endpoint(tmp_path, monkeypatch):
    import evalgate.cli as cli
    from evalgate.public_sample import PUBLIC_TARGET, SAMPLE_DATASET

    source = Path("configs/adapters/workspace.yaml").read_text()
    spoof = tmp_path / "spoof.yaml"
    spoof.write_text(
        source.replace("endpoint: /api/chat", "endpoint: https://private.invalid/api/chat")
    )
    monkeypatch.setattr(
        cli,
        "resolve_inventory",
        lambda *a, **k: pytest.fail("private endpoint must be rejected before I/O"),
    )
    assert (
        main(
            [
                "run",
                "--workspace-live",
                "--workspace-id",
                "sample",
                "--dataset",
                str(SAMPLE_DATASET),
                "--target-url",
                PUBLIC_TARGET,
                "--adapter-config",
                str(spoof),
            ]
        )
        == 2
    )


def test_unexpected_document_never_stages_even_with_correct_digest(tmp_path):
    from evalgate.public_sample import stage_public_sample

    report = public_sample_report()
    report.cases[0].citations = [
        CitationRecord(id=1, document_id="private", filename="private.pdf", excerpt="private note")
    ]
    with pytest.raises(ValueError, match="unexpected citation"):
        stage_public_sample(report, tmp_path)
    assert not list(tmp_path.iterdir())


def test_staging_drops_all_raw_trace_and_tool_diagnostics(tmp_path):
    from evalgate.models import ToolCallRecord
    from evalgate.public_sample import stage_public_sample

    report = public_sample_report()
    row = report.cases[0]
    row.langfuse_trace_url = "https://private.invalid/trace"
    row.error = "private detail"
    row.tools = [ToolCallRecord(name="search", input={"private": "note"}, summary="private note")]
    row.scores.judge_reason = "private note"
    row.failure_reasons = ["private detail"]
    stage_public_sample(report, tmp_path)
    assert "private" not in (tmp_path / "latest.json").read_text()


@pytest.mark.parametrize(
    "tool,kind", [("calculate_from_table", "calculation"), ("query_table_rows", "table")]
)
def test_no_ranked_matching_document_fails_except_structured_table_tool(tool, kind):
    from evalgate.models import ToolCallRecord

    response = answer().model_copy(update={"retrieved_pages": []})
    case = EvalCase(id="q", question="Price?")
    assert any(
        "matching ranked document" in err
        for err in score_live_contract(case, response, {"rail": "d"}, abstained=False)
    )
    response.citations[0].kind = kind
    response.tools = [ToolCallRecord(name=tool, input={"document_id": "d"}, status="ok")]
    assert not score_live_contract(case, response, {"rail": "d"}, abstained=False)
    response.tools[0].input["document_id"] = "wrong-id"
    assert score_live_contract(case, response, {"rail": "d"}, abstained=False)
    response.tools[0].input["document_id"] = "d"
    response.tools[0].status = "error"
    assert score_live_contract(case, response, {"rail": "d"}, abstained=False)


def test_production_revision_must_match_exact_served_sha(monkeypatch):
    from evalgate.public_sample import PUBLIC_TARGET, verify_target_revision

    sha = "a" * 40
    seen = []

    def serve(url, **kwargs):
        seen.append(url)
        return httpx.Response(
            200, request=httpx.Request("GET", url), json={"deployment_revision": sha}
        )

    monkeypatch.setattr(httpx, "get", serve)
    verify_target_revision(sha, timeout=10)
    assert seen == [PUBLIC_TARGET + "/api/config"]
    with pytest.raises(ValueError, match="differs"):
        verify_target_revision("b" * 40, timeout=10)
    with pytest.raises(ValueError, match="40-character"):
        verify_target_revision("short", timeout=10)


def test_staged_public_release_label_preserves_validated_revision(tmp_path):
    from evalgate.public_sample import stage_public_sample

    report = public_sample_report()
    report.target_revision = "a" * 40
    stage_public_sample(report, tmp_path)
    staged = json.loads((tmp_path / "latest.json").read_text())
    assert staged["target_revision"] == "a" * 40
    assert staged["label"].endswith("RAG aaaaaaaa")
