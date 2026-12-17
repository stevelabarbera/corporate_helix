#!/usr/bin/env python3
"""Merge STRONG semantic candidates into one record per transaction.

Input: a corpus report from run_sec_semantic_corpus.py.
Output: transactions, each keeping EVERY supporting mention (document,
sentence, offsets, SHA-256, sec.gov URL) plus any conflicts between them.

Merge rule (deliberately simple and auditable, scoped to ONE issuer's corpus):
two mentions are the same transaction when their reported dates are within
DATE_TOLERANCE_DAYS AND one target's name tokens are a subset of the other's
(after case/diacritic folding, dropping legal suffixes and punctuation, and
keeping parenthetical acronyms). 'TSS' ⊂ 'Total Specific Solutions (TSS) B.V.'.

A mention whose name is only a legal suffix ('B.V.') is a FRAGMENT: attached
only if exactly one transaction shares its date, otherwise kept as its own
UNRESOLVED record. Nothing is dropped. Merging is a display grouping for
reviewers, NOT identity resolution: every record stays REVIEW-only.
"""
from __future__ import annotations

import argparse
import json
import re
import unicodedata
from datetime import datetime
from pathlib import Path

DATE_TOLERANCE_DAYS = 7
SUFFIXES = {
    "bv", "nv", "inc", "llc", "ltd", "limited", "gmbh", "ag", "sa", "plc",
    "corp", "corporation", "co", "lp", "srl", "ab", "oy", "as", "sas", "pty",
    "ua", "the",
}


def fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if not unicodedata.combining(c)).casefold()


def name_tokens(name: str | None) -> frozenset[str]:
    if not name:
        return frozenset()
    # 'B.V.' -> 'bv', 'U.A.' -> 'ua' before splitting on punctuation.
    text = re.sub(r"\b([A-Za-z])\.(?=[A-Za-z]\.)", r"\1", fold(name))
    text = re.sub(r"\b([a-z])\.", r"\1", text)
    words = re.findall(r"[a-z0-9]+", text)
    return frozenset(w for w in words if w not in SUFFIXES)


def parse_date(value: str | None):
    if not value:
        return None
    for fmt in ("%B %d, %Y", "%B %d %Y"):
        try:
            return datetime.strptime(re.sub(r"\s+", " ", value.strip()), fmt).date()
        except ValueError:
            pass
    return None


def mention(candidate: dict) -> dict:
    src = candidate["source"]
    return {
        "target_as_written": candidate["primary_target"],
        "reported_date": candidate["reported_date"],
        "ownership_percentage": candidate.get("ownership_percentage"),
        "predicate": candidate["predicate"],
        "evidence": " ".join(candidate["evidence"].split()),
        "form": src["form"],
        "filing_date": src["filing_date"],
        "accession": src["accession"],
        "filename": src["filename"],
        "document_url": src["document_url"],
        "sha256": src["sha256"],
        "start_char": candidate["start_char"],
        "end_char": candidate["end_char"],
    }


def _close(a, b) -> bool:
    return a is not None and b is not None and abs((a - b).days) <= DATE_TOLERANCE_DAYS


def reconcile(report: dict) -> dict:
    strong = [c for c in report["candidates"] if c.get("signal_tier") == "STRONG"]
    groups: list[dict] = []
    fragments: list[dict] = []
    # Longest names first so the fullest name seeds each group.
    for c in sorted(strong, key=lambda c: -len(name_tokens(c["primary_target"]))):
        toks, day = name_tokens(c["primary_target"]), parse_date(c["reported_date"])
        if not toks:
            fragments.append(c)
            continue
        for g in groups:
            if _close(day, g["day"]) and (toks <= g["tokens"] or g["tokens"] <= toks):
                g["members"].append(c)
                g["tokens"] |= toks
                break
        else:
            groups.append({"tokens": set(toks), "day": day, "members": [c]})
    unresolved = []
    for c in fragments:
        day = parse_date(c["reported_date"])
        same = [g for g in groups if _close(day, g["day"])]
        if len(same) == 1:
            same[0]["members"].append(c)
        else:
            unresolved.append(c)

    transactions = []
    for g in groups:
        ms = [mention(c) for c in g["members"]]
        names = sorted({m["target_as_written"] for m in ms}, key=lambda n: (-len(n), n))
        dates = sorted({m["reported_date"] for m in ms}, key=lambda d: parse_date(d))
        stakes = sorted({m["ownership_percentage"] for m in ms if m["ownership_percentage"]})
        filings = sorted({(m["accession"], m["form"], m["filing_date"]) for m in ms},
                         key=lambda f: f[2])
        conflicts = []
        if len(dates) > 1:
            conflicts.append({"field": "reported_date", "values": dates})
        if len(stakes) > 1:
            conflicts.append({"field": "ownership_percentage", "values": stakes})
        earliest = min(parse_date(d) for d in dates)
        transactions.append({
            "target": names[0],
            "name_variants": names[1:],
            "transaction_date": earliest.isoformat(),
            "reported_dates": dates,
            "ownership_percentage": stakes[0] if len(stakes) == 1 else None,
            "conflicts": conflicts,
            "mention_count": len(ms),
            "filings": [{"accession": a, "form": f, "filing_date": d} for a, f, d in filings],
            "first_disclosed": filings[0][2],
            "mentions": sorted(ms, key=lambda m: (m["filing_date"], m["filename"], m["start_char"])),
            "review_status": "REVIEW",
            "identity_verified": False,
            "asm_scope_authorized": False,
        })
    transactions.sort(key=lambda t: t["transaction_date"])
    return {
        "schema": "SEC_SEMANTIC_TRANSACTIONS_V1",
        "cik": report["cik"],
        "merge_rule": (f"same issuer corpus; dates within {DATE_TOLERANCE_DAYS} days; "
                       "target name tokens subset-related after folding"),
        "input_summary": report["summary"],
        "form_yield": report.get("form_yield"),
        "documents": report["documents"],
        "transactions": transactions,
        "unresolved_mentions": [mention(c) for c in unresolved],
        "non_strong_counts": {
            tier: sum(1 for c in report["candidates"] if c.get("signal_tier") == tier)
            for tier in ("CONDITIONAL", "WEAK")
        },
        "warning": "Grouping for review only; not identity resolution. Coverage = this CIK's SEC filings.",
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", required=True, help="run_sec_semantic_corpus.py output JSON")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    result = reconcile(json.loads(Path(a.report).read_text()))
    Path(a.out).write_text(json.dumps(result, indent=2, ensure_ascii=False))
    for t in result["transactions"]:
        flag = " [conflict]" if t["conflicts"] else ""
        print(f"{t['transaction_date']}  {t['target'][:60]:60} {t['ownership_percentage'] or '?':>7}"
              f"  {t['mention_count']:>2} mentions / {len(t['filings'])} filings{flag}")
    print(f"unresolved mentions: {len(result['unresolved_mentions'])}")


if __name__ == "__main__":
    main()
