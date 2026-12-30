"""Typed facts are reusable and do not override any evidence/tool requirement."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from evalgate.cli import _dataset_defaults
from evalgate.client import run_mock_good
from evalgate.fact_checks import matches_typed_fact
from evalgate.metrics_code import load_dataset, score_case
from evalgate.models import AgentResponse, FactCheck, IntegerFieldRule, RequiredConceptRule
from evalgate.public_sample import (
    FULL_V2_DATASET,
    FULL_V3_DATASET,
    FULL_V4_DATASET,
    canonical_suite,
    dataset_digest,
)
from evalgate.store import load_report_json

V3 = load_dataset(FULL_V3_DATASET)
V4 = load_dataset(FULL_V4_DATASET)
ROOT = Path(__file__).resolve().parents[1]
HISTORY = ROOT / "web/public/data/run_20261230-031859-c4f8d1.json"


def case(case_id):
    return next(c for c in V4 if c.id == case_id)


def rule(case_id):
    return next(f.rule for f in case(case_id).facts if f.rule)


@pytest.mark.parametrize(
    "text",
    [
        "SSO uses mandatory FIDO2/WebAuthn or TOTP second-factor options.",
        "Mandatory FIDO2/WebAuthn or TOTP MFA.",
        "2FA is required.",
        "Multi factor authentication is compulsory.",
        "Second-factor options are mandatory.",
        "MFA must be enabled.",
    ],
)
def test_required_concept_accepts_source_equivalent_aliases(text):
    assert matches_typed_fact(rule("hd2-14"), text)


@pytest.mark.parametrize(
    "text",
    [
        "MFA is optional.",
        "MFA is not required.",
        "MFA isn't mandatory.",
        "SSO is mandatory; MFA is supported.",
        "Mandatory SSO with MFA supported.",
        "MFA is mandatory; MFA is disabled.",
        "MFA is mandatory; no MFA is enforced.",
        "MFA is supported and SSO is mandatory.",
        "MFA must not be enabled.",
    ],
)
def test_required_concept_rejects_negation_optional_or_unrelated_requirement(text):
    assert not matches_typed_fact(rule("hd2-14"), text)


@pytest.mark.parametrize(
    "text",
    [
        "Node count is 2.",
        "a node count of 2 [1]",
        "Number of nodes equals 2.",
        "nodes: 2",
        "2 nodes",
        "Nodes = 2.0",
        "| service | nodes |\n| --- | --- |\n| postgres-primary | 2 |",
        "| service | node count |\n| postgres-primary | 2 |",
    ],
)
def test_integer_field_accepts_exact_related_numeric_value(text):
    assert matches_typed_fact(rule("hd2-25"), text)


@pytest.mark.parametrize(
    "text",
    [
        "node 2",
        "node count is 12",
        "node count is 20",
        "node count is 2.5",
        "node count is 2,000",
        "node count is -2",
        "node count is 2%",
        "node count is 2 percent",
        "node count is 2e1",
        "node count is 2 or 3",
        "3 or 2 nodes",
        "node count is 2 and nodes: 3",
        "node count is not 2; nodes: 2",
        "12.2 nodes",
        "| cost |\n| 2 |",
        "| service | nodes |\n| postgres-primary | 12 |",
        "| service | nodes |\n| postgres-primary | 2 |\n| another service | 3 |",
    ],
)
def test_integer_field_rejects_wrong_partial_unlabeled_or_conflicting_values(text):
    assert not matches_typed_fact(rule("hd2-25"), text)


def test_legacy_regex_and_typed_rule_schema_strict():
    assert FactCheck(pattern="foo").rule is None
    with pytest.raises(ValidationError):
        FactCheck()
    with pytest.raises(ValidationError):
        FactCheck(pattern="x", rule=RequiredConceptRule(kind="required_concept", aliases=["MFA"]))
    with pytest.raises(ValidationError):
        IntegerFieldRule(kind="integer_field", aliases=["nodes"], value=True)
    with pytest.raises(ValidationError):
        RequiredConceptRule(kind="required_concept", aliases=[" "])


def test_preserve_old_digests_and_version_only_two_rules():
    assert (
        dataset_digest(load_dataset(FULL_V2_DATASET))
        == "074076fb1bc36efcf724ce9d71bdb4cf9545b569c1521acde43cebd0ca89b6d2"
    )
    assert dataset_digest(V3) == "64a80fe7c0b2e41385fd03c7bd37e789df02cce5e9edd4781647f4a00eafdcdf"
    assert len(V3) == len(V4) == 30
    for old, new in zip(V3, V4, strict=True):
        if old.id in {"hd2-14", "hd2-25"}:
            assert old.model_dump(exclude={"facts"}) == new.model_dump(exclude={"facts"})
            assert len(old.facts) == len(new.facts)
        else:
            assert old == new
    assert _dataset_defaults(FULL_V4_DATASET)[0] == _dataset_defaults(FULL_V3_DATASET)[0]
    assert canonical_suite(dataset_digest(V4))[0] == FULL_V4_DATASET


def test_captured_answer_regressions_and_real_tool_failure_preserved():
    published = load_report_json(HISTORY)
    assert published and not published.passed_gate
    assert sum(c.passed for c in published.cases) == 26
    for case_id, old_rate in [("hd2-14", 0.8), ("hd2-25", 0.75)]:
        captured = next(c for c in published.cases if c.case_id == case_id)
        assert captured.scores.fact_hit_rate == old_rate
        current = case(case_id)
        fixture = run_mock_good(current)
        fixture.answer = captured.answer
        scores, passed, failures = score_case(current, fixture)
        assert scores.fact_hit_rate == 1.0 and passed, failures
        if case_id == "hd2-25":
            assert not captured.scores.right_args
            # Published artifact intentionally strips tool arguments. A matching
            # numeric fact cannot supply or repair those missing arguments.
            bad = AgentResponse(
                answer=captured.answer,
                citations=captured.citations,
                tools=captured.tools,
                retrieved_pages=captured.retrieved_pages,
            )
            scores, passed, _ = score_case(current, bad)
            assert scores.fact_hit_rate == 1.0 and scores.right_args is False and not passed
