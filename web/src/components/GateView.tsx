import { AlertTriangle, ArrowRight } from "lucide-react";
import type { CaseRunResult, EvalRunReport, RunIndexEntry } from "../types";
import {
  formatAdapterLabel,
  formatGateFailureDetail,
  formatMetricValue,
  formatThreshold,
  fmtDateTime,
  fmtDeltaRatio,
  fmtLatency,
  fmtPct,
  fmtRatio,
  fmtUsd,
} from "../lib/format";
import { findGate, observabilityLabel, safeReportUrl } from "../lib/report";
import { MetricChart } from "./MetricChart";
import { StatusBadge } from "./StatusBadge";

interface GateViewProps {
  current: EvalRunReport;
  baseline: EvalRunReport | null;
  displayLabel?: string;
  onInspectCase: (item: CaseRunResult) => void;
  fullBenchmark?: RunIndexEntry;
  liveChecks: RunIndexEntry[];
  onSelectRun: (file:string) => void;
}

export function GateView({ current, baseline, displayLabel, onInspectCase, fullBenchmark, liveChecks, onSelectRun }: GateViewProps) {
  const m = current.metrics;
  const labeledCases = current.cases.filter((item) => item.grading_scope === "contract + supplied labels").length;
  const b = baseline?.metrics ?? null;
  const worstCaseObj = current.worst_case
    ? current.cases.find((c) => c.case_id === current.worst_case?.case_id) ?? null
    : null;
  const gateNote = (metric: string, measured: unknown) => {
    const gate = findGate(current, metric);
    return gate ? formatThreshold(gate.metric, gate.mode, gate.threshold)
      : typeof measured === "number" && Number.isFinite(measured) ? "Reported · not gated" : "Not measured";
  };
  const gateFailed = (metric: string) => findGate(current, metric)?.status === "FAIL";
  const hasRecordedBaseline = current.gate_results.some(g => typeof g.baseline === "number");
  const comparisonLabel = baseline
    ? `vs ${baseline.label} (${formatAdapterLabel(baseline.adapter)})`
    : hasRecordedBaseline ? "vs recorded baseline" : "thresholds only (no compatible baseline)";
  const passedCases = current.cases.filter(c=>c.passed).length;
  const faithfulnessMeasured = typeof m.faithfulness === "number" && Number.isFinite(m.faithfulness);
  const tokenNote = current.adapter.startsWith("mock_") ? "fixture usage" : m.usage_estimated === true ? "estimated token usage"
    : m.usage_estimated === false ? "reported token usage" : "token usage not recorded";
  const costNote = current.adapter === "offline_rag" ? "inference disabled"
    : current.cases.every(c=>c.cost_reported===true) ? "reported cost" : "estimated or unrecorded cost";
  const targetUrl = safeReportUrl(current.target_url);
  const traceUrl = safeReportUrl(current.langfuse_trace_url);

  return (
    <div className="motion-enter space-y-6">
      {liveChecks.some(r=>r.run_id!==current.run_id) && (
        <div className="surface-card p-3 flex flex-wrap gap-2 items-center">
          <span className="text-xs" style={{color:"var(--color-text-secondary)"}}>Verified live checks:</span>
          {liveChecks.filter(r=>r.run_id!==current.run_id).map(r=>(
            <button className="rounded border px-2 py-1 text-xs hover:underline" key={r.run_id} onClick={()=>onSelectRun(r.file)}>{r.label} · {r.total_cases} cases</button>
          ))}
        </div>
      )}
      {fullBenchmark && fullBenchmark.run_id !== current.run_id && (
        <section className="surface-card p-4 flex flex-wrap items-center gap-3 justify-between">
          <div>
            <h2 className="text-sm font-medium">Full HarborDesk benchmark · {fullBenchmark.total_cases} questions</h2>
            <p className="mt-1 text-xs" style={{color:"var(--color-text-secondary)"}}>Open the complete evaluation, with its own offline/live verdict and review queue.</p>
          </div>
          <button className="rounded border px-3 py-2 text-xs" onClick={()=>onSelectRun(fullBenchmark.file)}>View {fullBenchmark.total_cases}-case benchmark</button>
        </section>
      )}
      <section
        className={`surface-card p-5 ${current.passed_gate ? "surface-card-pass" : "surface-card-fail"}`}
        aria-label="Quality gate verdict"
      >
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2.5">
              <StatusBadge status={current.passed_gate ? "PASS" : "BLOCKED"} label={current.passed_gate ? "Passed" : "Blocked"} />
              <span
                className="font-mono-num border px-2 py-0.5 text-xs"
                style={{
                  borderRadius: "var(--radius-badge)",
                  borderColor: "var(--color-border-hairline)",
                  color: "var(--color-text-secondary)",
                }}
              >
                {formatAdapterLabel(current.adapter)}
              </span>
              <span className="font-mono-num text-xs" style={{ color: "var(--color-text-muted)" }}>
                {passedCases}/{current.total_cases} cases passed · {fmtDateTime(current.created_at)}
              </span>
            </div>
            <h1
              className="mt-3 text-2xl font-medium tracking-tight"
              style={{ color: "var(--color-text-primary)", letterSpacing: "-0.02em", lineHeight: 1.2 }}
            >
              {displayLabel || current.label}
            </h1>
            <p className="mt-1.5 max-w-[68ch] text-sm" style={{ color: "var(--color-text-secondary)" }}>
              {current.passed_gate
                ? baseline
                  ? "All required configured gates passed against the compatible recorded baseline."
                  : "All required checks passed for this question set."
                : "One or more required quality gates failed. See the Gate column below for the exact failing rule."}
            </p>
            <p className="mt-2 text-xs" style={{ color: "var(--color-text-muted)" }}>
              {current.workspace_live_contract
                ? `Live model contract. ${labeledCases} labeled · ${current.total_cases - labeledCases} contract-only. Factual correctness is not scored for unlabeled questions.`
                : current.adapter === "offline_rag"
                  ? "Actual local RAG API benchmark with inference disabled. This measures retrieval, citations and deterministic answers, not live LLM quality."
                  : current.adapter === "live_http"
                  ? "HTTP target run. This profile did not require a live model for each answer."
                  : "Offline model fixture. These checks do not measure live LLM answer quality."}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {traceUrl && (
              <a
                href={traceUrl}
                target="_blank"
                rel="noreferrer"
                className="pressable inline-flex items-center gap-1.5 border px-3 py-1.5 text-xs font-medium"
                style={{
                  borderRadius: "var(--radius-control)",
                  borderColor: "var(--color-border-strong)",
                  backgroundColor: "var(--color-accent-subtle)",
                  color: "var(--color-accent-solid)",
                }}
              >
                <span>Open recorded Langfuse trace</span>
                <ArrowRight className="h-3.5 w-3.5 shrink-0" strokeWidth={1.5} aria-hidden="true" />
              </a>
            )}
            {targetUrl && current.adapter !== "offline_rag" && (
              <a
                href={targetUrl}
                target="_blank"
                rel="noreferrer"
                className="pressable inline-flex items-center gap-1.5 border px-3 py-1.5 text-xs font-medium"
                style={{
                  borderRadius: "var(--radius-control)",
                  borderColor: "var(--color-border-hairline)",
                  backgroundColor: "var(--color-bg-elevated)",
                  color: "var(--color-text-primary)",
                }}
              >
                <span>Open target agent</span>
                <ArrowRight className="h-3.5 w-3.5 shrink-0" strokeWidth={1.5} aria-hidden="true" />
              </a>
            )}
          </div>
        </div>
      </section>

      <section className="surface-card p-4" aria-label="Run provenance">
        <h2 className="text-sm font-medium">Run provenance</h2>
        <dl className="mt-3 grid gap-3 text-xs sm:grid-cols-2 lg:grid-cols-4">
          <div><dt style={{color:"var(--color-text-muted)"}}>Dataset version</dt>
            <dd className="font-mono-num mt-1 break-all">{current.dataset_name}</dd></div>
          <div><dt style={{color:"var(--color-text-muted)"}}>Tested target revision</dt>
            <dd className="font-mono-num mt-1 break-all" title={current.target_revision ?? undefined}>
              {current.target_revision ? current.target_revision.slice(0, 12) : "Not recorded"}</dd></div>
          <div><dt style={{color:"var(--color-text-muted)"}}>PostgreSQL persistence</dt>
            <dd className="mt-1">{observabilityLabel(current.observability?.postgres)}</dd></div>
          <div><dt style={{color:"var(--color-text-muted)"}}>Langfuse trace status</dt>
            <dd className="mt-1">{observabilityLabel(current.observability?.langfuse)}</dd></div>
        </dl>
        <p className="mt-3 text-xs" style={{color:"var(--color-text-muted)"}}>
          Evaluation run <code>{current.run_id}</code>{current.git_sha ? <> · Evaluator revision <code title={current.git_sha}>{current.git_sha.slice(0,12)}</code></> : null}.
          Historical reports without runtime provenance do not establish successful storage or tracing.
        </p>
      </section>

      <section className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-5" aria-label="Key metrics">
        <KpiCard
          label="Recall@5"
          value={fmtRatio(m.recall_at_5, 2)}
          delta={fmtDeltaRatio(m.recall_at_5, b?.recall_at_5, 2)}
          note={gateNote("recall_at_5",m.recall_at_5)}
          failed={gateFailed("recall_at_5")}
        />
        <KpiCard
          label="MRR"
          value={fmtRatio(m.mrr, 2)}
          delta={fmtDeltaRatio(m.mrr, b?.mrr, 2)}
          note={gateNote("mrr",m.mrr)}
          failed={gateFailed("mrr")}
        />
        <KpiCard
          label={faithfulnessMeasured ? "Faithfulness" : "Citation accuracy"}
          value={faithfulnessMeasured ? fmtRatio(m.faithfulness, 2) : fmtPct(m.citation_accuracy, 0)}
          delta={
            faithfulnessMeasured
              ? fmtDeltaRatio(m.faithfulness, b?.faithfulness, 2)
              : fmtDeltaRatio(m.citation_accuracy, b?.citation_accuracy, 2)
          }
          note={faithfulnessMeasured ? `${current.judge_enabled ? "LLM judge" : "Fixture score"} · ${gateNote("faithfulness",m.faithfulness)}` : `Deterministic · ${gateNote("citation_accuracy",m.citation_accuracy)}`}
          failed={gateFailed(faithfulnessMeasured ? "faithfulness" : "citation_accuracy")}
        />
        <KpiCard
          label="Correct tool"
          value={m.correct_tool_total > 0 ? `${m.correct_tool_hits}/${m.correct_tool_total}` : "—"}
          delta={fmtPct(m.correct_tool_rate, 0)}
          note={gateNote("correct_tool_rate",m.correct_tool_rate)}
          failed={gateFailed("correct_tool_rate")}
        />
        <KpiCard
          label="p95 latency / cost"
          value={fmtLatency(m.latency_p95_ms)}
          delta={`${fmtUsd(m.cost_per_query_usd)}/q`}
          note={`${tokenNote} · ${costNote} · ${gateNote("latency_p95_ms",m.latency_p95_ms)}`}
          failed={gateFailed("latency_p95_ms") || gateFailed("cost_per_query_usd")}
        />
      </section>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)]">
        <section className="surface-card overflow-hidden" aria-labelledby="gate-table-heading">
          <div className="flex flex-wrap items-baseline justify-between gap-2 px-5 pt-5 pb-3">
            <h2 id="gate-table-heading" className="text-sm font-medium" style={{ color: "var(--color-text-primary)" }}>
              Gate comparison
            </h2>
            <span className="font-mono-num text-xs" style={{ color: "var(--color-text-muted)" }}>
              {comparisonLabel}
            </span>
          </div>
          <div className="scroll-region" tabIndex={0} role="region" aria-label="Gate comparison table">
            <table className="w-full border-collapse text-start text-sm">
              <thead>
                <tr style={{ borderBottom: "1px solid var(--color-border-hairline)", color: "var(--color-text-muted)" }}>
                  <th scope="col" className="px-5 py-2.5 text-start text-xs font-medium">Metric</th>
                  <th scope="col" className="px-3 py-2.5 text-end text-xs font-medium">Baseline</th>
                  <th scope="col" className="px-3 py-2.5 text-end text-xs font-medium">This run</th>
                  <th scope="col" className="px-3 py-2.5 text-end text-xs font-medium">Gate</th>
                  <th scope="col" className="px-5 py-2.5 text-end text-xs font-medium">Status</th>
                </tr>
              </thead>
              <tbody>
                {current.gate_results.map((gate) => (
                  <tr
                    key={gate.metric}
                    style={{ borderBottom: "1px solid var(--color-border-hairline)" }}
                  >
                    <td className="px-5 py-3 text-sm" style={{ color: "var(--color-text-primary)" }}>
                      {gate.label}
                    </td>
                    <td className="font-mono-num px-3 py-3 text-end text-xs" style={{ color: "var(--color-text-muted)" }}>
                      {formatMetricValue(gate.metric, gate.baseline)}
                    </td>
                    <td
                      className="font-mono-num px-3 py-3 text-end text-xs font-medium"
                      style={{
                        color:
                          gate.status === "FAIL"
                            ? "var(--color-fail-fg)"
                            : "var(--color-text-primary)",
                      }}
                    >
                      {formatMetricValue(gate.metric, gate.current)}
                    </td>
                    <td className="font-mono-num px-3 py-3 text-end text-xs" style={{ color: "var(--color-text-secondary)" }}>
                      {gate.status === "FAIL" ? (
                        <div>
                          <div style={{ color: "var(--color-fail-fg)" }}>
                            {formatGateFailureDetail(gate)}
                          </div>
                          <div className="mt-0.5 text-[11px]" style={{ color: "var(--color-text-muted)" }}>
                            {formatThreshold(gate.metric, gate.mode, gate.threshold)}
                            {gate.max_drop !== null ? ` · max drop ${gate.max_drop.toFixed(2)}` : ""}
                          </div>
                        </div>
                      ) : (
                        <div>
                          {formatThreshold(gate.metric, gate.mode, gate.threshold)}
                          {gate.max_drop !== null && (
                            <div className="mt-0.5 text-[11px]" style={{ color: "var(--color-text-muted)" }}>
                              max drop {gate.max_drop.toFixed(2)}
                            </div>
                          )}
                        </div>
                      )}
                    </td>
                    <td className="px-5 py-3 text-end">
                      <StatusBadge status={gate.status} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        <div className="space-y-6">
          <MetricChart current={current} baseline={baseline} />

          {current.worst_case && (
            <section
              className="surface-card surface-card-fail p-5"
              aria-labelledby="worst-case-heading"
            >
              <div className="flex items-start justify-between gap-3">
                <div className="flex items-center gap-2">
                  <AlertTriangle className="h-4 w-4 shrink-0" style={{ color: "var(--color-fail-fg)" }} strokeWidth={1.75} aria-hidden="true" />
                  <h2 id="worst-case-heading" className="text-sm font-medium" style={{ color: "var(--color-fail-fg)" }}>
                    Worst case: {current.worst_case.case_id}
                  </h2>
                </div>
                {worstCaseObj && (
                  <button
                    type="button"
                    onClick={() => onInspectCase(worstCaseObj)}
                    className="pressable border px-2.5 py-1 text-xs font-medium"
                    style={{
                      borderRadius: "var(--radius-badge)",
                      borderColor: "var(--color-border-strong)",
                      color: "var(--color-text-primary)",
                      backgroundColor: "var(--color-bg-elevated)",
                    }}
                  >
                    Inspect case
                  </button>
                )}
              </div>
              <p className="mt-2.5 text-sm" style={{ color: "var(--color-text-primary)" }}>
                {current.worst_case.question}
              </p>
              <p className="font-mono-num mt-2 text-xs" style={{ color: "var(--color-text-secondary)" }}>
                {current.worst_case.expected_sources?.length
                  ? "Expected sources " + current.worst_case.expected_sources.join(", ")
                  : "Expected pp. " + (current.worst_case.expected_pages.join(", ") || "refusal")
                    + " · Retrieved pp. " + (current.worst_case.retrieved_pages.join(", ") || "none")}
              </p>
              {current.worst_case.failure_reasons.length > 0 && (
                <p className="mt-2 text-xs" style={{ color: "var(--color-text-muted)" }}>
                  {current.worst_case.failure_reasons[0]}
                </p>
              )}
            </section>
          )}
        </div>
      </div>
    </div>
  );
}

interface KpiCardProps {
  label: string;
  value: string;
  delta: string | null;
  note: string;
  failed: boolean;
}

function KpiCard({ label, value, delta, note, failed }: KpiCardProps) {
  return (
    <div className="surface-card p-4">
      <div className="text-xs font-medium" style={{ color: "var(--color-text-muted)" }}>
        {label}
      </div>
      <div className="mt-2 flex items-baseline justify-between gap-2">
        <span
          className="font-mono-num text-2xl font-medium tracking-tight"
          style={{ color: failed ? "var(--color-fail-fg)" : "var(--color-text-primary)" }}
        >
          {value}
        </span>
        {delta && (
          <span className="font-mono-num text-xs" style={{ color: "var(--color-text-secondary)" }}>
            {delta}
          </span>
        )}
      </div>
      <div className="mt-1.5 text-xs" style={{ color: "var(--color-text-muted)" }}>
        {note}
      </div>
    </div>
  );
}
