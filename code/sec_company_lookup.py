#!/usr/bin/env python3
"""Front door: company name, ticker or CIK -> SEC registrant (CIK), deterministically.

Uses only the SEC's own reference lists, cached locally with their fetch time:
  company_tickers.json   current listed registrants: ticker, CIK, SEC name
  cik-lookup-data.txt    every EDGAR entity name, including FORMER names

Decision contract (never guesses):
  MATCH      exactly one CIK satisfies the strongest applicable rule
  AMBIGUOUS  several CIKs tie; all are returned for the user to choose
  NO_MATCH   nothing matched; up to 5 *suggestions* (never auto-selected)

Rules, strongest first: explicit CIK; exact ticker; exact SEC name (current
listed name, then any EDGAR name incl. former); normalized name (corporate
suffixes/punctuation removed, via providers.edgar_resolver.identity_key).
A weaker rule is only consulted when every stronger one found nothing.
Similarity is used for suggestions only, never for a MATCH.
"""
from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import sys
import time
import urllib.request
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from providers.edgar_resolver import identity_key  # noqa: E402

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
NAMES_URL = "https://www.sec.gov/Archives/edgar/cik-lookup-data.txt"
DEFAULT_DIR = Path("data/raw/sec_reference")
MAX_AGE_DAYS = 7


def _exact(s: str) -> str:
    return " ".join((s or "").replace("\u2019", "'").casefold().split())


def _cik(value) -> str | None:
    digits = re.sub(r"\D", "", str(value or ""))
    return digits.zfill(10) if digits and len(digits) <= 10 else None


def ensure_reference(ref_dir: Path = DEFAULT_DIR, user_agent: str | None = None,
                     refresh: bool = False) -> dict:
    """Download the two SEC lists if missing, stale or refresh=True."""
    ref_dir.mkdir(parents=True, exist_ok=True)
    fetched = {}
    for url, name in ((TICKERS_URL, "company_tickers.json"), (NAMES_URL, "cik-lookup-data.txt")):
        path = ref_dir / name
        stale = not path.exists() or (time.time() - path.stat().st_mtime) > MAX_AGE_DAYS * 86400
        if refresh or stale:
            if not user_agent:
                if path.exists():
                    fetched[name] = "stale-cache"
                    continue
                raise SystemExit(f"{name} missing: set SEC_USER_AGENT to download it")
            req = urllib.request.Request(url, headers={"User-Agent": user_agent})
            with urllib.request.urlopen(req, timeout=120) as r:
                tmp = path.with_suffix(".part")
                tmp.write_bytes(r.read())
                tmp.replace(path)
            fetched[name] = "downloaded"
        else:
            fetched[name] = "cache"
    return fetched


