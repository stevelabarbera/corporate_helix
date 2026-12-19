#!/usr/bin/env python3
"""Offline, append-only SEC filing/attachment inventory and raw evidence archive.

This deliberately does NOT interpret M&A or approve an ASM scope.  Import
filings from the existing sec_identity.sqlite index, then attach saved SEC
accession index.json files and document bytes without any network requests.
The online SEC fetcher is a later, separately rate-limited work item.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

SEC_ARCHIVE = "https://www.sec.gov/Archives/edgar/data"
_ACCESSION = re.compile(r"^[0-9]{10}-[0-9]{2}-[0-9]{6}$")
_CIK = re.compile(r"^[0-9]{1,10}$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS corpus_filings(
    cik TEXT NOT NULL,
    accession TEXT NOT NULL,
    form TEXT NOT NULL,
    filing_date TEXT NOT NULL,
    source_url TEXT NOT NULL,
    source_index_url TEXT NOT NULL,
    listing_status TEXT NOT NULL DEFAULT 'PENDING',
    listing_sha256 TEXT,
    listing_file TEXT,
    PRIMARY KEY(cik, accession)
);
CREATE TABLE IF NOT EXISTS corpus_documents(
    cik TEXT NOT NULL,
    accession TEXT NOT NULL,
    filename TEXT NOT NULL,
    source_url TEXT NOT NULL,
    sec_type TEXT,
    sec_size TEXT,
    status TEXT NOT NULL DEFAULT 'PENDING',
    sha256 TEXT,
    stored_path TEXT,
    analysis_version TEXT,
    error_reason TEXT,
    PRIMARY KEY(cik, accession, filename),
    FOREIGN KEY(cik, accession) REFERENCES corpus_filings(cik, accession)
);
CREATE INDEX IF NOT EXISTS corpus_documents_by_state ON corpus_documents(status);
"""

def utcnow():
    return datetime.now(timezone.utc).isoformat()

def normalize_cik(cik):
    if not _CIK.fullmatch(str(cik)) or int(cik) < 1:
        raise ValueError("Invalid CIK")
    return str(int(cik)).zfill(10)

def validate_accession(accession):
    if not _ACCESSION.fullmatch(accession):
        raise ValueError("Invalid accession")
    return accession

def safe_filename(name):
    if not isinstance(name, str) or not name or name in (".", ".."):
        raise ValueError("Invalid document filename")
    if "/" in name or "\\" in name or "?" in name or "#" in name or "%" in name:
        raise ValueError("Document filename must be a single safe SEC archive name")
    if any(ord(ch) < 32 for ch in name):
        raise ValueError("Control character in document filename")
    return name

def document_url(cik, accession, filename):
    return (f"{SEC_ARCHIVE}/{int(cik)}/{accession.replace('-', '')}/"
            f"{quote(safe_filename(filename), safe='-._~')}")

def initialize(conn):
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)

def seed_filings(corpus_db, identity_db, cik):
    """Copy all index filing refs for one CIK, with NO date or form restriction."""
    cik = normalize_cik(cik)
    with sqlite3.connect(f"file:{Path(identity_db).resolve().as_posix()}?mode=ro", uri=True) as src:
        rows = src.execute(
            "SELECT accession,form,filing_date,source_url,source_index_url "
            "FROM sec_filing_refs WHERE cik=? ORDER BY filing_date, accession", (cik,)
        ).fetchall()
    with sqlite3.connect(corpus_db) as conn:
        initialize(conn)
        with conn:
            for accession, form, date, url, index_url in rows:
                validate_accession(accession)
                conn.execute(
                    "INSERT INTO corpus_filings(cik,accession,form,filing_date,"
                    "source_url,source_index_url) VALUES(?,?,?,?,?,?) "
                    "ON CONFLICT(cik,accession) DO NOTHING",
                    (cik, accession, form, date, url, index_url),
                )
    return {"cik": cik, "filings_in_source_index": len(rows),
            "warning": "Filing universe is bounded by imported SEC master.idx coverage"}

def enumerate_documents(corpus_db, cik, accession, listing_path, archive_dir):
    """Preserve a saved SEC index.json and enumerate ALL returned directory items.

    Reimport of an identical listing is idempotent. A changed listing is
    rejected for manual snapshot reconciliation rather than silently rewriting
    or losing an earlier document list.
    """
    cik = normalize_cik(cik)
    accession = validate_accession(accession)
    raw = Path(listing_path).read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    data = json.loads(raw)
    items = data.get("directory", {}).get("item")
    if not isinstance(items, list):
        raise ValueError("SEC index.json must contain directory.item array")
    docs = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            raise ValueError("Malformed SEC document item")
        name = safe_filename(item["name"])
        if name in {d[0] for d in docs}:
            raise ValueError(f"Duplicate document in SEC listing: {name}")
        docs.append((name, item.get("type"), str(item.get("size", ""))))
    destination = (Path(archive_dir) / cik / accession / "listing" /
                   f"{digest}.json")
    with sqlite3.connect(corpus_db) as conn:
        initialize(conn)
        row = conn.execute(
            "SELECT listing_sha256 FROM corpus_filings WHERE cik=? AND accession=?",
            (cik, accession)).fetchone()
        if row is None:
            raise ValueError("Unknown filing: import SEC filing references first")
        if row[0] and row[0] != digest:
            raise ValueError("SEC listing changed: preserve and reconcile the new snapshot")
        destination.parent.mkdir(parents=True, exist_ok=True)
        if not destination.exists():
            destination.write_bytes(raw)
        with conn:
            for name, sec_type, size in docs:
                conn.execute(
                    "INSERT INTO corpus_documents(cik,accession,filename,source_url,"
                    "sec_type,sec_size) VALUES(?,?,?,?,?,?) "
                    "ON CONFLICT(cik,accession,filename) DO NOTHING",
                    (cik, accession, name, document_url(cik, accession, name),
                     sec_type, size),
                )
            conn.execute(
                "UPDATE corpus_filings SET listing_status='ENUMERATED',"
                "listing_sha256=?,listing_file=? WHERE cik=? AND accession=?",
                (digest, str(destination), cik, accession),
            )
    return {"cik": cik, "accession": accession, "documents": len(docs),
            "listing_sha256": digest}

