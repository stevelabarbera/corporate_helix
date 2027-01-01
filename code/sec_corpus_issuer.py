#!/usr/bin/env python3
"""Issuer-wide SEC corpus progress and bounded, resumable work scheduling.

No form or date exclusions. Download and analysis are separate deliberate
modes. Status never performs network or model work. Every accession remains in
the inventory even when operational limits stop a particular run.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3

from sec_corpus_analyze_batch import SCHEMA as ANALYSIS_SCHEMA, analysis_key, run_batch
from sec_corpus_fetch import SecFetcher, fetch_accession
from sec_corpus_manifest import initialize, normalize_cik


def inventory(db_path, cik, *, key=None):
    cik = normalize_cik(cik)
    with sqlite3.connect(db_path) as db:
        initialize(db)
        if key is not None:
            db.executescript(ANALYSIS_SCHEMA)
        filings = db.execute(
            "SELECT accession,form,filing_date,listing_status FROM corpus_filings "
            "WHERE cik=? ORDER BY filing_date,accession", (cik,)
        ).fetchall()
        document_rows = db.execute(
            "SELECT accession,status,COUNT(*) FROM corpus_documents "
            "WHERE cik=? GROUP BY accession,status", (cik,)
        ).fetchall()
        analyzed = []
        if key is not None:
            analyzed = db.execute(
                "SELECT accession,disposition,COUNT(*) FROM corpus_document_analysis "
                "WHERE cik=? AND analysis_key=? GROUP BY accession,disposition", (cik,key)
            ).fetchall()
    docs = {}
    for accession, status, count in document_rows:
        docs.setdefault(accession, {})[status] = count
    analysis = {}
    for accession, state, count in analyzed:
        analysis.setdefault(accession, {})[state] = count
    coverage = []
    for accession, form, filed, listing_state in filings:
        states = docs.get(accession, {})
        ready = sum(states.get(v, 0) for v in ("DOWNLOADED", "ANALYZED", "ANALYZED_NO_MA"))
        coverage.append({
            "accession": accession, "form": form, "filing_date": filed,
            "listing_status": listing_state, "documents": sum(states.values()),
            "document_states": states, "ready_documents": ready,
            "analysis_states": analysis.get(accession, {}),
            "analysis_remaining": max(0, ready - sum(analysis.get(accession, {}).get(v, 0) for v in ("ANALYZED", "ANALYZED_NO_MA", "UNSUPPORTED")))
        })
    return coverage


def coverage_totals(rows):
    listing_states = {}
    document_states = {}
    analysis_states = {}
    for row in rows:
        state = row["listing_status"]
        listing_states[state] = listing_states.get(state, 0) + 1
        for status, count in row["document_states"].items():
            document_states[status] = document_states.get(status, 0) + count
        for status, count in row["analysis_states"].items():
            analysis_states[status] = analysis_states.get(status, 0) + count
    return {
        "total_filing_inventory": len(rows),
        "filing_listing_states": listing_states,
        "filings_with_enumerated_documents": sum(r["documents"] > 0 for r in rows),
        "document_count_in_inventory": sum(r["documents"] for r in rows),
        "ready_documents": sum(r["ready_documents"] for r in rows),
        "document_states": document_states,
        "analysis_states": analysis_states,
    }


def fetch_resolved(row, *, retry_not_found=False, retry_failed=False, include_deferred=True):
    """Count deferrals as resolved only for explicitly fast/inventory-only fetches."""
    states = row["document_states"]
    resolved = (row["ready_documents"] + (states.get("DEFERRED_NON_TEXT", 0) if include_deferred else 0) +
                (0 if retry_not_found else states.get("NOT_FOUND", 0)) +
                (0 if retry_failed else states.get("FAILED", 0)))
    return (row["listing_status"] == "ENUMERATED" and row["documents"] > 0
            and resolved == row["documents"])


def unfinished_accessions(rows, *, mode, retry_not_found=False, retry_failed=False):
    if mode == "fetch":
        return sum(not fetch_resolved(row, retry_not_found=retry_not_found,
                                      retry_failed=retry_failed) for row in rows)
    return sum(row["analysis_remaining"] > 0 for row in rows)


def run_issuer(db_path, cik, *, mode="status", archive_dir="data/raw/sec_corpus",
               out_dir="data/eval/sec_corpus/batch", max_accessions=None,
               max_documents_per_accession=5, sec_user_agent=None, delay=0.5,
               model="en_core_web_sm", allow_degraded=False, retry_not_found=False,
               retry_failed=False,
               chunk_chars=11000, overlap_chars=350):
    cik = normalize_cik(cik)
    if mode not in ("status", "fetch", "analyze"):
        raise ValueError("Unknown mode")
    if max_accessions is not None and max_accessions < 1:
        raise ValueError("max_accessions must be positive")
    if max_documents_per_accession is not None and max_documents_per_accession < 1:
        raise ValueError("max_documents_per_accession must be positive")
    key = analysis_key(model, allow_degraded, chunk_chars, overlap_chars)
    before = inventory(db_path, cik, key=key)
    before_totals = coverage_totals(before)
    summary = {
        "cik": cik, "mode": mode,
        **before_totals,
        "analysis_key": key, "actions": [],
    }
    if mode == "status":
        summary["filings"] = before
        return summary

    # A single instance imposes pacing across all filings in this invocation.
    fetcher = None
    if mode == "fetch":
        fetcher = SecFetcher(sec_user_agent or os.environ.get("SEC_USER_AGENT", ""), delay=delay)
    attempted = 0
    for row in before:
        if max_accessions is not None and attempted >= max_accessions:
            break
        accession = row["accession"]
        if mode == "fetch":
            # Schedule only accessions with unresolved listing/attachment downloads.
            if fetch_resolved(row, retry_not_found=retry_not_found,
                              retry_failed=retry_failed):
                continue
            attempted += 1
            result = fetch_accession(db_path, cik, accession, archive_dir, fetcher,
                                     max_documents=max_documents_per_accession,
                                     retry_not_found=retry_not_found,
                                     retry_failed=retry_failed)
            summary["actions"].append(result)
        else:
            # Only process available archived documents which still lack a
            # successful result under the selected extractor/version settings.
            if row["analysis_remaining"] == 0:
                continue
            attempted += 1
            result = run_batch(db_path, cik, accession, out_dir, model=model,
                               allow_degraded=allow_degraded, chunk_chars=chunk_chars,
                               overlap_chars=overlap_chars,
                               max_documents=max_documents_per_accession)
            summary["actions"].append(result)
    summary["accessions_visited"] = attempted
    after = inventory(db_path, cik, key=key)
    after_totals = coverage_totals(after)
    summary["before"] = before_totals
    summary["after"] = after_totals
    # Legacy top-level count fields now reflect the post-run snapshot.
    summary.update(after_totals)
    summary["unfinished_accessions_after"] = unfinished_accessions(
        after, mode=mode, retry_not_found=retry_not_found,
        retry_failed=retry_failed)
    # Preserve the historic meaning: accessions not selected in this run.
    summary["remaining_accessions_to_visit"] = max(
        0, unfinished_accessions(before, mode=mode,
                                 retry_not_found=retry_not_found,
                                 retry_failed=retry_failed) - attempted)
    summary["note"] = ("Operational limits only; all source filing entries remain inventoried. "
                       "Review errors and rerun to resume.")
    return summary


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", default="data/processed/sec_corpus.sqlite")
    p.add_argument("--cik", required=True)
    p.add_argument("--mode", choices=("status", "fetch", "analyze"), default="status")
    p.add_argument("--archive-dir", default="data/raw/sec_corpus")
    p.add_argument("--out-dir", default="data/eval/sec_corpus/batch")
    p.add_argument("--max-accessions", type=int, default=2)
    p.add_argument("--max-documents-per-accession", type=int, default=5)
    p.add_argument("--retry-failed", action="store_true",
                   help="Explicitly revisit transient document errors such as SEC HTTP 504")
    p.add_argument("--retry-not-found", action="store_true",
                   help="Explicitly retry preserved HTTP 404 file gaps")
    p.add_argument("--delay", type=float, default=0.5)
    p.add_argument("--model", default="en_core_web_sm")
    p.add_argument("--allow-degraded-parser", action="store_true")
    p.add_argument("--chunk-chars", type=int, default=11000)
    p.add_argument("--overlap-chars", type=int, default=350)
    a = p.parse_args()
    print(json.dumps(run_issuer(a.db, a.cik, mode=a.mode,
          archive_dir=a.archive_dir, out_dir=a.out_dir,
          max_accessions=a.max_accessions,
          max_documents_per_accession=a.max_documents_per_accession,
          delay=a.delay, retry_not_found=a.retry_not_found,
          retry_failed=a.retry_failed, model=a.model,
          allow_degraded=a.allow_degraded_parser,
          chunk_chars=a.chunk_chars, overlap_chars=a.overlap_chars),
          indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
