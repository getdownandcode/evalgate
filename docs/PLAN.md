# EvalGate Implementation Plan

This file keeps scope tight, prevents drift across sessions, and coordinates work between Antigravity and OpenCode (`opencode/deepseek-v4.1-flash-free`).

## Scope Guardrails

- Target a clean, medium-complexity codebase: readable Python modules, minimal dependencies, zero enterprise bloat.
- Never hardcode or commit API keys. All external integrations degrade gracefully when keys are absent.
- Never fabricate eval results, token counts, or human-agreement numbers.

## Milestones

1. **Scaffold & Context Docs** *(Antigravity)*
   - `docs/ARCHITECTURE.md`, `docs/PLAN.md`, `docs/PROGRESS.md`
   - `pyproject.toml`, `.gitignore`, `.env.example`, `sql/schema.sql`, `configs/gates.yaml`
   - `datasets/golden_30.jsonl` (30 cases grounded in real Microsoft FY24/FY25 10-K filings and Project 1 public corpus)
   - `datasets/human_labels_30.jsonl` (blank annotation template ready for human calibration)
   - Commit: `chore: scaffold EvalGate architecture, configs, and 30-case golden set`

2. **Core Python Runner & Deterministic Metrics** *(OpenCode Chunk 1)*
   - `src/evalgate/__init__.py`
   - `src/evalgate/models.py`
   - `src/evalgate/client.py` (`http`, `mock_good`, `mock_bad` adapters)
   - `src/evalgate/metrics_code.py`
   - Verify syntax & imports -> Commit

3. **LLM Judge, Calibration, Gate, Tracing, Store, CLI** *(OpenCode Chunks 2 & 3)*
   - `src/evalgate/metrics_judge.py`
   - `src/evalgate/calibrate.py`
   - `src/evalgate/gate.py`
   - `src/evalgate/tracing.py`
   - `src/evalgate/store.py`
   - `src/evalgate/cli.py`, `src/evalgate/__main__.py`
   - Verify -> Commit

4. **Dark-Themed Dashboard (`web/`) & CI/CD** *(Antigravity, parallel with OpenCode)*
   - Apply Jakub Krehel's `better-*` skills (`better-colors`, `better-typography`, `better-layout`, `better-ui`, `better-accessibility`, `better-motion`, `better-writing`) and `interfaces.dev` dark aesthetic.
   - Vite + React 19 + TypeScript + Tailwind v4
   - Views: Overview / Gate, Gate Comparison Table + Worst Case, 30-Case Explorer + Detail Drawer, Safety & Calibration, Architecture & Setup
   - `.github/workflows/eval-gate.yml`, `.github/workflows/deploy-pages.yml`, `vercel.json`
   - `streamlit_app.py` (optional companion) + `promptfoo/` config & provider *(OpenCode Chunk 5)*

5. **Tests & Real Runs** *(OpenCode Chunk 4 + Antigravity verification)*
   - `tests/` pytest suite (metrics, SSE client, gate PASS/BLOCKED, judge mock, calibration math, CLI)
   - Run `ruff check`, `ruff format --check`, `pytest`
   - Run **live eval** against `https://agentic-rag-platform-zeta.vercel.app` (with `GEMINI_API_KEY` judge if available!)
   - Run `mock_good` baseline + `mock_bad` deliberate regression snapshot into `web/public/data/`
   - Run `npm run build` in `web/` and inspect UI visually via browser verification / `better-interface` audit

6. **GitHub Repo, Live Deploy & PR Gate Proof** *(Antigravity)*
   - Create `getdownandcode/evalgate` public repo on GitHub, push `main`
   - Enable GitHub Pages via Actions, confirm live HTTPS URL renders cleanly
   - Open a real PR (`test/deliberate-regression`) with a deliberately degraded config
   - Confirm GitHub Actions `eval-gate.yml` **automatically FAILS with `Result: BLOCKED`** and posts the Markdown PR comment!
   - Update `docs/PROGRESS.md` and `README.md` with real results and exact optional API keys for the user.
