# HarborDesk v3 rubric corrections

The 30 questions, five fictional files, expected evidence, safety cases,
table tools, and gate thresholds are unchanged from v2. Only two labeled
answer checks change. V2's published results remain historical, not rescored.

| Case | Source and question | v2 false negative | v3 correction |
|---|---|---|---|
| hd2-21 | Runbook, Postmortem Timeline: which severities and which action-item fields? | Required the unasked word “blameless” | Require severity 1 and 2, owner, priority, completion date |
| hd2-25 | Cloud-spend CSV row 4: postgres-primary, US-EAST, $3,100.00, 2 nodes | Rejected the valid prose “node count is 2” | Accept exact integer 2 in natural phrasing or the original table form; reject 12, 20 and fractional values |

Both corrections were motivated by the recorded v2 live run
`20261230-011027-5e77cb`, not by altering the source documents. Use
`full30` for v3 or `full30v2` for the old rubric. The separate v3 human
review template has no completed or invented judgments. Never compare
scores across the two different dataset digests as a regression baseline.
