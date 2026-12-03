#!/usr/bin/env python3
"""Conservative LEI -> SEC CIK resolution for Corporate Helix.

A same-name SEC ticker lookup is a discovery heuristic, not an LEI-to-CIK
proof. An exact LEI crosswalk requires explicit recorded evidence and
must have one unambiguous CIK. Ambiguous or unverified entries never pivot.
"""
from __future__ import annotations

import csv
import sqlite3
from pathlib import Path
from typing import Any, Callable

from providers.edgar_resolver import identity_key, resolve_cik_by_name


def normalize_cik(value: Any) -> str | None:
    raw = str(value or "").strip()
    if not raw.isdigit() or len(raw) > 10 or int(raw) == 0:
        return None
    return raw.zfill(10)


def lookup_crosswalk(lei: str | None, path: str | None) -> dict[str, Any]:
    if not lei or not path:
        return {"status": "NO_CROSSWALK_ENTRY", "cik": None}
    db = Path(path)
    if not db.is_file():
        return {"status": "CROSSWALK_FILE_NOT_FOUND", "cik": None, "path": path}
    with db.open(newline="", encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))
    matches = [r for r in rows if (r.get("lei") or "").strip().upper() == lei.strip().upper()]
    verified = [
        r for r in matches
        if (r.get("verification_status") or "").strip().upper() == "VERIFIED"
        and (r.get("evidence_url") or "").strip().startswith(("https://", "http://"))
        and normalize_cik(r.get("cik"))
    ]
    ids = {normalize_cik(r["cik"]) for r in verified}
    # Any row for a LEI that conflicts with a verified CIK must be reviewed.
    all_ids = {normalize_cik(r.get("cik")) for r in matches if normalize_cik(r.get("cik"))}
    if len(ids) == 1 and all_ids == ids:
        row = verified[0]
        return {
            "status": "VERIFIED_CROSSWALK",
            "cik": next(iter(ids)),
            "identity_method": "VERIFIED_LEI_CIK_CROSSWALK",
            "identity_evidence_url": row["evidence_url"],
        }
    return {
        "status": "AMBIGUOUS_CROSSWALK" if len(all_ids) > 1 else "UNVERIFIED_CROSSWALK",
        "cik": None,
        "crosswalk_rows": len(matches),
    } if matches else {"status": "NO_CROSSWALK_ENTRY", "cik": None}


def discover_registrant_candidates(
    name: str, path: str | None,
) -> dict[str, Any]:
    """Discover CIK candidates in an optional SEC registrant-name CSV.

    Columns: cik, name, source_url.  Such an index can include former and
    unlisted registrants missed by ticker-only lookup.  Its names are CIK
    evidence, NOT LEI-to-CIK verification.  Fail closed on ambiguity.
    """
    if not path:
        return {"status": "NO_REGISTRANT_INDEX", "candidates": []}
    src = Path(path)
    if not src.is_file():
        return {"status": "REGISTRANT_INDEX_NOT_FOUND", "candidates": []}
    target = identity_key(name)
    if not target:
        return {"status": "INVALID_REGISTRANT_QUERY", "candidates": []}
    candidates: dict[str, dict[str, Any]] = {}
    with src.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames or not {"cik", "name", "source_url"}.issubset(reader.fieldnames):
            return {"status": "INVALID_REGISTRANT_INDEX", "candidates": []}
        for row in reader:
            if identity_key(row.get("name") or "") != target:
                continue
            cik = normalize_cik(row.get("cik"))
            source_url = (row.get("source_url") or "").strip()
            if not cik or not source_url.startswith("https://www.sec.gov/"):
                continue
            candidates.setdefault(cik, {
                "cik": cik, "registrant_name": row["name"],
                "evidence_url": source_url, "source": "SEC_REGISTRANT_INDEX",
            })
    found = list(candidates.values())
    return {
        "status": ("NO_REGISTRANT_MATCH" if not found
                   else "REGISTRANT_NAME_CANDIDATE" if len(found) == 1
                   else "AMBIGUOUS_REGISTRANT_NAME"),
        "candidates": found,
    }


