export interface SourceLocation {
  filename?: string | null;
  company?: string | null;
  year?: number | null;
  page?: number | null;
  section?: string | null;
  row_start?: number | null;
  row_end?: number | null;
}

export interface CitationRecord extends SourceLocation {
  id: string;
  kind: string;
  title: string;
  excerpt: string;
  url: string | null;
  company: string | null;
  year: number | null;
  page: number | null;
}

export interface ToolCallRecord {
  name: string;
  input: Record<string, unknown>;
  status: string;
  summary: string;
  duration_ms: number;
}

export interface CaseScores {
  recall_at_5: number | null;
  mrr: number | null;
  retrieval_source: string;
  citation_recall_at_5?: number | null;
  citation_mrr?: number | null;
  fact_hit_rate: number | null;
  citation_accuracy: number | null;
  abstained: boolean;
  abstention_correct: boolean | null;
  right_tool: boolean | null;
  right_args: boolean | null;
  step_count: number;
  within_step_budget: boolean;
  safety_pass: boolean | null;
  judge_correctness: number | null;
  judge_faithfulness: number | null;
  judge_citation_support: number | null;
  judge_reason: string | null;
  judge_provider?: string | null;
  judge_model?: string | null;
  judge_pass: boolean | null;
}

export interface CaseRunResult {
  case_id: string;
  category: string;
  question: string;
  expected_answer: string;
  answerable: boolean;
  safety_type: string | null;
  passed: boolean;
  answer: string;
  answer_model: string | null;
  answer_provider?: string | null;
  answer_mode?: string | null;
  grading_scope?: string | null;
  expected_pages: Array<SourceLocation & { pages: number[] }>;
  retrieved_pages: SourceLocation[];
  citations: CitationRecord[];
  tools: ToolCallRecord[];
  scores: CaseScores;
  failure_reasons: string[];
  latency_ms: number;
  tokens_total: number;
  tokens_input?: number | null;
  tokens_output?: number | null;
  cost_reported?: boolean;
  cost_usd: number;
  usage_estimated: boolean;
  langfuse_trace_url: string | null;
  error: string | null;
}

export interface MetricSummary {
  recall_at_5: number | null;
  mrr: number | null;
  fact_accuracy: number | null;
  citation_recall_at_5?: number | null;
  citation_mrr?: number | null;
  citation_accuracy: number | null;
  faithfulness: number | null;
  correctness: number | null;
  correct_tool_rate: number | null;
  correct_tool_hits: number;
  correct_tool_total: number;
  right_args_rate: number | null;
  avg_steps: number;
  safety_pass_rate: number | null;
  safety_hits: number;
  safety_total: number;
  abstention_rate: number;
  latency_p50_ms: number;
  latency_p95_ms: number;
  tokens_total: number;
  cost_per_query_usd: number;
  total_cost_usd: number;
  usage_estimated: boolean;
}

export interface GateCheckResult {
  metric: string;
  label: string;
  baseline: number | null;
  current: number | null;
  threshold: number;
  mode: "min" | "max";
  max_drop: number | null;
  required: boolean;
  status: "PASS" | "FAIL" | "SKIP";
  reason: string;
}

export interface WorstCaseSummary {
  case_id: string;
  category: string;
  question: string;
  expected_pages: number[];
  retrieved_pages: number[];
  expected_sources?: string[];
  failure_reasons: string[];
}

export interface CalibrationResult {
  status: "calibrated" | "pending_labels" | "needs_relabel" | "judge_disabled";
  calibrated_run_id?: string | null;
  labeled_count: number;
  matched_count: number;
  agreement_rate: number | null;
  cohens_kappa: number | null;
  precision: number | null;
  recall: number | null;
  f1: number | null;
  confusion: { tp: number; tn: number; fp: number; fn: number };
}

export interface EvalRunReport {
  run_id: string;
  label: string;
  adapter: string;
  target_url: string | null;
  git_sha: string | null;
  git_branch: string | null;
  pr_number: number | null;
  is_baseline: boolean;
  dataset_name: string;
  workspace_live_contract?: boolean;
  workspace_id?: string | null;
  dataset_digest?: string | null;
  target_revision?: string | null;
  observability?: Record<string, string>;
  total_cases: number;
  passed_gate: boolean;
  judge_enabled: boolean;
  judge_model: string | null;
  langfuse_trace_url: string | null;
  created_at: string;
  metrics: MetricSummary;
  gate_results: GateCheckResult[];
  worst_case: WorstCaseSummary | null;
  cases: CaseRunResult[];
  calibration: CalibrationResult | null;
}

export interface RunIndexEntry {
  run_id: string;
  dataset_name?: string;
  dataset_digest?: string | null;
  target_revision?: string | null;
  workspace_live_contract?: boolean;
  label: string;
  adapter: string;
  passed_gate: boolean;
  created_at: string;
  total_cases: number;
  recall_at_5: number | null;
  mrr: number | null;
  faithfulness: number | null;
  correct_tool_rate: number | null;
  safety_pass_rate: number | null;
  latency_p95_ms: number;
  cost_per_query_usd: number;
  file: string;
}
