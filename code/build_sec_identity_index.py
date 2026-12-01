#!/usr/bin/env python3
"""Import SEC EDGAR master.idx filing records into a local, auditable SQLite index.

This is an OFFLINE index importer: download the official SEC master.idx first.
SEC company.idx contains the same filing records but is fixed-width; master.idx
is pipe delimited and avoids truncating historically long registrant names.
Filing-index name observations are NOT proof of legal name effective periods or
of an LEI-to-CIK association.
"""
from __future__ import annotations

import argparse
import hashlib
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from providers.edgar_resolver import identity_key

SEC_ARCHIVES = "https://www.sec.gov/Archives/"
_PATH_RE = re.compile(r"^edgar/data/(\d+)/([0-9]{10}-[0-9]{2}-[0-9]{6})\.txt$")
_DATE_RE = re.compile(r"^(?:\d{8}|\d{4}-\d{2}-\d{2})$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS sec_entities(
    cik TEXT PRIMARY KEY,
    most_recent_observed_name TEXT NOT NULL,
    latest_filing_date TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sec_names(
    cik TEXT NOT NULL,
    observed_name TEXT NOT NULL,
    normalized_name TEXT NOT NULL,
    first_filing_date TEXT NOT NULL,
    last_filing_date TEXT NOT NULL,
    PRIMARY KEY (cik, observed_name),
    FOREIGN KEY(cik) REFERENCES sec_entities(cik)
);
CREATE INDEX IF NOT EXISTS idx_sec_names_lookup ON sec_names(normalized_name);
CREATE TABLE IF NOT EXISTS sec_filing_refs(
    accession TEXT NOT NULL,
    cik TEXT NOT NULL,
    observed_name TEXT NOT NULL,
    form TEXT NOT NULL,
    filing_date TEXT NOT NULL,
    archive_path TEXT NOT NULL,
    source_url TEXT NOT NULL,
    source_index_url TEXT NOT NULL,
    PRIMARY KEY (cik, accession),
    FOREIGN KEY(cik) REFERENCES sec_entities(cik)
);
CREATE INDEX IF NOT EXISTS idx_sec_filing_refs_cik_date ON sec_filing_refs(cik, filing_date);
CREATE TABLE IF NOT EXISTS sec_import_runs(
    source_sha256 TEXT NOT NULL,
    source_index_url TEXT NOT NULL,
    imported_at TEXT NOT NULL,
    record_count INTEGER NOT NULL,
    new_filings INTEGER NOT NULL,
    PRIMARY KEY (source_index_url, source_sha256)
);
"""


def parse_master_idx(text: str):
    """Yield validated filing rows; never silently skip malformed data rows."""
    started = False
    # SEC historical indexes differ slightly in header spacing and whether
    # the last column is called "Filename" or "File Name".
    expected_headers = (
        "cik", "company name", "form type", "date filed", "filename"
    )
    lines = text.splitlines()
    for number, line in enumerate(lines, 1):
        if not started:
            header = tuple("".join(part.lower().split()) for part in line.split("|"))
            if header == tuple("".join(part.split()) for part in expected_headers):
                started = True
            continue
        if not line.strip():
            continue
        pieces = line.split("|")
        # Actual SEC master indexes place a dashed ruler after the header.
        # Some variants include pipe column boundaries. Skip ONLY a line
        # whose nonempty cells consist entirely of separator glyphs.
        if all(not part.strip() or set(part.strip()) <= {"-", "="}
               for part in pieces):
            continue
        if len(pieces) != 5:
            raise ValueError(f"Malformed master.idx line {number}: expected five fields")
        raw_cik, name, form, filing_date, filename = (p.strip() for p in pieces)
        if not raw_cik.isdecimal() or not (1 <= int(raw_cik) <= 9999999999):
            raise ValueError(f"Invalid CIK on line {number}")
        cik = raw_cik.zfill(10)
        match = _PATH_RE.fullmatch(filename)
        if not match or int(match.group(1)) != int(cik):
            raise ValueError(f"Invalid accession or CIK/path mismatch on line {number}")
        if not _DATE_RE.fullmatch(filing_date):
            raise ValueError(
                f"Invalid filing date on line {number}: {filing_date[:40]!r}; "
                f"row_preview={line[:160]!r}"
            )
        try:
            # Daily SEC master indexes use YYYYMMDD; quarterly/full indexes
            # may use YYYY-MM-DD. Persist ISO dates consistently for ordering.
            source_format = "%Y%m%d" if len(filing_date) == 8 else "%Y-%m-%d"
            normalized_date = datetime.strptime(filing_date, source_format).date().isoformat()
        except ValueError as exc:
            raise ValueError(f"Invalid calendar date on line {number}") from exc
        if not name or not form or not identity_key(name):
            raise ValueError(f"Missing name/form on line {number}")
        yield {
            "cik": cik, "name": name, "normalized": identity_key(name),
            "form": form, "date": normalized_date, "path": filename,
            "accession": match.group(2),
        }
    if not started:
        # Expose potential header lines without dumping any full SEC response.
        candidates = [
            line.strip()[:180] for line in lines[:30]
            if "CIK" in line.upper() or "|" in line or "FILE NAME" in line.upper()
        ][:5]
        raise ValueError(
            "Missing master.idx pipe-delimited header; "
            f"header_candidates={candidates!r}"
        )


def migrate_filing_refs(conn: sqlite3.Connection) -> None:
    """Preserve old filing rows while upgrading accession-only primary keys.

    SEC master indexes can list the same submission accession beneath multiple
    registrant CIK archive directories. Each (CIK, accession) represents a
    distinct index attribution; an accession alone is not sufficient.
    """
    columns = conn.execute("PRAGMA table_info(sec_filing_refs)").fetchall()
    pk = [col[1] for col in sorted(columns, key=lambda col: col[5]) if col[5]]
    if pk == ["cik", "accession"]:
        return
    if pk != ["accession"]:
        raise ValueError(f"Unsupported sec_filing_refs schema: primary key {pk}")
    conn.execute("ALTER TABLE sec_filing_refs RENAME TO sec_filing_refs_legacy")
    conn.execute("""
        CREATE TABLE sec_filing_refs(
            accession TEXT NOT NULL,
            cik TEXT NOT NULL,
            observed_name TEXT NOT NULL,
            form TEXT NOT NULL,
            filing_date TEXT NOT NULL,
            archive_path TEXT NOT NULL,
            source_url TEXT NOT NULL,
            source_index_url TEXT NOT NULL,
            PRIMARY KEY (cik, accession),
            FOREIGN KEY(cik) REFERENCES sec_entities(cik)
        )
    """)
    conn.execute("""
        INSERT INTO sec_filing_refs
            (accession,cik,observed_name,form,filing_date,archive_path,
             source_url,source_index_url)
        SELECT accession,cik,observed_name,form,filing_date,archive_path,
               source_url,source_index_url
        FROM sec_filing_refs_legacy
    """)
    conn.execute("DROP TABLE sec_filing_refs_legacy")
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_sec_filing_refs_cik_date
        ON sec_filing_refs(cik, filing_date)
    """)


