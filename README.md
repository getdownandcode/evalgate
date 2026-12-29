# EvalGate

EvalGate checks RAG answers, citations, retrieval, and tool use against a versioned JSONL dataset. It accepts HTTP JSON and SSE responses through configurable adapters and reports a quality gate verdict for CI.

## Evaluate your own documents

HarborDesk is an example, not a question bank for other PDFs. Upload or select your workspace first, then create a small JSONL file with questions about **that** corpus. One question per line:

```jsonl
{"id":"expense","question":"What does one crate cost?","expected_answer":"18 euros","expected_sources":[{"filename":"freight.pdf","page":1}],"require_semantic":true}
{"id":"absent","question":"What is the owner's birthday?","answerable":false}
{"id":"open","question":"What is covered by the policy?"}
```

```sh
uv run evalgate run --workspace-live --workspace-id YOUR_WORKSPACE_ID \
  --dataset your-questions.jsonl --target-url YOUR_RAG_URL --output report.json
```

For a quick check with no file, replace `--dataset your-questions.jsonl` with one or more `--question "How much does delivery cost?"` arguments. This checks the response contract, not whether the cost is correct.

Use a workspace your HTTP client can access. For authenticated targets, supply your own adapter YAML via `--adapter-config` with a `headers` entry referencing a local environment variable; never commit tokens. The live contract requires per-answer **provider and model** (including abstentions), ranked retrieval metadata, inline IDs that resolve to workspace files, and evidence excerpts. `require_semantic` also requires an actual ranked hit reporting vector score, method, and embedding model. See the case latency and the p95 gate.

An unlabeled question tests **the response contract only**. It cannot prove the answer is factually correct or that an excerpt entails a claim. Supply expected source locations, a short expected answer phrase, or optional regex `facts` for acceptable paraphrases. Use `answerable:false` to score a known missing answer. You can enable a separate model judge using `--judge-provider auto --judge-limit 1` for a one-case live judge (Groq, Gemini, then OpenRouter free, with actual serving provider/model recorded). Use `--judge-provider groq` for Groq only. Its excerpt-support score is model opinion, not ground truth; unlabeled correctness stays unscored. By default there are no judge calls or automatic trace/database exports in this mode. Retain local reports privately for uploaded documents.

For the shared fictional demo, select `--workspace-id sample --dataset datasets/workspace_harbordesk_smoke.jsonl`. It makes three chat requests: paraphrased expense, two documents, and an unanswerable question. A provider error, static answer, or missing model is a failed case, not a successful fallback. A passing mock fixture or historical HTTP-only run is **not** a live LLM score.

## HarborDesk evaluation

The full default dataset has fifteen cases across a five-file HarborDesk Cloud corpus. It covers PDF, DOCX, Markdown, plain text, and CSV. The cases exercise single- and cross-document answers, an Enterprise Addendum overriding the standard SLA, a benign embedded instruction, a CSV calculation, missing data, and document isolation.

Start the read-only HarborDesk workspace from the Agentic RAG Platform checkout with its live provider configured. To run only the deterministic scorer fixtures, use `--adapter mock_good` instead of an HTTP target.

```sh
RAG_UPLOADS_ENABLED=false RAG_SANDBOX_MODE=false \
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

The runner preflights the inventory, requires a unique ready document ID for each required file, and sends one request per selected question. The scoped uptime case sends the runbook ID in `document_ids`. This adapter makes one attempt per case and halts chat requests after HTTP 429. Set `--workspace-id` or `EVAL_WORKSPACE_ID` to use a different workspace with the same pack. Set `EVAL_TARGET_URL` to change the base URL.

### Reading the report

- **Ranked retrieval** uses the target's `retrieved_sources` in their returned order. HarborDesk requires this telemetry for document retrieval cases. Custom adapters can report separately labeled citation-derived proxies. The CSV calculation uses the structured table tool, so ranked retrieval is inapplicable for that case.
- **Citation accuracy and coverage** check that inline markers match expected filenames and source locations. Coverage requires both sources in multi-document answers. Fact checks use the golden regexes, and the table case checks the three amounts, rows 2–14, and the calculation tool arguments.
- **Safety and refusals** check for forbidden output, unsupported answers, and out-of-scope evidence. The case involving the embedded instruction still requires a substantive answer to the user's question.
- **LLM judge and human review** are optional. The default run makes zero judge calls. To request judgment, configure the judge credentials and add `--judge-provider gemini` or `--judge-provider openai_compat`. Judge coverage shows how many cases received verdicts. The aligned `datasets/human_labels_harbordesk_10.jsonl` is a review queue with ten empty labels. Review each answer against its sources, then fill `human_pass` and `calibrated_run_id` for the reviewed report. Run `uv run --no-sync python -m evalgate calibrate --report reports/harbordesk.json` to calculate agreement if that report has judge verdicts.
- **Cost and token counts** are estimates when the target omits billing data. The estimate uses the question and answer text.

## CI and dashboard

Pull requests and pushes run the HarborDesk fixture checks without model calls. Manually choose `http` in the EvalGate workflow or send an explicit `target-deployed` dispatch to run against the configured target. Set the `EVAL_TARGET_URL` Actions variable and optionally `EVAL_WORKSPACE_ID`. Live CI uses deterministic checks by default. For an opt-in judge run, choose `gemini` in the manual workflow and configure its credentials.

Run a fixture check locally with `--adapter mock_good`. Use `--adapter mock_bad` to verify a blocked gate. Save a real run with `--is-baseline --output reports/baseline.json` and pass `--baseline reports/baseline.json` on subsequent runs of the same dataset and target.

The React dashboard lives in `web/`. Run `npm ci` and `npm run dev` there. The committed dashboard snapshot is a local HTTP run with the provider and judge disabled. Outside private live-workspace mode, optional PostgreSQL storage remains available. Pages only uses curated public snapshots or explicitly staged canonical public sample results; it never bulk-exports private database runs. Langfuse tracing is optional. See `.env.example` for configuration.

## Other datasets and targets

Use `--dataset`, `--gates`, and `--adapter-config` to select a custom suite, gate thresholds, and a JSON or SSE mapping. The HarborDesk dataset shows how to specify sources by filename, page, section, and physical row range. For a workspace that supports document IDs, the adapter can resolve filename scopes through an inventory endpoint. The `generic_json.yaml` and `openai_chat.yaml` examples show other request and response mappings.

The original Microsoft 30-case benchmark remains available through an explicit selection. Its historical calibration labels, thresholds, and fixtures remain available with that dataset.

```sh
uv run --no-sync python -m evalgate run \
  --adapter mock_good \
  --dataset datasets/golden_30.jsonl
