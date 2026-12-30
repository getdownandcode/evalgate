import type { EvalRunReport, GateCheckResult, RunIndexEntry } from "../types";

export type Review = {
  id: string;
  calibrated_run_id: string;
  human_pass: boolean | null;
  reviewed_by: "human" | "rubric_assisted" | null;
};
const object = (value: unknown): value is Record<string, unknown> =>
  Boolean(value && typeof value === "object" && !Array.isArray(value));
const text = (value: unknown): value is string => typeof value === "string";
const finite = (value: unknown): value is number => typeof value === "number" && Number.isFinite(value);
const safeFile = /^\.\/data\/[\w-]+\.json$/;

export function parseRunIndex(value: unknown): RunIndexEntry[] {
  if (!Array.isArray(value) || value.some((row) => !object(row) || !text(row.run_id)
      || !text(row.label) || !text(row.adapter) || !text(row.created_at)
      || !text(row.file) || !safeFile.test(row.file) || !Number.isInteger(row.total_cases)
      || Number(row.total_cases) < 1 || typeof row.passed_gate !== "boolean")) {
    throw new Error("The run index is malformed. Reload after a valid dashboard deployment.");
  }
  const list = value as RunIndexEntry[];
  if (new Set(list.map(r=>r.run_id)).size !== list.length || new Set(list.map(r=>r.file)).size !== list.length) {
    throw new Error("The run index has duplicate run identifiers or report files.");
  }
  return list;
}

export function parseRunReport(value: unknown, expectedId?: string): EvalRunReport {
  if (!object(value) || !text(value.run_id) || !text(value.label) || !text(value.dataset_name)
      || !text(value.adapter) || typeof value.passed_gate !== "boolean"
      || !object(value.metrics) || !Array.isArray(value.gate_results) || !Array.isArray(value.cases)
      || value.cases.length < 1 || value.total_cases !== value.cases.length) {
    throw new Error("The selected report is malformed or contains no cases.");
  }
  if (expectedId && value.run_id !== expectedId) {
    throw new Error("The loaded report does not match the selected run. Refresh the run index and retry.");
  }
  if (value.cases.some(c => !object(c) || !text(c.case_id) || !text(c.question) || !text(c.answer)
      || !text(c.category) || typeof c.passed !== "boolean" || !object(c.scores)
      || !Array.isArray(c.expected_pages) || !Array.isArray(c.retrieved_pages)
      || !Array.isArray(c.citations) || !Array.isArray(c.tools) || !Array.isArray(c.failure_reasons))) {
    throw new Error("The selected report contains invalid case records.");
  }
  if (Object.values(value.metrics).some(v=>v!==null && typeof v!=="boolean" && !finite(v))) {
    throw new Error("The selected report contains malformed metric values.");
  }
  if (new Set(value.cases.map(c=>c.case_id)).size !== value.cases.length) {
    throw new Error("The selected report contains duplicate case identifiers.");
  }
  if (value.gate_results.some(g=>!object(g) || !text(g.metric) || !text(g.label)
      || !finite(g.threshold) || !["min","max"].includes(String(g.mode))
      || !["PASS","FAIL","SKIP"].includes(String(g.status)))) {
    throw new Error("The selected report contains invalid gate records.");
  }
  return value as unknown as EvalRunReport;
}

const isActual = (r: RunIndexEntry) => r.adapter === "offline_rag" || r.adapter === "live_http";
function harborFullVersion(r: RunIndexEntry): number | null {
  if (!isActual(r) || (r.adapter === "live_http" && r.workspace_live_contract !== true)) return null;
  const dataset = r.dataset_name?.match(/^golden_harbordesk_(?:v(\d+)_)?\d+\.jsonl$/i);
  if (dataset) return Number(dataset[1] ?? 1);
  // Committed historical indexes lacked dataset metadata. Match only the explicit
  // old actual offline benchmark label; never infer "live" from an arbitrary label.
  return r.adapter === "offline_rag" && /HarborDesk.*full.*benchmark.*offline RAG/i.test(r.label)
    ? 1 : null;
}
const newest = (a: RunIndexEntry, b: RunIndexEntry) =>
  (Date.parse(b.created_at) || 0) - (Date.parse(a.created_at) || 0);
export function preferredFullRun(runs: RunIndexEntry[]): RunIndexEntry | undefined {
  return runs.filter(r=>harborFullVersion(r)!==null)
    .sort((a,b)=>(harborFullVersion(b)!-harborFullVersion(a)!) || b.total_cases-a.total_cases || newest(a,b))[0];
}
export function preferredRun(runs: RunIndexEntry[]): RunIndexEntry | undefined {
  return preferredFullRun(runs) ?? runs.filter(isActual).sort((a,b)=>
    Number(Boolean(b.workspace_live_contract))-Number(Boolean(a.workspace_live_contract)) || newest(a,b))[0];
}

