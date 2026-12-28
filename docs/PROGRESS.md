# EvalGate Progress Log

- **2026-12-29**: Project complete and deployed live.
- **Repository**: `https://github.com/getdownandcode/evalgate` (`main` green; demo PR [#1](https://github.com/getdownandcode/evalgate/pull/1) closed after confirming automated `Result: BLOCKED` failure + diff comment).
- **Dashboard**: `https://getdownandcode.github.io/evalgate/` (dynamically exported from Prisma PostgreSQL via `evalgate export-postgres` on every Pages build).
- **Live integrations verified**:
  - Project 1 (`https://agentic-rag-platform-zeta.vercel.app`, Groq `openai/gpt-oss-120b`)
  - LLM Judge: `gemini-3.5-flash-lite` primary + Groq `openai/gpt-oss-120b` fallback (**`30/30` scored**)
  - Langfuse JP Cloud v5: **`30/30` case traces + summary trace** linked directly on the dashboard
  - Prisma PostgreSQL: `eval_runs` & `eval_case_results` persisted from both local runs and GitHub Actions CI
  - Red-teaming: **`promptfoo` `7/7 passed (100%)`** in `4s` after fixing ms timeout (`45000`) and JS regex flags
  - Automated agreement check (LLM judge vs deterministic checks on latest live run): `30/30` (`100%`, Cohen's κ = `1.00`, `0` disagreements; `datasets/human_labels_30.jsonl` kept untouched for human review)
- **Project 1 diagnosis (read-only)**:
  - `src/agentic_rag/agent.py:994-1015` — after 2 Groq attempts, any minor quote-substring mismatch or inline ID mismatch drops through to abstention instead of falling back to `_synthesize_deterministic(ctx)` (line `985`).
