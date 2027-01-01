"""Exhibit 21 (subsidiaries of the registrant) extraction from the local SEC corpus.

Finds archived EX-21 documents in annual-report / registration filings, parses
each into (name, jurisdiction) rows, and keeps the filing it came from.

Output rows are disclosure evidence only: an Exhibit 21 lists *significant*
subsidiaries as of one fiscal year end. A name here never proves a current
legal relationship and never authorizes ASM scope.
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import unicodedata
from pathlib import Path

from bs4 import BeautifulSoup

EX21_FILENAME = re.compile(r"(?:ex|exhibit)[-_]?(?:x{1,2})?[-_]?21(?:[-_.]?0?1)?(?![0-9])", re.I)
EX21_FORMS = ("10-K", "10-K405", "10-KT", "10-K/A", "20-F", "S-1", "S-1/A", "S-4", "S-4/A", "10-12B", "10-12B/A")

HEADER_WORDS = re.compile(
    r"^(?:name(?: of (?:subsidiary|company|entity))?|subsidiar(?:y|ies)(?: of .*)?|legal name|entity|company"
    r"|jurisdiction.*|state.*(?:incorporation|organization|formation).*|state or country.*|country.*|place of .*|"
    r"(?:domestic|international|foreign|u\.?s\.?|non-u\.?s\.?) subsidiaries|percent.*|ownership.*|%|exhibit 21(?:\.1)?)$",
    re.I)
NOISE = re.compile(r"^(?:-?\s*\d+\s*-?|page \d+|\*+|†|\(\d\)|n/a)$", re.I)


def _clean(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "").replace("\u200b", "")
    return " ".join(text.split()).strip(" \t|*†‡")


def norm_name(name: str) -> str:
    """Comparison key: casefold, accents stripped, punctuation dropped, f/k/a tail removed."""
    name = unicodedata.normalize("NFKD", name or "")
    name = "".join(ch for ch in name if not unicodedata.combining(ch))
    name = re.split(r"\s*\(?\b(?:f/k/a|formerly known as|fka|formerly)\b", name, flags=re.I)[0]
    name = re.sub(r"\(\s*\d+(?:\.\d+)?\s*%.*?\)", " ", name)
    name = name.casefold().replace("&", " and ")
    name = re.sub(r"[^0-9a-z]+", " ", name)
    return " ".join(name.split())


def is_ex21_filename(filename: str) -> bool:
    return bool(EX21_FILENAME.search(filename or ""))


def _row_ok(name: str) -> bool:
    if not name or len(name) < 3 or len(name) > 220:
        return False
    if HEADER_WORDS.match(name) or NOISE.match(name):
        return False
    if not re.search(r"[A-Za-z]", name):
        return False
    return True


def parse_ex21(html: str) -> list[dict]:
    """Return [{'name', 'jurisdiction', 'raw'}] from an EX-21 document (HTML or text)."""
    soup = BeautifulSoup(html, "lxml")
    rows: list[dict] = []
    for tr in soup.find_all("tr"):
        cells = [_clean(td.get_text(" ")) for td in tr.find_all(["td", "th"])]
        cells = [c for c in cells if c and c not in ("%",)]
        if not cells:
            continue
        name = cells[0]
        if not _row_ok(name):
            continue
        juris = None
        for c in cells[1:]:
            if re.search(r"[A-Za-z]", c) and not re.fullmatch(r"\d+(?:\.\d+)?\s*%?", c):
                juris = c
                break
        rows.append({"name": name, "jurisdiction": juris, "raw": cells})
    if rows:
        return rows
    # Text / paragraph layout: one entity per line, optional "  (Jurisdiction)" or tab-separated jurisdiction.
    for p in soup.get_text("\n").splitlines():
        line = _clean(p)
        if not _row_ok(line):
            continue
        m = re.match(r"^(.*?)(?:\s{2,}|\t|\s+[-–]\s+|\s*\()([A-Z][A-Za-z .,'&-]{2,40})\)?$", p.strip())
        name, juris = (_clean(m.group(1)), _clean(m.group(2))) if m and _row_ok(_clean(m.group(1))) else (line, None)
        if re.search(r"\b(?:subsidiaries of|exhibit 21|following is a list|omitted|significant subsidiar)", name, re.I):
            continue
        rows.append({"name": name, "jurisdiction": juris, "raw": [line]})
    return rows


def find_ex21_documents(db: sqlite3.Connection, ciks: list[str]) -> list[dict]:
    q = f"""select d.cik, d.accession, d.filename, d.status, d.stored_path, d.source_url, f.form, f.filing_date
            from corpus_documents d join corpus_filings f using (cik, accession)
            where d.cik in ({','.join('?' * len(ciks))})
            order by f.filing_date"""
    out = []
    for row in db.execute(q, ciks):
        cik, acc, fn, status, path, url, form, fdate = row
        if not is_ex21_filename(fn) or not (form or "").upper().startswith(EX21_FORMS):
            continue
        if re.search(r"\.(?:jpe?g|gif|png|pdf)$", fn, re.I):
            continue
        out.append(dict(cik=cik, accession=acc, filename=fn, status=status, stored_path=path,
                        source_url=url, form=form, filing_date=fdate))
    return out


def extract(db_path: str, ciks: list[str], root: str = ".") -> dict:
    db = sqlite3.connect(db_path)
    docs = find_ex21_documents(db, ciks)
    filings = []
    for d in docs:
        entry = dict(d, entities=[], disposition=None)
        p = Path(root) / (d["stored_path"] or "")
        if d["status"] != "DOWNLOADED" or not d["stored_path"] or not p.is_file():
            entry["disposition"] = f"NOT_ARCHIVED:{d['status']}"
        else:
            entry["entities"] = parse_ex21(p.read_text(encoding="utf-8", errors="replace"))
            entry["disposition"] = "PARSED" if entry["entities"] else "PARSED_EMPTY"
        filings.append(entry)
    return {"ciks": ciks, "exhibit21_filings": filings}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("ciks", nargs="+")
    ap.add_argument("--db", default="data/processed/sec_corpus.sqlite")
    ap.add_argument("--out")
    a = ap.parse_args()
    res = extract(a.db, [c.zfill(10) for c in a.ciks])
    for f in res["exhibit21_filings"]:
        print(f["filing_date"], f["form"], f["filename"], f["disposition"], len(f["entities"]))
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
