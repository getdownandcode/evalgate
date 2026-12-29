import json
from pathlib import Path

import httpx
import pytest

from evalgate.calibrate import compute_calibration, load_human_labels_with_run_id
from evalgate.metrics_judge import JudgeConfig, parse_judge_json, score_with_judge
from evalgate.models import AgentResponse, CaseRunResult, CaseScores, EvalCase


def _case_and_response() -> tuple[EvalCase, AgentResponse]:
    case = EvalCase(
        id="q01",
        category="financial_math",
        question="What was Microsoft's FY25 revenue?",
        expected_answer="$100 million",
    )
    return case, AgentResponse(answer="Revenue was $100 million.")


def test_parse_judge_json_valid() -> None:
    raw = json.dumps(
        {
            "correctness": 1.2,
            "faithfulness": 0.85,
            "citation_support": 0.4,
            "pass": False,
            "reason": "  weakly supported  ",
        }
    )
    assert parse_judge_json(raw) == {
        "correctness": 1.0,
        "faithfulness": 0.85,
        "citation_support": 0.4,
        "pass": False,
        "reason": "weakly supported",
    }

    defaulted = parse_judge_json('{"correctness": 0.9, "faithfulness": 0.85}')
    assert defaulted is not None
    assert defaulted["citation_support"] == 0.85
    assert defaulted["pass"] is True
    assert defaulted["reason"] == ""


def test_parse_judge_json_fenced() -> None:
    raw = (
        "```json\n"
        '{"correctness": 0.6, "faithfulness": 0.75, "citation_support": 0.5, '
        '"reason": "ok"}\n'
        "```"
    )
    parsed = parse_judge_json(raw)
    assert parsed is not None
    assert parsed["correctness"] == 0.6
    assert parsed["faithfulness"] == 0.75
    assert parsed["pass"] is False
    assert parsed["reason"] == "ok"


@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        "[1, 2, 3]",
        '{"correctness": 0.9}',
        '{"correctness": "0.9", "faithfulness": 0.8}',
        '{"correctness": true, "faithfulness": 0.8}',
    ],
)
def test_parse_judge_json_invalid(raw: str) -> None:
    assert parse_judge_json(raw) is None


def test_score_with_judge_disabled() -> None:
    case, response = _case_and_response()
    scores = CaseScores()
    result = score_with_judge(case, response, scores, JudgeConfig(provider="none"))
    assert result is scores
    assert result.judge_correctness is None
    assert result.judge_pass is None
    assert result.judge_reason is None

    missing_key = JudgeConfig(provider="gemini", api_key=None)
    assert missing_key.enabled is False
    assert score_with_judge(case, response, scores, missing_key) is scores


def test_score_with_judge_gemini_mock_transport() -> None:
    case, response = _case_and_response()
    captured: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["api_key"] = request.headers.get("x-goog-api-key", "")
        body = json.loads(request.content)
        captured["prompt"] = body["contents"][0]["parts"][0]["text"]
        verdict = {
            "correctness": 0.9,
            "faithfulness": 0.85,
            "citation_support": 0.8,
            "pass": True,
            "reason": "Grounded in the citation.",
        }
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": json.dumps(verdict)}]}}]},
        )

    cfg = JudgeConfig(provider="gemini", model="gemini-2.5-flash", api_key="test-key")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        scores = score_with_judge(case, response, CaseScores(), cfg, client=client)

    assert "gemini-2.5-flash:generateContent" in captured["url"]
    assert captured["api_key"] == "test-key"
    assert "What was Microsoft's FY25 revenue?" in captured["prompt"]
    assert scores.judge_correctness == 0.9
    assert scores.judge_faithfulness == 0.85
    assert scores.judge_citation_support == 0.8
    assert scores.judge_pass is True
    assert scores.judge_reason == "Grounded in the citation."


def test_score_with_judge_falls_back_to_openai_compat() -> None:
    case, response = _case_and_response()

    def handler(request: httpx.Request) -> httpx.Response:
        if "generativelanguage.googleapis.com" in str(request.url):
            return httpx.Response(500, json={"error": "primary failed"})
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "correctness": 1.0,
                                    "faithfulness": 0.95,
                                    "citation_support": 0.9,
                                    "pass": True,
                                    "reason": "Verified via fallback.",
                                }
                            )
                        }
                    }
                ]
            },
        )

    cfg = JudgeConfig(
        provider="gemini",
        model="gemini-3.5-flash-lite",
        api_key="test-gemini",
        fallback_api_base="https://api.groq.com/openai/v1",
        fallback_api_key="test-groq",
        fallback_model="openai/gpt-oss-120b",
    )
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        scores = score_with_judge(case, response, CaseScores(), cfg, client=client)

    assert scores.judge_pass is True
    assert scores.judge_correctness == 1.0
    assert scores.judge_faithfulness == 0.95
    assert "fallback:openai/gpt-oss-120b" in (scores.judge_reason or "")


def test_score_with_judge_openai_compat_mock_transport() -> None:
    case, response = _case_and_response()

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer judge-key"
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "not json"}}]},
        )

    cfg = JudgeConfig(
        provider="openai_compat",
        model="gpt-4o-mini",
        api_key="judge-key",
        api_base="https://judge.example/v1",
    )
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        scores = score_with_judge(case, response, CaseScores(), cfg, client=client)

    assert scores.judge_reason == "Judge returned unparseable JSON."
    assert scores.judge_pass is None


def _run(case_id: str, judge_pass: bool | None) -> CaseRunResult:
    return CaseRunResult(
        case_id=case_id,
        category="financial_math",
        question="q",
        scores=CaseScores(judge_pass=judge_pass),
    )


