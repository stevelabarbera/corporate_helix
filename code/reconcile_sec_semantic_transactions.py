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
import collections
import json
import re
import unicodedata
from datetime import datetime
from pathlib import Path

DATE_TOLERANCE_DAYS = 7
MONTH_TOLERANCE_DAYS = 45
# Signing and closing of one deal are often weeks apart and each restated
# with "acquired" ('Merger Agreement, dated August 23, 2017 ... acquired').
SIGN_CLOSE_DAYS = 120
_COMMON_NAME_WORDS = {"restaurants", "restaurant", "group", "holdings", "holding", "international", "global",
                      "systems", "solutions", "software", "technologies", "technology", "services", "company",
                      "the", "and", "of", "capital", "partners", "brands", "networks", "financial", "american",
                      "national", "united", "data", "digital", "health", "energy", "media", "north", "new"}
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
    """Date and precision ('day' or 'month'); month dates map to the 1st."""
    if not value:
        return None
    v = re.sub(r"\s+", " ", value.strip()).replace(",", "")
    for fmt, prec in (("%B %d %Y", "day"), ("%B %Y", "month")):
        try:
            d = datetime.strptime(v, fmt).date()
            return _Dated(d, prec)
        except ValueError:
            pass
    return None


class _Dated:
    __slots__ = ("date", "precision")

    def __init__(self, date, precision):
        self.date, self.precision = date, precision

    def __sub__(self, other):
        return self.date - other.date

    def __lt__(self, other):
        return (self.date, self.precision != "day") < (other.date, other.precision != "day")

    def isoformat(self):
        return self.date.isoformat() if self.precision == "day" else self.date.strftime("%Y-%m")


