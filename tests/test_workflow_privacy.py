"""Release integration credentials and public output must stay within trusted scope."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
import yaml

from evalgate import cli

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
TRUSTED_LIVE = (
    "github.repository == 'getdownandcode/evalgate' && "
    "github.ref == 'refs/heads/main' && "
    "(github.event_name == 'repository_dispatch' || "
    "(github.event_name == 'workflow_dispatch' && github.event.inputs.adapter == 'http'))"
)
SERVICE_SECRETS = {
    "GEMINI_API_KEY",
    "GROQ_API_KEY",
    "OPENROUTER_API_KEY",
    "EVAL_JUDGE_API_KEY",
    "DATABASE_URL",
    "LANGFUSE_PUBLIC_KEY",
    "LANGFUSE_SECRET_KEY",
}


def workflow(name):
    return yaml.safe_load((WORKFLOWS / name).read_text())


def test_only_trusted_main_live_dispatch_gets_service_secrets():
    flow = workflow("eval-gate.yml")
    assert flow["permissions"]["actions"] == "read"
    steps = flow["jobs"]["quality-gate"]["steps"]
    checkout = next(step for step in steps if step.get("uses", "").startswith("actions/checkout"))
    assert checkout["with"]["persist-credentials"] is False
    dedupe = next(step for step in steps if step.get("id") == "dedupe")
    assert dedupe["if"] == TRUSTED_LIVE
    gate = next(step for step in steps if step.get("id") == "evalgate")
    for secret in SERVICE_SECRETS:
        expected = "${{ " + TRUSTED_LIVE + f" && secrets.{secret}" + " || '' }}"
        assert gate["env"][secret] == expected
    for step in steps:
        if step is not gate:
            assert not any("secrets." in str(value) for value in step.get("env", {}).values())
    assert "EXTRA_ARGS+=(--judge-provider none)" in gate["run"]


@pytest.mark.parametrize(
    ("event", "ref", "repo"),
    [
        ("pull_request", "refs/pull/1/merge", "getdownandcode/evalgate"),
        ("push", "refs/heads/main", "getdownandcode/evalgate"),
        ("workflow_dispatch", "refs/heads/feature", "getdownandcode/evalgate"),
        ("workflow_dispatch", "refs/heads/main", "someone/evalgate"),
    ],
)
def test_shell_guard_rejects_unauthorized_live_adapter(tmp_path, event, ref, repo):
    steps = workflow("eval-gate.yml")["jobs"]["quality-gate"]["steps"]
    script = next(step["run"] for step in steps if step.get("id") == "evalgate")
    output = tmp_path / "output"
    env = dict(
        os.environ,
        INPUT_ADAPTER="http",
        INPUT_LABEL="fictional test",
        GITHUB_EVENT_NAME=event,
        GITHUB_REF=ref,
        GITHUB_REPOSITORY=repo,
        GITHUB_OUTPUT=str(output),
    )
    result = subprocess.run(
        ["bash", "-c", script], cwd=tmp_path, env=env, capture_output=True, text=True, check=False
    )
    assert result.returncode == 0
    assert "trusted main branch" in result.stderr
    assert output.read_text().strip() == "exit_code=2"


def test_observability_and_watcher_keep_separate_authorized_scope():
    verify = workflow("verify-observability.yml")
    assert verify["jobs"]["verify"]["if"] == (
        "github.repository == 'getdownandcode/evalgate' && github.ref == 'refs/heads/main'"
    )
    assert verify["permissions"] == {"contents": "read"}
    assert workflow("watch-rag-production.yml")["permissions"]["actions"] == "write"


@pytest.mark.parametrize(
    "arguments",
    [
        ["run", "--adapter", "http", "--output", "web/public/data/private.json"],
        ["run", "--adapter", "http", "--comment-out", "web/public/private.md"],
        ["build-snapshots", "--include-live", "--data-dir", "web/public/data"],
    ],
)
def test_raw_http_report_cannot_write_into_public_assets(monkeypatch, tmp_path, capsys, arguments):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        cli, "run_evaluation", lambda **_: pytest.fail("Private publication must fail before HTTP")
    )
    result = cli.main(arguments + ["--target-url", "https://fictional-private.invalid"])
    assert result == 2
    assert "private by default" in capsys.readouterr().err
    assert not (tmp_path / "web").exists()
