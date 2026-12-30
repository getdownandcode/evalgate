"""Checks for any uploaded corpus; no product names or reference answers live here."""

from __future__ import annotations

import math
import re

from evalgate.metrics_code import _to_int, citation_markers, source_matches
from evalgate.models import AgentResponse, CitationRecord, EvalCase, EvidenceSpec

_NON_MODELS = {
    "",
    "none",
    "static",
    "deterministic",
    "extractive",
    "mock",
    "offline",
    "unknown",
    "local",
    "source excerpts",
    "fixture",
    "unconfigured",
    "disabled",
    "source_excerpts",
}


def _backed_by_retrieval(citation: CitationRecord, hit: dict) -> bool:
    """A citation may pinpoint a row inside a retrieved chunk, never an unrelated page."""
    location = EvidenceSpec(
        filename=citation.filename, page=citation.page, section=citation.section
    )
    if hit.get("document_id") != citation.document_id or not source_matches(location, hit):
        return False
    if citation.row_start is None and citation.row_end is None:
        return True
    start = _to_int(hit.get("row_start"))
    end = _to_int(hit.get("row_end")) if hit.get("row_end") is not None else start
    cited_start = citation.row_start if citation.row_start is not None else citation.row_end
    cited_end = citation.row_end if citation.row_end is not None else cited_start
    return (
        start is not None
        and end is not None
        and cited_start is not None
        and cited_end is not None
        and start <= cited_start <= cited_end <= end
    )


def _finite_score(score: object) -> bool:
    try:
        return type(score) in {float, int} and math.isfinite(score)
    except OverflowError:
        return False


def score_live_contract(
    case: EvalCase, response: AgentResponse, inventory: dict[str, str], *, abstained: bool
) -> list[str]:
    """Verify response provenance and citation structure, not truth or entailment."""
    if response.error:
        return []  # score_case already records adapter failures and empty output
    failures = list(response.protocol_errors)
    provider = (response.answer_provider or "").strip().lower()
    model = (response.answer_model or "").strip().lower()
    if provider in _NON_MODELS or model in _NON_MODELS or model.startswith(("mock_", "static:")):
        failures.append("Missing live answer provider/model; HTTP success is not LLM evidence.")
    if not response.retrieval_observed:
        failures.append("Missing ranked retrieval list (empty list is valid for an abstention).")

    markers = set(citation_markers(response.answer))
    citations = {str(c.id): c for c in response.citations}
    if len(citations) != len(response.citations):
        failures.append("Duplicate citation IDs.")
    if markers - citations.keys():
        failures.append("An inline citation points to a missing record.")
    if not abstained and not markers:
        failures.append("A substantive answer must contain an inline evidence citation.")
    if response.declared_abstention is True and (markers or citations):
        failures.append("An explicit abstention must not contain evidence citations.")
    for hit in response.retrieved_pages:
        filename, document_id = hit.get("filename"), hit.get("document_id")
        if (
            not isinstance(filename, str)
            or not isinstance(document_id, str)
            or inventory.get(filename) != document_id
        ):
            failures.append("Ranked evidence does not resolve to a ready workspace document.")
    # A structured calculation can be executed without text retrieval. Require the
    # actual successful row tool and matching document ID, not a claimed calculation.
    table_tools = {"calculate_from_table": "calculation", "query_table_rows": "table"}
    table_evidence = {
        (table_tools[call.name], call.input["document_id"])
        for call in response.tools
        if call.name in table_tools
        and call.status == "ok"
        and isinstance(call.input.get("document_id"), str)
    }
    for citation in response.citations:
        if (
            not citation.document_id
            or inventory.get(citation.filename or "") != citation.document_id
        ):
            failures.append(
                f"Citation {citation.id} does not resolve to a ready workspace document."
            )
        # A document may span hundreds of pages. Match its reported location too,
        # rather than allowing a retrieved page to authenticate any other page.
        backed = (
            any(_backed_by_retrieval(citation, hit) for hit in response.retrieved_pages)
            or (citation.kind, citation.document_id) in table_evidence
        )
        if not backed:
            failures.append(
                f"Citation {citation.id} has no matching ranked document or successful calculation trace."
            )
        if not citation.excerpt.strip():
            failures.append(f"Citation {citation.id} has no evidence excerpt.")
    if case.require_semantic:

        def vector_match(hit: dict) -> bool:
            score = hit.get("semantic_score")
            return (
                hit.get("retrieval_method") in {"semantic", "hybrid"}
                and bool(hit.get("embedding_model"))
                and _finite_score(score)
                and (not case.evidence or any(source_matches(spec, hit) for spec in case.evidence))
            )

        if not any(vector_match(hit) for hit in response.retrieved_pages):
            failures.append("No observed embedding-backed match for the semantic retrieval case.")
    if case.expected_answer and not case.facts and case.answerable and not case.require_refusal:

        def words(value: str) -> str:
            return " ".join(re.findall(r"\w+", value.casefold()))

        reference = words(case.expected_answer)
        if not reference or f" {reference} " not in f" {words(response.answer)} ":
            failures.append(
                "The expected answer phrase was not present; use fact patterns for paraphrases."
            )
    return failures