// These two published older indexes predate the provenance fields; their exact
// reports are known live contract checks. Future entries need explicit metadata.
const legacyVerifiedLive = new Set(["20261229-232816-603cda", "20261229-232750-641e0e"]);
export function isVerifiedLiveCheck(run: RunIndexEntry): boolean {
  return run.adapter === "live_http" && run.passed_gate && run.total_cases <= 3
    && (run.workspace_live_contract === true || (run.workspace_live_contract == null && legacyVerifiedLive.has(run.run_id)));
}

export function sameRecordedBaseline(current: EvalRunReport, candidate: EvalRunReport | null): EvalRunReport | null {
  if (!candidate || current.run_id === candidate.run_id || current.dataset_name !== candidate.dataset_name) return null;
  const fixtures = new Set(["mock_good","mock_bad"]);
  if (current.adapter !== candidate.adapter && !(fixtures.has(current.adapter) && fixtures.has(candidate.adapter))) return null;
  if ((current.dataset_digest || candidate.dataset_digest) && current.dataset_digest !== candidate.dataset_digest) return null;
  if (current.workspace_live_contract !== candidate.workspace_live_contract) return null;
  if (current.adapter === "live_http" && (current.target_url !== candidate.target_url || current.workspace_id !== candidate.workspace_id)) return null;
  if (current.cases.length !== candidate.cases.length || current.cases.some((c,i)=>c.case_id!==candidate.cases[i].case_id)) return null;
  const gates = current.gate_results.filter(g=>finite(g.baseline));
  if (!gates.length || !gates.every(g => {
    const actual = (candidate.metrics as unknown as Record<string,unknown>)[g.metric];
    return finite(actual) && Math.abs(actual-g.baseline!) < 1e-8;
  })) return null;
  return candidate;
}
export function findGate(report: EvalRunReport, metric: string): GateCheckResult | undefined {
  return report.gate_results.find(g=>g.metric===metric);
}
export function observabilityLabel(value: string | null | undefined): string {
  const labels: Record<string,string> = {
    not_requested: "Not requested",
    not_configured: "Not configured",
    failed: "Failed",
    stored: "Stored (commit confirmed)",
    verified: "Verified by readback",
    submitted_unconfirmed: "Submitted; not verified",
    blocked_by_public_guard: "Blocked by public privacy guard",
  };
  return (value && labels[value]) || "Not measured / not recorded";
}
export function parseReviewRows(raw: string, report: EvalRunReport): Review[] {
  const lines = raw.split(/\r?\n/).filter(line=>line.trim());
  if (!lines.length || lines.length > report.total_cases) throw new Error("Review file must contain matching case rows.");
  const ids = new Set(report.cases.map(c=>c.case_id));
  const seen = new Set<string>();
  return lines.map(line=>{
    const r: unknown = JSON.parse(line);
    if (!object(r) || !text(r.id) || !ids.has(r.id) || seen.has(r.id) || r.calibrated_run_id!==report.run_id
      || (r.human_pass===null ? r.reviewed_by!==null
        : typeof r.human_pass!=="boolean" || !["human","rubric_assisted"].includes(String(r.reviewed_by)))) {
      throw new Error("Review must match this run and unique case IDs, with a boolean verdict and explicit reviewer provenance.");
    }
    seen.add(r.id);
    // Keep only label metadata in browser memory, not imported document/answer text.
    return { id:r.id, calibrated_run_id:report.run_id, human_pass:r.human_pass, reviewed_by:r.reviewed_by } as Review;
  });
}
export function safeReportUrl(value: string | null | undefined, target?: string | null): string | null {
  if (!value || /^\/\/|[\\\u0000-\u001f\u007f]/.test(value)) return null;
  try {
    const relative = value.startsWith("/");
    if (relative && !target) return null;
    const u = relative ? new URL(value, target!) : new URL(value);
    if (!["https:","http:"].includes(u.protocol) || u.username || u.password
      || /^(?:localhost|127\.|0\.0\.0\.0$|\[::1\]|10\.|192\.168\.|172\.(?:1[6-9]|2\d|3[01])\.)/i.test(u.hostname)) return null;
    if (relative && u.origin!==new URL(target!).origin) return null;
    return u.href;
  } catch { return null; }
}
