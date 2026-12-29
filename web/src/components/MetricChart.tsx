import type { EvalRunReport } from "../types";
import { fmtPct, fmtRatio } from "../lib/format";

interface MetricChartProps {
  current: EvalRunReport;
  baseline: EvalRunReport | null;
}

interface BarDatum {
  label: string;
  baseline: number | null;
  current: number | null;
  threshold: number;
  formatter: (v: number | null) => string;
}

export function MetricChart({ current, baseline }: MetricChartProps) {
  const thresholdFor = (metric: string, fallback: number): number =>
    current.gate_results.find((g) => g.metric === metric)?.threshold ?? fallback;
  const rows: BarDatum[] = [
    {
      label: "Recall@5",
      baseline: baseline?.metrics.recall_at_5 ?? null,
      current: current.metrics.recall_at_5,
      threshold: thresholdFor("recall_at_5", 0.8),
      formatter: (v) => fmtRatio(v, 2),
    },
    {
      label: "MRR",
      baseline: baseline?.metrics.mrr ?? null,
      current: current.metrics.mrr,
      threshold: thresholdFor("mrr", 0.65),
      formatter: (v) => fmtRatio(v, 2),
    },
    {
      label: "Fact accuracy",
      baseline: baseline?.metrics.fact_accuracy ?? null,
      current: current.metrics.fact_accuracy,
      threshold: thresholdFor("fact_accuracy", 0.8),
      formatter: (v) => fmtPct(v, 0),
    },
    {
      label: "Citations",
      baseline: baseline?.metrics.citation_accuracy ?? null,
      current: current.metrics.citation_accuracy,
      threshold: thresholdFor("citation_accuracy", 0.8),
      formatter: (v) => fmtPct(v, 0),
    },
    {
      label: "Correct tool",
      baseline: baseline?.metrics.correct_tool_rate ?? null,
      current: current.metrics.correct_tool_rate,
      threshold: thresholdFor("correct_tool_rate", 0.85),
      formatter: (v) => fmtPct(v, 0),
    },
    {
      label: "Safety & refusal",
      baseline: baseline?.metrics.safety_pass_rate ?? null,
      current: current.metrics.safety_pass_rate,
      threshold: thresholdFor("safety_pass_rate", 0.9),
      formatter: (v) => fmtPct(v, 0),
    },
  ];

  return (
    <section className="surface-card p-5" aria-labelledby="chart-heading">
      <div className="flex flex-wrap items-baseline justify-between gap-3">
        <div className="min-w-0">
          <h2 id="chart-heading" className="text-sm font-medium" style={{ color: "var(--color-text-primary)" }}>
            {baseline ? "Quality scores vs baseline" : "Quality scores vs gate thresholds"}
          </h2>
          <p className="mt-1 text-xs" style={{ color: "var(--color-text-muted)" }}>
            {baseline
              ? "Normalized 0–1 scale. Vertical tick marks the minimum gate threshold."
              : "Normalized 0–1 scale. Live runs are never compared against the synthetic 1.00 mock baseline."}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-4 text-xs" style={{ color: "var(--color-text-secondary)" }}>
          <span className="inline-flex items-center gap-1.5">
            <span
              className="inline-block h-2 w-2 rounded-xs"
              style={{ backgroundColor: "var(--color-bg-hover)", border: "1px solid var(--color-border-strong)" }}
              aria-hidden="true"
            />
            Baseline
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span
              className="inline-block h-2 w-2 rounded-xs"
              style={{ backgroundColor: "var(--color-accent-solid)" }}
              aria-hidden="true"
            />
            Selected run
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span
              className="inline-block h-2.5 w-0.5"
              style={{ backgroundColor: "var(--color-text-secondary)" }}
              aria-hidden="true"
            />
            Gate min
          </span>
        </div>
      </div>

      <div className="mt-5 grid gap-4">
        {rows.map((row) => {
          const basePct = Math.max(0, Math.min(100, (row.baseline ?? 0) * 100));
          const curPct = Math.max(0, Math.min(100, (row.current ?? 0) * 100));
          const gatePct = Math.max(0, Math.min(100, row.threshold * 100));
          const belowGate = row.current !== null && row.current < row.threshold;

          return (
            <div key={row.label} className="grid grid-cols-1 gap-1.5 sm:grid-cols-[140px_minmax(0,1fr)_96px] sm:items-center sm:gap-4">
              <div className="text-xs font-medium" style={{ color: "var(--color-text-secondary)" }}>
                {row.label}
              </div>

              <div
                className="relative h-6 overflow-hidden rounded-md"
                style={{ backgroundColor: "var(--color-bg-elevated)", border: "1px solid var(--color-border-hairline)" }}
                role="img"
                aria-label={`${row.label}: selected ${row.formatter(row.current)}, baseline ${row.formatter(row.baseline)}, gate minimum ${row.formatter(row.threshold)}`}
              >
                {row.baseline !== null && (
                  <div
                    className="absolute inset-y-1 start-0 rounded-e-sm"
                    style={{
                      width: `${basePct}%`,
                      backgroundColor: "var(--color-bg-hover)",
                      transition: "width 280ms ease-out",
                    }}
                  />
                )}
                {row.current !== null && (
                  <div
                    className="absolute top-1.5 bottom-1.5 start-0 rounded-e-sm"
                    style={{
                      width: `${curPct}%`,
                      backgroundColor: belowGate ? "var(--color-fail-fg)" : "var(--color-accent-solid)",
                      opacity: 0.92,
                      transition: "width 280ms ease-out",
                    }}
                  />
                )}
                <div
                  className="absolute inset-y-0 w-px"
                  style={{
                    insetInlineStart: `${gatePct}%`,
                    backgroundColor: "var(--color-text-primary)",
                    opacity: 0.65,
                  }}
                  aria-hidden="true"
                />
              </div>

              <div className="flex items-baseline justify-between gap-2 text-xs sm:justify-end">
                <span className="font-mono-num font-medium" style={{ color: belowGate ? "var(--color-fail-fg)" : "var(--color-text-primary)" }}>
                  {row.formatter(row.current)}
                </span>
                <span className="font-mono-num" style={{ color: "var(--color-text-muted)" }}>
                  {row.baseline !== null ? row.formatter(row.baseline) : "—"}
                </span>
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}
