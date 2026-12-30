# Evaluation, release automation, and observability

## Evaluation profiles

- `golden_harbordesk_15.jsonl`: original full workspace benchmark.
- `golden_harbordesk_v3_30.jsonl`: current 30-question benchmark, with two rubric-only corrections and identical v2 gate thresholds.
- `golden_harbordesk_v2_30.jsonl`: immutable preceding 30-question rubric. Its historical results remain unchanged. Never compare different dataset digests as a baseline.
- Three-case smoke and three-case safety: bounded live checks.
- Private/custom workspace: explicit local questions/dataset. It does not send evaluation reports to configured external observability services.

For an actual offline RAG v3 run (no answer or judge provider calls), use the RAG checkout's existing Python environment and a clean Git working tree:

```sh
PYTHONPATH="$RAG_ROOT/src:$EVALGATE_ROOT/src" "$RAG_ROOT/.venv/bin/python" \
  scripts/evaluate_local_rag.py --rag-root "$RAG_ROOT" \
  --dataset datasets/golden_harbordesk_v3_30.jsonl \
  --gates configs/harbordesk_v2_gates.yaml \
  --labels datasets/human_labels_harbordesk_v3_30.jsonl \
  --output reports/v3-offline.json
```

This exercises the real local FastAPI sample chat route via its HTTP adapter and records the exact clean RAG Git revision before and after the run. The existing default remains the original 15-case suite. The corrected v3 rubric retains all strict v2 gate thresholds. Staging a canonical offline report preserves the actual blocked verdict if applicable and **does not replace** the latest live report.

Live full30 is a deliberate manual choice: select the `full30` suite in the EvalGate Actions workflow, or use the CLI's `--workspace-live` profile with its v3 dataset and matching public target. Select `full30v2` to explicitly rerun the historical v2 rubric. It uses 30 answer requests; make sure provider quotas allow it. The automatic production checks only use smoke and no judge.

## Automatic updates after a RAG release

RAG PR/push CI checks the exact checked-out RAG revision using offline data. It does not test an existing public endpoint as if a PR had deployed. The Vercel status workflow is the primary immediate live release authority: after verified current-main deployment, it either dispatches EvalGate using the existing optional, narrowly scoped cross-repository credential or runs the same three-question public smoke in the RAG repository using its own built-in token and pinned EvalGate code. This latter route stores the safe JSON result as a RAG Actions artifact; it does not automatically publish it to EvalGate Pages. The local release helper defers to an existing exact status authority.

EvalGate has a tokenless metadata-only backup watcher on an hourly schedule **and** trusted main pushes of the public report index/workflow. It confirms the public deployed SHA equals public RAG main; allows a fresh revision five minutes to settle; and refuses to dispatch if an exact live report, an existing EvalGate revision-bound attempt, or a non-skipped exact RAG status workflow already owns the evaluation. Failed attempts are not repeated. Missing or ambiguous metadata fails closed. Releases older than seven days are never automatically rediscovered. This gives status-triggered releases priority, avoids loops when live reports are published, and uses the existing same-repository token only for the opt-in fallback dispatch. GitHub cron itself can be delayed or dropped, so the watcher is not an exact-time guarantee. A manual force-repeat remains a deliberate opt-in; automatic checks use smoke and no judge.

Pages refreshes after a completed trusted live CI run. It accepts only the exact canonical public suite and bounded report archive from the default-branch EvalGate workflow, and replays recent immutable public artifacts. This retains historical reports rather than replacing them with just the latest artifact. Public artifacts are sanitized; private DB exports are never deployed to Pages.

## PostgreSQL and Langfuse

External observability is **opt-in** for an exact public fictional sample run, via `--observe-public-sample` (the trusted public live CI workflow explicitly opts in). Configured credentials alone no longer cause untrusted/private/legacy reports to be exported. Run artifacts can be separately redacted with `--public-artifact`.

PostgreSQL uses the SQL schema in `sql/schema.sql`. The migration adds a complete `report_json` column to existing EvalGate stores, with no destructive DDL. Repeating the same report ID/payload does not add duplicate case rows; the same ID with different content is rejected. SQL export defaults to a **local** `reports/postgres-export` directory, never the public dashboard.

Langfuse v5 uses generation observations only for actual model-provider answers; error and offline responses are spans. Exact response usage is attached only when reported by the model; estimates are not reported as actual provider usage or actual cost. A submitted trace is not considered verified until its summary observation can be read back from the SDK's observations endpoint.

The dedicated **Verify public observability integrations** workflow runs when installed or when tracing code changes on trusted main, and can be explicitly rerun manually. It uses the previously captured genuine canonical public smoke result, allocates a new verification ID and submits only a clearly labeled historical summary span—**zero fresh model calls**. With the existing configured database secret, it applies the idempotent bundled schema and reads the stored report back. With existing Langfuse keys, it verifies the submitted summary trace identity. It never stages the replay as a new quality benchmark. Status values are honest: `not_configured`, `failed`, `stored` (commit succeeded but readback not confirmed), `submitted_unconfirmed`, `verified`, or `blocked_by_public_guard`.

Run the same verification explicitly from your configured local environment:

```sh
uv run --extra postgres --extra langfuse python -m evalgate verify-public-observability \
  --report web/public/data/run_20261229-232816-603cda.json \
  --output reports/observability-verification.json --migrate-schema
```

A successful local SDK/double test is not confirmation of hosted service access. Only the hosted verification outcome can confirm those credentials and services.

## Optional DeepEval SDK

EvalGate's workflow and Python evaluation runner use their own validated metrics and optional provider judge, not DeepEval. The optional SDK can still be installed. Its pytest plugin is disabled in this repository's tests because it auto-imports telemetry before test fixtures and the locked version's old Sentry profiling option is incompatible with Sentry 3.1. For deliberate DeepEval use, explicitly opt out before importing it (the locked SDK imports successfully with these options):

```sh
DEEPEVAL_TELEMETRY_OPT_OUT=1 DEEPEVAL_DISABLE_DOTENV=1 DEEPEVAL_UPDATE_WARNING_OPT_OUT=1 \
  uv run --extra deepeval python -c 'import deepeval'
```
