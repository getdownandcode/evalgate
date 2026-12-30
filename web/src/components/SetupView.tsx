import { useState } from "react";
import { ArrowRight, Check, Copy } from "lucide-react";
import { DatasetBuilder } from "./DatasetBuilder";

const STEPS = [
  { title: "Pull request", detail: "Opens on GitHub with code or config change." },
  { title: "GitHub Actions", detail: "Runs ruff, pytest, and EvalGate CLI." },
  { title: "Workspace API", detail: "Checks the selected workspace and runs your short question set; three cases in the shared live smoke." },
  { title: "Evaluation", detail: "Scores ranked retrieval, inline citations, facts, and refusals." },
  { title: "Gate verdict", detail: "Compares to baseline; blocks PR on regression." },
  { title: "Persist & observe", detail: "Keeps private reports local. Stages only the exact public demo for the dashboard." },
];

const SECRETS = [
  { name: "GEMINI_API_KEY", required: false, purpose: "Optional Gemini model judge; auto also supports Groq and free OpenRouter." },
  { name: "DATABASE_URL", required: false, purpose: "Optional configured PostgreSQL storage; canonical public sample only with --observe-public-sample. Private workspace reports remain local." },
  { name: "LANGFUSE_PUBLIC_KEY", required: false, purpose: "Optional configured Langfuse tracing; canonical public sample only with --observe-public-sample." },
  { name: "LANGFUSE_SECRET_KEY", required: false, purpose: "Authenticates Langfuse Cloud trace ingestion." },
  { name: "EVAL_TARGET_URL", required: false, purpose: "Sets the target base URL for a live CI run." },
];

const COMMANDS = [
  { label: "Evaluate the HarborDesk workspace", cmd: "uv run python -m evalgate run --workspace-live --workspace-id sample --dataset datasets/workspace_harbordesk_smoke.jsonl --target-url http://127.0.0.1:8000 --output reports/harbordesk.json" },
  { label: "Evaluate v2 full 30 questions (live; 30 chat requests)", cmd: "uv run python -m evalgate run --workspace-live --workspace-id sample --dataset datasets/golden_harbordesk_v2_30.jsonl --target-url https://agentic-rag-platform-zeta.vercel.app --judge-provider none --output reports/full-v2-live.json" },
  { label: "Verify configured public storage/traces (no model calls)", cmd: "uv run python -m evalgate verify-public-observability --report web/public/data/run_20261229-232816-603cda.json --output reports/observability-verification.json" },
  { label: "Run deliberate regression check", cmd: "uv run python -m evalgate run --adapter mock_bad --baseline web/public/data/baseline.json" },
  { label: "Calibrate LLM judge vs humans", cmd: "uv run python -m evalgate calibrate --report reports/harbordesk.json" },
];

