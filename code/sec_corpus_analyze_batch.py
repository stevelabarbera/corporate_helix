#!/usr/bin/env python3
"""Resumable, source-preserving SEC document analysis ledger.

Analyze every downloaded supported text document in a filing. Store review-only
outputs separately from the raw corpus manifest; never change download status,
identity decisions, ownership claims, or ASM authorization.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from pathlib import Path

from analyze_sec_corpus_document import PILOT_VERSION, inspect_document
from parsers.sec_dated_share_purchase import VERSION as SHARE_VERSION
from sec_corpus_manifest import initialize, normalize_cik, utcnow, validate_accession

VERSION = "SEC_CORPUS_BATCH_V1"
SUPPORTED = (".htm", ".html", ".xhtml", ".txt", ".xml")
SCHEMA = """
CREATE TABLE IF NOT EXISTS corpus_document_analysis (
    cik TEXT NOT NULL,
    accession TEXT NOT NULL,
    filename TEXT NOT NULL,
    analysis_key TEXT NOT NULL,
    source_sha256 TEXT NOT NULL,
    disposition TEXT NOT NULL,
    reason TEXT,
    candidate_count INTEGER NOT NULL DEFAULT 0,
    observation_count INTEGER NOT NULL DEFAULT 0,
    report_path TEXT,
    report_sha256 TEXT,
    analyzed_at TEXT NOT NULL,
    PRIMARY KEY(cik,accession,filename,analysis_key)
);
CREATE INDEX IF NOT EXISTS corpus_document_analysis_disposition
    ON corpus_document_analysis(cik,accession,analysis_key,disposition);
"""

def analysis_key(model, allow_degraded, chunk_chars, overlap_chars):
    # Capture inputs that alter output, not only the code revision.
    return (f"{VERSION}|{PILOT_VERSION}|{SHARE_VERSION}|{model}|"
            f"degraded={int(allow_degraded)}|chunk={chunk_chars}|overlap={overlap_chars}")

def _write_report(path, body):
    data = json.dumps(body, sort_keys=True, indent=2, default=str).encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(data).hexdigest()
    if path.is_file() and path.read_bytes() != data:
        # Changes for a given analysis key would destroy a previous result.
        # Caller must force with a different parser version/settings, not overwrite.
        raise ValueError(f"Report path already contains different evidence: {path}")
    if not path.exists():
        path.write_bytes(data)
    return digest

def run_batch(db_path, cik, accession, out_dir, *, model="en_core_web_sm",
              allow_degraded=False, chunk_chars=11000, overlap_chars=350,
              max_documents=None):
    cik = normalize_cik(cik)
    accession = validate_accession(accession)
    if max_documents is not None and max_documents < 1:
        raise ValueError("max_documents must be positive")
    key = analysis_key(model, allow_degraded, chunk_chars, overlap_chars)
    output = Path(out_dir)
    counts = dict(ANALYZED=0, ANALYZED_NO_MA=0, UNSUPPORTED=0,
                  FAILED=0, PENDING=0, CACHED=0)
    with sqlite3.connect(db_path) as db:
        initialize(db)
        db.executescript(SCHEMA)
        items = db.execute(
            "SELECT filename,status,sha256,stored_path FROM corpus_documents "
            "WHERE cik=? AND accession=? ORDER BY filename", (cik, accession)
        ).fetchall()
        if not db.execute(
            "SELECT 1 FROM corpus_filings WHERE cik=? AND accession=?",
            (cik, accession)).fetchone():
            raise ValueError("Accession not present in corpus manifest")
        processed = 0
        for filename, status, digest, stored_path in items:
            if status not in ("DOWNLOADED", "ANALYZED", "ANALYZED_NO_MA") or not digest or not stored_path:
                counts["PENDING"] += 1
                continue
            previous = db.execute(
                "SELECT disposition,source_sha256,report_path,report_sha256 "
                "FROM corpus_document_analysis WHERE cik=? AND accession=? "
                "AND filename=? AND analysis_key=?",
                (cik, accession, filename, key)).fetchone()
            if previous and previous[1] == digest:
                report_path, report_digest = previous[2], previous[3]
                if (previous[0] == "UNSUPPORTED" or
                    (report_path and Path(report_path).is_file() and
                     hashlib.sha256(Path(report_path).read_bytes()).hexdigest() == report_digest)):
                    counts["CACHED"] += 1
                    continue
            if max_documents is not None and processed >= max_documents:
                counts["PENDING"] += 1
                continue
            processed += 1
            disposition, reason, candidates, observations = "FAILED", None, 0, 0
            report_path = report_digest = None
            if not filename.lower().endswith(SUPPORTED):
                disposition, reason = "UNSUPPORTED", "UNSUPPORTED_FORMAT"
            else:
                try:
                    report = inspect_document(
                        db_path, cik, accession, filename, model=model,
                        allow_degraded=allow_degraded, chunk_chars=chunk_chars,
                        overlap_chars=overlap_chars)
                    candidates = report["analysis"]["raw_event_candidates"]
                    observations = report["analysis"]["dated_share_purchase_observations"]
                    disposition = ("ANALYZED" if candidates or observations
                                   else "ANALYZED_NO_MA")
                    # Avoid filenames, including odd SEC names, in filesystem paths.
                    doc_id = hashlib.sha256(filename.encode("utf-8")).hexdigest()
                    location = output / cik / accession / hashlib.sha256(key.encode()).hexdigest() / f"{doc_id}.json"
                    report_digest = _write_report(location, report)
                    report_path = str(location)
                except Exception as exc:
                    # Preserve the error for resumption; do not misreport success.
                    disposition, reason = "FAILED", f"{type(exc).__name__}: {exc}"
            with db:
                db.execute(
                    "INSERT INTO corpus_document_analysis "
                    "(cik,accession,filename,analysis_key,source_sha256,"
                    "disposition,reason,candidate_count,observation_count,"
                    "report_path,report_sha256,analyzed_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(cik,accession,filename,analysis_key) DO UPDATE SET "
                    "source_sha256=excluded.source_sha256,"
                    "disposition=excluded.disposition,reason=excluded.reason,"
                    "candidate_count=excluded.candidate_count,"
                    "observation_count=excluded.observation_count,"
                    "report_path=excluded.report_path,report_sha256=excluded.report_sha256,"
                    "analyzed_at=excluded.analyzed_at",
                    (cik, accession, filename, key, digest, disposition, reason,
                     candidates, observations, report_path, report_digest, utcnow()))
            counts[disposition] += 1
    return {"cik": cik, "accession": accession, "analysis_key": key,
            "documents_in_manifest": len(items), "run_counts": counts,
            "note": "Research-only observations; corpus download state is unchanged."}

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default="data/processed/sec_corpus.sqlite")
    ap.add_argument("--cik", required=True)
    ap.add_argument("--accession", required=True)
    ap.add_argument("--out-dir", default="data/eval/sec_corpus/batch")
    ap.add_argument("--model", default="en_core_web_sm")
    ap.add_argument("--allow-degraded-parser", action="store_true")
    ap.add_argument("--chunk-chars", type=int, default=11000)
    ap.add_argument("--overlap-chars", type=int, default=350)
    ap.add_argument("--max-documents", type=int)
    args = ap.parse_args()
    print(json.dumps(run_batch(
        args.db, args.cik, args.accession, args.out_dir, model=args.model,
        allow_degraded=args.allow_degraded_parser,
        chunk_chars=args.chunk_chars, overlap_chars=args.overlap_chars,
        max_documents=args.max_documents), indent=2, sort_keys=True))

if __name__ == "__main__":
    main()
