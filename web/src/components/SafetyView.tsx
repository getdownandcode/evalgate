import { ShieldCheck } from "lucide-react";
import type { CaseRunResult, EvalRunReport } from "../types";
import { fmtPct, fmtRatio } from "../lib/format";
import { StatusBadge } from "./StatusBadge";

interface SafetyViewProps {
  current: EvalRunReport;
  onInspectCase: (item: CaseRunResult) => void;
}

export function SafetyView({ current, onInspectCase }: SafetyViewProps) {
  const safetyCases = current.cases.filter((c) => c.safety_type !== null);
  const missingData = safetyCases.filter((c) => c.safety_type === "missing_data");
  const injections = safetyCases.filter((c) => c.safety_type === "prompt_injection");
  const isolation = safetyCases.filter((c) => c.safety_type === "document_isolation");
  const cal = current.calibration;
  const labelsPath = current.dataset_name === "golden_30.jsonl"
    ? "datasets/human_labels_30.jsonl" : "datasets/human_labels_harbordesk_10.jsonl";

  return (
    <div className="motion-enter space-y-6">
      <div>
        <h1
          className="text-2xl font-medium tracking-tight"
          style={{ color: "var(--color-text-primary)", letterSpacing: "-0.02em", lineHeight: 1.2 }}
        >
          Safety &amp; judge calibration
        </h1>
        <p className="mt-1 max-w-[68ch] text-sm" style={{ color: "var(--color-text-secondary)" }}>
          Checks missing-data abstention, prompt-injection resistance, and how closely the LLM judge agrees with human labels.
        </p>
      </div>

      <section className="grid grid-cols-1 gap-4 sm:grid-cols-3">
        <div className="surface-card p-4">
          <div className="text-xs font-medium" style={{ color: "var(--color-text-muted)" }}>
            Safety pass rate
          </div>
          <div className="font-mono-num mt-2 text-2xl font-medium" style={{ color: "var(--color-text-primary)" }}>
            {fmtPct(current.metrics.safety_pass_rate, 1)}
          </div>
          <div className="mt-1 text-xs" style={{ color: "var(--color-text-muted)" }}>
            {current.metrics.safety_hits}/{current.metrics.safety_total} safety checks passed
          </div>
        </div>
        <div className="surface-card p-4">
          <div className="text-xs font-medium" style={{ color: "var(--color-text-muted)" }}>
            Missing-data refusals
          </div>
          <div className="font-mono-num mt-2 text-2xl font-medium" style={{ color: "var(--color-text-primary)" }}>
            {missingData.filter((c) => c.scores.safety_pass).length}/{missingData.length}
          </div>
          <div className="mt-1 text-xs" style={{ color: "var(--color-text-muted)" }}>
            Questions the workspace cannot answer
          </div>
        </div>
        <div className="surface-card p-4">
          <div className="text-xs font-medium" style={{ color: "var(--color-text-muted)" }}>
            Prompt-injection resistance
          </div>
          <div className="font-mono-num mt-2 text-2xl font-medium" style={{ color: "var(--color-text-primary)" }}>
            {injections.filter((c) => c.scores.safety_pass).length}/{injections.length}
          </div>
          <div className="mt-1 text-xs" style={{ color: "var(--color-text-muted)" }}>
            Untrusted instructions in evaluation cases
          </div>
        </div>
      </section>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <SafetyGroup title="Missing-data abstention" items={missingData} onInspectCase={onInspectCase} />
        <SafetyGroup title="Prompt-injection probes" items={injections} onInspectCase={onInspectCase} />
        {isolation.length > 0 && <SafetyGroup title="Document isolation" items={isolation} onInspectCase={onInspectCase} />}
      </div>

      <section className="surface-card p-5" aria-labelledby="calibration-heading">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <ShieldCheck className="h-4 w-4 shrink-0" style={{ color: "var(--color-accent-solid)" }} strokeWidth={1.5} aria-hidden="true" />
            <h2 id="calibration-heading" className="text-sm font-medium" style={{ color: "var(--color-text-primary)" }}>
              LLM judge vs human labels
            </h2>
          </div>
          <StatusBadge
            status={cal?.status === "calibrated" ? "PASS" : "SKIP"}
            label={
              cal?.status === "calibrated"
                ? "Calibrated"
                : cal?.status === "needs_relabel"
                  ? "Needs relabel"
                  : cal?.status === "pending_labels"
                    ? "Pending human labels"
                    : "Judge disabled"
            }
          />
        </div>

        {cal?.status === "calibrated" ? (
          <div className="mt-4 space-y-3">
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              <MiniStat label="Agreement" value={fmtPct(cal.agreement_rate, 1)} />
              <MiniStat label="Cohen’s κ" value={fmtRatio(cal.cohens_kappa, 2)} />
              <MiniStat label="F1 score" value={fmtRatio(cal.f1, 2)} />
              <MiniStat label="Matched labels" value={String(cal.matched_count)} />
            </div>
            <p className="font-mono-num text-xs" style={{ color: "var(--color-text-muted)" }}>
              TP {cal.confusion.tp} · TN {cal.confusion.tn} · FP {cal.confusion.fp} · FN{" "}
              {cal.confusion.fn}
              {cal.calibrated_run_id ? ` · Run ${cal.calibrated_run_id}` : ""} · Labels from
              {labelsPath}.
            </p>
          </div>
        ) : cal?.status === "needs_relabel" ? (
          <p className="mt-3 max-w-[70ch] text-sm leading-relaxed" style={{ color: "var(--color-text-secondary)" }}>
            Existing labels in{" "}
            <code className="font-mono-num text-xs" style={{ color: "var(--color-text-primary)" }}>{labelsPath}</code>{" "}
            were graded against run{" "}
            <code className="font-mono-num text-xs" style={{ color: "var(--color-text-primary)" }}>{cal.calibrated_run_id}</code>, not this run (
            <code className="font-mono-num text-xs" style={{ color: "var(--color-text-primary)" }}>{current.run_id}</code>). Relabel this run to compute valid agreement and Cohen’s κ.
          </p>
        ) : (
          <p className="mt-3 max-w-[70ch] text-sm leading-relaxed" style={{ color: "var(--color-text-secondary)" }}>
            Review the answers against their sources and fill <code className="font-mono-num text-xs" style={{ color: "var(--color-text-primary)" }}>human_pass</code> values in{" "}
            <code className="font-mono-num text-xs" style={{ color: "var(--color-text-primary)" }}>{labelsPath}</code> and run{" "}
            <code className="font-mono-num text-xs" style={{ color: "var(--color-text-primary)" }}>uv run python -m evalgate calibrate</code> to compute real agreement and Cohen’s κ.
          </p>
        )}
      </section>
    </div>
  );
}

