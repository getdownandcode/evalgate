"""Regression probes for false passes; all evidence is fictional and local."""

from pathlib import Path

import pytest

from evalgate.calibrate import compute_calibration, load_human_labels_with_run_id
from evalgate.gate import GateRule, evaluate_gates, load_gate_config
from evalgate.metrics_code import load_dataset, score_case, source_matches
from evalgate.metrics_judge import JudgeConfig, parse_judge_json, score_with_judge
from evalgate.models import (
    AgentResponse,
    CaseRunResult,
    CaseScores,
    CitationRecord,
    EvalCase,
    EvidenceSpec,
    MetricSummary,
)
from evalgate.workspace_checks import score_live_contract


@pytest.mark.parametrize(
    "bad_rule",
    [
        '{"facts":[{"pattern":"["}]}',
        '{"facts":[{"pattern":""}]}',
        '{"forbidden_patterns":["("]}',
        '{"forbidden_patterns":[" "]}',
    ],
)
def test_invalid_label_regex_refuses_dataset(tmp_path: Path, bad_rule: str):
    from json import dumps, loads

    path = tmp_path / "invalid.jsonl"
    path.write_text(dumps({"id": "q", "question": "Rate?", **loads(bad_rule)}))
    with pytest.raises(ValueError, match="Invalid eval case"):
        load_dataset(path)


def test_declared_empty_ranked_results_never_turn_citations_into_retrieval():
    case = EvalCase(
        id="q",
        question="Amount?",
        company="Test Co",
        evidence=[{"company": "Test Co", "year": 2025, "pages": [7]}],
    )
    response = AgentResponse(
        answer="100 [1]",
        retrieval_observed=True,
        citations=[CitationRecord(id=1, company="Test Co", year=2025, page=7)],
    )
    scores, passed, reasons = score_case(case, response)
    assert scores.citation_accuracy == 1
    assert scores.recall_at_5 == 0
    assert scores.retrieval_source == "retrieved_pages"
    assert not passed and any("Recall@5" in reason for reason in reasons)


@pytest.mark.parametrize(
    "bad_hit",
    [
        {"company": "Test Co", "page": 7},  # omitted requested year
        {"year": 2025, "page": 7},  # omitted requested company
        {"company": "Test Co", "year": 2025, "page": 7.8},
        {"company": "Test Co", "year": 2025, "page": "7.8"},
        {"company": "Test Co", "year": 2025, "page": float("nan")},
        {"company": "Test Co", "year": 2025, "page": "Infinity"},
    ],
)
def test_missing_or_invalid_ranked_page_identity_not_a_match(bad_hit):
    case = EvalCase(
        id="q",
        question="Amount?",
        company="Test Co",
        evidence=[{"company": "Test Co", "year": 2025, "pages": [7]}],
    )
    response = AgentResponse(
        answer="100 [1]",
        retrieved_pages=[bad_hit],
        citations=[CitationRecord(id=1, year=2025, page=7)],
    )
    scores, passed, _ = score_case(case, response)
    assert scores.recall_at_5 == 0
    assert scores.citation_accuracy == 0  # no claimed company on citation
    assert not passed


def test_fractional_and_nonfinite_workspace_pages_do_not_match():
    expected = EvidenceSpec(filename="test.pdf", page=7)
    for page in [7.5, "7.5", float("inf"), "NaN", True]:
        assert not source_matches(expected, {"filename": "test.pdf", "page": page})
    assert source_matches(expected, {"filename": "test.pdf", "page": "7"})


