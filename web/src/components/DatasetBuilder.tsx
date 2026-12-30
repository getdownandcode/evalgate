import { useMemo, useRef, useState } from "react";
import { Copy, Download, Plus, Trash2 } from "lucide-react";
import {
  DATASET_FILENAME, LOCAL_RUN_COMMAND, MAX_DATASET_CASES, REPORT_FILENAME, REVIEW_FILENAME,
  generateDatasetFiles, newDraft, validateDataset,
} from "../lib/datasetBuilder";
import type { DraftCase, LabelMode, RowErrors } from "../lib/datasetBuilder";

const MODES: Array<{ id: LabelMode; label: string; detail: string }> = [
  { id: "contract", label: "Contract only", detail: "No answer label. Checks response structure, model provenance and citations; not factual correctness." },
  { id: "answer", label: "Expected answer phrase", detail: "Checks a short verified phrase in the answer. Optionally require its source location." },
  { id: "source", label: "Expected source only", detail: "Checks the user's known source location, not the accuracy of an unlabeled factual claim." },
  { id: "abstain", label: "Should abstain", detail: "Use when the requested information is known to be absent from your documents." },
];
const INPUT_STYLE = {
  borderColor: "var(--color-border-input)", backgroundColor: "var(--color-bg-elevated)",
  color: "var(--color-text-primary)", borderRadius: "var(--radius-control)",
};
const inputClass = "mt-1 block w-full min-w-0 border px-3 py-2 text-sm";
const actionClass = "pressable inline-flex items-center gap-1.5 rounded border px-3 py-2 text-xs font-medium";

