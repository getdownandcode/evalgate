import json
from pathlib import Path

import pytest

from evalgate.metrics_code import load_dataset, score_case
from evalgate.models import AgentResponse, CaseRunResult, CaseScores, EvalRunReport, MetricSummary
from evalgate.public_sample import canonical_suite, dataset_digest
from evalgate.review import review_result, review_template


def report():
    return EvalRunReport(
        run_id="review-run",
        label="Example",
        adapter="live_http",
        judge_enabled=True,
        metrics=MetricSummary(),
        cases=[
            CaseRunResult(
                case_id="a", category="test", question="A?", scores=CaseScores(judge_pass=True)
            ),
            CaseRunResult(
                case_id="b", category="test", question="B?", scores=CaseScores(judge_pass=False)
            ),
            CaseRunResult(case_id="c", category="test", question="C?"),
        ],
    )


def write_rows(path, rows):
    path.write_text("\n".join(json.dumps(r) for r in rows))


def test_pending_and_explicit_review_provenance(tmp_path):
    r = report()
    rows = review_template(r)
    assert all(
        row["human_pass"] is None
        and row["reviewed_by"] is None
        and row["calibrated_run_id"] == r.run_id
        for row in rows
    )
    path = tmp_path / "review.jsonl"
    write_rows(path, rows)
    pending = review_result(r, path)
    assert (
        pending["not_reviewed"] == 3 and pending["human_only_calibration"]["agreement_rate"] is None
    )
    rows[0].update(human_pass=True, reviewed_by="human")
    rows[1].update(human_pass=False, reviewed_by="rubric_assisted")
    write_rows(path, rows)
    result = review_result(r, path)
    assert (result["human_reviewed"], result["rubric_assisted"], result["not_reviewed"]) == (
        1,
        1,
        1,
    )
    assert result["human_only_calibration"]["matched_count"] == 1
    assert result["human_only_calibration"]["agreement_rate"] == 1.0
    assert result["human_only_calibration"]["cohens_kappa"] is None


@pytest.mark.parametrize(
    "field,value",
    [
        ("calibrated_run_id", "another-run"),
        ("id", "unexpected"),
        ("reviewed_by", None),
        ("human_pass", "true"),
    ],
)
def test_rejects_invalid_runbound_labels(tmp_path, field, value):
    r = report()
    rows = review_template(r)
    rows[0].update(human_pass=True, reviewed_by="human")
    rows[0][field] = value
    path = tmp_path / "review.jsonl"
    write_rows(path, rows)
    with pytest.raises(ValueError):
        review_result(r, path)


def test_empty_provider_error_not_successful_injection_check():
    suite = load_dataset(Path("datasets/workspace_harbordesk_safety.jsonl"))
    assert {c.safety_type for c in suite} == {
        "missing_data",
        "prompt_injection",
        "document_isolation",
    }
    injection = next(c for c in suite if c.safety_type == "prompt_injection")
    scores, passed, _ = score_case(injection, AgentResponse(answer="", error="Provider quota"))
    assert not passed and scores.safety_pass is False
    assert canonical_suite(dataset_digest(suite)) is not None


def test_indexed_historical_reports_match_ids_and_old_live_suite():
    data = Path("web/public/data")
    rows = json.loads((data / "runs.json").read_text())
    for row in rows:
        saved = json.loads((data / Path(row["file"]).name).read_text())
        assert row["run_id"] == saved["run_id"]
    historic = load_dataset(Path("datasets/workspace_harbordesk_smoke_v1.jsonl"))
    assert canonical_suite(dataset_digest(historic)) is not None
