"""Replay bounded trusted public CI artifacts into a dashboard build, never private DB rows."""

from __future__ import annotations

import argparse
import io
import json
import subprocess
import zipfile
from pathlib import Path

from evalgate.models import EvalRunReport
from evalgate.public_sample import stage_public_sample

REPO = "getdownandcode/evalgate"
WORKFLOW = ".github/workflows/eval-gate.yml"
MAX_ZIP = 4 * 1024 * 1024
MAX_REPORT = 8 * 1024 * 1024
HISTORY_LIMIT = 20


def api(endpoint: str) -> dict:
    raw = subprocess.check_output(["gh", "api", endpoint], timeout=30)
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ValueError("Unexpected GitHub API response.")
    return payload


def trusted_run(run: dict) -> bool:
    return (
        run.get("repository", {}).get("full_name") == REPO
        and run.get("head_repository", {}).get("full_name") == REPO
        and str(run.get("path", "")).split("@", 1)[0] == WORKFLOW
        and run.get("head_branch") == "main"
        and run.get("event") in {"workflow_dispatch", "repository_dispatch"}
        and run.get("status") == "completed"
        and run.get("conclusion") in {"success", "failure"}
        and type(run.get("id")) is int
        and type(run.get("run_attempt")) is int
    )


def read_public_zip(raw: bytes) -> EvalRunReport:
    if len(raw) > MAX_ZIP:
        raise ValueError("Public CI artifact exceeds the archive limit.")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        entries = archive.infolist()
        if (
            len(entries) != 1
            or entries[0].filename != "eval-report.json"
            or entries[0].file_size > MAX_REPORT
        ):
            raise ValueError("Expected exactly one bounded canonical report file.")
        report = EvalRunReport.model_validate_json(archive.read(entries[0]))
    if (
        report.adapter != "live_http"
        or not report.workspace_live_contract
        or report.observability_replay
    ):
        raise ValueError(
            "Only actual canonical public live evaluation artifacts may enter this history."
        )
    return report


def load_run_artifact(run: dict) -> EvalRunReport | None:
    if not trusted_run(run):
        return None
    artifact_name = f"evalgate-public-sample-{run['run_attempt']}"
    items = api(f"repos/{REPO}/actions/runs/{run['id']}/artifacts")["artifacts"]
    matching = [
        item for item in items if item.get("name") == artifact_name and not item.get("expired")
    ]
    if not matching:
        return None
    if (
        len(matching) != 1
        or type(matching[0].get("id")) is not int
        or not 0 < matching[0].get("size_in_bytes", 0) <= MAX_ZIP
    ):
        raise ValueError("Ambiguous or oversized public sample artifact.")
    raw = subprocess.check_output(
        ["gh", "api", f"repos/{REPO}/actions/artifacts/{matching[0]['id']}/zip"], timeout=45
    )
    return read_public_zip(raw)


def publish_history(destination: Path, requested_run_id: int | None = None) -> int:
    runs = {}
    for event in ("repository_dispatch", "workflow_dispatch"):
        result = api(
            f"repos/{REPO}/actions/workflows/eval-gate.yml/runs?branch=main&event={event}&per_page={HISTORY_LIMIT}"
        )
        for item in result["workflow_runs"]:
            if trusted_run(item):
                runs[item["id"]] = item
    if requested_run_id is not None:
        requested = api(f"repos/{REPO}/actions/runs/{requested_run_id}")
        if not trusted_run(requested):
            raise ValueError("Requested workflow is not a trusted completed main EvalGate run.")
        runs[requested_run_id] = requested
    # Each deploy replays recent immutable artifacts, rather than resetting history
    # to the repository checkout plus only the newest workflow.
    count = 0
    for run in sorted(runs.values(), key=lambda value: value["id"]):
        try:
            report = load_run_artifact(run)
            if report is not None:
                stage_public_sample(report, destination)
                count += 1
        except (ValueError, KeyError, zipfile.BadZipFile, subprocess.SubprocessError) as exc:
            if requested_run_id == run["id"]:
                raise ValueError(
                    f"Requested public report {run['id']} was rejected ({type(exc).__name__})."
                ) from None
            print(
                f"Skipped incompatible or expired historical artifact {run['id']} ({type(exc).__name__})."
            )
    return count


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path("web/public/data"))
    parser.add_argument("--run-id", type=int)
    args = parser.parse_args()
    print(
        f"Staged or retained {publish_history(args.data_dir, args.run_id)} trusted public CI reports."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