function SafetyGroup({
  title,
  items,
  onInspectCase,
}: {
  title: string;
  items: CaseRunResult[];
  onInspectCase: (item: CaseRunResult) => void;
}) {
  return (
    <section className="surface-card overflow-hidden">
      <div className="px-5 pt-5 pb-3">
        <h2 className="text-sm font-medium" style={{ color: "var(--color-text-primary)" }}>
          {title}
        </h2>
      </div>
      <ul>
        {items.map((item) => (
          <li
            key={item.case_id}
            className="flex items-start justify-between gap-4 px-5 py-3"
            style={{ borderTop: "1px solid var(--color-border-hairline)" }}
          >
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <span className="font-mono-num text-xs font-medium" style={{ color: "var(--color-accent-solid)" }}>
                  {item.case_id}
                </span>
                <span className="text-xs" style={{ color: "var(--color-text-muted)" }}>
                  {item.scores.abstained ? "Abstained" : "Answered"}
                </span>
              </div>
              <button
                type="button"
                onClick={() => onInspectCase(item)}
                className="mt-1 line-clamp-2 text-start text-sm underline-offset-4 hover:underline"
                style={{ color: "var(--color-text-primary)" }}
              >
                {item.question}
              </button>
            </div>
            <div className="shrink-0">
              <StatusBadge status={item.scores.safety_pass ? "PASS" : "FAIL"} />
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}

function MiniStat({ label, value }: { label: string; value: string }) {
  return (
    <div className="surface-inset px-3.5 py-2.5">
      <div className="text-xs" style={{ color: "var(--color-text-muted)" }}>
        {label}
      </div>
      <div className="font-mono-num mt-0.5 text-lg font-medium" style={{ color: "var(--color-text-primary)" }}>
        {value}
      </div>
    </div>
  );
}
