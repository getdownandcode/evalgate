"""Run the full EvalGate benchmark against a local RAG fixture, without an LLM or network."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from agentic_rag.api import create_app
from agentic_rag.config import Settings
from fastapi.testclient import TestClient

from evalgate import adapters, cli
from evalgate.store import save_report_json


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rag-root", required=True, type=Path)
    parser.add_argument("--output", type=Path, default=Path("reports/local-rag-full15.json"))
    args = parser.parse_args()
    for key in ("DATABASE_URL", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"):
        os.environ[key] = ""
    project = Path(__file__).resolve().parents[1]
    with TemporaryDirectory(prefix="evalgate-full15-") as tmp:
        app = create_app(
            settings=Settings(
                _env_file=None,
                retrieval_mode="demo",
                llm_provider="none",
                storage_dir=Path(tmp),
                demo_data_dir=args.rag_root.resolve() / "data/public",
                sample_data_dir=args.rag_root.resolve() / "data/evaluation/harbordesk_pack/files",
                uploads_enabled=False,
                sandbox_mode=False,
            ),
            provider=None,
        )
        with TestClient(app) as client:
            inventory = {
                doc["filename"]: doc["id"]
                for doc in client.get("/api/workspaces/sample/documents").json()["documents"]
            }
            if set(inventory) != cli.PUBLIC_DOCUMENTS:
                raise ValueError(
                    "Local sample inventory must match all five fictional HarborDesk files."
                )
            # Run EvalGate's actual adapter, scorer, and gate; only the HTTP transport
            # is replaced by the real local FastAPI TestClient.
            cli.resolve_inventory = lambda *_a, **_kw: inventory
            cli.call_adapter_api = lambda *a, **kw: adapters.call_adapter_api(
                *a, **kw, client=client
            )
            report, _ = cli.run_evaluation(
                adapter="http",
                label="HarborDesk · full 15-case benchmark (offline RAG)",
                dataset_path=project / "datasets/golden_harbordesk_15.jsonl",
                gates_path=project / "configs/harbordesk_gates.yaml",
                target_url="http://testserver",
                adapter_config_path=project / "configs/adapters/workspace.yaml",
                workspace_id="sample",
                judge_provider="none",
                labels_path=project / "datasets/human_labels_harbordesk_15.jsonl",
            )
    report.adapter = "offline_rag"
    report.target_url = None
    save_report_json(report, args.output)
    print(cli.format_ascii_report(report))
    return 0 if report.passed_gate else 1


if __name__ == "__main__":
    raise SystemExit(main())
