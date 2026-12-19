#!/usr/bin/env python3
"""Bounded GLEIF -> SEC M&A investigation; no autonomous graph expansion.

L2 accounting edges create research leads, not acquisitions. Only exact LEI-
identified counterparties with an SEC-filing identity can yield transaction
evidence. Every result is REVIEW-only and provenance-bearing.
"""
from __future__ import annotations

from typing import Callable, Any

from iterative_expansion import HelixFact
from providers.gleif_relationship_provider import EDGE_FACT_TYPE
from root_entity_resolver import normalize_name

TRANSACTION_TYPES = {
    "ACQUIRED", "AGREED_TO_ACQUIRE", "MERGED_WITH",
    "MERGER", "COMPLETED_ACQUISITION",
}


def transaction_stage(event: dict[str, Any]) -> str:
    """Derive transaction stage without trusting legacy parser status."""
    kind = event.get("event_type")
    if kind == "AGREED_TO_ACQUIRE":
        return "AGREEMENT_NOT_CLOSING"
    if kind in ("ACQUIRED", "COMPLETED_ACQUISITION"):
        return "COMPLETION_CANDIDATE_REVIEW"
    return "TRANSACTION_STAGE_UNDETERMINED"


def _sec_pair_event(sec_fact: HelixFact, investigated: str, root: str) -> list[dict[str, Any]]:
    """SEC counterparty output must name our exact other legal entity.

    The provider extracts an event from a filing for 'investigated'. The
    counterparty (sec_fact.value) must be the known root company, otherwise
    it is not evidence about this L2 pair.
    """
    if normalize_name(sec_fact.value) != normalize_name(root):
        return []
    return [
        {
            "accession": ev.get("accession"),
            "filing_date": ev.get("filing_date"),
            "document_url": ev.get("document_url"),
            "event_type": ev.get("event_type"),
            "event_status": ev.get("status"),
            "normalized_transaction_stage": transaction_stage(ev),
            "filing_source_role": "RELATED_ENTITY_FILER",
            "extraction_rule": ev.get("extraction_rule"),
            "source_text": ev.get("source_text"),
        }
        for ev in sec_fact.evidence
        if ev.get("type") == "EDGAR_MA_EVENT"
        and ev.get("event_type") in TRANSACTION_TYPES
        and normalize_name(ev.get("pivot_name") or "") == normalize_name(investigated)
    ]


def _seed_filing_events(facts: list[HelixFact], seed_name: str,
                        target_name: str, direction: str) -> list[dict[str, Any]]:
    """Use existing parent SEC filing extraction to link a specific child.

    The parent seed is already queried by run_expansion. This does not
    duplicate SEC downloads, trust arbitrary substring mentions, or infer
    an acquisition from L2. Exact normalized counterparty plus original
    filing-pivot match is mandatory.
    """
    hits = []
    for fact in facts:
        if fact.source != "EDGAR_MA" or fact.fact_type != "LEGAL_ENTITY":
            continue
        if normalize_name(fact.value) != normalize_name(target_name):
            continue
        for evidence in fact.evidence:
            if (evidence.get("type") == "EDGAR_MA_EVENT"
                    and evidence.get("event_type") in TRANSACTION_TYPES
                    and normalize_name(evidence.get("pivot_name") or "") == normalize_name(seed_name)):
                hits.append({
                    "source": ("SEC_ACQUIRING_PARENT_FILING" if direction == "SEED_IS_PARENT"
                               else "SEC_ACQUIRED_COMPANY_FILING"),
                    "filing_source_role": ("PARENT_FILER" if direction == "SEED_IS_PARENT"
                                           else "CHILD_FILER"),
                    "filing_pivot": seed_name,
                    "accession": evidence.get("accession"),
                    "filing_date": evidence.get("filing_date"),
                    "document_url": evidence.get("document_url"),
                    "event_type": evidence.get("event_type"),
                    "event_status": evidence.get("status"),
                    "normalized_transaction_stage": transaction_stage(evidence),
                    "source_text": evidence.get("source_text"),
                    "decision": "REVIEW_ONLY_NOT_TRANSACTION_CONFIRMATION",
                })
    return hits


