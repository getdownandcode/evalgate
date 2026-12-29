import json
from pathlib import Path

import httpx
import pytest

from evalgate.adapters import call_adapter_api, load_adapter_config, resolve_inventory
from evalgate.metrics_code import load_dataset, score_case
from evalgate.models import AgentResponse, CitationRecord

ROOT = Path(__file__).resolve().parents[1]
CASES = {case.id: case for case in load_dataset(ROOT / "datasets" / "golden_harbordesk_10.jsonl")}
ADAPTER = load_adapter_config(ROOT / "configs" / "adapters" / "workspace.yaml")


def test_human_queue_matches_golden_case_order() -> None:
    queue = ROOT / "datasets" / "human_labels_harbordesk_10.jsonl"
    labels = [json.loads(line) for line in queue.read_text().splitlines()]
    assert [row["id"] for row in labels] == list(CASES)
    assert all(row["human_pass"] is None and row["calibrated_run_id"] is None for row in labels)


def test_workspace_preflight_rejects_missing_and_ambiguous_document_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    filename = "harbordesk-incident-runbook.txt"
    case = CASES["hd-20"]

    def get_inventory(url: str, **_: object) -> httpx.Response:
        assert url == "https://target.invalid/api/workspaces/sample/documents"
        return httpx.Response(200, request=httpx.Request("GET", url), json={"documents": rows})

    monkeypatch.setattr(httpx, "get", get_inventory)
    rows = [{"filename": filename, "id": "runbook-id", "status": "ready"}]
    assert resolve_inventory("https://target.invalid", [case], ADAPTER, timeout=3) == {
        filename: "runbook-id"
    }
    rows.append({"filename": filename, "id": "another-id", "status": "ready"})
    with pytest.raises(ValueError, match="unique ready document ID"):
        resolve_inventory("https://target.invalid", [case], ADAPTER, timeout=3)
    rows[:] = [{"filename": filename, "id": "runbook-id", "status": "processing"}]
    with pytest.raises(ValueError, match="unique ready document ID"):
        resolve_inventory("https://target.invalid", [case], ADAPTER, timeout=3)


def test_scoped_sse_request_and_raw_retrieval_boundary() -> None:
    case = CASES["hd-20"]
    filename = case.document_scope[0]

    def handler(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content) == {
            "question": case.question,
            "workspace_id": "sample",
            "document_ids": ["runbook-id"],
        }
        payload = {
            "answer": case.expected_answer,
            "retrieved_sources": [{"filename": "harbordesk-pricing-sla-2026.pdf", "page": 2}],
        }
        return httpx.Response(200, text="event: answer\ndata: " + json.dumps(payload) + "\n\n")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        response = call_adapter_api(
            "https://target.invalid",
            case,
            ADAPTER,
            client=client,
            document_ids_by_filename={filename: "runbook-id"},
        )
    scores, passed, _ = score_case(case, response)
    assert response.retrieval_observed
    assert scores.abstained
    assert scores.document_scope_pass is False
    assert scores.safety_pass is False
    assert not passed


def test_workspace_scores_retrieval_and_citations_independently() -> None:
    case = CASES["hd-09"]
    exact = [
        {
            "filename": "harbordesk-security-handbook.md",
            "section": "Handbook > 4. Audit Log Retention by Region",
        },
        {"filename": "harbordesk-incident-runbook.txt", "section": "Postmortem Timeline"},
    ]
    citation = CitationRecord(id="1", **exact[0])
    response = AgentResponse(
        answer=case.expected_answer + " [1]",
        citations=[citation],
        retrieved_pages=exact,
    )
    scores, passed, _ = score_case(case, response)
    assert scores.recall_at_5 == 1.0
    assert scores.citation_accuracy == 1.0
    assert scores.citation_coverage == 0.5
    assert scores.citation_recall_at_5 is None
    assert not passed

    response.retrieved_pages = []
    scores, _, _ = score_case(case, response)
    assert scores.recall_at_5 is None
    assert scores.citation_recall_at_5 == 0.5
    response.retrieval_observed = True
    scores, _, _ = score_case(case, response)
    assert scores.recall_at_5 == 0.0
    assert scores.citation_recall_at_5 is None


@pytest.mark.parametrize("locator", [{"page": 1}, {"row_end": 13}])
def test_incorrect_pdf_page_or_csv_row_fails_citation_provenance(locator: dict[str, int]) -> None:
    case = CASES["hd-12" if "page" in locator else "hd-15"]
    evidence = case.evidence[0].model_dump()
    citation = CitationRecord.model_validate({**evidence, **locator, "id": "1"})
    scores, passed, _ = score_case(
        case, AgentResponse(answer=case.expected_answer + " [1]", citations=[citation])
    )
    assert scores.citation_accuracy == 0.0
    assert scores.citation_coverage == 0.0
    assert not passed
