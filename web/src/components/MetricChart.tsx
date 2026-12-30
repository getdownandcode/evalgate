import type { EvalRunReport } from "../types";
import { fmtPct, fmtRatio } from "../lib/format";
import { findGate } from "../lib/report";

interface MetricChartProps {
  current: EvalRunReport;
  baseline: EvalRunReport | null;
}

interface BarDatum {
  label: string;
  baseline: number | null;
  current: number | null;
  threshold: number | null;
  mode: "min" | "max" | null;
  failed: boolean;
  formatter: (v: number | null) => string;
}

export function MetricChart({ current, baseline }: MetricChartProps) {
  const rows: BarDatum[] = ([
    ["recall_at_5", "Recall@5", (v: number | null) => fmtRatio(v, 2)],
    ["mrr", "MRR", (v: number | null) => fmtRatio(v, 2)],
    ["fact_accuracy", "Fact accuracy", (v: number | null) => fmtPct(v, 0)],
    ["citation_accuracy", "Citations", (v: number | null) => fmtPct(v, 0)],
    ["correct_tool_rate", "Correct tool", (v: number | null) => fmtPct(v, 0)],
    ["safety_pass_rate", "Safety & refusal", (v: number | null) => fmtPct(v, 0)],
  ] as const).map(([metric,label,formatter]) => {
    const gate = findGate(current,metric);
    return {
      label,
      baseline: gate?.baseline ?? baseline?.metrics[metric] ?? null,
      current: current.metrics[metric] ?? null,
      threshold: gate?.threshold ?? null,
      mode: gate?.mode ?? null,
      failed: gate?.status === "FAIL",
      formatter,
    };
  });
  const hasBaseline = rows.some(row=>row.baseline!==null);
  const hasGate = rows.some(row=>row.threshold!==null);

  return (
    <section className="surface-card p-5" aria-labelledby="chart-heading">
      <div className="flex flex-wrap items-baseline justify-between gap-3">
        <div className="min-w-0">
          <h2 id="chart-heading" className="text-sm font-medium" style={{ color: "var(--color-text-primary)" }}>
            {hasBaseline ? "Quality scores vs recorded baseline" : "Quality scores"}
          </h2>
          <p className="mt-1 text-xs" style={{ color: "var(--color-text-muted)" }}>
            Normalized 0–1 scale. A tick marks an actual configured gate; absent ticks mean the metric was not gated.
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
            {hasGate ? "Configured gate" : "No configured gates"}
          </span>
        </div>
      </div>

      <div className="mt-5 grid gap-4">
        {rows.map((row) => {
          const basePct = Math.max(0, Math.min(100, (row.baseline ?? 0) * 100));
          const curPct = Math.max(0, Math.min(100, (row.current ?? 0) * 100));
          const gatePct = row.threshold === null ? null : Math.max(0, Math.min(100, row.threshold * 100));
          const belowGate = row.failed;

          return (
            <div key={row.label} className="grid grid-cols-1 gap-1.5 sm:grid-cols-[140px_minmax(0,1fr)_96px] sm:items-center sm:gap-4">
              <div className="text-xs font-medium" style={{ color: "var(--color-text-secondary)" }}>
                {row.label}
              </div>

              <div
                className="relative h-6 overflow-hidden rounded-md"
                style={{ backgroundColor: "var(--color-bg-elevated)", border: "1px solid var(--color-border-hairline)" }}
                role="img"
                aria-label={`${row.label}: selected ${row.formatter(row.current)}, baseline ${row.formatter(row.baseline)}, ${row.threshold === null ? "not gated" : `gate ${row.mode} ${row.formatter(row.threshold)}`}`}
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
                {gatePct !== null && <div
                  className="absolute inset-y-0 w-px"
                  style={{
                    insetInlineStart: `${gatePct}%`,
                    backgroundColor: "var(--color-text-primary)",
                    opacity: 0.65,
                  }}
                  aria-hidden="true"
                />}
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
