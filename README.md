# EvalGate

Automated exam and PR guard for **[agentic-rag-platform](https://github.com/getdownandcode/agentic-rag-platform)** (`https://agentic-rag-platform-zeta.vercel.app`).

Every run asks 30 fixed Microsoft 10-K questions (math, tables, narrative, footnotes, cross-year, missing data, and prompt-injection probes), scores the answers, logs traces to Langfuse and PostgreSQL, and **fails GitHub Actions** when quality drops.

- **Live dashboard:** https://getdownandcode.github.io/evalgate/
- **Blocked demo PR (intentional regression):** https://github.com/getdownandcode/evalgate/pull/1

## How it works

```text
PR / manual run -> GitHub Actions (eval-gate.yml)
                -> 30 questions -> Project 1 POST /api/chat (SSE)
                -> Code checks + LLM judge (Gemini, Groq fallback)
                -> Save to PostgreSQL + trace in Langfuse Cloud
                -> Compare with baseline -> PASS or BLOCKED (exit 1 + PR comment)
                -> GitHub Pages exports latest runs directly from PostgreSQL
```

## Quick setup

```sh
git clone https://github.com/getdownandcode/evalgate.git
cd evalgate
cp .env.example .env
uv sync --dev --extra postgres --extra langfuse
```

Run tests (offline, uses no API keys):

```sh
uv run --no-sync python -m pytest -q
```

Run a live evaluation against Project 1:

```sh
uv run --no-sync python -m evalgate run \
  --adapter http \
  --label "Live Project 1 run" \
  --baseline web/public/data/baseline.json \
  --judge-provider gemini
```

Trigger a local blocked regression (exits `1`):

```sh
uv run --no-sync python -m evalgate run \
  --adapter mock_bad \
  --label 'PR "smaller chunk size"' \
  --baseline web/public/data/baseline.json
```

Export saved runs from PostgreSQL into the dashboard JSON folder:

```sh
uv run --no-sync python -m evalgate export-postgres --data-dir web/public/data
```

## Target any agent (pluggable adapter)

EvalGate isn't tied to Project 1. Point `--adapter-config` at any HTTP JSON or SSE endpoint plus your own JSONL dataset:

```sh
# Any OpenAI-compatible endpoint (OpenAI, Groq, OpenRouter, Ollama, vLLM)
TARGET_API_KEY=... uv run --no-sync python -m evalgate run \
  --adapter http \
  --adapter-config configs/adapters/openai_chat.yaml \
  --target-url https://api.groq.com/openai \
  --dataset datasets/golden_30.jsonl

# Any custom REST JSON RAG endpoint (copy and edit response_map dot-paths)
uv run --no-sync python -m evalgate run \
  --adapter http \
  --adapter-config configs/adapters/generic_json.yaml \
  --target-url https://your-rag-app.example.com \
  --dataset path/to/your_questions.jsonl
```

Presets live in `configs/adapters/` (`project1.yaml`, `generic_json.yaml`, `openai_chat.yaml`).

## Environment variables / GitHub Secrets

Core tests run without keys. Add these to `.env` (local) and **Repo Settings → Secrets and variables → Actions** (CI):

| Name | Type | Purpose |
| --- | --- | --- |
| `EVAL_TARGET_URL` | Variable | Agent base URL (default: Project 1 Vercel URL) |
| `GEMINI_API_KEY` | Secret | Primary LLM judge (`EVAL_JUDGE_MODEL`, e.g. `gemini-3.5-flash-lite`) |
| `EVAL_JUDGE_API_BASE` / `EVAL_JUDGE_API_KEY` | Var / Secret | Fallback OpenAI-compatible judge (e.g. Groq `https://api.groq.com/openai/v1`) |
| `DATABASE_URL` | Secret | Direct PostgreSQL URL (apply `sql/schema.sql` once; no pooling needed) |
| `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` | Secret | Langfuse Cloud tracing (`langfuse>=5.0`) |
| `LANGFUSE_BASE_URL` | Variable | Region URL (e.g. `https://jp.cloud.langfuse.com`) |

## Auto-run on direct pushes to Project 1's `main`

EvalGate CI runs on:
- **PRs and pushes to `evalgate`'s `main`** (fast deterministic check)
- **`repository_dispatch` (`target-deployed`)**, **daily cron (`03:00 UTC`)**, and **manual `workflow_dispatch` (`adapter=http`)** — runs live against Project 1 with Gemini/Groq judge, saves to Postgres + Langfuse, and **automatically refreshes GitHub Pages**.

To trigger EvalGate automatically whenever you push directly to **Project 1's `main`** (no PR needed), add `.github/workflows/notify-evalgate.yml` in Project 1 and set a fine-grained token secret `EVALGATE_DISPATCH_TOKEN` (with `contents: write` on `evalgate`):

```yaml
name: Notify EvalGate
on:
  push:
    branches: [main]
jobs:
  trigger:
    runs-on: ubuntu-latest
    steps:
      - run: |
          curl -sf -X POST \
            -H "Accept: application/vnd.github+json" \
            -H "Authorization: Bearer ${{ secrets.EVALGATE_DISPATCH_TOKEN }}" \
            https://api.github.com/repos/getdownandcode/evalgate/dispatches \
            -d '{"event_type":"target-deployed","client_payload":{"label":"Project 1 main (${{ github.sha }})"}}'
```

## Extra commands

- **Judge vs human calibration:** fill `human_pass` in `datasets/human_labels_30.jsonl`, then run `uv run --no-sync python -m evalgate calibrate --report reports/live.json`.
- **Red-team probes:** `npx promptfoo@latest eval -c promptfoo/promptfooconfig.yaml`.
- **Optional Streamlit dashboard:** `uv run --extra streamlit --extra postgres streamlit run streamlit_app.py`.

## Layout

- `src/evalgate/` — runner, SSE client, deterministic scorers, LLM judge, gate, Langfuse v5 tracer, Postgres store, CLI
- `datasets/` — `golden_30.jsonl` and `human_labels_30.jsonl`
- `configs/gates.yaml` — pass/fail thresholds and CI adapter profile
- `sql/schema.sql` — PostgreSQL tables (`eval_runs`, `eval_case_results`)
- `promptfoo/` — red-team config and custom provider
- `web/` — dark-themed React + TypeScript dashboard deployed to GitHub Pages (also works on Vercel via `vercel.json`, Cloudflare Pages, or AWS Amplify)
