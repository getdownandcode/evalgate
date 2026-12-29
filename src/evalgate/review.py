"""Run-bound manual review. No answers are automatically labeled by this module."""

from __future__ import annotations

import json
from pathlib import Path

from evalgate.calibrate import compute_calibration
from evalgate.models import EvalRunReport


def review_template(report: EvalRunReport) -> list[dict]:
    return [
        {
            "id": case.case_id,
            "calibrated_run_id": report.run_id,
            "question": case.question,
            "answer": case.answer,
            "expected_answer": case.expected_answer,
            "expected_sources": [
                source.model_dump(exclude_none=True) for source in case.expected_pages
            ],
            "human_pass": None,
            "reviewed_by": None,
            "notes": "",
        }
        for case in report.cases
    ]


def review_result(report: EvalRunReport, path: Path) -> dict:
    allowed = {case.case_id for case in report.cases}
    seen: set[str] = set()
    human: dict[str, bool] = {}
    assisted: dict[str, bool] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if (
            not isinstance(row, dict)
            or row.get("id") not in allowed
            or row.get("calibrated_run_id") != report.run_id
        ):
            raise ValueError("Review labels must match this exact report run and case IDs.")
        case_id = row["id"]
        if case_id in seen:
            raise ValueError("Duplicate review label.")
        seen.add(case_id)
        verdict = row.get("human_pass")
        if verdict is None:
            continue
        provenance = row.get("reviewed_by")
        if type(verdict) is not bool or provenance not in {"human", "rubric_assisted"}:
            raise ValueError(
                "A reviewed verdict needs a boolean human_pass and reviewed_by=human or rubric_assisted."
            )
        target = human if provenance == "human" else assisted
        target[case_id] = verdict
    calibration = compute_calibration(
        report.cases,
        human,
        report.judge_enabled,
        run_id=report.run_id,
        calibrated_run_id=report.run_id if human else None,
    )
    return {
        "run_id": report.run_id,
        "total_cases": len(allowed),
        "human_reviewed": len(human),
        "rubric_assisted": len(assisted),
        "not_reviewed": len(allowed) - len(human) - len(assisted),
        "human_only_calibration": calibration.model_dump(),
    }
