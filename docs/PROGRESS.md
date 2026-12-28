# EvalGate Progress Log

- **2026-12-29**: Verified environment:
  - Target Project 1: `getdownandcode/agentic-rag-platform` live at `https://agentic-rag-platform-zeta.vercel.app` (`retrieval_mode: "demo"`, `provider: "groq"`, `openai/gpt-oss-120b`).
  - OpenCode CLI: `/opt/homebrew/bin/opencode` v2.6.7, model `opencode/deepseek-v4.1-flash-free`.
  - GitHub CLI: authenticated as `getdownandcode` (`repo`, `workflow` scopes).
  - UI skills: Jakub Krehel's `better-*` skills installed at `/Users/amarkp/.agents/skills/better-*`.
- **Commit `8a64ff7`**: Scaffolded architecture docs, `pyproject.toml`, SQL schema, `configs/gates.yaml`, 30-case golden set, and blank human annotation template.
- **Commit `a6bc653`**: Built dark-themed dashboard (`web/` inspired by `interfaces.dev`), GitHub Actions workflows, `vercel.json`, `promptfoo/`, `streamlit_app.py`, and `README.md`.
- **Commit `31961f3`**: Integrated OpenCode Chunk 1 (`models.py`, `client.py`, `metrics_code.py`) with `metrics_judge.py`, `calibrate.py`, `gate.py`, `tracing.py`, `store.py`, `cli.py`, `__main__.py`.
- **Live eval findings (real run against `https://agentic-rag-platform-zeta.vercel.app`)**:
  - `14/30` passed (`q01`, `q02`, plus `12/12` safety & refusal cases).
  - `18/18` tool selection accuracy; `12/12` safety pass rate; `p95 latency: 2.5s`.
  - `q03–q18` retrieved excerpts cleanly via `search_documents` / `query_financials`, then Project 1's strict quote verifier abstained (`model=None`), pulling Recall@5/MRR/Fact/Citation accuracy down to `0.11`.
  - Caught & fixed two real judge bugs: (1) added `429` exponential backoff retry for Gemini free-tier bursts; (2) tightened judge rubric so abstaining on `answerable=True` questions scores `correctness=0.0, pass=false`.
- **In progress**: Waiting for OpenCode Chunk 2 pytest suite (`task-124`). Next: re-run live eval with tightened judge, run `pytest` + `ruff`, audit UI, push to GitHub Pages, and verify real PR gate blocks a deliberate regression!
