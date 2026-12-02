#!/usr/bin/env python3
"""Bounded SEC EDGAR quarterly master-index backfill into the existing identity DB.

Only completed calendar quarters are eligible: the SEC's current-quarter full
index is mutable. Explicitly bound the range (default maximum four quarters).
No filing documents are downloaded. Each source is validated, cached with its
SHA-256, and imported transactionally; source revisions require manual review.
"""
from __future__ import annotations

import argparse
from datetime import date
import hashlib
import json
from pathlib import Path
import re
import time
from typing import Callable

from build_sec_identity_index import import_index, parse_master_idx
from refresh_sec_identity_index import (
    _existing_hashes, fetch_index, response_preview,
)

_QUARTER_RE = re.compile(r"^(\d{4})-Q([1-4])$")


def parse_quarter(value: str) -> tuple[int, int]:
    match = _QUARTER_RE.fullmatch(value)
    if not match:
        raise argparse.ArgumentTypeError("Quarter must have format YYYY-Q1..YYYY-Q4")
    year, quarter = map(int, match.groups())
    if year < 1994:
        raise argparse.ArgumentTypeError("EDGAR quarterly indexes start in 1994")
    return year, quarter


def completed_quarter(value: tuple[int, int], *, today: date) -> bool:
    year, q = value
    return (year, q) < (today.year, (today.month - 1) // 3 + 1)


def quarters_between(start: tuple[int, int], end: tuple[int, int]):
    if start > end:
        raise ValueError("Start quarter follows end quarter")
    year, quarter = start
    while (year, quarter) <= end:
        yield year, quarter
        quarter += 1
        if quarter == 5:
            year, quarter = year + 1, 1


def quarterly_master_url(year: int, quarter: int) -> str:
    return f"https://www.sec.gov/Archives/edgar/full-index/{year}/QTR{quarter}/master.idx"


def backfill(
    db_path: str,
    cache_dir: str,
    start: tuple[int, int],
    end: tuple[int, int],
    *,
    agent: str,
    fetcher: Callable[[str, str], bytes | None] = fetch_index,
    max_quarters: int = 4,
    pause_seconds: float = 1.0,
    today: date | None = None,
) -> dict:
    if not agent.strip() or "@" not in agent or "your-email@" in agent.lower() or "example.com" in agent.lower():
        raise ValueError("SEC User-Agent must identify the caller and contain a real contact email")
    if max_quarters < 1:
        raise ValueError("max_quarters must be positive")
    quarters = list(quarters_between(start, end))
    if len(quarters) > max_quarters:
        raise ValueError(f"Requested {len(quarters)} quarters exceeds --max-quarters {max_quarters}")
    today = today or date.today()
    if not completed_quarter(end, today=today):
        raise ValueError("Quarterly backfill only accepts completed quarters; use daily refresh for current quarter")

    db = Path(db_path)
    cache = Path(cache_dir)
    cache.mkdir(parents=True, exist_ok=True)
    results = []
    for i, (year, quarter) in enumerate(quarters):
        if i and pause_seconds:
            time.sleep(pause_seconds)
        url = quarterly_master_url(year, quarter)
        payload = fetcher(url, agent)
        key = f"{year}-Q{quarter}"
        if payload is None:
            results.append({"quarter": key, "status": "INDEX_NOT_PUBLISHED_RETRYABLE", "url": url})
            continue
        sha = hashlib.sha256(payload).hexdigest()
        try:
            records = list(parse_master_idx(payload.decode("utf-8-sig", "replace")))
        except ValueError as exc:
            raise ValueError(
                f"Invalid SEC quarterly index {key} at {url}: {exc}; "
                f"bytes={len(payload)}, sha256={sha}, preview={response_preview(payload)!r}. "
                "No index was imported."
            ) from exc
        if not records:
            raise ValueError(f"Empty SEC quarterly index {key}: {url}")
        target = cache / f"master.{year}.QTR{quarter}.{sha[:12]}.idx"
        if not target.exists():
            target.write_bytes(payload)
        hashes = _existing_hashes(db, url)
        if hashes and sha not in hashes:
            results.append({
                "quarter": key, "status": "SOURCE_REVISED_REVIEW_REQUIRED",
                "url": url, "sha256": sha, "previous_sha256": sorted(hashes),
                "saved_path": str(target),
            })
            continue
        imported = import_index(str(db), str(target), url)
        results.append({
            "quarter": key, "status": imported["status"],
            "records": imported["records"], "new_filings": imported["new_filings"],
            "sha256": sha, "url": url,
        })
    status = (
        "REVIEW_REQUIRED" if any(x["status"] == "SOURCE_REVISED_REVIEW_REQUIRED" for x in results)
        else "COMPLETE_WITH_GAPS" if any(x["status"] == "INDEX_NOT_PUBLISHED_RETRYABLE" for x in results)
        else "COMPLETE"
    )
    return {"status": status, "start": f"{start[0]}-Q{start[1]}",
            "end": f"{end[0]}-Q{end[1]}", "results": results}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--start", type=parse_quarter, required=True, help="First YYYY-Qn quarter (inclusive)")
    ap.add_argument("--end", type=parse_quarter, required=True, help="Last YYYY-Qn quarter (inclusive)")
    ap.add_argument("--user-agent", required=True, help="Research organization and genuine contact email")
    ap.add_argument("--db", default="data/processed/sec_identity.sqlite")
    ap.add_argument("--cache-dir", default="data/raw/sec_quarterly_index")
    ap.add_argument("--max-quarters", type=int, default=4)
    args = ap.parse_args()
    result = backfill(args.db, args.cache_dir, args.start, args.end,
                      agent=args.user_agent, max_quarters=args.max_quarters)
    print(json.dumps(result, indent=2))
    if result["status"] != "COMPLETE":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