def migrate_import_runs(conn: sqlite3.Connection) -> None:
    """Upgrade legacy hash-only keys without losing any source run evidence.

    Earlier indexes keyed import runs by hash alone, accidentally merging
    distinct SEC index URLs with identical contents. Preserve existing rows;
    new writes use the (source_index_url, source_sha256) composite key.
    """
    columns = conn.execute("PRAGMA table_info(sec_import_runs)").fetchall()
    pk = [column[1] for column in sorted(columns, key=lambda c: c[5]) if column[5]]
    if pk == ["source_index_url", "source_sha256"]:
        return
    if pk != ["source_sha256"]:
        raise ValueError(f"Unsupported sec_import_runs schema: primary key {pk}")
    conn.execute("ALTER TABLE sec_import_runs RENAME TO sec_import_runs_legacy")
    conn.execute("""
        CREATE TABLE sec_import_runs(
            source_sha256 TEXT NOT NULL,
            source_index_url TEXT NOT NULL,
            imported_at TEXT NOT NULL,
            record_count INTEGER NOT NULL,
            new_filings INTEGER NOT NULL,
            PRIMARY KEY (source_index_url, source_sha256)
        )
    """)
    conn.execute("""
        INSERT INTO sec_import_runs
            (source_sha256, source_index_url, imported_at, record_count, new_filings)
        SELECT source_sha256, source_index_url, imported_at, record_count, new_filings
        FROM sec_import_runs_legacy
    """)
    conn.execute("DROP TABLE sec_import_runs_legacy")