@pytest.mark.parametrize(
    ("section", "matches"),
    [
        ("Handbook > 2. Standard > 2.1 Limits", True),
        ("standard>LIMITS", True),
        ("Handbook > Premium > Limits", False),
        ("Limits", False),
        ("Standard > Limits > Details", False),
        (None, False),
    ],
)
def test_qualified_heading_does_not_match_another_section_with_the_same_leaf(section, matches):
    expected = EvidenceSpec(filename="plans.md", section="Standard > Limits")
    assert source_matches(expected, {"filename": "plans.md", "section": section}) is matches
    if isinstance(section, str) and section.casefold().endswith("limits"):
        # A historical leaf-only label still accepts a qualified citation.
        leaf = EvidenceSpec(filename="plans.md", section="Limits")
        assert source_matches(leaf, {"filename": "plans.md", "section": section})


def test_wrong_hierarchy_cannot_satisfy_source_or_live_retrieval_proof():
    case = EvalCase(
        id="q",
        question="What is the Standard limit?",
        evidence=[{"filename": "plans.md", "section": "Standard > Limits"}],
    )
    response = AgentResponse(
        answer="10 seats [1]",
        answer_model="real-model",
        answer_provider="groq",
        retrieval_observed=True,
        citations=[
            CitationRecord(
                id=1,
                filename="plans.md",
                document_id="d",
                section="Standard > Limits",
                excerpt="10 seats",
            )
        ],
        retrieved_pages=[
            {"filename": "plans.md", "document_id": "d", "section": "Premium > Limits"}
        ],
    )
    scores, _, _ = score_case(case, response)
    assert scores.recall_at_5 == 0
    wrong_citation = response.model_copy(
        update={
            "citations": [response.citations[0].model_copy(update={"section": "Premium > Limits"})]
        }
    )
    scores, passed, _ = score_case(case, wrong_citation)
    assert not passed and scores.citation_accuracy == 0
    failures = score_live_contract(case, response, {"plans.md": "d"}, abstained=False)
    assert any("matching ranked" in reason for reason in failures)
    response.retrieved_pages[0]["section"] = "Handbook > Standard > Limits"
    assert not score_live_contract(case, response, {"plans.md": "d"}, abstained=False)


def test_citation_must_be_backed_by_actual_retrieved_location():
    case = EvalCase(id="q", question="Rate?")
    response = AgentResponse(
        answer="18 euros [1]",
        answer_provider="gemini",
        answer_model="real-model",
        retrieval_observed=True,
        citations=[
            CitationRecord(id=1, filename="test.pdf", document_id="d", page=7, excerpt="18 euros")
        ],
        retrieved_pages=[{"filename": "test.pdf", "document_id": "d", "page": 2}],
    )
    assert any(
        "matching ranked" in reason
        for reason in score_live_contract(case, response, {"test.pdf": "d"}, abstained=False)
    )
    response.retrieved_pages[0]["page"] = 7
    assert not score_live_contract(case, response, {"test.pdf": "d"}, abstained=False)
    response.declared_abstention = True
    assert any(
        "abstention" in reason
        for reason in score_live_contract(case, response, {"test.pdf": "d"}, abstained=True)
    )


@pytest.mark.parametrize("value", [None, float("nan"), float("inf")])
def test_required_unavailable_or_nonfinite_metric_blocks(value):
    rule = GateRule(metric="fact_accuracy", label="Accuracy", threshold=0.8)
    rows, passed = evaluate_gates(MetricSummary(fact_accuracy=value), None, {rule.metric: rule})
    assert not passed and rows[0].status == "FAIL"


def test_deliberate_no_judge_skip_requires_explicit_policy():
    rule = GateRule(metric="correctness", label="Correctness", threshold=0.8)
    config = {rule.metric: rule}
    rows, passed = evaluate_gates(
        MetricSummary(), None, config, skip_missing_metrics={"correctness"}
    )
    assert passed and rows[0].status == "SKIP"
    rows, passed = evaluate_gates(
        MetricSummary(correctness=float("nan")), None, config, skip_missing_metrics={"correctness"}
    )
    assert not passed and rows[0].status == "FAIL"
    assert not evaluate_gates(MetricSummary(), None, {})[1]