class SecCompanyIndex:
    def __init__(self, tickers: dict, names_text: str, fetched_at: dict | None = None):
        self.fetched_at = fetched_at or {}
        self.by_cik: dict[str, dict] = {}
        self.by_ticker: dict[str, set] = defaultdict(set)
        self.listed_exact: dict[str, set] = defaultdict(set)
        self.any_exact: dict[str, set] = defaultdict(set)
        self.normalized: dict[str, set] = defaultdict(set)
        for row in tickers.values():
            cik = _cik(row["cik_str"])
            rec = self.by_cik.setdefault(cik, {"cik": cik, "sec_name": row["title"], "tickers": [], "edgar_names": []})
            rec["tickers"].append(row["ticker"])
            self.by_ticker[row["ticker"].upper()].add(cik)
            self.listed_exact[_exact(row["title"])].add(cik)
        for line in names_text.splitlines():
            parts = line.rsplit(":", 2)
            if len(parts) != 3 or not parts[0].strip():
                continue
            name, cik = parts[0].strip(), _cik(parts[1])
            if not cik:
                continue
            rec = self.by_cik.setdefault(cik, {"cik": cik, "sec_name": None, "tickers": [], "edgar_names": []})
            rec["edgar_names"].append(name)
            self.any_exact[_exact(name)].add(cik)
            key = identity_key(name)
            if key:
                self.normalized[key].add(cik)
        for rec in self.by_cik.values():
            if rec["sec_name"] is None and rec["edgar_names"]:
                rec["sec_name"] = rec["edgar_names"][-1]

    @classmethod
    def load(cls, ref_dir: Path = DEFAULT_DIR, user_agent: str | None = None, refresh: bool = False):
        status = ensure_reference(ref_dir, user_agent, refresh)
        tickers = json.loads((ref_dir / "company_tickers.json").read_text())
        names = (ref_dir / "cik-lookup-data.txt").read_text(encoding="latin-1")
        when = {n: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime((ref_dir / n).stat().st_mtime))
                for n in ("company_tickers.json", "cik-lookup-data.txt")}
        return cls(tickers, names, {"files": when, "status": status})

    def _candidate(self, cik: str, rule: str) -> dict:
        rec = self.by_cik.get(cik, {"cik": cik, "sec_name": None, "tickers": [], "edgar_names": []})
        current = rec["sec_name"]
        former = [n for n in dict.fromkeys(rec["edgar_names"]) if _exact(n) != _exact(current or "")]
        return {"cik": cik, "sec_name": current, "tickers": rec["tickers"],
                "other_edgar_names": former[:10], "matched_by": rule,
                "submissions_url": f"https://data.sec.gov/submissions/CIK{cik}.json"}

    def _decide(self, query: str, rule: str, ciks: set) -> dict:
        cands = sorted((self._candidate(c, rule) for c in ciks),
                       key=lambda c: (not c["tickers"], c["sec_name"] or ""))
        status = "MATCH" if len(cands) == 1 else "AMBIGUOUS"
        return {"query": query, "status": status, "rule": rule, "candidates": cands,
                "reference": self.fetched_at}

    def lookup(self, query: str) -> dict:
        q = (query or "").strip()
        if not q:
            return {"query": query, "status": "NO_MATCH", "rule": None, "candidates": [], "suggestions": []}
        if re.fullmatch(r"(?i)(cik)?\s*\d{1,10}", q):
            cik = _cik(q)
            if cik in self.by_cik:
                return self._decide(q, "cik", {cik})
        rules = [
            ("ticker", self.by_ticker.get(q.upper(), set()) if re.fullmatch(r"[A-Za-z][A-Za-z0-9.\-]{0,9}", q) else set()),
            ("exact_listed_name", self.listed_exact.get(_exact(q), set())),
            ("exact_edgar_name", self.any_exact.get(_exact(q), set())),
            ("normalized_name", self.normalized.get(identity_key(q), set()) if identity_key(q) else set()),
        ]
        hits = [(rule, ciks) for rule, ciks in rules if ciks]
        if hits:
            # A ticker that is also a company name (e.g. 'TARGET'?) is
            # reported together with the name rule's result so nothing hides.
            rule, ciks = hits[0]
            result = self._decide(q, rule, ciks)
            if rule == "ticker" and len(hits) > 1 and hits[1][1] - ciks:
                result["also_matches_name"] = [self._candidate(c, hits[1][0]) for c in sorted(hits[1][1] - ciks)][:10]
            return result
        keys = difflib.get_close_matches(identity_key(q) or _exact(q), list(self.normalized), n=5, cutoff=0.8)
        sugg = [self._candidate(c, "suggestion_only") for k in keys for c in sorted(self.normalized[k])][:5]
        return {"query": q, "status": "NO_MATCH", "rule": None, "candidates": [],
                "suggestions": sugg, "reference": self.fetched_at}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("query", help="Company name, ticker, or CIK")
    ap.add_argument("--ref-dir", default=str(DEFAULT_DIR))
    ap.add_argument("--user-agent", default=os.environ.get("SEC_USER_AGENT"))
    ap.add_argument("--refresh", action="store_true", help="re-download the SEC lists")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    res = SecCompanyIndex.load(Path(a.ref_dir), a.user_agent, a.refresh).lookup(a.query)
    if a.json:
        print(json.dumps(res, indent=2))
        return
    print(f"{res['status']}  ({res['rule'] or 'no rule matched'})  query={res['query']!r}")
    for c in res["candidates"]:
        former = f"  formerly: {', '.join(c['other_edgar_names'][:3])}" if c["other_edgar_names"] else ""
        print(f"  CIK {c['cik']}  {c['sec_name']}  {','.join(c['tickers']) or '(no ticker)'}{former}")
    for c in res.get("also_matches_name", []):
        print(f"  note: name also matches CIK {c['cik']} {c['sec_name']}")
    for c in res.get("suggestions", []):
        print(f"  suggestion (not a match): CIK {c['cik']}  {c['sec_name']}")
    sys.exit(0 if res["status"] == "MATCH" else 2)


if __name__ == "__main__":
    main()
