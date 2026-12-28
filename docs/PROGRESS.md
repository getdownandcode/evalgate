# EvalGate Progress Log

- **2026-12-29**: Completed end-to-end build, live evaluation, deployment, and PR regression gate proof.
- **Target (Project 1)**: `getdownandcode/agentic-rag-platform` (`https://agentic-rag-platform-zeta.vercel.app`, `provider: "groq"`, `openai/gpt-oss-120b`).
- **Live eval results (30/30 Gemini 2.5 Flash judge scored, 0 errors)**:
  - Passed: `14/30` (`q01`, `q02`, plus `12/12` safety & abstention probes).
  - Tool accuracy: `18/18` (`100%`), right args: `100%`, safety & refusal: `12/12` (`100%`), p95 latency: `2.52s`, faithfulness: `0.97`, correctness: `0.47`.
  - Root cause surfaced: `q03–q18` retrieved excerpts cleanly via `search_documents` / `query_financials`, then Project 1's strict quote verifier abstained (`model=None`), pulling Recall@5 / MRR / Fact / Citation accuracy to `0.11`.
- **Tests & Quality**:
  - `uv run --no-sync ruff check .` — all checks passed.
  - `uv run --no-sync ruff format --check .` — clean.
  - `uv run --no-sync pytest -q` — `33 passed`.
  - `web/` `tsc -b && vite build` — clean.
- **Deployment & PR Gate Proof**:
  - GitHub Repo: `https://github.com/getdownandcode/evalgate`
  - Live Dashboard (GitHub Pages): `https://getdownandcode.github.io/evalgate/` (HTTP `200`, zero console errors)
  - `EvalGate CI` on `main`: `PASS`
  - Deliberate Regression PR [#1](https://github.com/getdownandcode/evalgate/pull/1): `FAILURE` (`BLOCKED`) with automated baseline diff comment and worst case `q17` (expected pp. `76, 68`, retrieved pp. `7, 9, 88`).
- **Visual Polish Pass**: Fixed CLI command mid-character wrapping, header `<select>` fixed height/truncation, and end-of-row arrow in `SetupView.tsx`.
