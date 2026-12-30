"""LLM judge vs human annotation calibration metrics (agreement and Cohen's kappa)."""

from __future__ import annotations

import json
from pathlib import Path

from evalgate.models import CalibrationResult, CaseRunResult


def load_human_labels_with_run_id(path: Path) -> tuple[dict[str, bool], str | None]:
    """Load non-null human_pass labels and the run ID they were calibrated against."""
    labels: dict[str, bool] = {}
    run_ids: set[str] = set()
    if not path.is_file():
        return labels, None
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        row = json.loads(line)
        case_id = str(row.get("id", "")).strip()
        verdict = row.get("human_pass")
        if case_id and isinstance(verdict, bool):
            if case_id in labels:
                raise ValueError(f"Duplicate reviewed case in label file: {case_id}")
            labels[case_id] = verdict
            raw_run_id = row.get("calibrated_run_id")
            if not isinstance(raw_run_id, str) or not raw_run_id.strip():
                raise ValueError(f"Reviewed case {case_id} must be bound to a report run ID")
            run_ids.add(raw_run_id.strip())
    if len(run_ids) == 1:
        return labels, next(iter(run_ids))
    if len(run_ids) > 1:
        return labels, ",".join(sorted(run_ids))
    return labels, None


def load_human_labels(path: Path) -> dict[str, bool]:
    """Load non-null human_pass boolean labels keyed by case ID."""
    labels, _ = load_human_labels_with_run_id(path)
    return labels


def compute_calibration(
    cases: list[CaseRunResult],
    human_labels: dict[str, bool],
    judge_enabled: bool,
    *,
    run_id: str | None = None,
    calibrated_run_id: str | None = None,
) -> CalibrationResult:
    """Compare LLM judge verdicts against human labels without fabricating scores."""
    if not human_labels:
        return CalibrationResult(
            status="pending_labels" if judge_enabled else "judge_disabled",
            calibrated_run_id=calibrated_run_id,
            labeled_count=0,
            matched_count=0,
            agreement_rate=None,
            cohens_kappa=None,
            precision=None,
            recall=None,
            f1=None,
            confusion={"tp": 0, "tn": 0, "fp": 0, "fn": 0},
        )
    if not judge_enabled:
        return CalibrationResult(
            status="judge_disabled",
            calibrated_run_id=calibrated_run_id,
            labeled_count=len(human_labels),
            matched_count=0,
            agreement_rate=None,
            cohens_kappa=None,
            precision=None,
            recall=None,
            f1=None,
            confusion={"tp": 0, "tn": 0, "fp": 0, "fn": 0},
        )
    if (run_id is not None or calibrated_run_id is not None) and run_id != calibrated_run_id:
        return CalibrationResult(
            status="needs_relabel",
            calibrated_run_id=calibrated_run_id,
            labeled_count=len(human_labels),
            matched_count=0,
            agreement_rate=None,
            cohens_kappa=None,
            precision=None,
            recall=None,
            f1=None,
            confusion={"tp": 0, "tn": 0, "fp": 0, "fn": 0},
        )

    tp = tn = fp = fn = 0
    for item in cases:
        if item.case_id not in human_labels:
            continue
        judge_verdict = item.scores.judge_pass
        if judge_verdict is None:
            continue
        human_verdict = human_labels[item.case_id]
        if judge_verdict and human_verdict:
            tp += 1
        elif not judge_verdict and not human_verdict:
            tn += 1
        elif judge_verdict and not human_verdict:
            fp += 1
        else:
            fn += 1

    n = tp + tn + fp + fn
    if n == 0:
        return CalibrationResult(
            status="pending_labels",
            calibrated_run_id=calibrated_run_id,
            labeled_count=len(human_labels),
            matched_count=0,
            agreement_rate=None,
            cohens_kappa=None,
            precision=None,
            recall=None,
            f1=None,
            confusion={"tp": 0, "tn": 0, "fp": 0, "fn": 0},
        )

    po = (tp + tn) / n
    p_judge_pos = (tp + fp) / n
    p_human_pos = (tp + fn) / n
    p_judge_neg = (tn + fn) / n
    p_human_neg = (tn + fp) / n
    pe = (p_judge_pos * p_human_pos) + (p_judge_neg * p_human_neg)
    kappa = None if abs(1.0 - pe) < 1e-12 else (po - pe) / (1.0 - pe)

    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0

    return CalibrationResult(
        status="calibrated",
        calibrated_run_id=calibrated_run_id,
        labeled_count=len(human_labels),
        matched_count=n,
        agreement_rate=round(po, 4),
        cohens_kappa=round(kappa, 4) if kappa is not None else None,
        precision=round(precision, 4),
        recall=round(recall, 4),
        f1=round(f1, 4),
        confusion={"tp": tp, "tn": tn, "fp": fp, "fn": fn},
    )
