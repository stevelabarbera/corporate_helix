#!/usr/bin/env python3
"""Bounded EDGAR daily master-index downloader and SQLite refresh coordinator.

Fetch each business-day daily master index at most once per invocation. Missing
files remain retryable; changed files previously imported are quarantined for
review, never silently overwrite historical evidence.
"""
from __future__ import annotations

import argparse
from datetime import date, timedelta
import hashlib
import json
from pathlib import Path
import sqlite3
import time
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from build_sec_identity_index import import_index, parse_master_idx


def daily_master_url(day: date) -> str:
    q = (day.month - 1) // 3 + 1
    return (f"https://www.sec.gov/Archives/edgar/daily-index/"
            f"{day.year}/QTR{q}/master.{day:%Y%m%d}.idx")


def days_between(start: date, end: date):
    if start > end:
        raise ValueError("Start date follows end date")
    day = start
    while day <= end:
        if day.weekday() < 5:
            yield day
        day += timedelta(days=1)


def response_preview(data: bytes, limit: int = 160) -> str:
    """Sanitized bounded text sample, for diagnosing invalid SEC responses."""
    preview = data[:limit].decode("utf-8", errors="replace")
    return "".join(ch if ch.isprintable() else " " for ch in preview)


def fetch_index(url: str, agent: str) -> bytes | None:
    """Only 404 is a missing index. Other failures halt the run for retry."""
    req = Request(url, headers={"User-Agent": agent, "Accept-Encoding": "identity"})
    try:
        with urlopen(req, timeout=45) as response:
            content_type = response.headers.get("Content-Type", "")
            data = response.read()
            # Some access-control/error responses arrive as HTTP 200 HTML.
            # Do not let them masquerade as valid SEC index downloads.
            if data.lstrip().lower().startswith((b"<!doctype html", b"<html")):
                raise ValueError(
                    f"SEC returned HTML instead of a master index at {url}; "
                    f"Content-Type={content_type!r}, bytes={len(data)}, "
                    f"preview={response_preview(data)!r}. "
                    "Use a real contact email in --user-agent and check SEC access."
                )
    except HTTPError as exc:
        if exc.code == 404:
            return None
        raise RuntimeError(f"SEC HTTP {exc.code} at {url}") from exc
    except URLError as exc:
        raise RuntimeError(f"SEC connectivity error at {url}: {exc.reason}") from exc
    return data


def _existing_hashes(db_path: Path, url: str) -> set[str]:
    if not db_path.is_file():
        return set()
    with sqlite3.connect(f"file:{db_path.resolve().as_posix()}?mode=ro", uri=True) as conn:
        try:
            return {row[0] for row in conn.execute(
                "SELECT source_sha256 FROM sec_import_runs WHERE source_index_url=?", (url,)
            )}
        except sqlite3.OperationalError as exc:
            raise ValueError("SEC identity SQLite database lacks import-run metadata") from exc


def refresh(
    db_path: str,
    cache_dir: str,
    start: date,
    end: date,
    *,
    agent: str,
    fetcher: Callable[[str, str], bytes | None] = fetch_index,
    max_days: int = 31,
    pause_seconds: float = 0.2,
) -> dict:
    """Refresh a bounded date window; revisions and 404s remain explicit."""
    if not agent.strip() or agent.strip().lower() in {"agent", "python", "corporate helix"}:
        raise ValueError("Provide an identifying SEC User-Agent with a contact email")
    if "@" not in agent or "example.com" in agent.lower() or "example.org" in agent.lower():
        raise ValueError("SEC User-Agent must include a real contact email, not an example placeholder")
    dates = list(days_between(start, end))
    if not dates:
        return {"status": "NO_WEEKDAYS", "results": []}
    if len(dates) > max_days:
        raise ValueError(f"Requested {len(dates)} weekdays exceeds --max-days {max_days}")
    if end >= date.today():
        raise ValueError("Only completed dates before today can be refreshed")

    db = Path(db_path)
    cache = Path(cache_dir)
    cache.mkdir(parents=True, exist_ok=True)
    results = []
    for i, day in enumerate(dates):
        url = daily_master_url(day)
        if i and pause_seconds:
            time.sleep(pause_seconds)
        content = fetcher(url, agent)
        if content is None:
            results.append({"day": day.isoformat(), "status": "INDEX_NOT_PUBLISHED_RETRYABLE", "url": url})
            continue
        sha = hashlib.sha256(content).hexdigest()
        # Validate BEFORE caching or importing; malformed responses must not
        # become successful snapshots.
        try:
            rows = list(parse_master_idx(content.decode("utf-8-sig", "replace")))
        except ValueError as exc:
            raise ValueError(
                f"Invalid SEC master index at {url}: {exc}; "
                f"bytes={len(content)}, sha256={sha}, "
                f"preview={response_preview(content)!r}. "
                "No index was imported. Verify the SEC response and "
                "use a genuine contact email in --user-agent."
            ) from exc
        if not rows:
            raise ValueError(f"Empty SEC master index at {url}")
        target = cache / f"master.{day:%Y%m%d}.{sha[:12]}.idx"
        if not target.exists():
            target.write_bytes(content)
        hashes = _existing_hashes(db, url)
        if hashes and sha not in hashes:
            results.append({
                "day": day.isoformat(), "status": "SOURCE_REVISED_REVIEW_REQUIRED",
                "url": url, "sha256": sha, "previous_sha256": sorted(hashes),
                "saved_path": str(target),
            })
            continue
        result = import_index(str(db), str(target), url)
        results.append({
            "day": day.isoformat(), "status": result["status"],
            "records": result["records"], "new_filings": result["new_filings"],
            "sha256": sha, "url": url,
        })
    return {
        "status": ("REVIEW_REQUIRED" if any(x["status"] == "SOURCE_REVISED_REVIEW_REQUIRED" for x in results)
                   else "COMPLETE_WITH_GAPS" if any(x["status"] == "INDEX_NOT_PUBLISHED_RETRYABLE" for x in results)
                   else "COMPLETE"),
        "start": start.isoformat(), "end": end.isoformat(), "results": results,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--start", required=True, type=date.fromisoformat, help="Inclusive YYYY-MM-DD")
    ap.add_argument("--end", required=True, type=date.fromisoformat, help="Inclusive YYYY-MM-DD")
    ap.add_argument("--user-agent", required=True, help="Identifying application and contact email")
    ap.add_argument("--db", default="data/processed/sec_identity.sqlite")
    ap.add_argument("--cache-dir", default="data/raw/sec_daily_index")
    ap.add_argument("--max-days", type=int, default=31)
    a = ap.parse_args()
    result = refresh(a.db, a.cache_dir, a.start, a.end,
                     agent=a.user_agent, max_days=a.max_days)
    print(json.dumps(result, indent=2))
    if result["status"] != "COMPLETE":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