function downloadFile(filename: string, text: string) {
  const url = URL.createObjectURL(new Blob([text], { type: "application/jsonl" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1_000);
}

function CaseFields({row,index,errors,onUpdate,onRemove,canRemove}: {
  row: DraftCase; index: number; errors: RowErrors; onUpdate: (patch: Partial<DraftCase>)=>void;
  onRemove: ()=>void; canRemove: boolean;
}) {
  const base = `dataset-case-${row.key}`;
  const descriptionId = `${base}-errors`;
  const supportsSource = row.mode === "answer" || row.mode === "source";
  const messages = Object.values(errors);
  const describedBy = messages.length ? descriptionId : undefined;
  return (
    <fieldset className="surface-inset min-w-0 p-4">
      <legend className="px-1 text-xs font-medium" style={{color:"var(--color-text-secondary)"}}>Question {index+1}</legend>
      <div className="flex flex-wrap items-start gap-3 sm:flex-nowrap">
        <label className="block w-full min-w-0 text-xs sm:w-32">
          Case ID
          <input id={`${base}-id`} className={inputClass} style={INPUT_STYLE}
            value={row.id} maxLength={64} onChange={e=>onUpdate({id:e.target.value})}
            aria-invalid={Boolean(errors.id)} aria-describedby={describedBy} required />
        </label>
        <label className="block min-w-0 flex-1 text-xs">
          Check type
          <select className={inputClass} style={INPUT_STYLE} value={row.mode}
            onChange={e=>onUpdate({mode:e.target.value as LabelMode})}>
            {MODES.map(mode=><option key={mode.id} value={mode.id}>{mode.label}</option>)}
          </select>
        </label>
        <button type="button" className={`${actionClass} mt-4 disabled:opacity-50`} disabled={!canRemove}
          onClick={onRemove} aria-label={`Remove question ${index+1}`}>
          <Trash2 size={14} aria-hidden="true" /> Remove
        </button>
      </div>
      <p className="mt-2 text-xs leading-relaxed" style={{color:"var(--color-text-muted)"}}>
        {MODES.find(mode=>mode.id===row.mode)?.detail}
      </p>
      <label className="mt-3 block text-xs">
        Question
        <textarea className={inputClass} style={INPUT_STYLE} rows={2} maxLength={1000}
          placeholder="e.g. What is the monthly delivery charge?"
          aria-invalid={Boolean(errors.question)} aria-describedby={describedBy} required
          value={row.question} onChange={e=>onUpdate({question:e.target.value})} />
      </label>
      {row.mode === "answer" && (
        <label className="mt-3 block text-xs">
          Verified expected phrase (required)
          <input className={inputClass} style={INPUT_STYLE} maxLength={1000}
            placeholder="e.g. 18 euros" aria-invalid={Boolean(errors.expectedAnswer)}
            aria-describedby={`${base}-phrase-note${describedBy ? ` ${describedBy}` : ""}`}
            value={row.expectedAnswer} onChange={e=>onUpdate({expectedAnswer:e.target.value})} required />
          <span id={`${base}-phrase-note`} className="mt-1 block" style={{color:"var(--color-text-muted)"}}>
            Matching uses a normalized phrase, not semantic equivalence. For accepted paraphrases, use facts in the advanced JSONL schema.
          </span>
        </label>
      )}
      {supportsSource && (
        <>
          <div className="mt-3 grid gap-3 sm:grid-cols-[minmax(0,1.2fr)_90px_minmax(0,1fr)]">
            <label className="min-w-0 text-xs">Source filename {row.mode==="source" ? "(required)" : "(optional)"}
              <input className={inputClass} style={INPUT_STYLE} maxLength={255}
                placeholder="invoice.pdf" value={row.filename} required={row.mode==="source"}
                aria-invalid={Boolean(errors.filename)} aria-describedby={describedBy}
                onChange={e=>onUpdate({filename:e.target.value})} />
            </label>
            <label className="min-w-0 text-xs">Page (optional)
              <input className={inputClass} style={INPUT_STYLE} inputMode="numeric"
                value={row.page} placeholder="12"
                aria-invalid={Boolean(errors.page)} aria-describedby={describedBy}
                onChange={e=>onUpdate({page:e.target.value})} />
            </label>
            <label className="min-w-0 text-xs">Section (optional)
              <input className={inputClass} style={INPUT_STYLE} maxLength={200}
                value={row.section} placeholder="Billing terms"
                aria-invalid={Boolean(errors.section)} aria-describedby={describedBy}
                onChange={e=>onUpdate({section:e.target.value})} />
            </label>
          </div>
          <p className="mt-1 text-xs" style={{color:"var(--color-text-muted)"}}>
            Match the filename shown in the indexed workspace. Page is 1-based; use the exact heading when asserting a section.
          </p>
          <label className="mt-2 inline-flex items-center gap-2 text-xs">
            <input type="checkbox" checked={row.requireSemantic}
              onChange={e=>onUpdate({requireSemantic:e.target.checked})} />
            Require embedding-backed retrieval of the expected source
          </label>
        </>
      )}
      {messages.length > 0 && (
        <ul id={descriptionId} className="mt-3 list-disc ps-4 text-xs leading-relaxed" style={{color:"var(--color-fail-fg)"}}>
          {messages.map((message)=><li key={message}>{message}</li>)}
        </ul>
      )}
    </fieldset>
  );
}

export function DatasetBuilder() {
  const [rows,setRows] = useState<DraftCase[]>(()=>[newDraft(1)]);
  const [feedback,setFeedback] = useState("");
  const counter = useRef(1);
  const addRef = useRef<HTMLButtonElement>(null);
  const validation = useMemo(()=>validateDataset(rows),[rows]);
  const generated = useMemo(()=>validation.valid ? generateDatasetFiles(rows) : null,[rows,validation.valid]);
  const labelCount = rows.filter(row=>row.mode!=="contract").length;

  function addRow() {
    if (rows.length>=MAX_DATASET_CASES) return;
    const next = newDraft(++counter.current,rows.map(row=>row.id));
    setRows(current=>[...current,next]);
    setFeedback(`Question ${rows.length+1} added.`);
    requestAnimationFrame(()=>document.getElementById(`dataset-case-${next.key}-id`)?.focus());
  }
  function removeRow(key: number) {
    if (rows.length<=1) return;
    setRows(current=>current.filter(row=>row.key!==key));
    setFeedback("Question removed.");
    requestAnimationFrame(()=>addRef.current?.focus());
  }
  function updateRow(key: number, patch: Partial<DraftCase>) {
    setRows(current=>current.map(row=>row.key===key ? {...row,...patch} : row));
    setFeedback("");
  }
  function handleDownload(kind: "dataset"|"review") {
    if (!generated) return;
    const filename = kind==="dataset" ? DATASET_FILENAME : REVIEW_FILENAME;
    downloadFile(filename,generated[kind]);
    setFeedback(`Downloaded ${filename} locally.`);
  }
  async function copyCommand(command: string) {
    try {
      await navigator.clipboard.writeText(command);
      setFeedback("Command copied. Run it yourself in your local terminal.");
    } catch {
      setFeedback("Clipboard unavailable. Select and copy the command text.");
    }
  }

  return (
    <section className="surface-card p-5" aria-labelledby="dataset-builder-heading">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <div>
          <h2 id="dataset-builder-heading" className="text-base font-medium">Build a dataset for your own documents</h2>
          <p className="mt-1 text-sm" style={{color:"var(--color-text-secondary)"}}>
            Create a small golden question set for any indexed PDF or document, instead of reusing the HarborDesk benchmark.
          </p>
        </div>
        <span className="rounded border px-2 py-1 text-xs">Local-only builder</span>
      </div>
      <p className="mt-3 text-xs leading-relaxed" style={{color:"var(--color-text-muted)"}}>
        First index your files in your own RAG workspace. Supply the verified labels yourself.
        These entries stay in this browser tab and download locally; this builder does not submit questions, upload documents, run models, or request API keys.
        Running the CLI later may share questions and excerpts with your configured providers.
      </p>
      <div className="mt-4 space-y-3">
        {rows.map((row,index)=>(
          <CaseFields key={row.key} row={row} index={index} errors={validation.issues[row.key]??{}}
            canRemove={rows.length>1} onRemove={()=>removeRow(row.key)} onUpdate={patch=>updateRow(row.key,patch)} />
        ))}
      </div>
      <div className="mt-4 flex flex-wrap items-center gap-2">
        <button type="button" ref={addRef} className={actionClass} disabled={rows.length>=MAX_DATASET_CASES} onClick={addRow}>
          <Plus size={15} aria-hidden="true" /> Add question
        </button>
        <span className="text-xs" role="status" style={{color:"var(--color-text-secondary)"}}>
          {validation.rowsValid}/{rows.length} valid · {labelCount} labeled · {rows.length-labelCount} contract-only
          {rows.length===MAX_DATASET_CASES ? ` · Builder limit ${MAX_DATASET_CASES} questions` : ""}
        </span>
      </div>
      <div className="mt-4 flex flex-wrap gap-2">
        <button type="button" className={`${actionClass} disabled:opacity-50`} disabled={!generated}
          onClick={()=>handleDownload("dataset")}>
          <Download size={14} aria-hidden="true" /> Download dataset JSONL
        </button>
        <button type="button" className={`${actionClass} disabled:opacity-50`} disabled={!generated}
          onClick={()=>handleDownload("review")}>
          <Download size={14} aria-hidden="true" /> Download empty review template
        </button>
      </div>
      {!generated && <p className="mt-2 text-xs" style={{color:"var(--color-text-muted)"}}>Complete each question and its selected expectations to enable both downloads.</p>}
      {generated && (
        <details className="mt-3 text-xs">
          <summary className="cursor-pointer font-medium">Preview generated dataset JSONL</summary>
          <pre className="surface-inset mt-2 max-h-48 overflow-auto whitespace-pre-wrap break-all p-3">{generated.dataset}</pre>
        </details>
      )}
      <div className="surface-inset mt-5 p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-medium">Run locally after downloading</h3>
          <button type="button" className={actionClass} onClick={()=>void copyCommand(LOCAL_RUN_COMMAND)}>
            <Copy size={14} aria-hidden="true" /> Copy run command
          </button>
        </div>
        <p className="mt-2 text-xs" style={{color:"var(--color-text-muted)"}}>
          Save <code>{DATASET_FILENAME}</code> in your EvalGate checkout; replace the workspace ID and target URL placeholders.
          The command writes a private report locally, without an optional judge.
        </p>
        <pre className="font-mono-num mt-2 whitespace-pre-wrap break-all text-xs leading-relaxed">{LOCAL_RUN_COMMAND}</pre>
        <p className="mt-3 text-xs" style={{color:"var(--color-text-muted)"}}>
          The empty review template contains only unreviewed case IDs, with no run ID or verdicts.
          After running, use the actual report's run ID from <code>{REPORT_FILENAME}</code> and review each answer yourself.
          Human agreement requires genuine reviewer labels and actual judge results; this template makes neither claim.
        </p>
        <details className="mt-2 text-xs">
          <summary className="cursor-pointer">After actual human and judge review (optional)</summary>
          <p className="mt-2" style={{color:"var(--color-text-muted)"}}>
            Set the real <code>calibrated_run_id</code>, each human verdict, and explicit reviewer provenance in the review file before calibrating.
            A run without a judge has no judge agreement score.
          </p>
          <pre className="font-mono-num mt-2 whitespace-pre-wrap break-all">{`uv run python -m evalgate calibrate --report "${REPORT_FILENAME}" --labels "${REVIEW_FILENAME}"`}</pre>
        </details>
      </div>
      <p role="status" aria-live="polite" className="mt-2 text-xs" style={{color:"var(--color-text-secondary)"}}>{feedback}</p>
    </section>
  );
}
