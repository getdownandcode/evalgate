# HarborDesk v4 (typed rubric experiment)

V4 retains the exact 30 questions, evidence, tools, expected arguments and
strict v2 gate thresholds. Only two fact matchers change: required concept
aliases (mandatory MFA, 2FA, second factor) and exact integer field aliases
(node count/nodes), including labeled table cells. These are deterministic
bounded grammar checks, not a general semantic judge. Ambiguous or conflicting
values and explicit negation fail closed. Legacy regex facts continue unchanged.

The d825401 v3 live run remains **26/30, blocked**; no historical rescoring.
A matching fact never repairs a wrong tool argument, citation or missing evidence.
Use the explicit `full30v4` manual profile or CLI dataset
`datasets/golden_harbordesk_v4_30.jsonl` to run the new digest. The default v3
profile remains unchanged until separately approved. Human labels stay pending.
