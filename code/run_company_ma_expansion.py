#!/usr/bin/env python3
"""Corporate Helix: SEC M&A candidates + GLEIF L2 relationship evidence.

The graph preserves independent SEC event and GLEIF accounting relationship
evidence. Neither parser candidates nor L2 edges authorize recursion or ASM
attribution by themselves. --json includes full facts and source coverage.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from iterative_expansion import HelixFact
from providers.edgar_ma_provider import EdgarMAExpansionProvider
from providers.gleif_relationship_provider import GleifRelationshipEvidenceProvider
from ma_cross_source import run_integrated
from ma_bidirectional import investigate_l2_leads
from providers.edgar_resolver import fetch_ma_filings
from sec_identity_bridge import resolve_sec_identity, normalize_cik
from sec_candidate_research import research_candidates


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--company", required=True)
    ap.add_argument("--cik", default=None, help="SEC CIK for delisted issuers")
    ap.add_argument("--sec-user-agent", default=os.environ.get("SEC_USER_AGENT"))
    ap.add_argument("--lei-index", default="data/processed/gleif_lei.sqlite")
    ap.add_argument("--sec-cik-crosswalk", default=None,
                    help="Audited CSV: lei,cik,verification_status,evidence_url")
    ap.add_argument("--sec-registrant-index", default=None,
                    help="Optional SEC registrant-name CSV: cik,name,source_url (discovery-only)")
    ap.add_argument("--sec-index-db", default=None,
                    help="Optional local SQLite SEC registrant index (discovery-only)")
    ap.add_argument("--rr-index", default="data/processed/gleif_rr.sqlite")
    ap.add_argument("--max-iterations", type=int, default=10)
    ap.add_argument("--max-gleif-edges", type=int, default=150)
    ap.add_argument("--max-sec-candidates", type=int, default=100)
    ap.add_argument("--sec-research-alias", action="append", default=[],
                    help="Additional documented names to research (repeatable, research-only)")
    ap.add_argument("--max-sec-research-ciks", type=int, default=0,
                    help="Max additional SEC CIK candidates to research independently")
    ap.add_argument("--gleif-sec-probes", type=int, default=0,
                    help="Number of distinct L2 counterparties to investigate with SEC (default: 0)")
    ap.add_argument("--as-of", default=None,
                    help="GLEIF snapshot eligibility date YYYY-MM-DD")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    if args.max_sec_research_ciks < 0:
        ap.error("--max-sec-research-ciks must be nonnegative")

    seed = HelixFact(
        fact_type="COMPANY", value=args.company, identifier=args.cik,
        source="SEED", confidence="HIGH", status="ACCEPTED",
        pivot_eligible=True,
        metadata={"identifiers": {"cik": args.cik}},
    )
    # Capture SEC identity and retrieval diagnostics per research probe.
    # No guessed CIK is acceptable: an unresolved name is explicitly recorded.
    if not args.sec_user_agent:
        print("WARNING: SEC_USER_AGENT missing; SEC requests may be rejected.",
              file=sys.stderr)
    agent = args.sec_user_agent or "CorporationHelix research contact@example.com"

    def fetch(pivot):
        diagnostics = {
            "status": "NO_SEC_IDENTITY",
            "cik": None,
            "identity_method": None,
            "filings_retrieved": 0,
            "sections_retrieved": 0,
        }
        pivot.metadata["sec_probe"] = diagnostics
        identifiers = pivot.metadata.get("identifiers") or {}
        supplied = normalize_cik(identifiers.get("cik"))
        identifier = normalize_cik(pivot.identifier)
        if supplied:
            cik = supplied
            diagnostics["identity_method"] = "EXPLICIT_CIK"
            diagnostics["identity_status"] = "USER_SUPPLIED_CIK"
        elif identifier:
            cik = identifier
            diagnostics["identity_method"] = "IDENTIFIER_CIK"
            diagnostics["identity_status"] = "EXPLICIT_IDENTIFIER_CIK"
        else:
            resolved = resolve_sec_identity(
                pivot.value, identifiers.get("lei"), agent,
                crosswalk_path=args.sec_cik_crosswalk,
                registrant_index_path=args.sec_registrant_index,
                sec_index_db_path=args.sec_index_db,
            )
            cik = resolved.get("cik")
            diagnostics.update({
                "identity_method": resolved.get("identity_method"),
                "identity_status": resolved["status"],
                "identity_verified_lei_cik": resolved.get("identity_verified_lei_cik", resolved["status"] == "VERIFIED_CROSSWALK"),
                "crosswalk_status": resolved.get("crosswalk_status"),
                "identity_evidence_url": resolved.get("identity_evidence_url"),
                "registrant_index_status": resolved.get("registrant_index_status"),
                "sec_index_status": resolved.get("sec_index_status"),
                "registrant_name": resolved.get("registrant_name"),
                "identity_candidates": resolved.get("candidates"),
                "identity_review_required": resolved.get("identity_review_required", False),
                "identity_collision_ciks": resolved.get("collision_ciks", []),
                "ticker_candidate_cik": resolved.get("ticker_candidate_cik"),
            })
        if not cik:
            return None
        diagnostics["cik"] = str(cik).zfill(10)
        diagnostics["status"] = "CIK_RESOLVED_FETCH_PENDING"
        data = fetch_ma_filings(cik, agent)
        filings = list((data or {}).get("filings") or [])
        diagnostics["filings_retrieved"] = len(filings)
        diagnostics["sections_retrieved"] = sum(
            len(filing.get("sections") or []) for filing in filings
        )
        diagnostics["status"] = (
            "NO_SEC_FILINGS" if not filings
            else "NO_SEC_SECTIONS" if not diagnostics["sections_retrieved"]
            else "FILINGS_RETRIEVED"
        )
        return data

    edgar = EdgarMAExpansionProvider(fetch_filings_fn=fetch)
    gleif = GleifRelationshipEvidenceProvider(
        args.lei_index, args.rr_index, as_of_date=args.as_of,
        max_edges=args.max_gleif_edges,
    )
    # Anchor the root's exact legal-name LEI before the SEC provider runs.
    # A GLEIF parent relationship is not itself an SEC filing identity.
    seed_lei = gleif._resolve_exact_lei(seed)
    if seed_lei:
        seed.metadata["identifiers"]["lei"] = seed_lei
    result, integration = run_integrated(
        seed, edgar, gleif, max_iterations=args.max_iterations,
        max_sec_candidates=args.max_sec_candidates,
    )

    reverse = investigate_l2_leads(
        seed=seed, facts=result.facts, edgar_provider=edgar,
        max_probes=args.gleif_sec_probes,
    )

    # Secondary research is deliberately outside trusted graph expansion.
    # Candidate CIKs and their extracted leads remain separate and REVIEW-only.
    candidate_research = None
    if args.max_sec_research_ciks:
        def research_extract(company_name, payload):
            research_pivot = HelixFact(
                fact_type="COMPANY", value=company_name, source="SEC_RESEARCH",
                confidence="LOW", status="REVIEW", pivot_eligible=False,
            )
            provider = EdgarMAExpansionProvider(
                fetch_filings_fn=lambda pivot: payload,
                authorize_pivot_fn=None,
            )
            return list(provider(research_pivot, 0))

        research_probe = dict(seed.metadata.get("sec_probe") or {})
        if args.sec_research_alias:
            alternatives = list(research_probe.get("identity_candidates") or [])
            for alias in dict.fromkeys(args.sec_research_alias):
                alternate = resolve_sec_identity(
                    alias, None, agent,
                    registrant_index_path=args.sec_registrant_index,
                    sec_index_db_path=args.sec_index_db,
                )
                for item in alternate.get("candidates") or []:
                    alternatives.append({**item, "source": "ALIAS:" + alias + ":" + item.get("source", "SEC_NAME")})
                if alternate.get("ticker_candidate_cik"):
                    alternatives.append({"cik": alternate["ticker_candidate_cik"],
                                         "source": "ALIAS:" + alias + ":SEC_TICKER_CANDIDATE",
                                         "registrant_name": alias})
            research_probe["identity_candidates"] = alternatives
        candidate_research = research_candidates(
            seed.value, research_probe,
            max_additional=args.max_sec_research_ciks,
            fetch_fn=lambda cik: fetch_ma_filings(cik, agent),
            extract_fn=research_extract,
            sec_index_db_path=args.sec_index_db,
        )

    if args.json:
        print(json.dumps({
            **result.to_dict(),
            "cross_source": integration,
            "gleif_to_sec_research": reverse,
            "sec_candidate_research": candidate_research,
        }, indent=2, ensure_ascii=False))
        return 0

    print("=" * 72)
    print("CORPORATE HELIX -- SEC AND GLEIF RELATIONSHIP DISCOVERY")
    print("=" * 72)
    print(f"Seed        : {args.company}")
    print(f"Converged   : {result.converged} ({result.stop_reason})")
    print(f"Iterations  : {result.iterations_run}")
    print(f"Facts       : {len(result.facts)}")
    print(f"GLEIF edges : {integration['relationship_facts']}")
    print(f"SEC links   : {len(integration['links'])}")
    if candidate_research is not None:
        print("Additional SEC CIKs researched:", candidate_research["investigated_additional"])
        print("SEC CIK paths deferred:", candidate_research["deferred"])
    print(f"L2 leads    : {reverse['leads_found']} ({reverse['leads_probed']} SEC-probed)")
    print()
    for fact in result.facts:
        if fact.fact_type == "CORPORATE_RELATIONSHIP":
            child, parent = fact.metadata["child"], fact.metadata["parent"]
            print(f"- {child.get('legal_name') or child['lei']} "
                  f"--{fact.metadata['relationship_type']}--> "
                  f"{parent.get('legal_name') or parent['lei']} "
                  "(GLEIF L2, REVIEW)")
        else:
            print(f"- {fact.value} ({fact.source}, {fact.status})")
    for lead in reverse["leads"]:
        if lead["decision"] == "SEC_TRANSACTION_CANDIDATE_FOUND_REVIEW":
            print(f"  SEC research lead: {lead['related_name']} (REVIEW)")
    if integration["errors"]:
        print(f"GLEIF enrichment errors: {len(integration['errors'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