def mention(candidate: dict) -> dict:
    src = candidate["source"]
    return {
        "target_as_written": candidate["primary_target"],
        "reported_date": candidate["reported_date"],
        "ownership_percentage": candidate.get("ownership_percentage"),
        "predicate": candidate["predicate"],
        "derived_from": candidate.get("derived_from"),   # 'linked_closing': agreement + later closing sentence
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
    """Same transaction date: within DATE_TOLERANCE_DAYS, or the same calendar
    month when either side is only month-precise ('April 2021')."""
    if a is None or b is None:
        return False
    if "month" in (a.precision, b.precision):
        # 'January 2014' (read as Jan 1) vs 'December 31, 2013' is the same
        # closing reported coarsely; allow roughly one month either way.
        return abs((a - b).days) <= MONTH_TOLERANCE_DAYS
    return abs((a - b).days) <= DATE_TOLERANCE_DAYS


def reconcile(report: dict) -> dict:
    strong = [c for c in report["candidates"] if c.get("signal_tier") == "STRONG"]
    announced = [c for c in report["candidates"]
                 if c.get("signal_tier") == "ANNOUNCED" and name_tokens(c.get("primary_target"))]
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
    # A same-name group backed only by month-precision dates and fewer
    # mentions is usually a later filing restating the deal with a nearby
    # but wrong date ("such as our acquisition of Eureka" in January 2025).
    # Fold it into the larger same-name record and keep its date as a
    # conflict for review instead of reporting a second transaction.
    groups.sort(key=lambda g: -len(g["members"]))
    kept = []
    for g in groups:
        month_only = all((parse_date(c["reported_date"]) or _Dated(None, "month")).precision == "month"
                         for c in g["members"])
        host = next((k for k in kept if k["tokens"] == g["tokens"] or
                     (g["tokens"] <= k["tokens"] and len(g["tokens"]) > 0)), None)
        if host is not None and month_only and len(g["members"]) < len(host["members"]):
            host["members"].extend(g["members"])
            host.setdefault("folded_dates", []).extend(c["reported_date"] for c in g["members"])
            continue
        kept.append(g)
    groups = kept
    # Same-name groups within SIGN_CLOSE_DAYS: one deal (signing vs closing).
    # The larger group's date stands; the other is kept as a flagged conflict.
    kept = []
    for g in groups:
        host = next((k for k in kept if g["day"] is not None and k["day"] is not None
                     and (g["tokens"] <= k["tokens"] or k["tokens"] <= g["tokens"])
                     and abs((g["day"] - k["day"]).days) <= SIGN_CLOSE_DAYS), None)
        if host is not None:
            host["members"].extend(g["members"])
            host["tokens"] |= g["tokens"]
            host.setdefault("folded_dates", []).extend(c["reported_date"] for c in g["members"])
            continue
        kept.append(g)
    groups = kept
    # Same exact day and a shared distinctive word: one deal under two names
    # ('Habit Burger Grill' / 'The Habit Restaurants, Inc.' on March 18, 2020).
    kept = []
    for g in groups:
        host = next((k for k in kept if g["day"] is not None and k["day"] is not None
                     and g["day"].precision == k["day"].precision == "day" and g["day"].date == k["day"].date
                     and (g["tokens"] & k["tokens"]) - _COMMON_NAME_WORDS), None)
        if host is not None:
            host["members"].extend(g["members"])
            host["tokens"] |= g["tokens"]
            continue
        kept.append(g)
    groups = kept
    unresolved = []
    for c in fragments:
        day = parse_date(c["reported_date"])
        same = [g for g in groups if _close(day, g["day"])]
        if len(same) == 1:
            same[0]["members"].append(c)
        else:
            unresolved.append(c)

    # Announcements carry no completion date: attach each to a completed
    # transaction of the same name (ANNOUNCED within a year before it), else
    # keep it as an announced-only record. Never merged into the wrong deal.
    pending = []
    for c in announced:
        toks = name_tokens(c["primary_target"])
        # Announcements are often restated in filings made after closing, so
        # compare the announcement's own date when it states one.
        said = parse_date(c.get("reported_date"))
        when = said.date if said else datetime.strptime(c["source"]["filing_date"], "%Y-%m-%d").date()
        match = [g for g in groups if (toks <= g["tokens"] or g["tokens"] <= toks)
                 and g["day"] is not None and -31 <= (g["day"].date - when).days <= 366]
        if not match and not said:
            # Undated restatement after closing ('Signet entered into a definitive
            # agreement to acquire Zale' in a 2016 10-K): the one same-name deal
            # completed before this filing.
            match = [g for g in groups if (toks <= g["tokens"] or g["tokens"] <= toks)
                     and g["day"] is not None and g["day"].date <= when]
        if len(match) == 1:
            match[0].setdefault("announcements", []).append(c)
            continue
        for g in pending:
            if toks <= g["tokens"] or g["tokens"] <= toks:
                g["members"].append(c); g["tokens"] |= toks
                break
        else:
            pending.append({"tokens": set(toks), "day": None, "members": [c]})

    transactions = []
    for g in groups + pending:
        ms = [mention(c) for c in g["members"]]
        ann = [mention(c) for c in g.get("announcements", [])]
        # A STRONG mention ('as if we had acquired Aconex') is a completion even when
        # its only date was dropped as a statement heading; the date stays None.
        completed = g["day"] is not None or any(c.get("signal_tier") == "STRONG" for c in g["members"])
        # Display name: the longest clean name (a clause like "Company acquired all of ... X" never wins).
        counts = collections.Counter(m["target_as_written"] for m in ms + ann)
        clause = lambda n: len(re.findall(r"\b[a-z]{2,}\b", n)) >= 3
        names = sorted(counts, key=lambda n: (clause(n), -len(n), n))
        dates = sorted({m["reported_date"] for m in ms if m["reported_date"]}, key=lambda d: parse_date(d))
        dated = [parse_date(d) for d in dates]
        # A month-only date that agrees with a precise one is not a conflict.
        precise = {p.date for p in dated if p.precision == "day"}
        conflict_dates = [d for d, p in zip(dates, dated) if p.precision == "day"] if len(precise) > 1 else []
        stakes = sorted({m["ownership_percentage"] for m in ms if m["ownership_percentage"]})
        filings = sorted({(m["accession"], m["form"], m["filing_date"]) for m in ms},
                         key=lambda f: f[2])
        conflicts = []
        if conflict_dates:
            conflicts.append({"field": "reported_date", "values": conflict_dates})
        folded = [d for d in g.get("folded_dates", []) if d and parse_date(d)]   # undated mentions carry no date to compare
        if folded:
            main = [d for d in dates if d not in folded]
            conflicts.append({"field": "reported_date",
                              "values": sorted(set(main[:1] + folded), key=lambda d: parse_date(d))})
            dated = [parse_date(d) for d in main] or dated
        conflicts = [c for i, c in enumerate(conflicts) if c not in conflicts[:i]]
        if len(stakes) > 1:
            conflicts.append({"field": "ownership_percentage", "values": stakes})
        # The date most mentions agree on (precise dates first); earliest breaks ties.
        votes = collections.Counter((p.precision, p.date) for p in
                                    (parse_date(m["reported_date"]) for m in ms) if p is not None)
        best = (min(dated, key=lambda p: (p.precision != "day", -votes[(p.precision, p.date)], p.date))
                if dated else None)
        transactions.append({
            "target": names[0],
            "name_variants": names[1:],
            "status": "COMPLETED" if completed else "ANNOUNCED",
            "transaction_date": best.isoformat() if best else None,
            "date_precision": best.precision if best else None,
            "announcement_mentions": sorted(ann, key=lambda m: m["filing_date"]),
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
    transactions.sort(key=lambda t: (t["transaction_date"] or t["first_disclosed"]))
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