def discover_sqlite_registrant_candidates(
    name: str, path: str | None,
) -> dict[str, Any]:
    """Return exact normalized name candidates from locally indexed SEC filings.

    Each CIK remains distinct: aliases cannot prove same legal entity or LEI.
    """
    if not path:
        return {"status": "NO_SEC_INDEX", "candidates": []}
    db = Path(path)
    if not db.is_file():
        return {"status": "SEC_INDEX_NOT_FOUND", "candidates": []}
    target = identity_key(name)
    if not target:
        return {"status": "INVALID_REGISTRANT_QUERY", "candidates": []}
    try:
        with sqlite3.connect(f"file:{db.resolve().as_posix()}?mode=ro", uri=True) as conn:
            rows = conn.execute("""
                SELECT n.cik,n.observed_name,f.source_url
                FROM sec_names n JOIN sec_filing_refs f
                ON f.cik=n.cik AND f.observed_name=n.observed_name
                WHERE n.normalized_name=?
                GROUP BY n.cik ORDER BY n.cik
            """, (target,)).fetchall()
    except sqlite3.DatabaseError:
        return {"status": "INVALID_SEC_INDEX", "candidates": []}
    found = [{
        "cik": cik, "registrant_name": observed_name,
        "evidence_url": source_url, "source": "SEC_SQLITE_INDEX"
    } for cik, observed_name, source_url in rows]
    return {
        "status": ("NO_REGISTRANT_MATCH" if not found
                   else "REGISTRANT_NAME_CANDIDATE" if len(found)==1
                   else "AMBIGUOUS_REGISTRANT_NAME"),
        "candidates": found,
    }


def resolve_sec_identity(
    name: str, lei: str | None, agent: str,
    *, crosswalk_path: str | None = None,
    registrant_index_path: str | None = None,
    sec_index_db_path: str | None = None,
    ticker_lookup: Callable[[str, str], str | None] = resolve_cik_by_name,
) -> dict[str, Any]:
    linked = lookup_crosswalk(lei, crosswalk_path)
    if linked["status"] == "VERIFIED_CROSSWALK":
        return linked
    if linked["status"] == "AMBIGUOUS_CROSSWALK":
        return linked
    # Exact ticker-title identity is a research candidate, never an
    # independently verified LEI-to-CIK mapping.
    cik = normalize_cik(ticker_lookup(name, agent))
    registrants = discover_registrant_candidates(name, registrant_index_path)
    sqlite_registrants = discover_sqlite_registrant_candidates(name, sec_index_db_path)
    all_candidates = registrants["candidates"] + sqlite_registrants["candidates"]
    # De-duplicate by CIK; preserve the local SQLite evidence when both agree.
    candidates_by_cik = {r["cik"]: r for r in all_candidates}
    reg_ids = set(candidates_by_cik)
    candidates = list(candidates_by_cik.values())
    # A mismatch across two SEC-derived name sources requires review, not
    # an arbitrary selection of a convenient filing identity.
    combined = reg_ids | ({cik} if cik else set())
    if len(combined) > 1:
        return {
            "status": "AMBIGUOUS_SEC_REGISTRANT",
            "cik": None, "identity_method": "SEC_NAME_DISCOVERY",
            "candidates": candidates,
            "ticker_candidate_cik": cik,
            "registrant_index_status": registrants["status"],
            "sec_index_status": sqlite_registrants["status"],
            "crosswalk_status": linked["status"],
            "identity_verified_lei_cik": False,
        }
    if cik:
        return {
            "status": "TICKER_EXACT_NAME_CANDIDATE",
            "cik": cik, "identity_method": "SEC_TICKERS_EXACT_NAME",
            "crosswalk_status": linked["status"],
            "registrant_index_status": registrants["status"],
            "sec_index_status": sqlite_registrants["status"],
            "identity_verified_lei_cik": False,
        }
    if len(reg_ids) == 1:
        candidate = candidates[0]
        return {
            "status": "REGISTRANT_NAME_CANDIDATE",
            "cik": candidate["cik"],
            "identity_method": ("SEC_SQLITE_INDEX_EXACT_NAME"
                                if candidate["source"] == "SEC_SQLITE_INDEX"
                                else "SEC_REGISTRANT_INDEX_EXACT_NAME"),
            "identity_evidence_url": candidate["evidence_url"],
            "registrant_name": candidate["registrant_name"],
            "crosswalk_status": linked["status"],
            "registrant_index_status": registrants["status"],
            "sec_index_status": sqlite_registrants["status"],
            "identity_verified_lei_cik": False,
        }
    return {
        "status": "NO_SEC_IDENTITY",
        "cik": None, "identity_method": "SEC_NAME_DISCOVERY",
        "crosswalk_status": linked["status"],
        "registrant_index_status": registrants["status"],
        "sec_index_status": sqlite_registrants["status"],
        "identity_verified_lei_cik": False,
    }