def investigate_l2_leads(
    *, seed: HelixFact, facts: list[HelixFact], edgar_provider: Callable,
    max_probes: int = 3,
) -> dict[str, Any]:
    """Probe SEC for a bounded set of new entities surfaced by L2 edges.

    Does not append parser output into the trusted expansion graph. Every
    candidate is reviewed independently. Successful SEC pair matches don't
    imply that GLEIF relationship effective date equals acquisition date.
    """
    max_probes = max(0, int(max_probes))
    # SEC candidate enrichment may add sibling edges: never treat these
    # as research leads for the original seed.
    seed_lei = (seed.metadata.get("identifiers") or {}).get("lei")
    if not seed_lei:
        # Research fixtures and older consumers need not supply a typed LEI.
        # Recover it ONLY from an edge whose original identity anchor points
        # to an endpoint bearing the seed's exact normalized legal name.
        # SEC-enriched siblings cannot authorize a seed identity by proximity.
        anchors = {
            anchor
            for e in facts if e.fact_type == EDGE_FACT_TYPE
            for anchor in [e.metadata.get("identity_anchor_lei")]
            if anchor and any(
                endpoint.get("lei") == anchor
                and normalize_name(endpoint.get("legal_name") or "")
                    == normalize_name(seed.value)
                for endpoint in (e.metadata.get("child") or {},
                                 e.metadata.get("parent") or {})
            )
        }
        seed_lei = next(iter(anchors)) if len(anchors) == 1 else None
    edges = [
        e for e in facts if e.fact_type == EDGE_FACT_TYPE
        and e.metadata.get("identity_anchor_lei") == seed_lei
        and (e.metadata.get("child", {}).get("lei") == seed_lei
             or e.metadata.get("parent", {}).get("lei") == seed_lei)
    ]
    # Prioritize entities consolidated by the seed (potential acquisition
    # targets), then earlier relationship starts; preserve stable record order.
    leads = {}
    for edge in edges:
        ev = next((e for e in edge.evidence
                   if e.get("type") == "GLEIF_L2_ACCOUNTING_RELATIONSHIP"), None)
        if not ev or not ev.get("period_valid"):
            continue
        anchor_lei = edge.metadata.get("identity_anchor_lei")
        child, parent = edge.metadata["child"], edge.metadata["parent"]
        if child["lei"] == anchor_lei:
            opposite = parent
            direction = "SEED_IS_CHILD"
        elif parent["lei"] == anchor_lei:
            opposite = child
            direction = "SEED_IS_PARENT"
        else:
            continue
        if not opposite.get("legal_name") or opposite["lei"] == anchor_lei:
            continue
        ident = opposite["lei"]
        lead = leads.setdefault(ident, {
            "related_lei": ident,
            "related_name": opposite["legal_name"],
            "direction": direction,
            "relationship_fact_keys": [],
            "relationship_dates": [],
            "registration_statuses": [],
            "eligible_by_current_snapshot": [],
            "temporal_classifications": [],
            "temporal_reasons": [],
            "temporal_as_of_dates": [],
            "decision": "NOT_PROBED",
            "sec_events": [],
            "parent_sec_events": [],
            "seed_filing_events": [],
        })
        if edge.value not in lead["relationship_fact_keys"]:
            lead["relationship_fact_keys"].append(edge.value)
        if ev.get("relationship_start"):
            lead["relationship_dates"].append(ev["relationship_start"])
        if ev.get("registration_status"):
            lead["registration_statuses"].append(ev["registration_status"])
        if "eligible_by_current_snapshot_as_of" in ev:
            lead["eligible_by_current_snapshot"].append(bool(ev["eligible_by_current_snapshot_as_of"]))
        temporal = ev.get("temporal_assessment")
        if isinstance(temporal, dict):
            classification = temporal.get("classification")
            if classification in ("CURRENT_SUPPORTED", "CURRENT_UNRESOLVED", "HISTORICAL_ONLY"):
                lead["temporal_classifications"].append(classification)
            lead["temporal_reasons"].extend(temporal.get("reasons") or [])
            if temporal.get("as_of_date"):
                lead["temporal_as_of_dates"].append(temporal["as_of_date"])

    # A historical relationship can be valuable for discovering a historical
    # SEC transaction, but is never evidence of current corporate control.
    for lead in leads.values():
        classes = lead["temporal_classifications"]
        lead["temporal_classification"] = (
            "CURRENT_SUPPORTED" if "CURRENT_SUPPORTED" in classes
            else "CURRENT_UNRESOLVED" if "CURRENT_UNRESOLVED" in classes
            else "HISTORICAL_ONLY" if classes and set(classes) == {"HISTORICAL_ONLY"}
            else "NOT_ASSESSED"
        )
        lead["temporal_reasons"] = sorted(set(lead["temporal_reasons"]))
        lead["temporal_as_of_dates"] = sorted(set(lead["temporal_as_of_dates"]))
        lead["current_ownership_proven"] = False
        lead["asm_scope_authorized"] = False

    temporal_rank = {
        "CURRENT_SUPPORTED": 0,
        "CURRENT_UNRESOLVED": 1,
        "NOT_ASSESSED": 2,
        "HISTORICAL_ONLY": 3,
    }
    # Deterministic research priority, not acquisition-date inference.
    ranked = sorted(leads.values(), key=lambda x: (
        0 if x["direction"] == "SEED_IS_CHILD" else 1,
        temporal_rank[x["temporal_classification"]],
        0 if any(x["eligible_by_current_snapshot"]) else 1,
        0 if "PUBLISHED" in x["registration_statuses"] else 1,
        -max((int(d[:4]) for d in x["relationship_dates"] if d[:4].isdigit()), default=0),
        x["related_name"].casefold(),
    ))
    for lead in ranked:
        matches = _seed_filing_events(
            facts, seed.value, lead["related_name"], lead["direction"]
        )
        lead["seed_filing_events"] = matches
        lead["seed_filing_source_role"] = (
            "ACQUIRED_COMPANY_FILER" if lead["direction"] == "SEED_IS_CHILD"
            else "ACQUIRING_PARENT_FILER"
        )
        # Compatibility field: never label a child's filings as parent's.
        lead["parent_sec_events"] = (
            matches if lead["direction"] == "SEED_IS_PARENT" else []
        )
        lead["parent_side_decision"] = (
            "SEC_PARENT_TRANSACTION_CANDIDATE_REVIEW"
            if lead["parent_sec_events"]
            else "NO_PARENT_SIDE_PAIR_EVENT_IN_CURRENT_GRAPH"
        )
        lead["seed_filing_decision"] = (
            "SEC_SEED_TRANSACTION_CANDIDATE_REVIEW"
            if matches else "NO_SEED_FILING_PAIR_EVENT_IN_CURRENT_GRAPH"
        )
    for idx, lead in enumerate(ranked, 1):
        lead["research_priority"] = idx
        lead["priority_basis"] = "DIRECT_PARENT_FIRST_THEN_TEMPORAL_SUPPORT_ELIGIBILITY_REGISTRATION_RECENCY"
    attempted = ranked[:max_probes]
    for lead in attempted:
        probe = HelixFact(
            fact_type="LEGAL_ENTITY",
            value=lead["related_name"],
            identifier=None,  # LEI is not a SEC CIK.
            source="GLEIF_L2_RESEARCH_PROBE",
            confidence="MEDIUM",
            status="REVIEW",
            pivot_eligible=False,
            metadata={"identifiers": {"lei": lead["related_lei"]},
                      "research_only": True},
        )
        try:
            sec_facts = list(edgar_provider(probe, 0) or [])
        except Exception as exc:
            lead["decision"] = "SEC_PROBE_ERROR"
            lead["error"] = f"{type(exc).__name__}: {exc}"
            lead["sec_probe"] = dict(probe.metadata.get("sec_probe") or {})
            continue
        coverage = probe.metadata.get("sec_probe")
        lead["sec_probe"] = dict(coverage) if coverage else {
            "status": "UNKNOWN_PROVIDER_COVERAGE",
            "cik": None, "filings_retrieved": None, "sections_retrieved": None,
        }
        status = lead["sec_probe"]["status"]
        if status == "NO_SEC_IDENTITY":
            lead["decision"] = "NO_SEC_IDENTITY"
            continue
        if status == "NO_SEC_FILINGS":
            lead["decision"] = "NO_SEC_FILINGS_RETRIEVED"
            continue
        if status == "NO_SEC_SECTIONS":
            lead["decision"] = "NO_SEC_SECTIONS_RETRIEVED"
            continue
        matches = []
        for sec_fact in sec_facts:
            matches.extend(_sec_pair_event(
                sec_fact, lead["related_name"], seed.value,
            ))
        if matches:
            lead["decision"] = "SEC_TRANSACTION_CANDIDATE_FOUND_REVIEW"
            lead["sec_events"] = matches
        else:
            lead["decision"] = (
                "SEC_FILINGS_EXAMINED_NO_PAIR_EVENT"
                if status == "FILINGS_RETRIEVED"
                else "NO_SEC_PAIR_EVENT_FOUND_COVERAGE_UNKNOWN"
            )
    return {
        "leads_found": len(ranked),
        "leads_probed": len(attempted),
        "leads_deferred": max(0, len(ranked) - len(attempted)),
        "probe_limit": max_probes,
        "leads": ranked,
        "policy": {
            "gleif_l2_is_acquisition": False,
            "probe_results_pivot_eligible": False,
            "no_sec_result_excludes_acquisition": False,
            "parent_side_sec_evidence_is_review_only": True,
            "seed_filing_evidence_is_review_only": True,
            "indirect_family_edges_excluded": True,
            "temporal_support_is_not_ownership_proof": True,
            "historical_leads_remain_researchable": True,
        },
    }
