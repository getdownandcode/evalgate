-- EvalGate PostgreSQL schema for storing evaluation runs and per-case results.
-- Works on Neon, Supabase, RDS, or local PostgreSQL 15+.

CREATE TABLE IF NOT EXISTS eval_runs (
    run_id TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    adapter TEXT NOT NULL,
    target_url TEXT,
    git_sha TEXT,
    git_branch TEXT,
    pr_number INTEGER,
    is_baseline BOOLEAN NOT NULL DEFAULT FALSE,
    dataset_name TEXT NOT NULL,
    total_cases INTEGER NOT NULL,
    passed_gate BOOLEAN NOT NULL,
    judge_enabled BOOLEAN NOT NULL DEFAULT FALSE,
    judge_model TEXT,
    langfuse_trace_url TEXT,
    metrics_json JSONB NOT NULL,
    gate_results_json JSONB NOT NULL,
    worst_case_json JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    report_json JSONB
);

CREATE INDEX IF NOT EXISTS idx_eval_runs_created_at ON eval_runs (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_eval_runs_baseline ON eval_runs (is_baseline, created_at DESC);

CREATE TABLE IF NOT EXISTS eval_case_results (
    id BIGSERIAL PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES eval_runs(run_id) ON DELETE CASCADE,
    case_id TEXT NOT NULL,
    category TEXT NOT NULL,
    answerable BOOLEAN NOT NULL,
    safety_type TEXT,
    passed BOOLEAN NOT NULL,
    answer TEXT NOT NULL,
    answer_model TEXT,
    abstained BOOLEAN NOT NULL DEFAULT FALSE,
    expected_pages_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    retrieved_pages_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    citations_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    tools_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    scores_json JSONB NOT NULL,
    failure_reasons_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    latency_ms DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    tokens_total INTEGER NOT NULL DEFAULT 0,
    cost_usd DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    usage_estimated BOOLEAN NOT NULL DEFAULT TRUE,
    langfuse_trace_url TEXT,
    error TEXT
);

CREATE INDEX IF NOT EXISTS idx_eval_case_results_run_id ON eval_case_results (run_id);
CREATE INDEX IF NOT EXISTS idx_eval_case_results_case_id ON eval_case_results (case_id);

-- Non-destructive migration for existing installs; new rows preserve the complete report.
ALTER TABLE eval_runs ADD COLUMN IF NOT EXISTS report_json JSONB;
