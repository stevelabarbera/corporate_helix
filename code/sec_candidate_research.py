#!/usr/bin/env python3
"""Bounded, research-only examination of alternate SEC CIK candidates.

Never promotes candidate identities, parser events or scope into the trusted
expansion graph. Keep evidence explicitly tied to the CIK it came from.
"""
from __future__ import annotations

from typing import Any, Callable
import sqlite3
from pathlib import Path

from iterative_expansion import HelixFact
from sec_identity_bridge import normalize_cik


def enrich_form_evidence(candidates: list[dict], index_path: str | None):
    """Attach observed SEC index form counts; never infer legal identity."""
    if not index_path or not Path(index_path).is_file():
        return candidates
    try:
        with sqlite3.connect(f"file:{Path(index_path).resolve().as_posix()}?mode=ro",
                             uri=True) as conn:
            for candidate in candidates:
                forms = conn.execute(
                    "SELECT form, COUNT(*) FROM sec_filing_refs WHERE cik=? "
                    "GROUP BY form ORDER BY form",
                    (candidate["cik"],)
                ).fetchall()
                candidate["observed_form_counts"] = {form: count for form, count in forms}
                form_names = {form.upper() for form, _ in forms}
                names = " ".join(candidate.get("registrant_names") or []).upper()
                if "/ADR" in names or form_names == {"F-6"}:
                    role = "ADR_DEPOSITARY_PROGRAM_CANDIDATE"
                elif form_names and form_names <= {"D", "D/A"}:
                    role = "FORM_D_OFFERING_ONLY_OBSERVED"
                elif form_names & {"10-K", "10-Q", "20-F", "40-F", "8-K", "6-K"}:
                    role = "ISSUER_REPORTING_FORMS_OBSERVED"
                else:
                    role = "UNKNOWN"
                candidate["filing_role_evidence"] = role
    except sqlite3.DatabaseError:
        for candidate in candidates:
            candidate["filing_role_evidence"] = "INDEX_QUERY_ERROR"
    return candidates


def plan_candidates(probe: dict[str, Any], *, max_additional: int):
    """All distinct candidate CIKs, including ticker and selected identities.

    The already-researched primary CIK is represented as REUSED_PRIMARY,
    not fetched a second time. Excess candidates remain DEFERRED, never lost.
    """
    if max_additional < 0:
        raise ValueError("max_additional must be nonnegative")
    candidates: dict[str, dict] = {}

    def add(cik, method, name=None, url=None):
        normalized = normalize_cik(cik)
        if normalized:
            entry = candidates.setdefault(normalized, {
                "cik": normalized, "sources": [], "registrant_names": [],
                "evidence_urls": [],
            })
            if method not in entry["sources"]:
                entry["sources"].append(method)
            if name and name not in entry["registrant_names"]:
                entry["registrant_names"].append(name)
            if url and url not in entry["evidence_urls"]:
                entry["evidence_urls"].append(url)

    primary = normalize_cik(probe.get("cik"))
    add(primary, probe.get("identity_method") or "PRIMARY",
        probe.get("registrant_name"), probe.get("identity_evidence_url"))
    add(probe.get("ticker_candidate_cik"), "SEC_TICKER_CANDIDATE")
    for candidate in probe.get("identity_candidates") or []:
        add(candidate.get("cik"), candidate.get("source") or "SEC_NAME_CANDIDATE",
            candidate.get("registrant_name"), candidate.get("evidence_url"))

    ordered = sorted(candidates.values(), key=lambda r: (r["cik"] != primary, r["cik"]))
    budget = 0
    for candidate in ordered:
        if candidate["cik"] == primary and probe.get("status") in (
                "FILINGS_RETRIEVED", "NO_SEC_FILINGS", "NO_SEC_SECTIONS"):
            candidate["research_status"] = "REUSED_PRIMARY"
            candidate["filings_retrieved"] = probe.get("filings_retrieved", 0)
            candidate["sections_retrieved"] = probe.get("sections_retrieved", 0)
        elif budget < max_additional:
            candidate["research_status"] = "PENDING"
            budget += 1
        else:
            candidate["research_status"] = "DEFERRED_BUDGET"
            candidate["reason"] = "MAX_ADDITIONAL_CIK_RESEARCH_REACHED"
    return ordered


def research_candidates(
    seed_name: str, probe: dict[str, Any], *, max_additional: int,
    fetch_fn: Callable[[str], dict[str, Any]],
    extract_fn: Callable[[str, dict[str, Any]], list] | None = None,
    sec_index_db_path: str | None = None,
):
    """Research each additional CIK separately; failures don't erase other paths.

    extract_fn accepts (seed_name, fetched_data) and returns HelixFact-like
    objects; callers must not push returned research leads into trusted graph.
    """
    planned = enrich_form_evidence(
        plan_candidates(probe, max_additional=max_additional), sec_index_db_path)
    for candidate in planned:
        if candidate["research_status"] != "PENDING":
            continue
        try:
            payload = fetch_fn(candidate["cik"]) or {}
            filings = list(payload.get("filings") or [])
            candidate["filings_retrieved"] = len(filings)
            candidate["sections_retrieved"] = sum(
                len(f.get("sections") or []) for f in filings
            )
            if extract_fn is not None and filings:
                facts = extract_fn(seed_name, payload)
                candidate["ma_leads"] = [{
                    "value": f.value, "fact_type": f.fact_type,
                    "status": "REVIEW", "pivot_eligible": False,
                    "source_cik": candidate["cik"],
                    "evidence": f.evidence,
                    "source_role": "UNVERIFIED_SEC_REGISTRANT",
                } for f in facts]
            else:
                candidate["ma_leads"] = []
            candidate["research_status"] = (
                "FILINGS_RETRIEVED" if filings else "NO_QUALIFYING_MA_FILINGS"
            )
        except Exception as exc:
            candidate["research_status"] = "RESEARCH_ERROR"
            candidate["error"] = f"{type(exc).__name__}: {exc}"
    return {
        "policy": {
            "research_not_identity_verification": True,
            "research_leads_not_graph_facts": True,
            "automatic_recursion": False,
            "asm_scope_authorized": False,
        },
        "max_additional_ciks": max_additional,
        "candidates": planned,
        "investigated_additional": sum(
            r["research_status"] in ("FILINGS_RETRIEVED",
                                      "NO_QUALIFYING_MA_FILINGS", "RESEARCH_ERROR")
            for r in planned
        ),
        "deferred": sum(r["research_status"] == "DEFERRED_BUDGET" for r in planned),
    }
