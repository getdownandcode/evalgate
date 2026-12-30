import { useEffect, useRef } from "react";
import { Clock, ExternalLink, Wrench, X } from "lucide-react";
import type { CaseRunResult, SourceLocation } from "../types";
import { formatCategoryLabel, fmtLatency, fmtRatio, fmtUsd } from "../lib/format";
import { StatusBadge } from "./StatusBadge";
import { safeReportUrl } from "../lib/report";

interface CaseDrawerProps {
  item: CaseRunResult | null;
  targetUrl?: string | null;
  onClose: () => void;
}

export function CaseDrawer({ item, targetUrl, onClose }: CaseDrawerProps) {
  const closeRef = useRef<HTMLButtonElement | null>(null);
  const panelRef = useRef<HTMLDivElement | null>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    if (!item) return;
    previousFocusRef.current =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;
    closeRef.current?.focus();
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") { event.preventDefault(); onClose(); return; }
      if (event.key !== "Tab" || !panelRef.current) return;
      const panel = panelRef.current;
      const focusable = [...panel.querySelectorAll<HTMLElement>(
        'button:not([disabled]), a[href], input:not([disabled]), [tabindex="0"]'
      )].filter(el=>el.getClientRects().length>0);
      const first = focusable[0], last = focusable.at(-1);
      if (!first || !last) { event.preventDefault(); closeRef.current?.focus(); return; }
      if (event.shiftKey && (document.activeElement===first || !panel.contains(document.activeElement))) {
        event.preventDefault(); last.focus();
      } else if (!event.shiftKey && (document.activeElement===last || !panel.contains(document.activeElement))) {
        event.preventDefault(); first.focus();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      document.body.style.overflow = previousOverflow;
      if (previousFocusRef.current?.isConnected) previousFocusRef.current.focus();
    };
  }, [item, onClose]);

  if (!item) return null;

  const expectedSources = item.expected_pages.flatMap((spec) =>
    spec.pages?.length ? spec.pages.map((page) => describeSource({ ...spec, page })) : [describeSource(spec)],
  );
  const retrievedSources = item.retrieved_pages.map(describeSource);
  const citationProxy = item.scores.retrieval_source === "citation_proxy";
  const legacyProxy = item.scores.retrieval_source === "citations_fallback";
  const retrievalUnavailable = item.scores.retrieval_source === "unavailable" || citationProxy;
  const retrievalLabel = legacyProxy ? "Citation-derived sources" : "Ranked retrieved sources";
  const traceUrl = safeReportUrl(item.langfuse_trace_url);

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end"
      role="dialog"
      aria-modal="true"
      aria-labelledby="drawer-title"
    >
      <div
        aria-hidden="true"
        onClick={onClose}
        className="backdrop-scrim absolute inset-0"
      />

      <div
        ref={panelRef}
        className="drawer-overlay motion-drawer relative z-10 flex h-full w-full max-w-2xl flex-col overflow-y-auto border-s p-6"
        style={{
          backgroundColor: "var(--color-bg-surface)",
          borderColor: "var(--color-border-hairline)",
          boxShadow: "var(--shadow-drawer)",
        }}
      >
        <div className="flex items-start justify-between gap-4">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-mono-num text-xs font-medium" style={{ color: "var(--color-accent-solid)" }}>
                {item.case_id}
              </span>
              <span className="text-xs" style={{ color: "var(--color-text-muted)" }}>
                {formatCategoryLabel(item.category)}
              </span>
              <StatusBadge status={item.passed ? "PASS" : "FAIL"} />
              {item.grading_scope && (
                <span className="text-xs" style={{ color: "var(--color-text-secondary)" }}>
                  {item.grading_scope === "contract only" ? "Contract only · correctness not scored" : "Contract + supplied labels"}
                </span>
              )}
              {traceUrl && (
                <a
                  href={traceUrl}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 text-xs underline-offset-4 hover:underline"
                  style={{ color: "var(--color-accent-solid)" }}
                >
                  <span>View Langfuse trace</span>
                  <ExternalLink className="h-3 w-3 shrink-0" strokeWidth={1.5} aria-hidden="true" />
                </a>
              )}
            </div>
            <h2
              id="drawer-title"
              className="mt-2 text-base font-medium leading-snug"
              style={{ color: "var(--color-text-primary)" }}
            >
              {item.question}
            </h2>
          </div>

          <button
            ref={closeRef}
            type="button"
            onClick={onClose}
            aria-label="Close case details"
            className="pressable inline-flex h-8 w-8 shrink-0 items-center justify-center border"
            style={{
              borderRadius: "var(--radius-control)",
              backgroundColor: "var(--color-bg-elevated)",
              borderColor: "var(--color-border-hairline)",
              color: "var(--color-text-secondary)",
            }}
          >
            <X className="h-4 w-4" strokeWidth={1.5} aria-hidden="true" />
          </button>
        </div>

        <div className="mt-5 grid grid-cols-2 gap-3 sm:grid-cols-4">
          <StatTile label={citationProxy || legacyProxy ? "Citation proxy Recall@5" : "Recall@5"} value={fmtRatio(citationProxy ? item.scores.citation_recall_at_5 : item.scores.recall_at_5, 2)} />
          <StatTile label={citationProxy || legacyProxy ? "Citation proxy MRR@5" : "MRR@5"} value={fmtRatio(citationProxy ? item.scores.citation_mrr : item.scores.mrr, 2)} />
          <StatTile label="Latency" value={fmtLatency(item.latency_ms)} />
          <StatTile label={item.cost_reported === true ? "Reported cost" : "Est. cost"} value={fmtUsd(item.cost_usd)} />
        </div>

        {item.failure_reasons.length > 0 && (
          <div
            className="mt-5 border p-4"
            style={{
              borderRadius: "var(--radius-control)",
              backgroundColor: "var(--color-fail-bg)",
              borderColor: "var(--color-fail-border)",
            }}
          >
            <h3 className="text-xs font-medium" style={{ color: "var(--color-fail-fg)" }}>
              Failure reasons
            </h3>
            <ul className="mt-2 list-disc space-y-1 ps-5 text-sm" style={{ color: "var(--color-text-primary)" }}>
              {item.failure_reasons.map((reason, idx) => (
                <li key={idx}>{reason}</li>
              ))}
            </ul>
          </div>
        )}

        <div className="mt-6 grid gap-5">
          <div>
            <h3 className="text-xs font-medium uppercase tracking-wider" style={{ color: "var(--color-text-muted)" }}>
              Agent answer
            </h3>
            <div className="surface-inset mt-2 p-4 text-sm leading-relaxed" style={{ color: "var(--color-text-primary)" }}>
              {item.error ? (
                <span style={{ color: "var(--color-fail-fg)" }}>{item.error}</span>
              ) : (
                item.answer || "No answer returned."
              )}
              {item.answer_mode === "extractive" || item.answer_provider === "extractive" ? (
                <p className="mt-2 text-xs" style={{color:"var(--color-warn-fg)"}}>Local source fallback · no AI model generated this answer.</p>
              ) : item.answer_model ? (
                <p className="mt-2 font-mono-num text-xs" style={{ color: "var(--color-text-muted)" }}>
                  Model: {item.answer_provider ? item.answer_provider + " / " : "provider not reported / "}{item.answer_model}
                </p>
              ) : !item.error && <p className="mt-2 text-xs">Answer model not reported.</p>}
              {typeof item.tokens_input === "number" && typeof item.tokens_output === "number" && (
                <p className="mt-1 font-mono-num text-xs" style={{color:"var(--color-text-muted)"}}>
                  {item.usage_estimated ? "Estimated" : "Reported"} tokens: {item.tokens_input} input + {item.tokens_output} output
                </p>
              )}
            </div>
          </div>

          <div>
            <h3 className="text-xs font-medium uppercase tracking-wider" style={{ color: "var(--color-text-muted)" }}>
              Expected answer
            </h3>
            <p className="mt-2 text-sm leading-relaxed" style={{ color: "var(--color-text-secondary)" }}>
              {item.expected_answer || "—"}
            </p>
          </div>

          <div className="grid gap-4 sm:grid-cols-2">
            <div className="surface-inset p-3.5">
              <div className="text-xs font-medium" style={{ color: "var(--color-text-muted)" }}>
                Expected sources
              </div>
              <div className="font-mono-num mt-1.5 text-xs" style={{ color: "var(--color-text-primary)" }}>
                {expectedSources.length > 0 ? expectedSources.map((entry, index) => <div key={index}>{entry}</div>) : "None expected"}
              </div>
            </div>
            <div className="surface-inset p-3.5">
              <div className="text-xs font-medium" style={{ color: "var(--color-text-muted)" }}>
                {retrievalLabel}
              </div>
              <div className="font-mono-num mt-1.5 text-xs" style={{ color: "var(--color-text-primary)" }}>
                {retrievedSources.length > 0
                  ? retrievedSources.map((entry, index) => <div key={index}>{entry}</div>)
                  : retrievalUnavailable ? "Unavailable" : item.scores.retrieval_source === "not_applicable" ? "Not applicable" : "None"}
              </div>
            </div>
          </div>

          {(item.scores.judge_reason || item.scores.judge_model) && (
            <div className="surface-inset p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-xs font-medium uppercase tracking-wider" style={{ color: "var(--color-text-muted)" }}>
                  LLM judge evaluation
                </h3>
                <span className="font-mono-num text-xs" style={{ color: "var(--color-text-secondary)" }}>
                  Faithfulness {fmtRatio(item.scores.judge_faithfulness, 2)} · Correctness {fmtRatio(item.scores.judge_correctness, 2)}
                </span>
              </div>
              <p className="mt-2 text-sm leading-relaxed" style={{ color: "var(--color-text-secondary)" }}>
                {item.scores.judge_provider && <span>{item.scores.judge_provider} / {item.scores.judge_model}</span>}
                {item.scores.judge_reason && <span> {item.scores.judge_reason}</span>}
              </p>
            </div>
          )}

          <div>
            <h3 className="text-xs font-medium uppercase tracking-wider" style={{ color: "var(--color-text-muted)" }}>
              Tool trace ({item.tools.length})
            </h3>
            {item.tools.length === 0 ? (
              <p className="mt-2 text-xs" style={{ color: "var(--color-text-muted)" }}>
                No tools recorded for this turn.
              </p>
            ) : (
              <ol className="mt-2 space-y-2">
                {item.tools.map((tool, index) => (
                  <li key={index} className="surface-inset p-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="inline-flex items-center gap-1.5 font-mono-num text-xs font-medium" style={{ color: "var(--color-text-primary)" }}>
                        <Wrench className="h-3.5 w-3.5 shrink-0" strokeWidth={1.5} aria-hidden="true" />
                        {tool.name}
                      </span>
                      <span className="inline-flex items-center gap-1 font-mono-num text-xs" style={{ color: "var(--color-text-muted)" }}>
                        <Clock className="h-3 w-3 shrink-0" strokeWidth={1.5} aria-hidden="true" />
                        {fmtLatency(tool.duration_ms)}
                      </span>
                    </div>
                    {tool.summary && (
                      <p className="mt-1.5 text-xs" style={{ color: "var(--color-text-secondary)" }}>
                        {tool.summary}
                      </p>
                    )}
                    <pre
                      className="font-mono-num mt-2 overflow-x-auto rounded-md p-2 text-xs"
                      style={{
                        backgroundColor: "var(--color-bg-canvas)",
                        color: "var(--color-text-muted)",
                      }}
                    >
                      {JSON.stringify(tool.input, null, 2)}
                    </pre>
                  </li>
                ))}
              </ol>
            )}
          </div>

          <div>
            <h3 className="text-xs font-medium uppercase tracking-wider" style={{ color: "var(--color-text-muted)" }}>
              Citations ({item.citations.length})
            </h3>
            {item.citations.length === 0 ? (
              <p className="mt-2 text-xs" style={{ color: "var(--color-text-muted)" }}>
                No citations returned.
              </p>
            ) : (
              <ul className="mt-2 space-y-2">
                {item.citations.map((cit) => (
                  <li key={cit.id} className="surface-inset p-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="text-xs font-medium" style={{ color: "var(--color-text-primary)" }}>
                        [{cit.id}] {cit.title || cit.kind}
                      </span>
                      {safeReportUrl(cit.url,targetUrl) ? (
                        <a
                          href={safeReportUrl(cit.url,targetUrl) ?? undefined}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-1 text-xs underline-offset-4 hover:underline"
                          style={{ color: "var(--color-accent-solid)" }}
                        >
                          <span>
                            {cit.year ? `FY${String(cit.year).slice(-2)}` : "Source"}
                            {cit.page ? ` p. ${cit.page}` : ""}
                          </span>
                          <ExternalLink className="h-3 w-3 shrink-0" strokeWidth={1.5} aria-hidden="true" />
                        </a>
                      ) : (
                        <span className="font-mono-num text-xs" style={{ color: "var(--color-text-muted)" }}>
                          {cit.page ? `p. ${cit.page}` : cit.kind}
                        </span>
                      )}
                    </div>
                    {cit.filename && (
                      <p className="mt-1 text-xs" style={{ color: "var(--color-text-muted)" }}>
                        {describeSource(cit)}
                      </p>
                    )}
                    {cit.excerpt && (
                      <p className="mt-1.5 text-xs leading-relaxed" style={{ color: "var(--color-text-secondary)" }}>
                        “{cit.excerpt}”
                      </p>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

function describeSource(source: SourceLocation): string {
  const label = source.filename ?? (source.year ? "FY" + String(source.year).slice(-2) : source.company);
  const page = source.page == null ? null : "p. " + source.page;
  const rows = source.row_start == null ? null
    : source.row_end && source.row_end !== source.row_start
      ? "rows " + source.row_start + "–" + source.row_end : "row " + source.row_start;
  return [label, page, source.section, rows].filter(Boolean).join(" · ") || "Source";
}

function StatTile({ label, value }: { label: string; value: string }) {
  return (
    <div className="surface-inset px-3 py-2.5">
      <div className="text-xs" style={{ color: "var(--color-text-muted)" }}>
        {label}
      </div>
      <div className="font-mono-num mt-0.5 text-sm font-medium" style={{ color: "var(--color-text-primary)" }}>
        {value}
      </div>
    </div>
  );
}
