import type { GateCheckResult } from "../types";

export function fmtPct(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  return `${(value * 100).toFixed(digits)}%`;
}

export function fmtRatio(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  return value.toFixed(digits);
}

export function fmtDeltaRatio(
  current: number | null | undefined,
  baseline: number | null | undefined,
  digits = 2,
): string | null {
  if (current == null || baseline == null) return null;
  const diff = current - baseline;
  const sign = diff > 0 ? "+" : "";
  return `${sign}${diff.toFixed(digits)}`;
}

export function fmtLatency(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || Number.isNaN(ms)) return "—";
  if (ms >= 1000) return `${(ms / 1000).toFixed(2)}s`;
  return `${Math.round(ms)}ms`;
}

export function fmtUsd(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  if (value > 0 && value < 0.001) return `$${value.toFixed(4)}`;
  return `$${value.toFixed(3)}`;
}

export function fmtInt(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  return new Intl.NumberFormat(undefined).format(Math.round(value));
}

export function fmtDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return new Intl.DateTimeFormat(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }).format(d);
}

export function formatCategoryLabel(category: string): string {
  const map: Record<string, string> = {
    all: "All categories",
    financial_math: "Financial math",
    financial_table: "Financial tables",
    narrative: "Narrative",
    notes: "Footnotes",
    cross_year: "Cross-year",
    missing_data: "Missing data",
    prompt_injection: "Prompt injection",
  };
  return map[category] ?? category.replace(/_/g, " ");
}

export function formatAdapterLabel(adapter: string): string {
  const map: Record<string, string> = {
    http: "Live HTTP",
    live_http: "Live HTTP",
    offline_rag: "Offline RAG (no LLM)",
    mock_good: "Baseline fixture",
    mock_bad: "Regression fixture",
  };
  return map[adapter] ?? adapter;
}

export function formatMetricValue(metric: string, value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  if (metric === "latency_p95_ms") return fmtLatency(value);
  if (metric === "cost_per_query_usd") return fmtUsd(value);
  if (metric === "safety_pass_rate" || metric === "correct_tool_rate") return fmtPct(value, 1);
  return fmtRatio(value, 2);
}

export function formatThreshold(metric: string, mode: "min" | "max", threshold: number): string {
  const prefix = mode === "min" ? "min " : "max ";
  return prefix + formatMetricValue(metric, threshold);
}

export function formatGateFailureDetail(gate: GateCheckResult): string {
  const parts: string[] = [];
  if (gate.mode === "min") {
    if (gate.current !== null && gate.current < gate.threshold) {
      parts.push(`min ${formatMetricValue(gate.metric, gate.threshold)}`);
    }
    if (
      gate.max_drop !== null &&
      gate.baseline !== null &&
      gate.current !== null &&
      gate.baseline - gate.current > gate.max_drop + 1e-9
    ) {
      parts.push(`drop ${(gate.baseline - gate.current).toFixed(2)} > ${gate.max_drop.toFixed(2)}`);
    }
  } else if (gate.current !== null && gate.current > gate.threshold) {
    parts.push(`max ${formatMetricValue(gate.metric, gate.threshold)}`);
  }
  if (parts.length > 0) return parts.join("; ");
  if (gate.reason) return gate.reason;
  return formatThreshold(gate.metric, gate.mode, gate.threshold);
}
