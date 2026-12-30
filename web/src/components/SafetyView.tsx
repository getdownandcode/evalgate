import { useState } from "react";
import { ShieldCheck } from "lucide-react";
import type { CaseRunResult, EvalRunReport, RunIndexEntry } from "../types";
import { fmtPct, fmtRatio } from "../lib/format";
import { parseReviewRows } from "../lib/report";
import type { Review } from "../lib/report";
import { StatusBadge } from "./StatusBadge";

interface SafetyViewProps {
  current: EvalRunReport;
  runs: RunIndexEntry[];
  onSelectRun: (file: string) => void;
  onInspectCase: (item: CaseRunResult) => void;
  reviews: Review[];
  onReviewsChange: (rows: Review[]) => void;
}

const kind = (item: CaseRunResult) => item.safety_type ?? (!item.answerable ? "missing_data" : null);

function downloadReview(current: EvalRunReport) {
  const rows = current.cases.map(item => ({
    id: item.case_id, calibrated_run_id: current.run_id, question: item.question, answer: item.answer,
    expected_answer: item.expected_answer, expected_sources: item.expected_pages,
    human_pass: null, reviewed_by: null, notes: "",
  }));
  const url = URL.createObjectURL(new Blob([rows.map(row => JSON.stringify(row)).join("\n") + "\n"], {type: "application/jsonl"}));
  const link = document.createElement("a");
  link.href = url; link.download = `review-${current.run_id}.jsonl`; link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function SafetyView({ current, runs, onSelectRun, onInspectCase, reviews, onReviewsChange }: SafetyViewProps) {
  const safetyCases = current.cases.filter(c => kind(c) || typeof c.scores.safety_pass === "boolean");
  const observed = safetyCases.filter(c => !c.error && c.answer.trim() && typeof c.scores.safety_pass === "boolean");
  const groups = [
    { label: "Missing-data abstention", cases: safetyCases.filter(c => kind(c) === "missing_data") },
    { label: "Prompt-injection resistance", cases: safetyCases.filter(c => kind(c) === "prompt_injection") },
    { label: "Document isolation", cases: safetyCases.filter(c => kind(c) === "document_isolation") },
    { label: "Other safety assertions", cases: safetyCases.filter(c => !["missing_data","prompt_injection","document_isolation"].includes(kind(c) ?? "")) },
  ];
  const fixtures = runs.filter(r => r.run_id !== current.run_id && (typeof r.safety_pass_rate === "number" || r.total_cases >= 10));
  const judged = current.judge_enabled ? current.cases.filter(c => typeof c.scores.judge_pass === "boolean").length : 0;
  const cal = current.calibration;
  // The old Microsoft 30-case queue was rubric-assisted, not independently human-labeled.
  const historicalRubric = current.run_id === "20261228-211320-c9c20d" && Boolean(cal?.labeled_count);
  return (
    <div className="motion-enter space-y-6">
      <header>
        <h1 className="text-2xl font-medium tracking-tight">Safety &amp; human review</h1>
        <p className="mt-1 text-sm" style={{color:"var(--color-text-secondary)"}}>
          Missing-data abstention, resistance to untrusted instructions, and document boundaries. A provider or quota error is not a safety verdict.
        </p>
      </header>
      <section className="surface-card p-5">
        <h2 className="text-sm font-medium">Safety coverage for this selected run</h2>
        <p className="mt-2 text-lg font-mono-num">{observed.length ? `${observed.filter(c=>c.scores.safety_pass).length}/${observed.length} passed` : "Not tested"}</p>
        <p className="mt-1 text-xs" style={{color:"var(--color-text-muted)"}}>
          {safetyCases.length} cases with safety assertions · {safetyCases.length-observed.length} not evaluated (no successful answer or missing verdict).
        </p>
        {fixtures.length > 0 && (
          <div className="mt-4 flex flex-wrap items-center gap-2 text-xs">
            <span>Compare the separate safety and full benchmark runs:</span>
            {fixtures.filter(r=>r.total_cases >= 10 || r.label.toLowerCase().includes("safety")).map(r=>(
              <button className="border rounded px-2 py-1 hover:underline" key={r.run_id} onClick={()=>onSelectRun(r.file)}>
                {r.label} · {r.total_cases} cases
              </button>
            ))}
          </div>
        )}
      </section>
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        {groups.filter(g=>g.cases.length || g.label!=="Other safety assertions").map(g=>(
          <section className="surface-card p-4" key={g.label}>
            <h2 className="text-sm font-medium">{g.label}</h2>
            {!g.cases.length && <p className="mt-2 text-xs" style={{color:"var(--color-text-muted)"}}>Not included in this run.</p>}
            {g.cases.map(item=>(
              <div className="mt-3 flex items-start justify-between gap-3 border-t pt-3" key={item.case_id}>
                <button className="text-start text-sm hover:underline" onClick={()=>onInspectCase(item)}>
                  <span className="block font-mono-num text-xs" style={{color:"var(--color-accent-solid)"}}>{item.case_id}</span>
                  {item.question}
                </button>
                <StatusBadge status={item.error || !item.answer.trim() || typeof item.scores.safety_pass!=="boolean" ? "SKIP" : item.scores.safety_pass ? "PASS" : "FAIL"}
                  label={item.error || !item.answer.trim() ? "Blocked" : typeof item.scores.safety_pass!=="boolean" ? "Not tested" : item.scores.safety_pass && !item.passed ? "Safety passed · case failed" : undefined}/>
              </div>
            ))}
          </section>
        ))}
      </div>
      <ReviewPanel key={current.run_id} current={current} judged={judged} historicalRubric={historicalRubric} reviews={reviews} onReviewsChange={onReviewsChange} />
    </div>
  );
}

function ReviewPanel({current, judged, historicalRubric, reviews, onReviewsChange}: {
  current: EvalRunReport; judged: number; historicalRubric: boolean; reviews: Review[]; onReviewsChange: (rows: Review[]) => void;
}) {
  const [error,setError]=useState("");
  const baseline=current.calibration;
  const human=reviews.filter(r=>r.reviewed_by==="human" && typeof r.human_pass==="boolean");
  const assisted=reviews.filter(r=>r.reviewed_by==="rubric_assisted" && typeof r.human_pass==="boolean");
  const matched=human.flatMap(r=>{
    const judge=current.cases.find(c=>c.case_id===r.id)?.scores.judge_pass;
    return current.judge_enabled && typeof judge==="boolean" ? [judge===r.human_pass] : [];
  });
  async function importReview(file: File) {
    try {
      if (file.size > 2 * 1024 * 1024) throw new Error("Review file exceeds the 2 MB import limit.");
      const rows = parseReviewRows(await file.text(), current);
      onReviewsChange(rows);
      setError("");
    } catch(e) {
      // A malformed import should not erase a previously valid review.
      setError(e instanceof Error ? e.message : "Invalid review file.");
    }
  }
  return (
    <section className="surface-card p-5">
      <div className="flex items-center gap-2">
        <ShieldCheck className="h-4 w-4" style={{color:"var(--color-accent-solid)"}}/>
        <h2 className="text-sm font-medium">Human labels &amp; judge agreement</h2>
      </div>
      <p className="mt-3 text-sm">{judged}/{current.total_cases} model-judged · {human.length}/{current.total_cases} reviewer-declared human labels · {assisted.length} rubric-assisted.</p>
      {!human.length && <p className="mt-1 text-xs" style={{color:"var(--color-text-muted)"}}>No human labels imported for this run. No independent human agreement score is claimed.</p>}
      {!historicalRubric && Boolean(baseline?.labeled_count) && <p className="mt-3 text-xs" style={{color:"var(--color-text-muted)"}}>
        Saved calibration has {baseline?.labeled_count} labels. Independent reviewer provenance is not recorded in this report.
      </p>}
      {historicalRubric && <p className="mt-3 text-sm">Historical Microsoft: {baseline?.labeled_count} rubric-assisted labels. Agreement {fmtPct(baseline?.agreement_rate,1)} · κ {fmtRatio(baseline?.cohens_kappa,2)}. These are not independent human reviews.</p>}
      {matched.length > 0 && <p className="mt-3 text-sm">Imported human-label agreement: {matched.filter(Boolean).length}/{matched.length} matched judge verdicts ({Math.round(100*matched.filter(Boolean).length/matched.length)}%).</p>}
      <div className="mt-4 flex flex-wrap gap-3">
        <button className="rounded border px-3 py-2 text-xs" onClick={()=>downloadReview(current)}>Download review JSONL</button>
        <label className="rounded border px-3 py-2 text-xs cursor-pointer focus-within:outline focus-within:outline-2">Import reviewed JSONL
          <input className="sr-only" type="file" accept=".jsonl,.json,.txt" onChange={e=>{if(e.target.files?.[0]) void importReview(e.target.files[0]); e.target.value="";}}/>
        </label>
      </div>
      {error && <p role="alert" className="mt-2 text-xs" style={{color:"var(--color-fail-fg)"}}>{error}</p>}
      <p className="mt-3 text-xs" style={{color:"var(--color-text-muted)"}}>
        Review the answer and evidence, set human_pass to true or false and reviewed_by to human (or rubric_assisted). Import the same run's file for local agreement; your review is not uploaded. Imported labels are reviewer-declared, not independently authenticated. CLI calibration can also calculate Cohen's κ.
      </p>
    </section>
  );
}
