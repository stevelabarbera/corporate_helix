#!/usr/bin/env python3
"""Offline, review-only M&A extraction over every chunk of an archived SEC document.

No form allowlist and no keyword-based skipping. Raw document and source
manifest are never modified. A preview report is written separately; the
corpus document remains DOWNLOADED until a later reviewed status workflow.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from pathlib import Path

from parsers.edgar_ma_extractor import EdgarMAExtractor
from parsers.sec_dated_share_purchase import detect_dated_corporate_share_purchases
from providers.edgar_resolver import _decode_filing_bytes, strip_html
from sec_corpus_manifest import normalize_cik, validate_accession

PILOT_VERSION = "SEC_FULL_DOCUMENT_PILOT_V1"

def iter_chunks(text: str, *, chunk_chars=11000, overlap_chars=350):
    if not (1000 <= chunk_chars <= 200000) or not (0 <= overlap_chars < chunk_chars):
        raise ValueError("Invalid chunk or overlap")
    start = 0
    while start < len(text):
        end = min(len(text), start + chunk_chars)
        yield start, end, text[start:end]
        if end == len(text):
            break
        start = end - overlap_chars

def inspect_document(db_path, cik, accession, filename, *,
                     model="en_core_web_sm", allow_degraded=False,
                     chunk_chars=11000, overlap_chars=350):
    cik = normalize_cik(cik)
    accession = validate_accession(accession)
    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            "SELECT f.form,f.filing_date,d.source_url,d.status,d.sha256,d.stored_path "
            "FROM corpus_documents d JOIN corpus_filings f "
            "ON (f.cik=d.cik AND f.accession=d.accession) "
            "WHERE d.cik=? AND d.accession=? AND d.filename=?",
            (cik, accession, filename)).fetchone()
    if not row:
        raise ValueError("Document not present in manifest")
    form, filing_date, source_url, status, digest, stored_path = row
    if status not in ("DOWNLOADED", "ANALYZED", "ANALYZED_NO_MA") or not digest or not stored_path:
        raise ValueError("Document has no archived bytes ready for analysis")
    raw = Path(stored_path).read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("Archived evidence hash mismatch")
    name = filename.lower()
    if name.endswith((".htm", ".html", ".xhtml")):
        text = strip_html(_decode_filing_bytes(raw), unwrap_source_lines=True)
    elif name.endswith((".txt", ".xml")):
        text = _decode_filing_bytes(raw)
    else:
        raise ValueError("Unsupported document type for this pilot; preserve raw bytes")
    extractor = EdgarMAExtractor(spacy_model=model, allow_degraded=allow_degraded)
    candidates = []
    chunk_results = []
    chunks = list(iter_chunks(text, chunk_chars=chunk_chars,
                              overlap_chars=overlap_chars))
    for number, (start, end, body) in enumerate(chunks, 1):
        # Every chunk is analyzed, including those without M&A keywords.
        parsed = extractor.parse_section(body, None)
        chunk_results.append({
            "chunk": number, "start_char": start, "end_char": end,
            "completed_event_count": len(parsed["completed_events"]),
            "raw_event_count": len(parsed["raw_events"]),
            "org_count": len(parsed["fused"]["orgs"]),
        })
        for event in parsed["raw_events"]:
            candidates.append({
                "event": event,
                "chunk": number,
                "start_char": start,
                "end_char": end,
                "review_status": "REVIEW",
                "identity_verified": False,
                "pivot_eligible": False,
                "asm_scope_authorized": False,
            })
    # Independent, document-wide precise narrative observations. Keeping
    # these separate from production parser events makes recall improvements
    # measurable without modifying established parser or trust semantics.
    share_purchase_observations = detect_dated_corporate_share_purchases(text)
    return {
        "schema": PILOT_VERSION,
        "source": {"cik": cik, "accession": accession, "form": form,
                   "filing_date": filing_date, "filename": filename,
                   "document_url": source_url, "sha256": digest},
        "analysis": {
            "model": model, "extractor_mode": extractor.mode,
            "degraded_reason": extractor.degraded_reason,
            "raw_bytes": len(raw), "normalized_characters": len(text),
            "chunk_characters": chunk_chars, "overlap_characters": overlap_chars,
            "chunks_analyzed": len(chunks),
            "raw_event_candidates": len(candidates),
            "dated_share_purchase_observations": len(share_purchase_observations),
            "completed_event_candidates": sum(
                e["event"].get("status") == "COMPLETED" for e in candidates),
            "full_text_analyzed_without_form_or_keyword_prefilter": True,
            "corpus_status_unchanged": True,
        },
        "chunks": chunk_results,
        "candidates": candidates,
        "dated_share_purchase_observations": share_purchase_observations,
        "warning": "Candidates are heuristic research observations, not verified deals or ownership.",
    }

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default="data/processed/sec_corpus.sqlite")
    ap.add_argument("--cik", required=True)
    ap.add_argument("--accession", required=True)
    ap.add_argument("--filename", required=True)
    ap.add_argument("--model", default="en_core_web_sm")
    ap.add_argument("--allow-degraded-parser", action="store_true")
    ap.add_argument("--chunk-chars", type=int, default=11000)
    ap.add_argument("--overlap-chars", type=int, default=350)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    report = inspect_document(
        args.db, args.cik, args.accession, args.filename,
        model=args.model, allow_degraded=args.allow_degraded_parser,
        chunk_chars=args.chunk_chars, overlap_chars=args.overlap_chars)
    output = Path(args.out)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, sort_keys=True, default=str),
                      encoding="utf-8")
    print(json.dumps({
        "output": str(output), "source": report["source"],
        "analysis": report["analysis"],
        "sample_candidates": report["candidates"][:5],
        "dated_share_purchase_observations": report["dated_share_purchase_observations"],
    }, indent=2, sort_keys=True, default=str))

if __name__ == "__main__":
    main()
