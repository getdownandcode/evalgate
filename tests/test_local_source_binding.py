"""An editable install must not misidentify the RAG revision being evaluated."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def fixture_checkout(root: Path, value: str) -> Path:
    pkg = root / "src" / "agentic_rag"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").touch()
    (pkg / "api.py").write_text(f"create_app = {value!r}\n")
    (pkg / "config.py").write_text(f"Settings = {value!r}\n")
    return root


def run_binding(requested: Path, installed: Path, *, cached: bool):
    code = """
from pathlib import Path
import sys
from evaluate_local_rag import load_rag_app, verify_rag_imports
if sys.argv[2] == "True":
    import agentic_rag.api
app, settings = load_rag_app(Path(sys.argv[1]))
verify_rag_imports(Path(sys.argv[1]))
print(app, settings)
"""
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        str(path) for path in (installed / "src", ROOT / "scripts", ROOT / "src")
    )
    return subprocess.run(
        [sys.executable, "-c", code, str(requested), str(cached)],
        env=env,
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def test_binds_requested_checkout_instead_of_other_editable_install(tmp_path):
    requested = fixture_checkout(tmp_path / "requested", "requested")
    installed = fixture_checkout(tmp_path / "installed", "installed")

    result = run_binding(requested, installed, cached=False)

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "requested requested"


def test_rejects_wrong_checkout_already_cached(tmp_path):
    requested = fixture_checkout(tmp_path / "requested", "requested")
    installed = fixture_checkout(tmp_path / "installed", "installed")

    result = run_binding(requested, installed, cached=True)

    assert result.returncode != 0
    assert "not from the requested checkout" in result.stderr


def test_accepts_cached_requested_checkout(tmp_path):
    requested = fixture_checkout(tmp_path / "requested", "requested")

    result = run_binding(requested, requested, cached=True)

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "requested requested"


def test_rejects_missing_requested_package(tmp_path):
    installed = fixture_checkout(tmp_path / "installed", "installed")

    result = run_binding(tmp_path / "missing", installed, cached=False)

    assert result.returncode != 0
    assert "no valid src/agentic_rag package" in result.stderr
