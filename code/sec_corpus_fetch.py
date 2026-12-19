#!/usr/bin/env python3
"""Fetch one indexed SEC accession and its complete directory into local corpus.

Network requests are strictly bounded to official SEC archive paths and sent
serially with explicit pacing. Indexing/document ingestion is restartable:
already archived bytes are checked before being reused. Failed requests are
recorded, never interpreted as 'no M&A'. This does not invoke M&A extraction.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from sec_corpus_manifest import (
    SEC_ARCHIVE, archive_document, document_url, enumerate_documents,
    initialize, normalize_cik, utcnow, validate_accession,
)

NETWORK_SCHEMA = """
CREATE TABLE IF NOT EXISTS corpus_fetch_failures(
    cik TEXT NOT NULL,
    accession TEXT NOT NULL,
    filename TEXT NOT NULL,
    error TEXT NOT NULL,
    attempted_at TEXT NOT NULL,
    PRIMARY KEY(cik,accession,filename)
);
"""

class SecFetcher:
    def __init__(self, user_agent, *, delay=0.5, retries=2, timeout=45,
                 max_bytes=100_000_000, transport=None, sleeper=None):
        if not user_agent or "example.com" in user_agent or "YOUR_REAL" in user_agent:
            raise ValueError("Set SEC_USER_AGENT with genuine contact information")
        if delay < 0.11 or retries < 0 or max_bytes < 1024:
            raise ValueError("Unsafe rate limit, retry count or byte cap")
        self.user_agent = user_agent
        self.delay = delay
        self.retries = retries
        self.timeout = timeout
        self.max_bytes = max_bytes
        self.transport = transport or urllib.request.urlopen
        self.sleeper = sleeper or time.sleep
        self._requests = 0

    def get(self, url):
        if not url.startswith(SEC_ARCHIVE + "/"):
            raise ValueError("SEC archive URL required")
        last = None
        for attempt in range(self.retries + 1):
            if self._requests:
                self.sleeper(self.delay * (2 ** attempt))
            self._requests += 1
            req = urllib.request.Request(url, headers={
                "User-Agent": self.user_agent, "Accept-Encoding": "identity"})
            try:
                with self.transport(req, timeout=self.timeout) as response:
                    # Avoid reading an unbounded remote response.
                    content = response.read(self.max_bytes + 1)
                    if len(content) > self.max_bytes:
                        raise ValueError(f"SEC response exceeds {self.max_bytes} bytes")
                    if not content:
                        raise ValueError("Empty SEC response")
                    return content
            except urllib.error.HTTPError as exc:
                last = exc
                if exc.code not in (429, 500, 502, 503, 504):
                    raise
            except (urllib.error.URLError, TimeoutError) as exc:
                last = exc
        raise last

def _record_failure(db_path, cik, accession, filename, error, *, is_listing, not_found=False):
    with sqlite3.connect(db_path) as db:
        initialize(db)
        db.executescript(NETWORK_SCHEMA)
        with db:
            db.execute(
                "INSERT INTO corpus_fetch_failures VALUES (?,?,?,?,?) "
                "ON CONFLICT(cik,accession,filename) DO UPDATE SET "
                "error=excluded.error,attempted_at=excluded.attempted_at",
                (cik, accession, filename, str(error)[:900], utcnow()),
            )
            if is_listing:
                db.execute("UPDATE corpus_filings SET listing_status='FAILED' "
                           "WHERE cik=? AND accession=?", (cik, accession))
            else:
                db.execute(
                    "UPDATE corpus_documents SET status=?, error_reason=? "
                    "WHERE cik=? AND accession=? AND filename=? "
                    "AND status NOT IN ('ANALYZED','ANALYZED_NO_MA')",
                    ('NOT_FOUND' if not_found else 'FAILED', str(error)[:900], cik, accession, filename),
                )

def _clear_failure(db_path, cik, accession, name):
    with sqlite3.connect(db_path) as db:
        with db:
            db.execute("DELETE FROM corpus_fetch_failures WHERE "
                       "cik=? AND accession=? AND filename=?", (cik, accession, name))

TEXT_EXTENSIONS = (".htm", ".html", ".xhtml", ".txt", ".xml")


def non_text_reason(accession, filename):
    """Why a listed file carries no extractable text of its own, or None.

    Used only when a caller opts in with defer_non_text=True. The file stays in
    the inventory with status DEFERRED_NON_TEXT and this reason (auditable,
    never silent) and can be fetched later by rerunning without the option.
    """
    name = filename.lower()
    if name == f"{accession}.txt":
        return "full-submission bundle; its individual documents are fetched separately"
    if name.endswith(("-index-headers.html", "-index.html")):
        return "EDGAR index page, not filing content"
    if re.fullmatch(r"r\d+\.htm", name) or name in ("filingsummary.xml", "metalinks.json"):
        return "XBRL viewer page re-rendering the primary document's financial statements"
    if re.search(r"(_(cal|def|lab|pre)\.xml|_htm\.xml|\.xsd)$", name):
        return "XBRL data file; its facts duplicate the primary document"
    if not name.endswith(TEXT_EXTENSIONS):
        return f"non-text file type ({Path(name).suffix or 'none'})"
    return None


def fetch_accession(db_path, cik, accession, archive_dir, fetcher, *,
                    max_documents=None, retry_not_found=False, retry_failed=True,
                    defer_non_text=False):
    """Fetch the saved directory list and every pending file (or bounded sample).

    max_documents is for deliberate pilot tests; it does not change inventory.
    defer_non_text records images/archives/index pages as DEFERRED_NON_TEXT
    instead of downloading them (default off: unchanged behavior).
    """
    cik = normalize_cik(cik)
    accession = validate_accession(accession)
    if max_documents is not None and max_documents < 0:
        raise ValueError("max_documents must be >= 0")
    with sqlite3.connect(db_path) as db:
        initialize(db)
        db.executescript(NETWORK_SCHEMA)
        row = db.execute(
            "SELECT listing_file,listing_status FROM corpus_filings "
            "WHERE cik=? AND accession=?", (cik, accession)).fetchone()
    if row is None:
        raise ValueError("Unknown filing; seed submissions before fetching")

    result = {"cik": cik, "accession": accession, "listing": None,
              "documents_downloaded": 0, "documents_reused": 0,
              "document_errors": [], "deferred_budget": 0}
    listing_file, listing_status = row
    if listing_status == "ENUMERATED" and listing_file and Path(listing_file).is_file():
        listing_path = Path(listing_file)
        result["listing"] = "REUSED"
    else:
        listing_url = (f"{SEC_ARCHIVE}/{int(cik)}/{accession.replace('-', '')}/index.json")
        try:
            listing_bytes = fetcher.get(listing_url)
            with tempfile.TemporaryDirectory() as tmp:
                temporary = Path(tmp) / "index.json"
                temporary.write_bytes(listing_bytes)
                enumerate_documents(db_path, cik, accession, temporary, archive_dir)
            result["listing"] = "FETCHED"
            _clear_failure(db_path, cik, accession, "@listing")
        except Exception as exc:
            _record_failure(db_path, cik, accession, "@listing",
                            f"{type(exc).__name__}: {exc}", is_listing=True)
            result["listing"] = "FAILED"
            result["listing_error"] = f"{type(exc).__name__}: {exc}"
            return result

    # The accession listing is itself often listed as index.json. Its exact
    # bytes are already archived by enumerate_documents(); register those
    # bytes as the document too, without making a second SEC HTTP request.
    # This does not consume the optional budget for *new* downloads.
    with sqlite3.connect(db_path) as db:
        docs = db.execute(
            "SELECT filename,source_url,status,sha256,stored_path "
            "FROM corpus_documents WHERE cik=? AND accession=? ORDER BY filename",
            (cik, accession)).fetchall()
    attempted = 0
    result["deferred_non_text"] = 0
    for filename, url, status, digest, stored in docs:
        if status == "DEFERRED_NON_TEXT" and defer_non_text:
            result["deferred_non_text"] += 1
            continue
        if defer_non_text and status not in ("DOWNLOADED", "ANALYZED", "ANALYZED_NO_MA") \
                and filename != "index.json":
            reason = non_text_reason(accession, filename)
            if reason:
                with sqlite3.connect(db_path) as db:
                    db.execute("UPDATE corpus_documents SET status='DEFERRED_NON_TEXT', error_reason=? "
                               "WHERE cik=? AND accession=? AND filename=?",
                               (reason, cik, accession, filename))
                result["deferred_non_text"] += 1
                continue
        if status == "FAILED" and not retry_failed:
            result.setdefault("document_failed_retained", 0)
            result["document_failed_retained"] += 1
            continue
        if status == 'NOT_FOUND' and not retry_not_found:
            result.setdefault('document_not_found_retained', 0)
            result['document_not_found_retained'] += 1
            continue
        if status in ("DOWNLOADED", "ANALYZED", "ANALYZED_NO_MA") and stored and Path(stored).is_file():
            result["documents_reused"] += 1
            continue
        if filename == "index.json":
            try:
                expected_url = document_url(cik, accession, filename)
                if url != expected_url:
                    raise ValueError("Manifest URL does not match validated SEC archive path")
                # listing_path comes from the preserved original SEC listing,
                # not a constructed or untrusted filesystem path.
                if result["listing"] == "FETCHED":
                    with sqlite3.connect(db_path) as db:
                        listing_path = Path(db.execute(
                            "SELECT listing_file FROM corpus_filings WHERE cik=? AND accession=?",
                            (cik, accession)).fetchone()[0])
                archive_document(db_path, cik, accession, filename,
                                 listing_path, archive_dir)
                result["documents_reused"] += 1
                _clear_failure(db_path, cik, accession, filename)
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
                _record_failure(db_path, cik, accession, filename, error, is_listing=False)
                result["document_errors"].append({"filename": filename, "error": error})
            continue
        if max_documents is not None and attempted >= max_documents:
            result["deferred_budget"] += 1
            continue
        attempted += 1
        try:
            # Never use an untrusted stored URL for outbound requests: derive
            # the SEC-only destination from validated accession+filename.
            expected_url = document_url(cik, accession, filename)
            if url != expected_url:
                raise ValueError("Manifest URL does not match validated SEC archive path")
            content = fetcher.get(expected_url)
            with tempfile.TemporaryDirectory() as tmp:
                temporary = Path(tmp) / "document"
                temporary.write_bytes(content)
                archive_document(db_path, cik, accession, filename, temporary, archive_dir)
            result["documents_downloaded"] += 1
            _clear_failure(db_path, cik, accession, filename)
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            _record_failure(db_path, cik, accession, filename, error, is_listing=False,
                            not_found=isinstance(exc, urllib.error.HTTPError) and exc.code == 404)
            result["document_errors"].append({"filename": filename, "error": error})
    return result

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="data/processed/sec_corpus.sqlite")
    parser.add_argument("--archive-dir", default="data/raw/sec_corpus")
    parser.add_argument("--cik", required=True)
    parser.add_argument("--accession", required=True)
    parser.add_argument("--max-documents", type=int, default=None,
                        help="Optional pilot cap on new document downloads")
    parser.add_argument("--skip-failed", action="store_true",
                        help="Preserve previous transient failures without retrying this run")
    parser.add_argument("--retry-not-found", action="store_true",
                        help="Explicitly retry earlier HTTP 404 document gaps")
    parser.add_argument("--delay", type=float, default=0.5)
    parser.add_argument("--retries", type=int, default=2)
    parser.add_argument("--max-bytes", type=int, default=100_000_000)
    args = parser.parse_args()
    agent = os.environ.get("SEC_USER_AGENT", "")
    fetcher = SecFetcher(agent, delay=args.delay, retries=args.retries,
                         max_bytes=args.max_bytes)
    print(json.dumps(fetch_accession(args.db, args.cik, args.accession,
                                     args.archive_dir, fetcher,
                                     max_documents=args.max_documents,
                                     retry_not_found=args.retry_not_found,
                                     retry_failed=not args.skip_failed),
                     indent=2, sort_keys=True))

if __name__ == "__main__":
    main()
