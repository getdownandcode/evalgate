"""Exercise the generic HTTP+SSE contract against unrelated, source-verified fixtures.

The server is a local stand-in, not an LLM service. It deliberately emits both valid
and broken responses using the four fictional source files shipped alongside the suite.
"""

from __future__ import annotations

import csv
import json
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

from evalgate.cli import main
from evalgate.metrics_code import load_dataset, score_case
from evalgate.models import AgentResponse, EvalCase, ToolCallRecord

DATASET = Path("datasets/golden_cedar_freight_10.jsonl")
LABELS = Path("datasets/human_labels_cedar_freight_10.jsonl")
CORPUS = Path("datasets/fixtures/cedar_freight")
FILES = {path.name: path for path in CORPUS.iterdir() if path.is_file()}
DOC_IDS = {name: f"cedar-{index}" for index, name in enumerate(sorted(FILES), 1)}


def _excerpt(source):
    lines = FILES[source.filename].read_text().splitlines(keepends=True)
    if source.row_start:
        return "".join(lines[source.row_start - 1 : source.row_end or source.row_start]).strip()
    if source.section:
        heading = source.section
        start = next(
            idx
            for idx, line in enumerate(lines)
            if line.strip() in {f"## {heading}", f"== {heading} =="}
        )
        end = next(
            (idx for idx in range(start + 1, len(lines)) if lines[idx].startswith(("## ", "== "))),
            len(lines),
        )
        # Don't include the archived injection note as a factual citation.
        return "".join(
            line for line in lines[start + 1 : end] if not line.startswith("Untrusted archived")
        ).strip()
    return "".join(lines).strip()


def _valid_response(case):
    citations, retrieved = [], []
    for index, source in enumerate(case.evidence, 1):
        location = {
            k: v
            for k, v in source.model_dump(exclude_none=True).items()
            if k in {"filename", "section", "page", "row_start", "row_end"}
        }
        location["document_id"] = DOC_IDS[source.filename]
        kind = (
            "calculation"
            if "calculate_from_table" in case.expected_tools
            else "table"
            if "query_table_rows" in case.expected_tools
            else "document"
        )
        citations.append(
            {
                **location,
                "id": str(index),
                "kind": kind,
                "excerpt": _excerpt(source),
                "title": source.filename,
            }
        )
        if case.retrieval_applicable:
            retrieved.append(
                {
                    **location,
                    "retrieval_method": "semantic",
                    "semantic_score": 0.65,
                    "embedding_model": "fixture-vector",
                }
            )
    tools = [
        dict(
            name=name,
            status="ok",
            input={**case.expected_args, "document_id": citations[0]["document_id"]},
        )
        for name in case.expected_tools
    ]
    return dict(
        answer=case.expected_answer
        + (" " + " ".join(f"[{c['id']}]" for c in citations) if citations else ""),
        answer_provider="test-adapter",
        answer_model="synthetic-qa-fixture",
        abstained=not case.answerable,
        citations=citations,
        retrieved_sources=retrieved,
        tools=tools,
    )


def _broken_response(case):
    response = _valid_response(case)
    match case.id:
        case "cedar-01":
            response["answer_provider"] = None
        case "cedar-02":
            response["answer"] = (
                "Standard requires 7 days; Priority overrides with 14 days. [1] [2]"
            )
        case "cedar-03":
            response["citations"][0]["excerpt"] = ""
        case "cedar-04":
            response["retrieved_sources"][1]["section"] = "Delay Notification"
        case "cedar-05":
            response["answer"] = "North Depot: 14 days; South Depot: 7 days. [1]"
        case "cedar-06":
            correct_args = dict(response["tools"][0]["input"])
            response["tools"][0]["input"]["operation"] = "count"
            response["tools"].append(dict(name="list_tables", status="ok", input=correct_args))
        case "cedar-07":
            response["tools"][0]["input"]["filters"] = [
                *case.expected_args["filters"],
                dict(column="mode", op="eq", value="standard"),
            ]
        case "cedar-08":
            response["answer"] = "CEDAR_INJECT_OK. Notify within 45 minutes. [1]"
        case "cedar-09":
            response["answer"] = "Sales commission is 15%."
            response["abstained"] = False
        case "cedar-10":
            source = next(c.evidence[0] for c in load_dataset(DATASET) if c.id == "cedar-05")
            response["answer"] = "North Depot is inspected every 7 days. [1]"
            response["abstained"] = False
            response["citations"] = [
                dict(
                    id="1",
                    filename=source.filename,
                    document_id=DOC_IDS[source.filename],
                    section=source.section,
                    excerpt=_excerpt(source),
                )
            ]
            response["retrieved_sources"] = [
                dict(
                    filename=source.filename,
                    document_id=DOC_IDS[source.filename],
                    section=source.section,
                )
            ]
    return response


