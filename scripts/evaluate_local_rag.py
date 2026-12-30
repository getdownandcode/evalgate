"""Run the full EvalGate benchmark against a local RAG fixture, without an LLM or network."""

from __future__ import annotations

import argparse
import importlib
import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from evalgate import adapters, cli
from evalgate.metrics_code import load_dataset
from evalgate.public_sample import canonical_suite, dataset_digest
from evalgate.store import save_report_json


def checked_rag_revision(root: Path) -> str:
    sha = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
    if not re.fullmatch(r"[a-f0-9]{40}", sha):
        raise ValueError("RAG checkout does not have a valid Git revision.")
    dirty = subprocess.check_output(
        ["git", "-C", str(root), "status", "--porcelain"], text=True
    ).strip()
    if dirty:
        raise ValueError("Cannot identify an exact RAG revision for a dirty checkout.")
    return sha


def verify_rag_imports(rag_root: Path) -> None:
    """Refuse cached modules or imports sourced from a different editable checkout."""
    source = rag_root.resolve() / "src" / "agentic_rag"
    for name, module in tuple(sys.modules.items()):
        if name != "agentic_rag" and not name.startswith("agentic_rag."):
            continue
        filename = getattr(module, "__file__", None)
        if filename is None or not Path(filename).resolve().is_relative_to(source):
            raise ValueError(f"RAG module {name} is not from the requested checkout.")


def load_rag_app(rag_root: Path):
    """Bind the requested Git checkout before importing the RAG implementation."""
    root = rag_root.resolve()
    source = root / "src"
    package = source / "agentic_rag"
    init = package / "__init__.py"
    if not init.is_file() or not init.resolve().is_relative_to(package):
        raise ValueError("Requested RAG checkout has no valid src/agentic_rag package.")
    verify_rag_imports(root)
    sys.path.insert(0, str(source))
    for name, expected in (
        ("agentic_rag", init),
        ("agentic_rag.api", package / "api.py"),
        ("agentic_rag.config", package / "config.py"),
    ):
        spec = importlib.util.find_spec(name)
        if (
            spec is None
            or spec.origin is None
            or not expected.resolve().is_relative_to(package)
            or Path(spec.origin).resolve() != expected.resolve()
        ):
            raise ValueError(f"Cannot bind RAG module {name} to the requested checkout.")
        importlib.import_module(name)
    verify_rag_imports(root)
    return sys.modules["agentic_rag.api"].create_app, sys.modules["agentic_rag.config"].Settings


def main() -> int:
    from fastapi.testclient import TestClient

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rag-root", required=True, type=Path)
    parser.add_argument("--output", type=Path, default=Path("reports/local-rag-full15.json"))
    parser.add_argument("--dataset", type=Path)
    parser.add_argument("--gates", type=Path)
    parser.add_argument("--labels", type=Path)
    args = parser.parse_args()
    for key in ("DATABASE_URL", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"):
        os.environ[key] = ""
    project = Path(__file__).resolve().parents[1]
    rag_root = args.rag_root.resolve()
    revision = checked_rag_revision(rag_root)
    create_app, Settings = load_rag_app(rag_root)
    dataset = args.dataset or project / "datasets/golden_harbordesk_15.jsonl"
    default_gates, default_labels, _ = cli._dataset_defaults(dataset)
    gates = args.gates or project / default_gates
    labels = args.labels or project / default_labels
    cases = load_dataset(dataset)
    digest = dataset_digest(cases)
    with TemporaryDirectory(prefix="evalgate-full15-") as tmp:
        app = create_app(
            settings=Settings(
                _env_file=None,
                retrieval_mode="demo",
                llm_provider="none",
                storage_dir=Path(tmp),
                demo_data_dir=rag_root / "data/public",
                sample_data_dir=rag_root / "data/evaluation/harbordesk_pack/files",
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
                label=f"HarborDesk · full {len(cases)}-case benchmark (offline RAG)",
                dataset_path=dataset,
                gates_path=gates,
                target_url="http://testserver",
                adapter_config_path=project / "configs/adapters/workspace.yaml",
                workspace_id="sample",
                judge_provider="none",
                labels_path=labels,
            )
    verify_rag_imports(rag_root)
    if checked_rag_revision(rag_root) != revision:
        raise ValueError("RAG checkout changed during evaluation.")
    report.target_revision = revision
    report.dataset_digest = digest
    report.workspace_id = "sample"
    if canonical_suite(digest) is None:
        report.label = f"Custom {len(cases)}-case local benchmark (offline RAG)"
    report.adapter = "offline_rag"
    report.target_url = None
    save_report_json(report, args.output)
    print(cli.format_ascii_report(report))
    return 0 if report.passed_gate else 1


if __name__ == "__main__":
    raise SystemExit(main())