export function SetupView() {
  const [copiedIdx, setCopiedIdx] = useState<number | null>(null);

  const handleCopy = async (text: string, idx: number) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedIdx(idx);
      window.setTimeout(() => setCopiedIdx((cur) => (cur === idx ? null : cur)), 1800);
    } catch {
      setCopiedIdx(null);
    }
  };

  return (
    <div className="motion-enter space-y-6">
      <div>
        <h1
          className="text-2xl font-medium tracking-tight"
          style={{ color: "var(--color-text-primary)", letterSpacing: "-0.02em", lineHeight: 1.2 }}
        >
          Architecture &amp; CI setup
        </h1>
        <p className="mt-1 max-w-[68ch] text-sm" style={{ color: "var(--color-text-secondary)" }}>
          The workspace profile checks provider provenance and citations; supplied labels enable factual checks. An optional model judge grades excerpt support. Private live reports stay local; only the canonical public sample may be staged for this dashboard.
        </p>
      </div>

      <DatasetBuilder />

      <section className="surface-card p-5" aria-labelledby="flow-heading">
        <h2 id="flow-heading" className="text-sm font-medium" style={{ color: "var(--color-text-primary)" }}>
          Evaluation pipeline
        </h2>
        <ol className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {STEPS.map((step, idx) => (
            <li key={step.title} className="surface-inset flex items-start gap-3 p-3.5">
              <span
                className="font-mono-num inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-xs font-medium"
                style={{
                  backgroundColor: "var(--color-accent-subtle)",
                  color: "var(--color-accent-solid)",
                }}
              >
                {idx + 1}
              </span>
              <div className="min-w-0">
                <div className="flex items-center gap-1.5 text-sm font-medium" style={{ color: "var(--color-text-primary)" }}>
                  <span>{step.title}</span>
                  {idx !== 2 && idx < STEPS.length - 1 && (
                    <ArrowRight className="hidden h-3 w-3 shrink-0 lg:inline" style={{ color: "var(--color-text-muted)" }} strokeWidth={1.5} aria-hidden="true" />
                  )}
                </div>
                <p className="mt-0.5 text-xs leading-relaxed" style={{ color: "var(--color-text-secondary)" }}>
                  {step.detail}
                </p>
              </div>
            </li>
          ))}
        </ol>
      </section>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <section className="surface-card p-5" aria-labelledby="commands-heading">
          <h2 id="commands-heading" className="text-sm font-medium" style={{ color: "var(--color-text-primary)" }}>
            CLI commands
          </h2>
          <div className="mt-4 space-y-3">
            {COMMANDS.map((entry, idx) => (
              <div key={entry.label} className="surface-inset p-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-medium" style={{ color: "var(--color-text-secondary)" }}>
                    {entry.label}
                  </span>
                  <button
                    type="button"
                    onClick={() => handleCopy(entry.cmd, idx)}
                    aria-label={`Copy command: ${entry.label}`}
                    className="pressable inline-flex items-center gap-1 border px-2 py-0.5 text-xs"
                    style={{
                      borderRadius: "var(--radius-badge)",
                      borderColor: "var(--color-border-hairline)",
                      backgroundColor: "var(--color-bg-surface)",
                      color: copiedIdx === idx ? "var(--color-pass-fg)" : "var(--color-text-secondary)",
                    }}
                  >
                    {copiedIdx === idx ? (
                      <>
                        <Check className="h-3 w-3 shrink-0" strokeWidth={1.75} aria-hidden="true" />
                        <span>Copied</span>
                      </>
                    ) : (
                      <>
                        <Copy className="h-3 w-3 shrink-0" strokeWidth={1.5} aria-hidden="true" />
                        <span>Copy</span>
                      </>
                    )}
                  </button>
                </div>
                <pre
                  className="font-mono-num mt-2 whitespace-pre-wrap break-words text-xs leading-relaxed"
                  style={{ color: "var(--color-text-primary)" }}
                >
                  {entry.cmd}
                </pre>
              </div>
            ))}
          </div>
        </section>

        <section className="surface-card overflow-hidden" aria-labelledby="secrets-heading">
          <div className="px-5 pt-5 pb-3">
            <h2 id="secrets-heading" className="text-sm font-medium" style={{ color: "var(--color-text-primary)" }}>
              Optional GitHub Secrets
            </h2>
          </div>
          <ul>
            {SECRETS.map((secret) => (
              <li key={secret.name} className="px-5 py-3" style={{ borderTop: "1px solid var(--color-border-hairline)" }}>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <code className="font-mono-num text-xs font-medium" style={{ color: "var(--color-accent-solid)" }}>
                    {secret.name}
                  </code>
                  <span className="text-xs" style={{ color: "var(--color-text-muted)" }}>
                    {secret.required ? "Required" : "Optional"}
                  </span>
                </div>
                <p className="mt-1 text-xs leading-relaxed" style={{ color: "var(--color-text-secondary)" }}>
                  {secret.purpose}
                </p>
              </li>
            ))}
          </ul>
        </section>
      </div>
    </div>
  );
}
