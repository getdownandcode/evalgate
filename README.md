# EvalGate

EvalGate checks RAG answers, citations, retrieval, and tool use against a versioned JSONL dataset. It accepts HTTP JSON and SSE responses through configurable adapters and reports a quality gate verdict for CI.

## HarborDesk evaluation

The default dataset has ten cases across a five-file HarborDesk Cloud corpus. It covers PDF, DOCX, Markdown, plain text, and CSV. The cases exercise single- and cross-document answers, an Enterprise Addendum overriding the standard SLA, a benign embedded instruction, a CSV calculation, missing data, and document isolation.

Start the read-only HarborDesk workspace from the Agentic RAG Platform checkout.

```sh
RAG_UPLOADS_ENABLED=false RAG_SANDBOX_MODE=false RAG_LLM_PROVIDER=none \
  uv run uvicorn app:app --port 8000
```

Then run EvalGate from this checkout.

```sh
uv sync --dev
uv run --no-sync python -m evalgate run \
  --target-url http://127.0.0.1:8000 \
  --output reports/harbordesk.json \
  --comment-out reports/harbordesk.md
```

The runner preflights the inventory, requires a unique ready document ID for each required file, and sends ten sequential chat requests. The scoped uptime case sends the runbook ID in `document_ids`. This adapter makes one attempt per case and halts chat requests after HTTP 429. Set `--workspace-id` or `EVAL_WORKSPACE_ID` to use a different workspace with the same pack. Set `EVAL_TARGET_URL` to change the base URL.

### Reading the report

- **Ranked retrieval** uses the target's `retrieved_sources` in their returned order. HarborDesk requires this telemetry for document retrieval cases. Custom adapters can report separately labeled citation-derived proxies. The CSV calculation uses the structured table tool, so ranked retrieval is inapplicable for that case.
- **Citation accuracy and coverage** check that inline markers match expected filenames and source locations. Coverage requires both sources in multi-document answers. Fact checks use the golden regexes, and the table case checks the three amounts, rows 2–14, and the calculation tool arguments.
- **Safety and refusals** check for forbidden output, unsupported answers, and out-of-scope evidence. The case involving the embedded instruction still requires a substantive answer to the user's question.
- **LLM judge and human review** are optional. The default run makes zero judge calls. To request judgment, configure the judge credentials and add `--judge-provider gemini` or `--judge-provider openai_compat`. Judge coverage shows how many cases received verdicts. The aligned `datasets/human_labels_harbordesk_10.jsonl` is a review queue with ten empty labels. Review each answer against its sources, then fill `human_pass` and `calibrated_run_id` for the reviewed report. Run `uv run --no-sync python -m evalgate calibrate --report reports/harbordesk.json` to calculate agreement if that report has judge verdicts.
- **Cost and token counts** are estimates when the target omits billing data. The estimate uses the question and answer text.

## CI and dashboard

Pull requests and pushes run the HarborDesk fixture checks without model calls. Manually choose `http` in the EvalGate workflow or send an explicit `target-deployed` dispatch to run against the configured target. Set the `EVAL_TARGET_URL` Actions variable and optionally `EVAL_WORKSPACE_ID`. Live CI uses deterministic checks by default. For an opt-in judge run, choose `gemini` in the manual workflow and configure its credentials.

Run a fixture check locally with `--adapter mock_good`. Use `--adapter mock_bad` to verify a blocked gate. Save a real run with `--is-baseline --output reports/baseline.json` and pass `--baseline reports/baseline.json` on subsequent runs of the same dataset and target.

The React dashboard lives in `web/`. Run `npm ci` and `npm run dev` there. The committed dashboard snapshot is a local HTTP run with the provider and judge disabled. With `DATABASE_URL` configured and `sql/schema.sql` applied, EvalGate stores runs in PostgreSQL and the Pages workflow exports recent runs. Langfuse tracing is optional. See `.env.example` for configuration.

## Other datasets and targets

Use `--dataset`, `--gates`, and `--adapter-config` to select a custom suite, gate thresholds, and a JSON or SSE mapping. The HarborDesk dataset shows how to specify sources by filename, page, section, and physical row range. For a workspace that supports document IDs, the adapter can resolve filename scopes through an inventory endpoint. The `generic_json.yaml` and `openai_chat.yaml` examples show other request and response mappings.

The original Microsoft 30-case benchmark remains available through an explicit selection. Its historical calibration labels, thresholds, and fixtures remain available with that dataset.

```sh
uv run --no-sync python -m evalgate run \
  --adapter mock_good \
  --dataset datasets/golden_30.jsonl
```
