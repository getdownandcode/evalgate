"""Opt-in genuine PostgreSQL round trip using a disposable local test schema."""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path

import pytest

from evalgate.models import CaseRunResult, EvalRunReport, MetricSummary
from evalgate.store import export_runs_from_postgres, save_to_postgres


@pytest.fixture
def local_database():
    url = os.getenv("EVALGATE_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set EVALGATE_TEST_DATABASE_URL to a disposable local PostgreSQL.")
    psycopg = pytest.importorskip("psycopg")
    from psycopg import conninfo, sql

    params = conninfo.conninfo_to_dict(url)
    if params.get("host") not in {"127.0.0.1", "localhost"}:
        raise ValueError("Test must use a local disposable PostgreSQL endpoint.")
    schema = f"evalgate_test_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(url, autocommit=True) as root:
        root.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        scoped = conninfo.make_conninfo(url, options=f"-c search_path={schema}")
        try:
            with psycopg.connect(scoped) as conn:
                migration = Path("sql/schema.sql").read_text()
                conn.execute(migration)
                conn.execute(migration)
            yield scoped
        finally:
            root.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def test_same_run_is_idempotent_and_full_metadata_roundtrips(local_database, tmp_path):
    import psycopg

    report = EvalRunReport(
        run_id="20261230-000001-a1b2c3",
        label="fictional",
        adapter="live_http",
        target_url="https://example.invalid",
        target_revision="b" * 40,
        workspace_live_contract=True,
        workspace_id="sample",
        dataset_digest="fixture-digest",
        adapter_config_digest="fixture-adapter",
        total_cases=1,
        metrics=MetricSummary(),
        observability={"postgres": "verified", "langfuse": "not_configured"},
        cases=[
            CaseRunResult(
                case_id="q1",
                category="synthetic",
                question="What is the fictional price?",
                answer="42",
                answer_provider="groq",
                answer_model="fixture-model",
                tokens_input=0,
                tokens_output=2,
                tokens_total=2,
                cost_reported=True,
            )
        ],
    )
    assert save_to_postgres(report, local_database)
    assert save_to_postgres(report, local_database)
    with psycopg.connect(local_database) as conn:
        assert conn.execute("SELECT COUNT(*) FROM eval_runs").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM eval_case_results").fetchone()[0] == 1
    with pytest.raises(ValueError, match="different report"):
        save_to_postgres(report.model_copy(update={"label": "collision"}), local_database)
    exported = export_runs_from_postgres(tmp_path, local_database)
    assert len(exported) == 1
    assert exported[0].model_dump(mode="json") == report.model_dump(mode="json")
    assert json.loads((tmp_path / "latest.json").read_text())["target_revision"] == "b" * 40


def test_historical_replay_reads_back_actual_db_without_model_calls(
    local_database, tmp_path, monkeypatch
):
    from evalgate.cli import main
    from evalgate.store import read_report_from_postgres

    monkeypatch.setenv("DATABASE_URL", local_database)
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "")
    source = Path("web/public/data/run_20261229-232816-603cda.json")
    result = tmp_path / "verification.json"
    # Missing optional Langfuse is accurately reported; the SQL part must verify.
    assert (
        main(
            [
                "verify-public-observability",
                "--report",
                str(source),
                "--output",
                str(result),
                "--migrate-schema",
            ]
        )
        == 1
    )
    payload = json.loads(result.read_text())
    assert payload["observability"] == {"postgres": "verified", "langfuse": "not_configured"}
    assert payload["observability_replay"] and payload["source_run_id"] == "20261229-232816-603cda"
    actual = read_report_from_postgres(payload["run_id"], local_database)
    assert (
        actual is not None
        and actual.observability_replay
        and actual.source_run_id == payload["source_run_id"]
    )
    assert actual.run_id != actual.source_run_id