@pytest.mark.parametrize(
    "raw",
    [
        "gates: {}",
        "gates: {fact_acuracy: {threshold: 0.9}}",  # typo
        "gates: {fact_accuracy: {threshold: .nan}}",
        "gates: {fact_accuracy: {threshold: 0.9, mode: typo}}",
        "gates: {fact_accuracy: {threshold: 0.9, max_drop: -0.1}}",
    ],
)
def test_malformed_gate_profiles_refused(tmp_path, raw):
    path = tmp_path / "gates.yaml"
    path.write_text(raw)
    with pytest.raises(ValueError):
        load_gate_config(path)


@pytest.mark.parametrize(
    "raw",
    [
        '{"correctness":1.2,"faithfulness":0.8}',
        '{"correctness":0.9,"faithfulness":0.8,"citation_support":NaN}',
        '{"correctness":0.9,"faithfulness":0.8,"pass":"yes"}',
    ],
)
def test_malformed_judge_data_not_fixed_into_perfect_result(raw):
    assert parse_judge_json(raw) is None


def test_missing_verdict_is_not_fabricated_for_calibration():
    import httpx

    def handler(request):
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"correctness":0.9,"faithfulness":0.9}'}}],
                "model": "fixture-judge",
            },
        )

    case = EvalCase(id="q", question="Price?", expected_answer="18 euros")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        scores = score_with_judge(
            case,
            AgentResponse(answer="18 euros"),
            CaseScores(),
            JudgeConfig(
                provider="groq",
                model="fixture",
                api_key="fixture",
                api_base="https://fixture.invalid",
            ),
            client,
        )
    assert scores.judge_correctness == 0.9
    assert scores.judge_pass is None and scores.judge_citation_support is None


def test_unbound_or_duplicated_historical_labels_refused(tmp_path):
    path = tmp_path / "labels.jsonl"
    path.write_text('{"id":"q","human_pass":true}\n')
    with pytest.raises(ValueError, match="bound"):
        load_human_labels_with_run_id(path)
    row = '{"id":"q","human_pass":true,"calibrated_run_id":"run-a"}\n'
    path.write_text(row + row)
    with pytest.raises(ValueError, match="Duplicate"):
        load_human_labels_with_run_id(path)
    result = compute_calibration(
        [CaseRunResult(case_id="q", category="test", scores=CaseScores(judge_pass=True))],
        {"q": True},
        True,
        run_id="run-a",
    )
    assert result.status == "needs_relabel" and result.agreement_rate is None


def test_table_citation_location_can_narrow_a_ranked_row_range():
    response = AgentResponse(
        answer="18 euros [1]",
        answer_provider="gemini",
        answer_model="model",
        retrieval_observed=True,
        citations=[
            CitationRecord(
                id=1,
                filename="table.csv",
                document_id="d",
                row_start=3,
                row_end=4,
                excerpt="18 euros",
            )
        ],
        retrieved_pages=[
            {"filename": "table.csv", "document_id": "d", "row_start": 2, "row_end": 8}
        ],
    )
    case = EvalCase(id="q", question="Amount?")
    assert not score_live_contract(case, response, {"table.csv": "d"}, abstained=False)
    response.citations[0].row_end = 9
    assert score_live_contract(case, response, {"table.csv": "d"}, abstained=False)


def test_huge_semantic_score_is_invalid_without_crashing_evaluator():
    response = AgentResponse(
        answer="18 euros [1]",
        answer_provider="gemini",
        answer_model="model",
        retrieval_observed=True,
        citations=[CitationRecord(id=1, filename="table.csv", document_id="d", excerpt="18 euros")],
        retrieved_pages=[
            {
                "filename": "table.csv",
                "document_id": "d",
                "retrieval_method": "semantic",
                "embedding_model": "test",
                "semantic_score": 10**500,
            }
        ],
    )
    case = EvalCase(id="q", question="Amount?", require_semantic=True)
    assert any(
        "embedding-backed" in reason
        for reason in score_live_contract(case, response, {"table.csv": "d"}, abstained=False)
    )