def archive_document(corpus_db, cik, accession, filename, source_path, archive_dir):
    """Archive original bytes by hash; never mark them analyzed just by downloading."""
    cik = normalize_cik(cik)
    accession = validate_accession(accession)
    filename = safe_filename(filename)
    raw = Path(source_path).read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    destination = Path(archive_dir) / cik / accession / "documents" / digest
    with sqlite3.connect(corpus_db) as conn:
        initialize(conn)
        row = conn.execute(
            "SELECT sha256,status FROM corpus_documents "
            "WHERE cik=? AND accession=? AND filename=?", (cik, accession, filename)
        ).fetchone()
        if row is None:
            raise ValueError("Document not in accession manifest")
        if row[0] and row[0] != digest:
            raise ValueError("Downloaded bytes differ from already archived evidence")
        destination.parent.mkdir(parents=True, exist_ok=True)
        if not destination.exists():
            destination.write_bytes(raw)
        with conn:
            conn.execute(
                "UPDATE corpus_documents SET sha256=?,stored_path=?,status=CASE "
                "WHEN status IN ('ANALYZED','ANALYZED_NO_MA') THEN status "
                "ELSE 'DOWNLOADED' END, error_reason=NULL "
                "WHERE cik=? AND accession=? AND filename=?",
                (digest, str(destination), cik, accession, filename),
            )
    return {"sha256": digest, "stored_path": str(destination), "bytes": len(raw)}

def coverage(corpus_db, cik):
    cik = normalize_cik(cik)
    with sqlite3.connect(corpus_db) as conn:
        initialize(conn)
        total = conn.execute(
            "SELECT COUNT(*) FROM corpus_filings WHERE cik=?", (cik,)).fetchone()[0]
        listing = dict(conn.execute(
            "SELECT listing_status,COUNT(*) FROM corpus_filings "
            "WHERE cik=? GROUP BY listing_status", (cik,)).fetchall())
        states = dict(conn.execute(
            "SELECT status,COUNT(*) FROM corpus_documents "
            "WHERE cik=? GROUP BY status", (cik,)).fetchall())
    return {"cik": cik, "filings": total, "filing_listing_states": listing,
            "documents": sum(states.values()), "document_states": states,
            "complete": (total > 0 and listing.get("ENUMERATED", 0) == total
                         and not any(states.get(s, 0) for s in ("PENDING", "DOWNLOADED", "FAILED", "UNSUPPORTED"))
                         and sum(states.values()) > 0),
            "note": "Complete means this imported-index snapshot only; not all SEC history."}

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default="data/processed/sec_corpus.sqlite")
    sub = ap.add_subparsers(dest="command", required=True)
    seed = sub.add_parser("seed")
    seed.add_argument("--identity-db", default="data/processed/sec_identity.sqlite")
    seed.add_argument("--cik", required=True)
    enum = sub.add_parser("enumerate")
    enum.add_argument("--cik", required=True)
    enum.add_argument("--accession", required=True)
    enum.add_argument("--index-json", required=True)
    enum.add_argument("--archive-dir", default="data/raw/sec_corpus")
    ing = sub.add_parser("archive")
    ing.add_argument("--cik", required=True)
    ing.add_argument("--accession", required=True)
    ing.add_argument("--name", required=True)
    ing.add_argument("--file", required=True)
    ing.add_argument("--archive-dir", default="data/raw/sec_corpus")
    cov = sub.add_parser("coverage")
    cov.add_argument("--cik", required=True)
    args = ap.parse_args()
    if args.command == "seed":
        result = seed_filings(args.db, args.identity_db, args.cik)
    elif args.command == "enumerate":
        result = enumerate_documents(args.db, args.cik, args.accession, args.index_json, args.archive_dir)
    elif args.command == "archive":
        result = archive_document(args.db, args.cik, args.accession, args.name, args.file, args.archive_dir)
    else:
        result = coverage(args.db, args.cik)
    print(json.dumps(result, indent=2, sort_keys=True))

if __name__ == "__main__":
    main()
