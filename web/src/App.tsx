import { useEffect, useState } from "react";
import { Activity, ExternalLink, ListChecks, ShieldCheck, Workflow } from "lucide-react";
import type { CaseRunResult, EvalRunReport, RunIndexEntry } from "./types";
import { formatAdapterLabel, fmtDateTime } from "./lib/format";
import { CaseDrawer } from "./components/CaseDrawer";
import { CasesView } from "./components/CasesView";
import { GateView } from "./components/GateView";
import { SafetyView } from "./components/SafetyView";
import { SetupView } from "./components/SetupView";

type TabId = "overview" | "cases" | "safety" | "setup";

const TABS: Array<{ id: TabId; label: string; icon: typeof Activity }> = [
  { id: "overview", label: "Overview", icon: Activity },
  { id: "cases", label: "Cases", icon: ListChecks },
  { id: "safety", label: "Safety", icon: ShieldCheck },
  { id: "setup", label: "Setup", icon: Workflow },
];

export function App() {
  const [tab, setTab] = useState<TabId>("overview");
  const [runs, setRuns] = useState<RunIndexEntry[]>([]);
  const [selectedFile, setSelectedFile] = useState<string>("./data/latest.json");
  const [current, setCurrent] = useState<EvalRunReport | null>(null);
  const [baseline, setBaseline] = useState<EvalRunReport | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [selectedCase, setSelectedCase] = useState<CaseRunResult | null>(null);

  useEffect(() => {
    let active = true;
    async function loadInitial() {
      setLoading(true);
      setError(null);
      try {
        const [runsRes, baseRes] = await Promise.all([
          fetch("./data/runs.json"),
          fetch("./data/baseline.json"),
        ]);
        if (runsRes.ok) {
          const list = (await runsRes.json()) as RunIndexEntry[];
          if (active && list.length > 0) {
            setRuns(list);
            const full = list.find(r => r.total_cases === 15 && r.adapter === "live_http") ?? list.find(r => r.total_cases === 15 && r.adapter === "offline_rag");
            setSelectedFile((full ?? list[0]).file);
          }
        }
        if (baseRes.ok) {
          const base = (await baseRes.json()) as EvalRunReport;
          if (active) setBaseline(base);
        }
      } catch (err) {
        if (active) setError(err instanceof Error ? err.message : "Unable to load evaluation index.");
      }
    }
    loadInitial();
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    let active = true;
    async function loadRun() {
      setLoading(true);
      setError(null);
      try {
        const res = await fetch(selectedFile);
        if (!res.ok) throw new Error(`HTTP ${res.status} loading ${selectedFile}`);
        const data = (await res.json()) as EvalRunReport;
        if (active) setCurrent(data);
      } catch (err) {
        if (active) {
          setError(
            err instanceof Error
              ? `Unable to load run data (${err.message}). Rebuild snapshots and refresh.`
              : "Unable to load run data. Refresh to retry.",
          );
        }
      } finally {
        if (active) setLoading(false);
      }
    }
    loadRun();
    return () => {
      active = false;
    };
  }, [selectedFile]);

  useEffect(() => {
    const names: Record<TabId, string> = {
      overview: "Overview",
      cases: "Cases",
      safety: "Safety",
      setup: "Setup",
    };
    document.title = `${names[tab]} — EvalGate`;
  }, [tab]);

  return (
    <div className="min-h-dvh" style={{ backgroundColor: "var(--color-bg-canvas)" }}>
      <a href="#main-content" className="skip-link">
        Skip to content
      </a>

      <header className="header-chrome sticky top-0 z-40 border-b backdrop-blur-md">
        <div className="mx-auto flex h-full max-w-6xl items-center justify-between gap-4 px-4 sm:px-6">
          <div className="flex min-w-0 items-center gap-3">
            <span
              className="inline-flex h-7 w-7 shrink-0 items-center justify-center border text-xs font-semibold"
              style={{
                borderRadius: "var(--radius-badge)",
                backgroundColor: "var(--color-bg-elevated)",
                borderColor: "var(--color-border-strong)",
                color: "var(--color-accent-solid)",
              }}
              aria-hidden="true"
            >
              E
            </span>
            <span className="truncate text-sm font-medium tracking-tight" style={{ color: "var(--color-text-primary)" }}>
              EvalGate
            </span>
          </div>

          <nav className="flex items-center gap-1" aria-label="Dashboard sections">
            {TABS.map(({ id, label, icon: Icon }) => {
              const active = tab === id;
              return (
                <button
                  key={id}
                  type="button"
                  aria-label={label}
                  aria-current={active ? "page" : undefined}
                  onClick={() => setTab(id)}
                  className="pressable inline-flex items-center gap-1.5 px-2.5 py-1.5 text-xs font-medium"
                  style={{
                    borderRadius: "var(--radius-control)",
                    backgroundColor: active ? "var(--color-bg-elevated)" : "transparent",
                    color: active ? "var(--color-text-primary)" : "var(--color-text-secondary)",
                    border: active ? "1px solid var(--color-border-hairline)" : "1px solid transparent",
                  }}
                >
                  <Icon className="h-3.5 w-3.5 shrink-0" strokeWidth={1.5} aria-hidden="true" />
                  <span className="hidden sm:inline">{label}</span>
                </button>
              );
            })}
          </nav>

          <div className="flex shrink-0 items-center gap-2">
            {runs.length > 0 && (
              <label className="hidden md:block">
                <span className="sr-only">Select evaluation run</span>
                <select
                  name="run-selector"
                  value={selectedFile}
                  onChange={(e) => setSelectedFile(e.target.value)}
                  className="h-8 max-w-[240px] truncate whitespace-nowrap border px-2.5 text-xs"
                  style={{
                    borderRadius: "var(--radius-control)",
                    backgroundColor: "var(--color-bg-elevated)",
                    borderColor: "var(--color-border-input)",
                    color: "var(--color-text-primary)",
                  }}
                >
                  {runs.map((run) => (
                    <option key={run.run_id} value={run.file}>
                      {run.label} · {formatAdapterLabel(run.adapter)} · {fmtDateTime(run.created_at)} ({run.run_id.slice(-6)})
                    </option>
                  ))}
                </select>
              </label>
            )}
            <a
              href="https://github.com/getdownandcode/evalgate"
              target="_blank"
              rel="noreferrer"
              aria-label="View EvalGate repository on GitHub"
              className="pressable inline-flex h-8 w-8 items-center justify-center border"
              style={{
                borderRadius: "var(--radius-control)",
                borderColor: "var(--color-border-hairline)",
                color: "var(--color-text-secondary)",
              }}
            >
              <ExternalLink className="h-3.5 w-3.5" strokeWidth={1.5} aria-hidden="true" />
            </a>
          </div>
        </div>
      </header>

      <main id="main-content" className="mx-auto max-w-6xl px-4 py-8 sm:px-6">
        {runs.length > 1 && (
          <div className="mb-5 md:hidden">
            <label className="block">
              <span className="mb-1 block text-xs" style={{ color: "var(--color-text-muted)" }}>
                Evaluation run
              </span>
              <select
                name="run-selector-mobile"
                value={selectedFile}
                onChange={(e) => setSelectedFile(e.target.value)}
                className="w-full border px-3 py-2 text-base"
                style={{
                  borderRadius: "var(--radius-control)",
                  backgroundColor: "var(--color-bg-elevated)",
                  borderColor: "var(--color-border-input)",
                  color: "var(--color-text-primary)",
                }}
              >
                {runs.map((run) => (
                  <option key={run.run_id} value={run.file}>
                    {run.label} · {fmtDateTime(run.created_at)} · {formatAdapterLabel(run.adapter)}
                  </option>
                ))}
              </select>
            </label>
          </div>
        )}

        {error && (
          <div
            role="alert"
            className="surface-card p-5 text-sm"
            style={{
              borderColor: "var(--color-fail-border)",
              color: "var(--color-fail-fg)",
            }}
          >
            {error}
          </div>
        )}

        {loading && !current && !error && (
          <div className="surface-card p-8 text-sm" style={{ color: "var(--color-text-secondary)" }}>
            Loading evaluation run…
          </div>
        )}

        {current && tab === "overview" && (
          <GateView
            current={current}
            baseline={current.adapter === "live_http" || current.dataset_name !== baseline?.dataset_name ? null : baseline}
            onInspectCase={setSelectedCase}
            fullBenchmark={runs.find(r=>r.total_cases===15 && r.adapter==="live_http") ?? runs.find(r=>r.total_cases===15 && r.adapter==="offline_rag")}
            liveChecks={runs.filter(r=>r.adapter==="live_http" && r.passed_gate && r.total_cases===3)}
            onSelectRun={setSelectedFile}
          />
        )}
        {current && tab === "cases" && (
          <CasesView cases={current.cases} onInspectCase={setSelectedCase} />
        )}
        {current && tab === "safety" && (
          <SafetyView current={current} runs={runs} onSelectRun={setSelectedFile} onInspectCase={setSelectedCase} />
        )}
        {tab === "setup" && <SetupView />}
      </main>

      <footer
        className="mx-auto max-w-6xl border-t px-4 py-6 text-xs sm:px-6"
        style={{
          borderColor: "var(--color-border-hairline)",
          color: "var(--color-text-muted)",
        }}
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span>
            EvalGate · Live runs exported from PostgreSQL &amp; traced in Langfuse Cloud
          </span>
          <span>Estimated usage flagged wherever upstream omits token counts.</span>
        </div>
      </footer>

      <CaseDrawer item={selectedCase} onClose={() => setSelectedCase(null)} />
    </div>
  );
}

export default App;