def import_index(db_path: str, index_path: str, source_url: str) -> dict:
    """Transactional and idempotent by source URL + content hash AND accession."""
    if not source_url.startswith("https://www.sec.gov/Archives/edgar/"):
        raise ValueError("source_url must be an official SEC EDGAR archive index URL")
    source_bytes = Path(index_path).read_bytes()
    source_hash = hashlib.sha256(source_bytes).hexdigest()
    records = list(parse_master_idx(source_bytes.decode("utf-8-sig", "replace")))
    if not records:
        raise ValueError("Empty SEC index; refusing to record success")
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.executescript(SCHEMA)
        new_filings = 0
        with conn:
            migrate_import_runs(conn)
            migrate_filing_refs(conn)
            if conn.execute(
                "SELECT 1 FROM sec_import_runs WHERE source_index_url=? AND source_sha256=?",
                (source_url, source_hash),
            ).fetchone():
                return {"status": "ALREADY_IMPORTED", "records": len(records), "new_filings": 0}
            for r in records:
                existing = conn.execute(
                    "SELECT archive_path FROM sec_filing_refs WHERE cik=? AND accession=?",
                    (r["cik"], r["accession"]),
                ).fetchone()
                if existing:
                    if existing[0] != r["path"]:
                        raise ValueError(
                            f"Conflicting SEC filing path for CIK {r['cik']} "
                            f"accession {r['accession']}"
                        )
                    continue
                conn.execute("""
                    INSERT INTO sec_entities(cik,most_recent_observed_name,latest_filing_date)
                    VALUES(?,?,?) ON CONFLICT(cik) DO UPDATE SET
                    most_recent_observed_name=CASE WHEN excluded.latest_filing_date >
                    sec_entities.latest_filing_date THEN excluded.most_recent_observed_name
                    ELSE sec_entities.most_recent_observed_name END,
                    latest_filing_date=MAX(sec_entities.latest_filing_date,excluded.latest_filing_date)
                """, (r["cik"], r["name"], r["date"]))
                conn.execute("""
                    INSERT INTO sec_names(cik,observed_name,normalized_name,first_filing_date,last_filing_date)
                    VALUES(?,?,?,?,?) ON CONFLICT(cik,observed_name) DO UPDATE SET
                    first_filing_date=MIN(first_filing_date,excluded.first_filing_date),
                    last_filing_date=MAX(last_filing_date,excluded.last_filing_date)
                """, (r["cik"], r["name"], r["normalized"], r["date"], r["date"]))
                conn.execute("""
                    INSERT INTO sec_filing_refs(accession,cik,observed_name,form,filing_date,
                                                 archive_path,source_url,source_index_url)
                    VALUES(?,?,?,?,?,?,?,?)
                """, (r["accession"],r["cik"],r["name"],r["form"],r["date"],
                      r["path"], SEC_ARCHIVES+r["path"], source_url))
                new_filings += 1
            conn.execute("""
                INSERT INTO sec_import_runs(source_sha256,source_index_url,imported_at,record_count,new_filings)
                VALUES(?,?,?,?,?)
            """, (source_hash,source_url,datetime.now(timezone.utc).isoformat(),len(records),new_filings))
    return {"status":"IMPORTED","records":len(records),"new_filings":new_filings}


def main() -> None:
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--index", required=True, help="Downloaded SEC master.idx file")
    ap.add_argument("--source-url", required=True, help="Original official SEC archive URL")
    ap.add_argument("--db", default="data/processed/sec_identity.sqlite")
    args=ap.parse_args()
    print(import_index(args.db,args.index,args.source_url))


if __name__=="__main__":
    main()
