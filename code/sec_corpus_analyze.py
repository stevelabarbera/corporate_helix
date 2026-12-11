#!/usr/bin/env python3
"""Offline SEC corpus text screening with document-level coverage and provenance.

This is a recall-oriented FIRST PASS, not transaction extraction. It does not
assert buyers, targets, ownership, deal completion, or ASM authorization.
There is no form or keyword prefilter: every downloaded document is examined.
"""
from __future__ import annotations

import argparse
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import sqlite3

from sec_corpus_manifest import initialize, normalize_cik, utcnow

VERSION = "sec-corpus-screen-v1"
TEXT_EXTENSIONS = {".txt", ".htm", ".html", ".xhtml", ".xml", ".json", ".csv"}
SIGNALS = re.compile(
    r"\b(?:acquisitions?|acquir(?:e|ed|es|ing)|mergers?|merged|"
    r"divest(?:ed|iture|itures|ment|ments)?|disposals?|disposed|"
    r"subsidiar(?:y|ies)|business combinations?|asset purchases?|"
    r"share purchases?|purchase agreements?|sale of (?:the )?business|"
    r"change of control|takeovers?)\b", re.IGNORECASE
)
SCHEMA = """
CREATE TABLE IF NOT EXISTS corpus_analysis_runs (
    cik TEXT NOT NULL,
    accession TEXT NOT NULL,
    filename TEXT NOT NULL,
    version TEXT NOT NULL,
    source_sha256 TEXT,
    disposition TEXT NOT NULL,
    reason TEXT,
    chars INTEGER NOT NULL DEFAULT 0,
    signals INTEGER NOT NULL DEFAULT 0,
    analyzed_at TEXT NOT NULL,
    PRIMARY KEY (cik,accession,filename,version)
);
CREATE TABLE IF NOT EXISTS corpus_document_signals (
    cik TEXT NOT NULL,
    accession TEXT NOT NULL,
    filename TEXT NOT NULL,
    version TEXT NOT NULL,
    source_sha256 TEXT NOT NULL,
    signal_ordinal INTEGER NOT NULL,
    term TEXT NOT NULL,
    char_start INTEGER NOT NULL,
    context TEXT NOT NULL,
    PRIMARY KEY (cik,accession,filename,version,signal_ordinal)
);
"""

class _HTMLText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.hidden += 1
        if tag in ("p", "div", "br", "tr", "li", "h1", "h2", "h3"):
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.hidden:
            self.hidden -= 1
        if tag in ("p", "div", "tr", "li"):
            self.parts.append(" ")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def _decode(raw):
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError("Cannot decode text as UTF-8 or CP1252")


def _extract(filename, raw):
    ext = Path(filename).suffix.lower()
    if ext not in TEXT_EXTENSIONS:
        return None
    decoded = _decode(raw)
    if ext in (".htm", ".html", ".xhtml", ".xml"):
        parser = _HTMLText()
        parser.feed(decoded)
        decoded = " ".join(parser.parts)
    return re.sub(r"\s+", " ", decoded).strip()


def analyze(corpus_db, cik, accession=None, max_signals=1000):
    cik = normalize_cik(cik)
    if max_signals < 1:
        raise ValueError("max_signals must be positive")
    counts = {"ANALYZED": 0, "ANALYZED_NO_MA": 0, "UNSUPPORTED": 0,
              "FAILED": 0, "SKIPPED_NOT_DOWNLOADED": 0}
    with sqlite3.connect(corpus_db) as db:
        initialize(db)
        db.executescript(SCHEMA)
        where = "WHERE cik=?"
        params = [cik]
        if accession:
            where += " AND accession=?"
            params.append(accession)
        rows = db.execute(
            f"SELECT accession,filename,status,sha256,stored_path "
            f"FROM corpus_documents {where} ORDER BY accession,filename", params
        ).fetchall()
        for acc, filename, status, digest, location in rows:
            if status not in ("DOWNLOADED", "ANALYZED", "ANALYZED_NO_MA", "UNSUPPORTED", "FAILED"):
                counts["SKIPPED_NOT_DOWNLOADED"] += 1
                continue
            if not digest or not location:
                # Not successfully archived; do not falsely mark analyzed.
                counts["SKIPPED_NOT_DOWNLOADED"] += 1
                continue
            disposition, reason, body, findings = "FAILED", None, "", []
            try:
                raw = Path(location).read_bytes()
                if hashlib.sha256(raw).hexdigest() != digest:
                    raise ValueError("Archived source checksum mismatch")
                body = _extract(filename, raw)
                if body is None:
                    disposition, reason, body = "UNSUPPORTED", "UNSUPPORTED_FILE_EXTENSION", ""
                else:
                    for i, match in enumerate(SIGNALS.finditer(body)):
                        if i >= max_signals:
                            break
                        findings.append((i, match.group(), match.start(),
                                         body[max(0, match.start()-160):match.end()+240]))
                    disposition = "ANALYZED" if findings else "ANALYZED_NO_MA"
                    if len(findings) == max_signals:
                        reason = "SIGNAL_CAP_REACHED"
            except (OSError, UnicodeError, ValueError) as exc:
                reason = f"{type(exc).__name__}: {exc}"
                body = ""
            with db:
                db.execute(
                    "INSERT INTO corpus_analysis_runs "
                    "(cik,accession,filename,version,source_sha256,disposition,"
                    "reason,chars,signals,analyzed_at) VALUES(?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(cik,accession,filename,version) DO UPDATE SET "
                    "source_sha256=excluded.source_sha256,disposition=excluded.disposition,"
                    "reason=excluded.reason,chars=excluded.chars,signals=excluded.signals,"
                    "analyzed_at=excluded.analyzed_at",
                    (cik, acc, filename, VERSION, digest, disposition, reason,
                     len(body), len(findings), utcnow())
                )
                db.execute(
                    "DELETE FROM corpus_document_signals WHERE "
                    "cik=? AND accession=? AND filename=? AND version=?",
                    (cik, acc, filename, VERSION)
                )
                db.executemany(
                    "INSERT INTO corpus_document_signals VALUES(?,?,?,?,?,?,?,?,?)",
                    [(cik, acc, filename, VERSION, digest, *entry) for entry in findings]
                )
                db.execute(
                    "UPDATE corpus_documents SET status=?,analysis_version=?,error_reason=? "
                    "WHERE cik=? AND accession=? AND filename=?",
                    (disposition, VERSION, reason, cik, acc, filename)
                )
            counts[disposition] += 1
    return {"cik": cik, "accession": accession, "analysis_version": VERSION,
            "documents_seen": len(rows), "counts": counts,
            "note": "Signals are text matches, NOT verified M&A transactions."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="data/processed/sec_corpus.sqlite")
    parser.add_argument("--cik", required=True)
    parser.add_argument("--accession")
    parser.add_argument("--max-signals", type=int, default=1000)
    args = parser.parse_args()
    print(json.dumps(analyze(args.db, args.cik, args.accession, args.max_signals),
                     indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
