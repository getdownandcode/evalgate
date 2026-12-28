# EvalGate Progress Log

- **2026-12-29**: Verified environment:
  - Target Project 1: `getdownandcode/agentic-rag-platform` live at `https://agentic-rag-platform-zeta.vercel.app` (`retrieval_mode: "demo"`, `provider: "groq"`, `openai/gpt-oss-120b`).
  - OpenCode CLI: `/opt/homebrew/bin/opencode` v2.6.7, model `opencode/deepseek-v4.1-flash-free` smoke-tested (`OPENCODE_OK`).
  - GitHub CLI: authenticated as `getdownandcode` (`repo`, `workflow` scopes).
  - UI skills: Jakub Krehel's `better-*` skills installed at `/Users/amarkp/.agents/skills/better-*`.
  - Env secrets available locally: `GEMINI_API_KEY` (not printed or committed). Optional missing keys: `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `DATABASE_URL`.
- **Step 1**: Scaffolding repo, docs, configs, SQL schema, and 30-case golden dataset.
