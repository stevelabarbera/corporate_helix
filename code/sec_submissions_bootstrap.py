#!/usr/bin/env python3
"""Bootstrap the SEC corpus from saved, official SEC submissions JSON files.

Offline and source-preserving.  Works independently of master.idx.  The main
SEC company JSON lists historical continuation files; supply all of them to
avoid silently claiming that partial histories are complete.

No live HTTP requests, ownership assertions, or M&A parsing occur here.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
from pathlib import Path

from sec_corpus_manifest import (
    SEC_ARCHIVE, initialize, normalize_cik, utcnow, validate_accession,
)

BASE_URL = "https://data.sec.gov/submissions/"
_SHARD = re.compile(r"^CIK[0-9]{10}-submissions-[0-9]{3,}\.json$")
_ISODATE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")

EXTRA_SCHEMA = """
CREATE TABLE IF NOT EXISTS corpus_submission_sources(
    cik TEXT NOT NULL,
    source_url TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    stored_path TEXT NOT NULL,
    imported_at TEXT NOT NULL,
    filing_records INTEGER NOT NULL,
    PRIMARY KEY(cik,source_url,sha256)
);
CREATE TABLE IF NOT EXISTS corpus_filing_sources(
    cik TEXT NOT NULL,
    accession TEXT NOT NULL,
    source_url TEXT NOT NULL,
    source_sha256 TEXT NOT NULL,
    form TEXT NOT NULL,
    filing_date TEXT NOT NULL,
    primary_document TEXT,
    PRIMARY KEY(cik,accession,source_url,source_sha256),
    FOREIGN KEY(cik,accession) REFERENCES corpus_filings(cik,accession)
);
"""

def _load(path):
    raw = Path(path).read_bytes()
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("SEC submissions JSON must be an object")
    return raw, data

def _records(payload):
    if "filings" in payload:
        if not isinstance(payload["filings"], dict):
            raise ValueError("Invalid filings object")
        payload = payload["filings"].get("recent")
    if not isinstance(payload, dict):
        raise ValueError("Missing submissions filing arrays")
    required = ("accessionNumber", "form", "filingDate", "primaryDocument")
    for col in required:
        if not isinstance(payload.get(col), list):
            raise ValueError(f"Missing or invalid SEC submissions column {col}")
    length = len(payload["accessionNumber"])
    if any(len(payload[k]) != length for k in required):
        raise ValueError("Unequal SEC submissions column lengths")
    seen = set()
    records = []
    for i in range(length):
        accession, form, date, primary = (payload[k][i] for k in required)
        validate_accession(accession)
        if accession in seen:
            raise ValueError(f"Duplicate SEC accession in submission page: {accession}")
        seen.add(accession)
        if not isinstance(form, str) or not form.strip() or not isinstance(date, str) or not _ISODATE.fullmatch(date):
            raise ValueError(f"Invalid form/date for {accession}")
        # The SEC submissions primaryDocument field is metadata, NOT a
        # filename we open or join to a local filesystem path. Real historical
        # filings can contain relative paths, percent signs or other atypical
        # names. Retain the original value verbatim: rejecting it here loses
        # the entire filing inventory. Validate paths only at the later point
        # where we build an archive URL or filesystem destination.
        if not isinstance(primary, str):
            raise ValueError(f"Invalid primaryDocument type for {accession}")
        records.append((accession, form, date, primary))
    return records

def import_submissions(corpus_db, cik, main_json, shard_dir, archive_dir):
    cik = normalize_cik(cik)
    main_raw, main = _load(main_json)
    if normalize_cik(main.get("cik", "")) != cik:
        raise ValueError("SEC submissions CIK does not match requested CIK")
    listings = main.get("filings", {}).get("files")
    if not isinstance(listings, list):
        raise ValueError("Missing older-file inventory; cannot establish source coverage")
    shards = []
    names_seen = set()
    for shard in listings:
        if not isinstance(shard, dict) or not isinstance(shard.get("name"), str):
            raise ValueError("Invalid SEC continuation description")
        name = shard["name"]
        if not _SHARD.fullmatch(name) or not name.startswith(f"CIK{cik}-"):
            raise ValueError(f"Unsafe or mismatched SEC continuation filename: {name}")
        if name in names_seen:
            raise ValueError(f"Repeated SEC continuation filename: {name}")
        names_seen.add(name)
        path = Path(shard_dir) / name
        if not path.is_file():
            raise ValueError(f"Missing SEC continuation: {path}")
        raw, data = _load(path)
        shards.append((name, raw, data))
    sources = [(f"CIK{cik}.json", main_raw, main)] + shards
    parsed = []
    accession_index = {}
    for name, raw, data in sources:
        url = BASE_URL + name
        records = _records(data)
        digest = hashlib.sha256(raw).hexdigest()
        parsed.append((name, url, raw, digest, records))
        for accession, form, date, primary in records:
            prior = accession_index.get(accession)
            identity = (form, date, primary)
            if prior is not None and prior != identity:
                raise ValueError(f"Conflicting SEC submission observations: {accession}")
            accession_index[accession] = identity

    # Validate against current corpus before inserting anything. A record
    # in the master.idx index may use a different primary-document URL, so we
    # validate form/date but retain the prior source_url and both provenances.
    with sqlite3.connect(corpus_db) as db:
        initialize(db)
        db.executescript(EXTRA_SCHEMA)
        for accession, (form, date, _) in accession_index.items():
            existing = db.execute(
                "SELECT form,filing_date FROM corpus_filings WHERE cik=? AND accession=?",
                (cik, accession)).fetchone()
            if existing and tuple(existing) != (form, date):
                raise ValueError(f"Source disagreement on form/date for {accession}: {existing} vs {(form,date)}")
        prepared = []
        for name, url, raw, digest, records in parsed:
            path = Path(archive_dir) / cik / "submissions" / f"{digest}.json"
            prepared.append((url, raw, digest, str(path), records))
        for url, raw, digest, path, _ in prepared:
            destination = Path(path)
            destination.parent.mkdir(parents=True, exist_ok=True)
            if not destination.exists():
                destination.write_bytes(raw)
            elif hashlib.sha256(destination.read_bytes()).hexdigest() != digest:
                raise ValueError(f"Damaged archived submissions source: {destination}")
        with db:
            for url, raw, digest, path, records in prepared:
                db.execute(
                    "INSERT OR IGNORE INTO corpus_submission_sources "
                    "(cik,source_url,sha256,stored_path,imported_at,filing_records) "
                    "VALUES(?,?,?,?,?,?)",
                    (cik, url, digest, path, utcnow(), len(records)),
                )
                for accession, form, date, primary in records:
                    # Use a known official SEC archive listing URL as the
                    # canonical filing entrypoint, not a fabricated primary URL
                    # when the primary-document field is absent.
                    listing_url = f"{SEC_ARCHIVE}/{int(cik)}/{accession.replace('-', '')}/index.json"
                    db.execute(
                        "INSERT OR IGNORE INTO corpus_filings "
                        "(cik,accession,form,filing_date,source_url,source_index_url) "
                        "VALUES(?,?,?,?,?,?)",
                        (cik, accession, form, date, listing_url, url),
                    )
                    db.execute(
                        "INSERT OR IGNORE INTO corpus_filing_sources "
                        "(cik,accession,source_url,source_sha256,form,filing_date,primary_document) "
                        "VALUES(?,?,?,?,?,?,?)",
                        (cik, accession, url, digest, form, date, primary),
                    )
    return {
        "cik": cik,
        "source_files": len(sources),
        "historical_continuation_files": len(shards),
        "distinct_filing_records": len(accession_index),
        "filing_sources_recorded": sum(len(rows) for _, _, _, _, rows in parsed),
        "scope": "All records in supplied SEC submissions source and all declared continuation pages",
        "warning": "Not a guarantee of all historical SEC filings; reconcile against other source indexes.",
    }

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default="data/processed/sec_corpus.sqlite")
    ap.add_argument("--cik", required=True)
    ap.add_argument("--main-json", required=True, help="Saved official CIK##########.json")
    ap.add_argument("--shard-dir", required=True, help="Directory of ALL referenced older SEC submissions JSON files")
    ap.add_argument("--archive-dir", default="data/raw/sec_corpus")
    args = ap.parse_args()
    print(json.dumps(import_submissions(args.db, args.cik, args.main_json,
                                         args.shard_dir, args.archive_dir),
                     indent=2, sort_keys=True))

if __name__ == "__main__":
    main()
