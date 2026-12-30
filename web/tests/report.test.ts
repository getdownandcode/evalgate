import assert from "node:assert/strict";
import { test } from "node:test";
import { readFileSync } from "node:fs";
import {
  parseRunIndex, parseRunReport, preferredRun, preferredFullRun, sameRecordedBaseline,
  parseReviewRows, findGate, observabilityLabel, isVerifiedLiveCheck, safeReportUrl,
} from "../src/lib/report.ts";
import type { RunIndexEntry, EvalRunReport } from "../src/types.ts";
const data = (name: string) => JSON.parse(readFileSync(new URL(`../public/data/${name}`,import.meta.url),"utf8"));
const index = parseRunIndex(data("runs.json"));
const run = (id: string) => parseRunReport(data(index.find(r=>r.run_id===id)!.file.split("/").at(-1)!));
const oldFull = index.find(r=>r.adapter==="offline_rag" && r.total_cases===15)!;

test("all historical published reports and index still validate", ()=>{
  assert.ok(index.length>0);
  for(const item of index) assert.equal(run(item.run_id).run_id,item.run_id);
});
test("newest actual 30-case v2 becomes default even if blocked, not Microsoft or mock", ()=>{
  // Keep selection-policy fixtures independent of the growing published catalog.
  const record=(id: string, patch: Partial<RunIndexEntry> = {}): RunIndexEntry=>({
    run_id:id,file:`./data/run_${id}.json`,label:id,adapter:"offline_rag",
    dataset_name:"golden_harbordesk_15.jsonl",total_cases:15,created_at:"2030-01-01T00:00:00Z",
    passed_gate:true,recall_at_5:null,mrr:null,faithfulness:null,correct_tool_rate:null,
    safety_pass_rate:null,latency_p95_ms:0,cost_per_query_usd:0,...patch,
  });
  const full15=record("actual-v1");
  const olderV2=record("older-v2",{dataset_name:"golden_harbordesk_v2_30.jsonl",total_cases:30,
    created_at:"2029-01-01T00:00:00Z"});
  const latestV2=record("actual-v2",{dataset_name:"golden_harbordesk_v2_30.jsonl",total_cases:30,
    passed_gate:false,created_at:"2030-02-01T00:00:00Z"});
  const microsoft=record("microsoft",{dataset_name:"golden_30.jsonl",total_cases:30,
    created_at:"2031-01-01T00:00:00Z"});
  const mock=record("mock-v2",{dataset_name:"golden_harbordesk_v2_30.jsonl",total_cases:30,
    adapter:"mock_good",created_at:"2031-01-01T00:00:00Z"});
  const unverifiedLive=record("unverified-live",{dataset_name:"golden_harbordesk_v2_30.jsonl",total_cases:30,
    adapter:"live_http",created_at:"2032-01-01T00:00:00Z"});
  const catalog=[full15,olderV2,microsoft,mock,latestV2,unverifiedLive];
  assert.equal(preferredFullRun(catalog)?.run_id,latestV2.run_id);
  assert.equal(preferredRun([...catalog].reverse())?.run_id,latestV2.run_id);
  assert.equal(preferredFullRun([full15,olderV2])?.run_id,olderV2.run_id);
  assert.equal(preferredFullRun([full15,microsoft,mock,unverifiedLive])?.run_id,full15.run_id);
  assert.equal(preferredRun([mock]),undefined);
});
test("invalid/mismatched reports and index fail closed", ()=>{
  assert.throws(()=>parseRunIndex([{}]),/malformed/);
  assert.throws(()=>parseRunIndex([...index,index[0]]),/duplicate/);
  const current=run(oldFull.run_id);
  assert.throws(()=>parseRunReport(current,"wrong-run"),/does not match/);
  assert.throws(()=>parseRunReport({...current,cases:[]}),/no cases/);
  assert.throws(()=>parseRunReport({...current,metrics:{...current.metrics,recall_at_5:"wrong"}}),/malformed metric/);
});
test("actual and mock reports are not compatible merely because dataset names match", ()=>{
  const current=run(oldFull.run_id);
  const candidate: EvalRunReport={...current,adapter:"mock_good",run_id:"mock-other"};
  assert.equal(sameRecordedBaseline(current,candidate),null);
});
test("only gate records define thresholds and live provenance/observability are explicit", ()=>{
  const live=run("20261229-232816-603cda");
  assert.equal(findGate(live,"recall_at_5"),undefined);
  assert.equal(findGate(live,"case_pass_rate")?.threshold,1);
  assert.equal(observabilityLabel(undefined),"Not measured / not recorded");
  assert.equal(observabilityLabel("submitted_unconfirmed"),"Submitted; not verified");
  assert.equal(observabilityLabel("verified"),"Verified by readback");
  assert.equal(isVerifiedLiveCheck({...index.find(r=>r.run_id===live.run_id)!,run_id:"unverified-new"}),false);
});
test("review labels are run-scoped; empty, duplicate, wrong-run or ambiguous rows rejected", ()=>{
  const report=run(oldFull.run_id);
  const row={id:report.cases[0].case_id,calibrated_run_id:report.run_id,human_pass:true,reviewed_by:"human",answer:"private imported text"};
  assert.deepEqual(parseReviewRows(JSON.stringify(row),report),[{id:row.id,calibrated_run_id:row.calibrated_run_id,human_pass:true,reviewed_by:"human"}]);
  for(const raw of ["",JSON.stringify({...row,calibrated_run_id:"wrong"}),JSON.stringify({...row,human_pass:null}),JSON.stringify(row)+"\n"+JSON.stringify(row)])assert.throws(()=>parseReviewRows(raw,report),/Review/);
});
test("citation links resolve relative to evaluated public target; offline and unsafe links hidden", ()=>{
  assert.equal(safeReportUrl("/api/doc#page=1","https://example.com"),"https://example.com/api/doc#page=1");
  assert.equal(safeReportUrl("/api/doc","http://127.0.0.1:8000"),null);
  assert.equal(safeReportUrl("javascript:alert(1)"),null);
  assert.equal(safeReportUrl("//untrusted.example/path","https://example.com"),null);
  assert.equal(safeReportUrl("https://user:secret@example.com"),null);
});
