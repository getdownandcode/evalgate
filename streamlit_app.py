"""Optional Streamlit Community Cloud companion dashboard for EvalGate.

Reads evaluation runs from PostgreSQL when DATABASE_URL is configured,
or falls back to the static JSON snapshots in web/public/data/.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pandas as pd
import streamlit as st

DATA_DIR = Path(__file__).parent / "web" / "public" / "data"


def load_runs_from_postgres(database_url: str) -> list[dict]:
    import psycopg

    with psycopg.connect(database_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT run_id, label, adapter, passed_gate, total_cases,
                       metrics_json, gate_results_json, worst_case_json, created_at
                FROM eval_runs
                ORDER BY created_at DESC
                LIMIT 25
                """
            )
            rows = cur.fetchall()
    runs = []
    for row in rows:
        runs.append(
            {
                "run_id": row[0],
                "label": row[1],
                "adapter": row[2],
                "passed_gate": row[3],
                "total_cases": row[4],
                "metrics": row[5],
                "gate_results": row[6],
                "worst_case": row[7],
                "created_at": str(row[8]),
                "cases": [],
            }
        )
    return runs


def load_runs_from_json() -> list[dict]:
    index_path = DATA_DIR / "runs.json"
    if not index_path.is_file():
        latest_path = DATA_DIR / "latest.json"
        if latest_path.is_file():
            return [json.loads(latest_path.read_text())]
        return []
    index = json.loads(index_path.read_text())
    loaded = []
    for entry in index:
        rel = entry["file"].removeprefix("./data/").removeprefix("data/")
        fp = DATA_DIR / rel
        if fp.is_file():
            loaded.append(json.loads(fp.read_text()))
    return loaded


def main() -> None:
    st.set_page_config(page_title="EvalGate", layout="wide")
    st.title("EvalGate")
    st.caption("Evaluation and quality gate results for agentic-rag-platform")

    database_url = os.getenv("DATABASE_URL", "").strip()
    source_label = "JSON snapshots"
    runs: list[dict] = []
    if database_url:
        try:
            runs = load_runs_from_postgres(database_url)
            source_label = "PostgreSQL"
        except Exception as exc:
            st.warning(f"PostgreSQL unavailable ({exc}); falling back to JSON snapshots.")
    if not runs:
        runs = load_runs_from_json()

    if not runs:
        st.info("No evaluation runs found yet. Run `python -m evalgate run` first.")
        return

    st.sidebar.write(f"Source: **{source_label}**")
    labels = [f"{r['label']} ({r['adapter']})" for r in runs]
    selected_idx = st.sidebar.selectbox(
        "Select run", range(len(runs)), format_func=lambda i: labels[i]
    )
    run = runs[selected_idx]
    metrics = run["metrics"]

    verdict = "PASS" if run["passed_gate"] else "BLOCKED"
    st.subheader(f"Result: {verdict} — {run['label']}")

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric(
        "Recall@5",
        f"{metrics['recall_at_5']:.2f}" if metrics.get("recall_at_5") is not None else "—",
    )
    c2.metric("MRR", f"{metrics['mrr']:.2f}" if metrics.get("mrr") is not None else "—")
    c3.metric(
        "Correct tool",
        f"{metrics.get('correct_tool_hits', 0)}/{metrics.get('correct_tool_total', 0)}",
    )
    c4.metric("p95 latency", f"{metrics.get('latency_p95_ms', 0) / 1000:.2f}s")
    c5.metric("Cost / query", f"${metrics.get('cost_per_query_usd', 0):.3f}")

    if run.get("gate_results"):
        st.markdown("### Gate checks")
        st.dataframe(pd.DataFrame(run["gate_results"]), use_container_width=True, hide_index=True)

    if run.get("worst_case"):
        wc = run["worst_case"]
        st.error(
            f"Worst case `{wc['case_id']}`: expected pp. {wc.get('expected_pages')}, "
            f"retrieved pp. {wc.get('retrieved_pages')} — {'; '.join(wc.get('failure_reasons', []))}"
        )

    if run.get("cases"):
        st.markdown("### Cases")
        rows = [
            {
                "case_id": c["case_id"],
                "category": c["category"],
                "passed": c["passed"],
                "recall@5": c["scores"].get("recall_at_5"),
                "mrr": c["scores"].get("mrr"),
                "latency_ms": round(c.get("latency_ms", 0), 1),
                "question": c["question"],
            }
            for c in run["cases"]
        ]
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)


if __name__ == "__main__":
    main()
