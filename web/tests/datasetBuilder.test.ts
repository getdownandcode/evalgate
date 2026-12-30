import assert from "node:assert/strict";
import { test } from "node:test";
import {
  DATASET_FILENAME, LOCAL_RUN_COMMAND, MAX_DATASET_CASES, generateDatasetFiles,
  newDraft, validateDataset,
} from "../src/lib/datasetBuilder.ts";
import type { DraftCase } from "../src/lib/datasetBuilder.ts";

const row = (key: number, patch: Partial<DraftCase> = {}): DraftCase => ({
  ...newDraft(key), question: `Question ${key}?`, ...patch,
});
const read = (jsonl: string) => jsonl.trimEnd().split("\n").map(line=>JSON.parse(line));

test("contract-only export omits all ground-truth fields, including inactive drafts", ()=>{
  const item = row(1,{ id:"contract-1",question:"  What is covered?  ",
    expectedAnswer:"hidden draft",filename:"hidden.pdf",page:"5",section:"hidden",requireSemantic:true });
  assert.deepEqual(read(generateDatasetFiles([item]).dataset),[{id:"contract-1",question:"What is covered?"}]);
});

test("answer phrase, known source-only, and missing-document abstention match the CLI schema", ()=>{
  const rows = [
    row(1,{mode:"answer",expectedAnswer:" 18 euros ",filename:"freight.pdf",page:"1",section:"Billing",requireSemantic:true}),
    row(2,{mode:"source",filename:"工程 manual.pdf",section:"Eligibility"}),
    row(3,{mode:"abstain",expectedAnswer:"Hidden incompatible draft",filename:"ignored.pdf"}),
    row(4,{mode:"answer",expectedAnswer:"37 credits"}),
  ];
  const { dataset,review } = generateDatasetFiles(rows);
  assert.deepEqual(read(dataset),[
    {id:"q1",question:"Question 1?",answerable:true,expected_answer:"18 euros",expected_sources:[{filename:"freight.pdf",page:1,section:"Billing"}],require_semantic:true},
    {id:"q2",question:"Question 2?",answerable:true,expected_sources:[{filename:"工程 manual.pdf",section:"Eligibility"}]},
    {id:"q3",question:"Question 3?",answerable:false},
    {id:"q4",question:"Question 4?",answerable:true,expected_answer:"37 credits"},
  ]);
  const reviews=read(review);
  assert.equal(reviews.length,rows.length);
  for(let i=0;i<rows.length;i++) assert.deepEqual(reviews[i],{
    id:rows[i].id,calibrated_run_id:null,human_pass:null,reviewed_by:null,notes:"",
  });
  assert.ok(dataset.endsWith("\n") && review.endsWith("\n"));
});

test("duplicate IDs, missing expected data, paths and invalid page numbers block both downloads", ()=>{
  const invalidSets = [
    [row(1,{id:"repeat"}),row(2,{id:"Repeat"})],
    [row(1,{id:"bad id"})],
    [row(1,{question:"   "})],
    [row(1,{question:"x".repeat(1001)})],
    [row(1,{mode:"answer",expectedAnswer:"..."})],
    [row(1,{mode:"source",filename:""})],
    [row(1,{mode:"source",filename:"/private/report.pdf"})],
    [row(1,{mode:"source",filename:"C:\\report.pdf"})],
    [row(1,{mode:"source",filename:"report.pdf",page:"0"})],
    [row(1,{mode:"source",filename:"report.pdf",page:"-1"})],
    [row(1,{mode:"source",filename:"report.pdf",page:"1.5"})],
    [row(1,{mode:"source",filename:"report.pdf",page:"999999999999999999999999"})],
    [row(1,{mode:"answer",expectedAnswer:"Valid phrase",page:"2"})],
    [row(1,{mode:"answer",expectedAnswer:"Valid phrase",requireSemantic:true})],
    [row(1,{mode:"source",filename:"report.pdf",section:"a".repeat(201)})],
    [],
    Array.from({length:MAX_DATASET_CASES+1},(_,i)=>row(i+1)),
  ];
  for(const rows of invalidSets) {
    assert.equal(validateDataset(rows).valid,false,JSON.stringify(rows[0]));
    assert.throws(()=>generateDatasetFiles(rows),/Complete and correct every case/);
  }
});

test("new rows get unique default IDs even when a user previously edited them", ()=>{
  assert.equal(newDraft(2,["q1"," q2 ","Q3"]).id,"q4");
});

test("CLI command remains a static local template with no inferred target or credentials", ()=>{
  assert.match(LOCAL_RUN_COMMAND,/--workspace-live/);
  assert.match(LOCAL_RUN_COMMAND,/--workspace-id "YOUR_WORKSPACE_ID"/);
  assert.match(LOCAL_RUN_COMMAND,/--target-url "YOUR_RAG_URL"/);
  assert.match(LOCAL_RUN_COMMAND,/--judge-provider none/);
  assert.ok(LOCAL_RUN_COMMAND.includes(`--dataset "${DATASET_FILENAME}"`));
  assert.doesNotMatch(LOCAL_RUN_COMMAND,/https:\/\/|api[_-]?key|observe-public/i);
  assert.equal(LOCAL_RUN_COMMAND.split("\n").length,6);
  assert.ok(LOCAL_RUN_COMMAND.split("\n").slice(0,-1).every(line=>line.endsWith("\\")));
});