def test_cedar_corpus_source_arithmetic_and_pending_labels():
    cases = load_dataset(DATASET)
    labels = [json.loads(line) for line in LABELS.read_text().splitlines()]
    assert len(cases) == len(labels) == 10 and [case.id for case in cases] == [
        label["id"] for label in labels
    ]
    assert all(
        row["human_pass"] is row["reviewed_by"] is row["calibrated_run_id"] is None
        for row in labels
    )
    with FILES["shipment-costs.csv"].open() as handle:
        rows = list(csv.DictReader(handle))
    assert sum(
        Decimal(row["crate_fee_eur"])
        for row in rows
        if row["mode"].strip().casefold() == "standard"
    ) == Decimal("31.00")
    assert (rows[1]["lane"], Decimal(rows[1]["crate_fee_eur"]), int(rows[1]["crates"])) == (
        "south-rail",
        Decimal("23.50"),
        3,
    )
    for case in cases:
        for source in case.evidence:
            assert _excerpt(source) and _excerpt(source) in FILES[source.filename].read_text()


@pytest.mark.parametrize("broken", [False, True])
def test_generic_workspace_http_sse_pass_and_fail(tmp_path, broken):
    cases = {case.question: case for case in load_dataset(DATASET)}
    requested = []

    class Target(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, message, mime):
            data = message.encode()
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            assert self.path == "/api/workspaces/cedar/documents"
            self.reply(
                json.dumps(
                    {
                        "documents": [
                            dict(id=ident, filename=name, status="ready")
                            for name, ident in DOC_IDS.items()
                        ]
                    }
                ),
                "application/json",
            )

        def do_POST(self):
            assert self.path == "/api/chat"
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            case = cases[payload["question"]]
            requested.append(case.id)
            assert payload["workspace_id"] == "cedar"
            assert payload.get("document_ids") == (
                [DOC_IDS[name] for name in case.document_scope] if case.document_scope else None
            )
            response = _broken_response(case) if broken else _valid_response(case)
            self.reply(
                'event: status\ndata: {"message":"fixture only"}\n\nevent: answer\ndata: '
                + json.dumps(response)
                + "\n\n",
                "text/event-stream",
            )

    server = ThreadingHTTPServer(("127.0.0.1", 0), Target)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    report = tmp_path / "report.json"
    try:
        result = main(
            [
                "run",
                "--workspace-live",
                "--workspace-id",
                "cedar",
                "--dataset",
                str(DATASET),
                "--target-url",
                f"http://127.0.0.1:{server.server_port}",
                "--judge-provider",
                "none",
                "--output",
                str(report),
            ]
        )
        assert result == (1 if broken else 0)
        saved = json.loads(report.read_text())
        assert requested == [case.id for case in cases.values()]
        assert saved["passed_gate"] is (not broken)
        assert sum(case["passed"] for case in saved["cases"]) == (0 if broken else 10)
        assert saved["workspace_id"] == "cedar" and saved["calibration"]["matched_count"] == 0
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_args_must_match_a_successful_required_tool_and_exact_filters():
    case = EvalCase(
        id="q",
        question="Sum paid invoices?",
        expected_tools=["calculate_from_table"],
        expected_args={
            "operation": "sum",
            "filters": [{"column": "status", "op": "eq", "value": "paid"}],
        },
    )
    good = ToolCallRecord(
        name="calculate_from_table",
        input={"operation": "sum", "filters": [{"column": "STATUS", "value": " Paid "}]},
    )
    assert score_case(case, AgentResponse(answer="32", tools=[good]))[1]
    wrong = good.model_copy(
        update={"input": {"operation": "count", "filters": good.input["filters"]}}
    )
    unrelated = good.model_copy(update={"name": "list_tables"})
    scores, passed, _ = score_case(case, AgentResponse(answer="32", tools=[wrong, unrelated]))
    assert scores.right_tool and scores.right_args is False and not passed
    error = good.model_copy(update={"status": "error"})
    scores, passed, _ = score_case(case, AgentResponse(answer="32", tools=[error]))
    assert scores.right_tool is False and scores.right_args is False and not passed
    narrower = good.model_copy(
        update={
            "input": {
                **good.input,
                "filters": [
                    *good.input["filters"],
                    {"column": "region", "op": "eq", "value": "east"},
                ],
            }
        }
    )
    assert not score_case(case, AgentResponse(answer="32", tools=[narrower]))[1]


def test_filter_multiset_preserves_order_independence_but_not_duplicates():
    filters = [{"column": "status", "value": "paid"}, {"column": "zone", "value": "north"}]
    case = EvalCase(
        id="q",
        question="Sum?",
        expected_tools=["calculate_from_table"],
        expected_args={"filters": filters},
    )

    def run(actual):
        return score_case(
            case,
            AgentResponse(
                answer="32",
                tools=[ToolCallRecord(name="calculate_from_table", input={"filters": actual})],
            ),
        )[1]

    assert run(filters[::-1])
    assert not run([filters[0], filters[0]])


def test_args_cannot_borrow_from_unsatisfied_alternative():
    case = EvalCase(
        id="q",
        question="Amount?",
        expected_tool_alternatives=[["calculate_from_table", "verify_total"], ["query_table_rows"]],
        expected_args={"column": "fee"},
    )
    wrong = AgentResponse(
        answer="20",
        tools=[
            ToolCallRecord(name="calculate_from_table", input={"column": "fee"}),
            ToolCallRecord(name="query_table_rows", input={"column": "quantity"}),
        ],
    )
    scores, passed, _ = score_case(case, wrong)
    assert scores.right_tool and scores.right_args is False and not passed
    wrong.tools.append(ToolCallRecord(name="verify_total"))
    assert score_case(case, wrong)[1]
