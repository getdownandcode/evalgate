"""Exercise real watcher shell with bounded metadata-only doubles."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/watch-rag-production.yml"
SHA = "a" * 40
RAG = "getdownandcode/agentic-rag-platform"


@pytest.fixture
def watcher(tmp_path):
    for name, code in {
        "curl": """
import os,sys
if '/api/config' in ' '.join(sys.argv):
    print(os.environ['RUNTIME'])
else:
    if os.environ.get('STATUS_FAIL')=='yes':
        sys.exit(22)
    print(os.environ['STATUS_RUNS'])
""",
        "git": """
import os,sys
if 'rev-parse' in sys.argv:
    print(os.environ['MAIN'])
elif 'show' in sys.argv:
    print(os.environ['COMMITTED'])
""",
        "gh": """
import base64,os,sys
args=' '.join(sys.argv)
if '--method POST' in args:
    open(os.environ['DISPATCH'],'w').write(sys.stdin.read())
elif '/contents/' in args:
    print(base64.b64encode(os.environ['INDEX'].encode()).decode())
else:
    print(os.environ['TITLES'])
""",
    }.items():
        command = tmp_path / name
        command.write_text(f"#!{sys.executable}\n{textwrap.dedent(code)}\n")
        command.chmod(0o755)
    env = dict(
        os.environ,
        PATH=str(tmp_path) + os.pathsep + os.environ["PATH"],
        RUNTIME=json.dumps({"deployment_revision": SHA}),
        MAIN=SHA,
        COMMITTED=str(int(time.time()) - 600),
        INDEX="[]",
        STATUS_RUNS='{"total_count":0,"workflow_runs":[]}',
        TITLES="",
        DISPATCH=str(tmp_path / "dispatched.json"),
    )
    return env


def run(watcher, **overrides):
    workflow = yaml.safe_load(WORKFLOW.read_text())
    shell = workflow["jobs"]["check"]["steps"][0]["run"]
    result = subprocess.run(
        ["bash", "-c", shell],
        env=dict(watcher, **overrides),
        capture_output=True,
        text=True,
        check=False,
    )
    return result


def requested(watcher):
    file = Path(watcher["DISPATCH"])
    return json.loads(file.read_text()) if file.exists() else None


def status_run(*, status="completed", conclusion="success", sha=SHA):
    return {
        "id": 12345,
        "path": ".github/workflows/evalgate-production.yml",
        "head_sha": sha,
        "event": "status",
        "status": status,
        "conclusion": conclusion,
        "repository": {"full_name": RAG},
        "head_repository": {"full_name": RAG},
    }


def metadata(*runs):
    return json.dumps({"total_count": len(runs), "workflow_runs": list(runs)})


def test_watch_only_trusted_main_push_schedule_or_manual():
    flow = yaml.load(WORKFLOW.read_text(), Loader=yaml.BaseLoader)
    assert flow["on"]["schedule"][0]["cron"] == "23 * * * *"
    assert flow["on"]["push"]["branches"] == ["main"]
    assert flow["on"]["push"]["paths"] == [
        ".github/workflows/watch-rag-production.yml",
        "web/public/data/runs.json",
    ]
    assert "workflow_run" not in flow["on"]
    assert flow["jobs"]["check"]["if"] == (
        "github.repository == 'getdownandcode/evalgate' && github.ref == 'refs/heads/main'"
    )
    assert flow["permissions"] == {"contents": "read", "actions": "write"}


def test_fallback_only_for_matching_recent_revision_without_status_authority(watcher):
    result = run(watcher)
    assert result.returncode == 0, result.stderr
    assert requested(watcher) == {
        "ref": "main",
        "inputs": {
            "adapter": "http",
            "suite": "smoke",
            "judge_provider": "none",
            "label": f"RAG {SHA} · production smoke",
            "rag_revision": SHA,
        },
    }


@pytest.mark.parametrize(
    "overrides",
    [
        {"MAIN": "b" * 40},
        {"RUNTIME": '{"deployment_revision":"bad"}'},
        {"COMMITTED": str(int(time.time()) - 8 * 86400)},
        {"COMMITTED": str(int(time.time()) - 30)},
        {"TITLES": f"RAG {SHA} · production full30"},
        {"TITLES": f"RAG {SHA} · production smoke"},
    ],
)
def test_stale_invalid_new_or_attempted_revision_never_dispatches(watcher, overrides):
    result = run(watcher, **overrides)
    assert result.returncode == 0, result.stderr
    assert requested(watcher) is None


@pytest.mark.parametrize("passed", [True, False])
def test_any_exact_public_live_report_ends_watch_even_when_blocked(watcher, passed):
    index = [
        {
            "adapter": "live_http",
            "workspace_live_contract": True,
            "target_revision": SHA,
            "passed_gate": passed,
            "total_cases": 30,
        }
    ]
    result = run(watcher, INDEX=json.dumps(index))
    assert result.returncode == 0
    assert requested(watcher) is None


def test_exact_offline_report_is_not_evidence_of_live_attempt(watcher):
    index = [{"adapter": "offline_rag", "workspace_live_contract": False, "target_revision": SHA}]
    assert run(watcher, INDEX=json.dumps(index)).returncode == 0
    assert requested(watcher) is not None


@pytest.mark.parametrize(
    ("state", "verdict"),
    [
        ("queued", None),
        ("in_progress", None),
        ("completed", "success"),
        ("completed", "failure"),
        ("completed", "cancelled"),
    ],
)
def test_existing_exact_rag_production_status_authority_prevents_dispatch(watcher, state, verdict):
    result = run(watcher, STATUS_RUNS=metadata(status_run(status=state, conclusion=verdict)))
    assert result.returncode == 0, result.stderr
    assert "status workflow owns" in result.stdout
    assert requested(watcher) is None


def test_skipped_pending_status_is_not_an_evaluation_authority(watcher):
    result = run(watcher, STATUS_RUNS=metadata(status_run(conclusion="skipped")))
    assert result.returncode == 0, result.stderr
    assert requested(watcher) is not None


@pytest.mark.parametrize(
    "overrides",
    [
        {"STATUS_FAIL": "yes"},
        {"STATUS_RUNS": '{"total_count":200,"workflow_runs":[]}'},
        {"STATUS_RUNS": '{"total_count":1,"workflow_runs":[{"path":null}]}'},
        {"INDEX": '{"not":"an array"}'},
    ],
)
def test_unknown_authority_or_history_fails_closed(watcher, overrides):
    result = run(watcher, **overrides)
    assert result.returncode != 0
    assert requested(watcher) is None