def test_compute_calibration_exact_cohen_kappa() -> None:
    labels = {"q1": True, "q2": True, "q3": False, "q4": False}
    cases = [
        _run("q1", True),
        _run("q2", True),
        _run("q3", False),
        _run("q4", True),
        _run("q5", False),
    ]
    result = compute_calibration(cases, labels, judge_enabled=True)
    assert result.status == "calibrated"
    assert result.labeled_count == 4
    assert result.matched_count == 4
    assert result.agreement_rate == 0.75
    assert result.cohens_kappa == 0.5
    assert result.precision == 0.6667
    assert result.recall == 1.0
    assert result.f1 == 0.8
    assert result.confusion == {"tp": 2, "tn": 1, "fp": 1, "fn": 0}


def test_compute_calibration_pending_labels() -> None:
    no_labels = compute_calibration([], {}, judge_enabled=True)
    assert no_labels.status == "pending_labels"
    assert no_labels.labeled_count == 0
    assert no_labels.matched_count == 0
    assert no_labels.agreement_rate is None
    assert no_labels.cohens_kappa is None
    assert no_labels.confusion == {"tp": 0, "tn": 0, "fp": 0, "fn": 0}

    unjudged = compute_calibration([_run("q1", None)], {"q1": True}, judge_enabled=True)
    assert unjudged.status == "pending_labels"
    assert unjudged.labeled_count == 1
    assert unjudged.matched_count == 0
    assert unjudged.cohens_kappa is None


def test_compute_calibration_judge_disabled() -> None:
    with_labels = compute_calibration([_run("q1", True)], {"q1": True}, judge_enabled=False)
    assert with_labels.status == "judge_disabled"
    assert with_labels.labeled_count == 1
    assert with_labels.matched_count == 0
    assert with_labels.cohens_kappa is None

    without_labels = compute_calibration([], {}, judge_enabled=False)
    assert without_labels.status == "judge_disabled"


def test_compute_calibration_scopes_to_calibrated_run_id() -> None:
    labels = {"q1": True, "q2": False}
    cases = [_run("q1", True), _run("q2", True)]

    matched = compute_calibration(
        cases,
        labels,
        judge_enabled=True,
        run_id="run-old",
        calibrated_run_id="run-old",
    )
    assert matched.status == "calibrated"
    assert matched.calibrated_run_id == "run-old"
    assert matched.matched_count == 2
    assert matched.agreement_rate == 0.5

    mismatched = compute_calibration(
        cases,
        labels,
        judge_enabled=True,
        run_id="run-new",
        calibrated_run_id="run-old",
    )
    assert mismatched.status == "needs_relabel"
    assert mismatched.calibrated_run_id == "run-old"
    assert mismatched.labeled_count == 2
    assert mismatched.matched_count == 0
    assert mismatched.agreement_rate is None
    assert mismatched.cohens_kappa is None
    assert mismatched.confusion == {"tp": 0, "tn": 0, "fp": 0, "fn": 0}


def test_human_labels_30_scoped_to_c9c20d() -> None:
    labels_path = Path(__file__).resolve().parents[1] / "datasets" / "human_labels_30.jsonl"
    labels, calibrated_run_id = load_human_labels_with_run_id(labels_path)
    assert len(labels) == 30
    assert calibrated_run_id == "20261228-211320-c9c20d"


def test_auto_judge_fallback_has_real_model_metadata(monkeypatch) -> None:
    monkeypatch.setenv("GROQ_API_KEY", "fixture-groq")
    monkeypatch.setenv("GEMINI_API_KEY", "fixture-gemini")
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture-openrouter")
    seen = []
    case, response = _case_and_response()

    def handler(request):
        seen.append(request.url.host)
        if request.url.host == "api.groq.com":
            return httpx.Response(429)
        if request.url.host == "generativelanguage.googleapis.com":
            return httpx.Response(
                200, json={"candidates": [{"content": {"parts": [{"text": "bad json"}]}}]}
            )
        payload = {
            "correctness": 1.0,
            "faithfulness": 0.9,
            "citation_support": 0.9,
            "pass": True,
            "reason": "supported",
        }
        return httpx.Response(
            200,
            json={
                "model": "served-free-model",
                "choices": [{"message": {"content": json.dumps(payload)}}],
            },
        )

    cfg = JudgeConfig.from_env("auto")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        scores = score_with_judge(case, response, CaseScores(), cfg, client=client)
    assert seen == ["api.groq.com", "generativelanguage.googleapis.com", "openrouter.ai"]
    assert scores.judge_provider == "openrouter"
    assert scores.judge_model == "served-free-model"
    assert scores.judge_correctness == 1.0


def test_unlabeled_model_judge_does_not_fabricate_correctness() -> None:
    from evalgate.models import EvalCase

    _, response = _case_and_response()
    cfg = JudgeConfig(
        provider="groq", model="test", api_key="fixture", api_base="https://api.groq.com/openai/v1"
    )
    payload = {
        "correctness": 1.0,
        "faithfulness": 0.9,
        "citation_support": 0.9,
        "pass": True,
        "reason": "supported",
    }
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(
                200,
                json={
                    "model": "actual",
                    "choices": [{"message": {"content": json.dumps(payload)}}],
                },
            )
        )
    ) as client:
        scores = score_with_judge(
            EvalCase(id="q", question="What is this?"), response, CaseScores(), cfg, client=client
        )
    assert scores.judge_correctness is None
    assert scores.judge_pass is None
    assert scores.judge_faithfulness == 0.9


def test_nonfinite_judge_score_is_not_a_perfect_pass():
    assert (
        parse_judge_json('{"correctness":NaN,"faithfulness":Infinity,"citation_support":NaN}')
        is None
    )
