"""Regression for two proven source-aligned rubric false negatives.

Fixture responses use captured public answer text with known-valid synthetic
evidence/trace data. This is not a rerun, rescore, or live-model claim.
"""

import json
from pathlib import Path

import pytest

from evalgate.cli import _dataset_defaults
from evalgate.client import run_mock_good
from evalgate.metrics_code import load_dataset, score_case
from evalgate.public_sample import FULL_V2_DATASET, FULL_V3_DATASET, canonical_suite, dataset_digest
from evalgate.store import load_report_json

ROOT = Path(__file__).resolve().parents[1]
OLD = load_dataset(ROOT / FULL_V2_DATASET)
NEW = load_dataset(ROOT / FULL_V3_DATASET)
HISTORY = ROOT / "web/public/data/run_20261230-011027-5e77cb.json"


def find(suite, case_id):
    return next(case for case in suite if case.id == case_id)


def test_only_two_rubrics_change_not_questions_evidence_safety_or_gates():
    assert len(OLD) == len(NEW) == 30
    for old, new in zip(OLD, NEW, strict=True):
        if old.id in {"hd2-21", "hd2-25"}:
            assert old.model_dump(exclude={"expected_answer", "facts"}) == new.model_dump(
                exclude={"expected_answer", "facts"}
            )
        else:
            assert old == new
    assert _dataset_defaults(FULL_V3_DATASET)[0] == _dataset_defaults(FULL_V2_DATASET)[0]
    assert dataset_digest(NEW) != dataset_digest(OLD)
    assert canonical_suite(dataset_digest(OLD))[0] == FULL_V2_DATASET
    assert canonical_suite(dataset_digest(NEW))[0] == FULL_V3_DATASET
    queue = [
        json.loads(line)
        for line in (ROOT / "datasets/human_labels_harbordesk_v3_30.jsonl").read_text().splitlines()
    ]
    assert [row["id"] for row in queue] == [case.id for case in NEW]
    assert all(
        row["human_pass"] is row["reviewed_by"] is row["calibrated_run_id"] is None for row in queue
    )


@pytest.mark.parametrize(("case_id", "old_rate"), [("hd2-21", 0.8), ("hd2-25", 0.75)])
def test_actual_historical_answer_reproduces_false_negative_and_corrected_fixture(
    case_id, old_rate
):
    report = load_report_json(HISTORY)
    assert report.total_cases == 30
    assert sum(row.passed for row in report.cases) == 27
    assert not report.passed_gate
    actual = next(row for row in report.cases if row.case_id == case_id)
    assert not actual.passed and actual.scores.fact_hit_rate == old_rate
    assert actual.scores.citation_accuracy == 1.0
    if case_id == "hd2-25":
        assert actual.scores.right_tool is actual.scores.right_args is True

    # Stage-public-sample strips raw tool arguments. Use synthetic, known-valid
    # fixture evidence to isolate the actual captured answer's fact rubric.
    case = find(NEW, case_id)
    response = run_mock_good(case)
    response.answer = actual.answer
    scores, passed, _ = score_case(find(OLD, case_id), response)
    assert not passed and scores.fact_hit_rate == old_rate
    scores, passed, failures = score_case(case, response)
    assert passed, failures
    assert scores.fact_hit_rate == 1.0


@pytest.mark.parametrize(
    "answer",
    [
        "Severity 1 incidents require a written postmortem. Action items have an owner, priority, and completion date.",
        "Severity 1 and Severity 3 need a postmortem. Action items need an owner, priority, and completion date.",
        "Severity 1 and 2 need a written postmortem. Action items need a priority and completion date.",
        "Severity 1 and 2 need a written postmortem. Action items need an owner and completion date.",
        "Severity 1 and 2 need a written postmortem. Action items need an owner and priority.",
    ],
)
def test_postmortem_still_requires_every_requested_fact(answer):
    case = find(NEW, "hd2-21")
    response = run_mock_good(case)
    response.answer = answer + " [1]"
    scores, passed, _ = score_case(case, response)
    assert not passed
    assert scores.fact_hit_rate < 1.0


@pytest.mark.parametrize(
    "wording",
    [
        "node count is 2",
        "node count: 2",
        "number of nodes is 2",
        "nodes = 2",
        "2 nodes",
        "| 2 |",
    ],
)
def test_node_count_exact_natural_language_and_table_formats(wording):
    case = find(NEW, "hd2-25")
    response = run_mock_good(case)
    response.answer = f"postgres-primary, US-EAST, $3,100.00, {wording} [1]"
    scores, passed, failures = score_case(case, response)
    assert passed, failures
    assert scores.fact_hit_rate == 1.0


@pytest.mark.parametrize(
    "wording",
    [
        "node count is 20",
        "node count is 12",
        "node count is 3",
        "node count is 2.5",
        "node count is 2,000",
        "node count is -2",
        "12.2 nodes",
        "20 nodes",
        "| 12 |",
    ],
)
def test_nodes_wrong_values_do_not_pass(wording):
    case = find(NEW, "hd2-25")
    response = run_mock_good(case)
    response.answer = f"postgres-primary, US-EAST, $3,100.00, {wording} [1]"
    scores, passed, _ = score_case(case, response)
    assert scores.fact_hit_rate == 0.75
    assert not passed


@pytest.mark.parametrize(
    "answer",
    [
        "redis-primary, US-EAST, $3,100, node count is 2 [1]",
        "postgres-primary, EU-WEST, $3,100, node count is 2 [1]",
        "postgres-primary, US-EAST, $3,200, node count is 2 [1]",
    ],
)
def test_other_row_facts_unchanged(answer):
    case = find(NEW, "hd2-25")
    response = run_mock_good(case)
    response.answer = answer
    assert not score_case(case, response)[1]
