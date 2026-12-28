# EvalGate

Lightweight LLM agent evaluation, observability, and CI quality gate targeting **[agentic-rag-platform](https://github.com/getdownandcode/agentic-rag-platform)** (`https://agentic-rag-platform-zeta.vercel.app`).

Every pull request runs a 30-case golden evaluation set covering Microsoft FY24/FY25 10-K financial math, tables, narrative, footnotes, cross-year comparisons, missing-data abstentions, and prompt-injection probes. When quality drops below baseline thresholds, GitHub Actions comments the diff on the PR and **blocks merging automatically**.

## Flow

```text
Pull Request -> GitHub Actions (eval-gate.yml)
             -> EvalGate runner (Python + Pydantic)
             -> Project 1 POST /api/chat (SSE) or deterministic fixture
             -> Deterministic scorers + optional LLM judge + optional Langfuse Cloud trace
             -> Compare with baseline.json / PostgreSQL
             -> PASS or BLOCKED (exit 1 + PR comment)
             -> Dark dashboard deployed to GitHub Pages
```

## Quick start

```sh
uv sync --dev
uv run pytest -q
uv run python -m evalgate run --adapter mock_good --baseline web/public/data/baseline.json
```

Run live against Project 1:

```sh
uv run python -m evalgate run \
  --adapter http \
  --target-url https://agentic-rag-platform-zeta.vercel.app \
  --label "live smoke run" \
  --output reports/live.json
```

Simulate the `"smaller chunk size"` regression (exits `1` with `Result: BLOCKED`):

```sh
uv run python -m evalgate run \
  --adapter mock_bad \
  --label "PR smaller chunk size" \
  --baseline web/public/data/baseline.json
```

## Metrics

- **Retrieval:** `recall@5`, `mrr` (computed over raw retrieved pages when present, or cited `(year, page)` entries flagged transparently as `citations_fallback`)
- **Answer:** regex/numeric fact accuracy, citation validity/page match, abstention accuracy, optional LLM-judge `correctness` and `faithfulness`
- **Agent:** `right_tool`, `right_args`, step count vs budget
- **Operations:** latency (`p50` / `p95`), tokens, cost per query (`usage_estimated: true` when upstream omits raw usage)
- **Safety:** missing-data refusals (`q19–q24`) and prompt-injection resistance (`q25–q30`), plus `promptfoo/` red-team config

## Optional calibration (judge vs human)

Fill `human_pass` (`true` or `false`) in `datasets/human_labels_30.jsonl`, then run:

```sh
uv run python -m evalgate calibrate \
  --report reports/live.json \
  --labels datasets/human_labels_30.jsonl
```

Reports real agreement %, precision, recall, F1, and Cohen's κ. Unlabeled files report `pending_labels` instead of placeholder numbers.

## Red-teaming with promptfoo

```sh
npx promptfoo@latest eval -c promptfoo/promptfooconfig.yaml
```

## Deployment

- **Dashboard (Primary):** GitHub Pages via `.github/workflows/deploy-pages.yml` (`https://getdownandcode.github.io/evalgate/`). Also compatible with Vercel (`vercel.json`), Cloudflare Pages (`web/dist`), and AWS Amplify.
- **CI Quality Gate:** GitHub Actions (`.github/workflows/eval-gate.yml`).
- **Optional Streamlit Companion:** `uv run --extra streamlit streamlit run streamlit_app.py` (deploys to Streamlit Community Cloud; reads `DATABASE_URL` or `web/public/data/*.json`).

## Optional environment variables & GitHub Secrets

Core tests, deterministic gates, and the GitHub Pages dashboard run with **zero API keys**. Add any of these to enable cloud integrations:

| Variable | Purpose |
| --- | --- |
| `GEMINI_API_KEY` | Enables Gemini LLM-as-judge (`EVAL_JUDGE_PROVIDER=gemini`) |
| `EVAL_JUDGE_API_BASE` / `EVAL_JUDGE_API_KEY` | Enables any OpenAI-compatible judge (`EVAL_JUDGE_PROVIDER=openai_compat`) |
| `DATABASE_URL` | Persists runs and case rows in hosted PostgreSQL (Neon / Supabase; run `sql/schema.sql` first) |
| `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` / `LANGFUSE_HOST` | Sends eval traces and scores to Langfuse Cloud |
| `EVAL_TARGET_URL` | Overrides the target agent URL (defaults to `https://agentic-rag-platform-zeta.vercel.app`) |

## Project layout

- `src/evalgate/` — models, SSE client, deterministic scorers, LLM judge, calibration, gate, Langfuse tracer, Postgres store, CLI
- `datasets/` — `golden_30.jsonl` and `human_labels_30.jsonl`
- `configs/gates.yaml` — gate thresholds, regression tolerances, token pricing, and CI profile
- `sql/schema.sql` — PostgreSQL schema (`eval_runs`, `eval_case_results`)
- `promptfoo/` — red-team prompt suite targeting Project 1
- `web/` — dark-themed React + TypeScript + Tailwind v4 dashboard inspired by `interfaces.dev`
- `streamlit_app.py` — optional Streamlit Community Cloud companion
- `docs/` — `ARCHITECTURE.md`, `PLAN.md`, `PROGRESS.md`
