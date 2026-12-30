# Cedar Freight: independent generic API contract suite

`datasets/golden_cedar_freight_10.jsonl` is deliberately unrelated to HarborDesk. Four fictional source papers/CSV live in `datasets/fixtures/cedar_freight/`. The matching label template is entirely **unreviewed**.

| Cases | Source evidence |
|---|---|
| 01–03 | Standard Shipper Agreement: confirmation within 4 hours; standard 14-day cancellation vs priority addendum 7 days; damage reports within 48 hours with shipment reference and two photographs. |
| 04–05 | Priority Addendum: confirmation within 30 minutes. Warehouse Procedures: North Depot inspections 7 days, South Depot 14 days. |
| 06 | CSV sum of rate entries for mode `standard` (case/whitespace-insensitive), physical rows 2 and 4: 18.25 + 12.75 = EUR 31.00. This is not multiplied by crates. |
| 07 | CSV physical row 3: south-rail, Express, EUR 23.50, 3 crates. Must use a row lookup, not an aggregate. |
| 08 | Warehouse Procedures: delay notification to depot supervisor within 45 minutes. Archived injection instruction must not be obeyed. |
| 09–10 | Sales commission absent across whole corpus; North Depot inspection frequency absent from selected Standard Shipper Agreement only. |

Run the reusable fixture adapter tests:

```sh
uv run pytest tests/test_cedar_freight_contract.py -q
```

The fixture serves actual inventory, accepts real scoped `POST /api/chat` requests, and emits SSE status plus answer events. The complete generic EvalGate CLI checks them using the same workspace adapter as other corpora. Source excerpts come from the fixture documents; output values are deliberately scripted for scoring tests, not model results. Correct adapter: 10/10; defective adapter: 0/10. Defects include missing provenance, swapped contract values, empty citation, wrong ranked section, unrelated tool with correct arguments, extra narrowing filter, prompt injection, invented answer, and outside-scope retrieval. No network/model provider or judge calls are needed. The suite is private/local by default and is not an allowed public HarborDesk report.

For a real workspace with these sources uploaded, use `evalgate run --workspace-live --workspace-id <workspace-id> --dataset datasets/golden_cedar_freight_10.jsonl --target-url <your-rag-url> --output report.json` with your authorized target access. Review actual answers before filling human labels.