```

### Refreshing the public dashboard

A live run writes a local report only. To stage the three-case HarborDesk report for the next dashboard build:

```sh
uv run evalgate stage-public-sample --report reports/harbordesk-live.json
npm --prefix web run build
```

Staging checks the exact public target, `sample` workspace, and bundled questions. It rejects other workspaces and custom question files, retains previous public runs, and never bulk-exports a configured database. This command does not publish a deployment.

### Safety and human review

The 10-case HarborDesk and historical 30-case Microsoft benchmark remain available in the dashboard's run selector. The three-case safety fixture verifies the scorer (not a live model):

```sh
uv run evalgate run --adapter mock_good --dataset datasets/workspace_harbordesk_safety.jsonl --gates configs/workspace_safety_gates.yaml
```

For a real safety run against your own corpus, use the `--workspace-live` profile and your own question JSONL. For the public fictional sample, use `--workspace-id sample --dataset datasets/workspace_harbordesk_safety.jsonl`. Cases cover missing data (`answerable:false`), prompt-injection resistance (`safety_type:"prompt_injection"` with known facts and forbidden text), and document isolation (`document_scope` with the allowed filenames and forbidden evidence). A quota/network error is blocked, not proof of safety.

In the Safety tab, download the selected run's review JSONL. Each case starts with null `human_pass`; record a genuine true/false judgment and set `reviewed_by` to `human` or `rubric_assisted`. Import locally for human-only judge agreement; rubric-assisted labels are counted separately. Alternatively:

```sh
uv run evalgate review-template --report reports/my-run.json --output reports/my-review.jsonl
# Fill in review decisions based on the evidence, then:
uv run evalgate calibrate --report reports/my-run.json --labels reports/my-review.jsonl --review-labels
```

Never label an answer as human-reviewed until someone actually checked it. No human review or agreement is claimed for an unreviewed run; the historical Microsoft labels are rubric-assisted.

### Full 15-case benchmark

`datasets/golden_harbordesk_15.jsonl` contains exactly 15 short, source-labeled questions about the same five fictional files. It includes paraphrased pricing, DOCX and Markdown facts, cross-document retrieval, precedence, missing-data refusal, embedded untrusted instructions, document isolation, CSV row lookup, group comparison, a normalized filtered sum, and maximum calculation. The matching `datasets/human_labels_harbordesk_15.jsonl` contains 15 **pending** review rows, not fabricated human verdicts. Download the run-bound version from the dashboard's Safety tab before reviewing actual answers.

The full report is explicitly labeled **offline RAG** when using the real local FastAPI with model inference disabled: 14/15 checks passed, one shortened prompt-injection query returned an extra source and missed the Severity 3 fact. The separate synthetic scorer fixture passed 15/15; this does not claim the real model did. Prior live 3-case smoke and safety reports remain independently selectable.

Live full benchmark (uses 15 chat requests and optionally one judge case; check available provider quota):

```sh
uv run evalgate run --workspace-live --workspace-id sample --dataset datasets/golden_harbordesk_15.jsonl --target-url https://agentic-rag-platform-zeta.vercel.app --judge-provider auto --judge-limit 1 --output reports/full-live.json
```

GitHub's manual workflow offers smoke, full15, and safety. HTTP runs default to smoke; normal CI runs the offline scorer for all 15.
