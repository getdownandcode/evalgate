import { useState } from "react";
import { ArrowRight, Check, Copy } from "lucide-react";

const STEPS = [
  { title: "Pull request", detail: "Opens on GitHub with code or config change." },
  { title: "GitHub Actions", detail: "Runs ruff, pytest, and EvalGate CLI." },
  { title: "Project 1 agent", detail: "POST /api/chat SSE returns answer, citations, tools." },
  { title: "Code + LLM judge", detail: "Scores Recall@5, MRR, citations, safety, cost." },
  { title: "Gate verdict", detail: "Compares to baseline; blocks PR on regression." },
  { title: "Persist & observe", detail: "Exports JSON, Postgres, Langfuse, and dashboard." },
];

const SECRETS = [
  { name: "GEMINI_API_KEY", required: false, purpose: "Enables LLM-as-judge faithfulness & correctness scoring." },
  { name: "DATABASE_URL", required: false, purpose: "Stores eval runs and case rows in hosted PostgreSQL (Neon/Supabase)." },
  { name: "LANGFUSE_PUBLIC_KEY", required: false, purpose: "Sends per-case spans and scores to Langfuse Cloud." },
  { name: "LANGFUSE_SECRET_KEY", required: false, purpose: "Authenticates Langfuse Cloud trace ingestion." },
  { name: "EVAL_TARGET_URL", required: false, purpose: "Overrides target endpoint (defaults to Project 1 Vercel URL)." },
];

const COMMANDS = [
  { label: "Run live eval against Project 1", cmd: "uv run python -m evalgate run --adapter http --label \"live check\"" },
  { label: "Run deliberate regression check", cmd: "uv run python -m evalgate run --adapter mock_bad --baseline web/public/data/baseline.json" },
  { label: "Run promptfoo red-team suite", cmd: "npx promptfoo@latest eval -c promptfoo/promptfooconfig.yaml" },
  { label: "Calibrate LLM judge vs humans", cmd: "uv run python -m evalgate calibrate --report reports/live.json --labels datasets/human_labels_30.jsonl" },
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
          Every integration degrades gracefully without credentials. Add GitHub Secrets below to turn on LLM judging, hosted PostgreSQL history, and Langfuse Cloud traces.
        </p>
      </div>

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
