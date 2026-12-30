# EvalGate Architecture

EvalGate is a lightweight framework that evaluates and observes LLM agents. Its demo targets [Agentic RAG Platform](https://agentic-rag-platform-zeta.vercel.app), but configurable adapters and datasets support other agents and document collections. The public HarborDesk benchmark has a historic 15-case suite and a stricter versioned 30-case suite. EvalGate scores retrieval, answers, tool calls, safety and operational metrics, then fails the GitHub quality check if the configured gates do not pass.

## End-to-End Flow

```mermaid
flowchart LR
    PR["Pull Request / Dispatch"] --> GHA["GitHub Actions: eval-gate.yml"]
    GHA --> RUN["EvalGate Runner (Python + Pydantic)"]
    RUN -->|HTTP JSON or SSE| AGENT["Target agent<br/>(e.g. Agentic RAG Platform)"]
    AGENT -->|answer + citations + tool traces| RUN
    RUN --> CODE["Deterministic Scorers<br/>Recall@5, MRR, Citations, Tool, Args, Safety, p95, Cost"]
    RUN --> JUDGE["LLM Judge (optional)<br/>Gemini / OpenAI-compat"]
    RUN --> TRACE["Langfuse Cloud (optional)<br/>Traces & Spans"]
    CODE --> GATE["Gate Comparator<br/>PR vs baseline.json / Postgres"]
    JUDGE --> GATE
    GATE -->|writes| STORE["PostgreSQL (optional) +<br/>JSON snapshots"]
    GATE -->|Result: PASS / BLOCKED| COMMENT["PR Comment + Exit Code 0/1"]
    STORE --> WEB["Dark Dashboard<br/>(GitHub Pages / Vercel / Cloudflare / Streamlit)"]
```

## Components

| Layer | File(s) | Purpose |
| --- | --- | --- |
| Schemas | `src/evalgate/models.py` | Pydantic v2 contracts for cases, traces, scores, gates, reports, calibration |
| Runner | `src/evalgate/runner.py` | Load cases and gates; validate target and inventory, evaluate each case, compare baselines, and assemble the report |
| Target Transport | `src/evalgate/adapters.py`, `src/evalgate/client.py` | Configurable HTTP JSON/SSE adapter and legacy SSE client |
| Response Accounting | `src/evalgate/response.py` | Normalize response metadata and calculate token/cost estimates only when needed |
| Mock Fixtures | `src/evalgate/mock_fixtures.py` | Deterministic good/bad examples for testing EvalGate itself, not real model performance |
| Code Metrics | `src/evalgate/metrics_code.py` | Pure Python scorers: Recall@5, MRR, fact regex hits, citation accuracy, tool/args/steps, p95 latency, estimated tokens/cost, safety |
| LLM Judge | `src/evalgate/metrics_judge.py` | Structured JSON rubric judge (Gemini or OpenAI-compatible); skips cleanly when no key is set |
| Calibration | `src/evalgate/calibrate.py` | Compares judge verdicts against human labels (`datasets/human_labels_30.jsonl`) using % agreement, precision, recall, F1, and Cohen's κ |
| Quality Gate | `src/evalgate/gate.py` | Compares run vs baseline + `configs/gates.yaml` thresholds, formats ASCII + Markdown tables, identifies worst case, exits `1` on `BLOCKED` |
| Observability | `src/evalgate/tracing.py` | Optional Langfuse Cloud exporter (graceful no-op when unconfigured) |
| Persistence | `src/evalgate/store.py`, `sql/schema.sql` | PostgreSQL persistence via `psycopg` when `DATABASE_URL` is set, plus JSON snapshot export for the static dashboard |
| CLI | `src/evalgate/cli.py`, `src/evalgate/__main__.py` | Parse arguments, invoke the runner, export reports or review templates, and return exit codes |
| Red-Teaming | `promptfoo/` | `promptfooconfig.yaml` + custom provider targeting `POST /api/chat` |
| Primary UI | `web/` | Dark-themed Vite + React + TypeScript dashboard inspired by `interfaces.dev`, deployed to GitHub Pages (plus `vercel.json` and `streamlit_app.py`) |
| CI/CD | `.github/workflows/` | `eval-gate.yml` (PR quality gate + PR comment) and `deploy-pages.yml` (live dashboard deployment) |

## Transparency & Honest Metrics

- Actual ranked retrieval and citation-proxy metrics are distinguished. A citation alone cannot establish retrieval recall; the live workspace contract requires independently observed ranked evidence.
- When Project 1's SSE response omits raw token counts, tokens and cost are estimated from input/output text length (~4 chars/token) using configurable per-million-token pricing and flagged `usage_estimated: true`.
- Calibration requires run-bound review labels. Pending and historical rubric-assisted reviews are disclosed, not presented as independent human ground truth.
- Baseline vs regression runs in the dashboard are clearly tagged by adapter (`live_http`, `mock_good`, `mock_bad`).

## Deployment Targets

- **GitHub Pages (Live Primary)**: Built automatically by `.github/workflows/deploy-pages.yml`. Zero secrets, zero cost.
- **GitHub Actions Eval Gate**: Runs automatically on PRs and pushes to `main`. Posts PR summary comment and blocks merging when `Result: BLOCKED`.
- **Vercel / Cloudflare Pages / AWS Amplify**: `vercel.json` included at root for one-click import; `web/dist` works identically on Cloudflare Pages or Amplify.
- **Streamlit Community Cloud (Optional Companion)**: `streamlit_app.py` reads directly from `DATABASE_URL` (Postgres) or `web/public/data/*.json`.
- **External Optional Services**: Langfuse Cloud (`LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST`), hosted PostgreSQL (`DATABASE_URL`), LLM Judge (`GEMINI_API_KEY` or `EVAL_JUDGE_API_KEY`).
