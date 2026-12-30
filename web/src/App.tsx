import { useCallback, useEffect, useState } from "react";
import { Activity, ExternalLink, ListChecks, ShieldCheck, Workflow } from "lucide-react";
import type { CaseRunResult, EvalRunReport, RunIndexEntry } from "./types";
import { formatAdapterLabel, fmtDateTime } from "./lib/format";
import { isVerifiedLiveCheck, parseRunIndex, parseRunReport, preferredFullRun, preferredRun, sameRecordedBaseline } from "./lib/report";
import type { Review } from "./lib/report";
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
  const [selectedFile, setSelectedFile] = useState("");
  const [baseline, setBaseline] = useState<EvalRunReport | null>(null);
  const [indexLoading, setIndexLoading] = useState(true);
  const [indexError, setIndexError] = useState<string | null>(null);
  const [indexAttempt, setIndexAttempt] = useState(0);
  const [runAttempt, setRunAttempt] = useState(0);
  const [reportState, setReportState] = useState<{ file: string; report: EvalRunReport | null; error: string | null }>({
    file: "", report: null, error: null,
  });
  const [selectedCase, setSelectedCase] = useState<CaseRunResult | null>(null);
  const [reviewsByRun, setReviewsByRun] = useState<Record<string, Review[]>>({});
  const selectedEntry = runs.find(run => run.file === selectedFile);
  const current = !indexLoading && !indexError && selectedFile !== '' && reportState.file === selectedFile
    && !reportState.error ? reportState.report : null;
  const loading = indexLoading || Boolean(!indexError && selectedFile && (reportState.file !== selectedFile
    || (!reportState.report && !reportState.error)));
  const error = indexError || (reportState.file === selectedFile ? reportState.error : null);

  const selectRun = useCallback((file: string) => {
    setSelectedCase(null);
    setSelectedFile(file);
  }, []);
  const closeCase = useCallback(() => setSelectedCase(null), []);
  const reloadIndex = () => {
    setSelectedCase(null);
    setIndexLoading(true);
    setIndexError(null);
    setReportState({file:"",report:null,error:null});
    setIndexAttempt(attempt => attempt + 1);
  };
  const reloadRun = () => {
    setSelectedCase(null);
    setReportState({file: "", report: null, error: null});
    setRunAttempt(attempt => attempt + 1);
  };

  useEffect(() => {
    const controller = new AbortController();
    setIndexLoading(true);
    setIndexError(null);
    setBaseline(null);
    void (async () => {
      try {
        const res = await fetch("./data/runs.json", {signal: controller.signal, cache: "no-cache"});
        if (!res.ok) throw new Error(`Run index unavailable (HTTP ${res.status}).`);
        const list = parseRunIndex(await res.json());
        if (controller.signal.aborted) return;
        setRuns(list);
        setSelectedFile(prev => list.some(r=>r.file===prev) ? prev : preferredRun(list)?.file ?? "");
      } catch (err) {
        if (!controller.signal.aborted) setIndexError(err instanceof Error ? err.message : "Unable to load evaluation index.");
      } finally {
        if (!controller.signal.aborted) setIndexLoading(false);
      }
    })();
    // The optional historical baseline can fail independently without blocking actual reports.
    void fetch("./data/baseline.json", {signal: controller.signal, cache: "no-cache"})
      .then(async res => {
        if (!res.ok) return;
        const base = parseRunReport(await res.json());
        if (!controller.signal.aborted) setBaseline(base);
      }).catch(() => {});
    return () => controller.abort();
  }, [indexAttempt]);

  useEffect(() => {
    if (!selectedEntry || indexLoading || indexError) return;
    const file = selectedEntry.file;
    const controller = new AbortController();
    setReportState({file, report: null, error: null});
    setSelectedCase(null);
    void (async()=>{
      try {
        const res = await fetch(file, {signal: controller.signal, cache: "no-cache"});
        if (!res.ok) throw new Error(`HTTP ${res.status} loading the selected report.`);
        const report = parseRunReport(await res.json(), selectedEntry.run_id);
        if (!controller.signal.aborted) setReportState({file, report, error: null});
      } catch (err) {
        if (!controller.signal.aborted) setReportState({file, report: null,
          error: err instanceof Error ? err.message : "Unable to load the selected report.",
        });
      }
    })();
    return () => controller.abort();
  }, [selectedEntry, indexLoading, indexError, runAttempt]);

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

      <header className="header-chrome sticky top-0 z-40 border-b backdrop-blur-md" inert={Boolean(selectedCase)}>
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
                  onChange={(e) => selectRun(e.target.value)}
                  className="h-8 max-w-[240px] truncate whitespace-nowrap border px-2.5 text-xs"
                  style={{
                    borderRadius: "var(--radius-control)",
                    backgroundColor: "var(--color-bg-elevated)",
                    borderColor: "var(--color-border-input)",
                    color: "var(--color-text-primary)",
                  }}
                >
                  <option value="" disabled>Select a report</option>
                  {runs.map((run) => (
                    <option key={run.run_id} value={run.file}>
                      {run.label} · {run.total_cases} cases · {formatAdapterLabel(run.adapter)} · {fmtDateTime(run.created_at)} ({run.run_id.slice(-6)})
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

      <main id="main-content" className="mx-auto max-w-6xl px-4 py-8 sm:px-6" inert={Boolean(selectedCase)} aria-busy={loading}>
        {runs.length > 0 && (
          <div className="mb-5 md:hidden">
            <label className="block">
              <span className="mb-1 block text-xs" style={{ color: "var(--color-text-muted)" }}>
                Evaluation run
              </span>
              <select
                name="run-selector-mobile"
                value={selectedFile}
                onChange={(e) => selectRun(e.target.value)}
                className="w-full border px-3 py-2 text-base"
                style={{
                  borderRadius: "var(--radius-control)",
                  backgroundColor: "var(--color-bg-elevated)",
                  borderColor: "var(--color-border-input)",
                  color: "var(--color-text-primary)",
                }}
              >
                <option value="" disabled>Select a report</option>
                {runs.map((run) => (
                  <option key={run.run_id} value={run.file}>
                    {run.label} · {run.total_cases} cases · {fmtDateTime(run.created_at)} · {formatAdapterLabel(run.adapter)}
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
            <p>{error}</p>
            <button type="button" className="mt-3 rounded border px-3 py-2 text-xs" onClick={indexError ? reloadIndex : reloadRun}>
              Retry
            </button>
            {!indexError && <button type="button" className="mt-3 ms-2 rounded border px-3 py-2 text-xs" onClick={reloadIndex}>Refresh run index</button>}
          </div>
        )}

        {loading && !current && !error && tab !== "setup" && (
          <div role="status" className="surface-card p-8 text-sm" style={{ color: "var(--color-text-secondary)" }}>
            Loading {indexLoading ? "evaluation index" : "selected evaluation run"}…
          </div>
        )}
        {!loading && !error && !current && tab !== "setup" && (
          <div className="surface-card p-8 text-sm" role="status">
            {runs.length ? "No actual benchmark is available yet. Select a saved fixture explicitly."
              : "No evaluation runs are available yet."}
            <button type="button" className="ms-3 rounded border px-3 py-2 text-xs" onClick={reloadIndex}>Refresh run index</button>
          </div>
        )}

        {current && tab === "overview" && (
          <GateView
            current={current}
            baseline={sameRecordedBaseline(current, baseline)}
            displayLabel={selectedEntry?.label}
            onInspectCase={setSelectedCase}
            fullBenchmark={preferredFullRun(runs)}
            liveChecks={runs.filter(isVerifiedLiveCheck)}
            onSelectRun={selectRun}
          />
        )}
        {current && tab === "cases" && (
          <CasesView key={current.run_id} cases={current.cases} onInspectCase={setSelectedCase} />
        )}
        {current && tab === "safety" && (
          <SafetyView current={current} runs={runs} onSelectRun={selectRun} onInspectCase={setSelectedCase}
            reviews={reviewsByRun[current.run_id] ?? []}
            onReviewsChange={rows => setReviewsByRun(prev=>({...prev, [current.run_id]:rows}))} />
        )}
        <div hidden={tab !== "setup"}><SetupView /></div>
      </main>

      <footer
        inert={Boolean(selectedCase)}
        className="mx-auto max-w-6xl border-t px-4 py-6 text-xs sm:px-6"
        style={{
          borderColor: "var(--color-border-hairline)",
          color: "var(--color-text-muted)",
        }}
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span>
            EvalGate · Published evaluation reports
          </span>
          <span>Provider, model, storage and trace provenance shown per run where recorded.</span>
        </div>
      </footer>

      <CaseDrawer item={selectedCase} targetUrl={current?.target_url} onClose={closeCase} />
    </div>
  );
}

export default App;
