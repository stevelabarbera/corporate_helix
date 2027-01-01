"""Divestiture / spin-off leads from a registrant's archived SEC filings (v0).

Pattern-based first pass, deliberately separate from the acquisition parser
(no change to its cache). Finds sentences where the registrant sells, divests,
spins off or separates a named business:

  'completed the sale of Pizza Hut China to Yum China Holdings'
  'we completed the spin-off of our China business'
  'sold the Long John Silver's and A&W All American Food Restaurants brands'
  'the separation of Yum China'

Every lead is review-only evidence with its document and offsets. A
divestiture lead never removes anything from ASM scope by itself; it tells a
reviewer which brands may have LEFT the group and when.
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from parsers.sec_semantic_dependency import _DATE  # noqa: E402
from reconcile_sec_semantic_transactions import name_tokens, parse_date  # noqa: E402

_NAME = r"((?:(?:the|our|its|the Company[’']s)\s+)?(?:[A-Z][\w&'’.!-]*(?:\s+(?:and|of|de|&)\s+|\s+)?){1,7}(?:(?:business(?:es)?|operations|division|segment|brands?)\b)?)"
_PATTERNS = [
    ("sale", re.compile(r"\b(?:completed|completion of|closed|closing of|consummated)\s+(?:the|its|our)\s+"
                        r"(?:sale|divestiture|disposition)\s+of\s+" + _NAME + r"(?:\s*\([^)]{0,60}\))?(?:\s*\bto\s+" + _NAME + r")?")),
    ("spin_off", re.compile(r"\b(?:completed|completion of|consummated)\s+(?:the|its|our)\s+(?:spin-?off|separation)\s+of\s+" + _NAME)),
    ("sale", re.compile(r"\b(?:we|the Company|YUM|Yum!?)\s+(?:sold|divested|spun off)\s+" + _NAME + r"(?:\s*\bto\s+" + _NAME + r")?")),
    ("agreement_to_sell", re.compile(r"\b(?:entered into|signed)\s+(?:a|an|definitive)\s+(?:definitive\s+)?(?:agreement|agreements)\s+"
                                     r"to\s+sell\s+" + _NAME + r"(?:\s*\bto\s+" + _NAME + r")?")),
]
_STOP_TAIL = re.compile(r"\s+(?:and|of|de|&|the)\s*$", re.I)
_SECURITIES = {"stock", "securities", "shares", "notes", "units", "debentures", "warrants", "bonds", "points"}
_GENERIC = {"business", "businesses", "assets", "restaurants", "units", "operations", "interest", "interests",
            "shares", "stock", "notes", "company", "property", "properties", "equipment", "it", "them"}


def _clean_name(raw: str | None) -> str | None:
    if not raw:
        return None
    n = re.split(r"\.\s|\s+See\s+Note\b|\s{2,}", raw)[0]        # never across a sentence or note reference
    n = _STOP_TAIL.sub("", n.strip(" ,.;:")).strip()
    n = re.sub(r"^(?:the|our|its|the Company[’']s|Company[’']s)\s+", "", n, flags=re.I)
    words = re.findall(r"[A-Za-z]+", n)
    if not words or (words[-1].lower() in _GENERIC and len(words) == 1):
        return None
    if words[-1].lower() in _SECURITIES or n.lower() in {"hilton honors", "hilton hhonors", "real estate"}:
        return None                                               # selling securities/points, not a business
    if len(words) == 1 and not (n.isupper() and 2 <= len(n) <= 6):
        return None                                               # 'Louisville', 'Newark': a site, not a business
    return n or None


def scan_text(text: str) -> list[dict]:
    text = re.sub(r"[ \t\r\f\v]*\n[ \t\r\f\v\n]*", "  ", text or "")
    out = []
    for kind, rx in _PATTERNS:
        for m in rx.finditer(text):
            target = _clean_name(m.group(1))
            if not target or not name_tokens(target):
                continue
            buyer = _clean_name(m.group(2)) if m.lastindex and m.lastindex >= 2 else None
            s0 = max(text.rfind(". ", 0, m.start()) + 2, m.start() - 400, 0)
            s1 = text.find(". ", m.end())
            s1 = m.end() + 300 if s1 < 0 or s1 - m.end() > 300 else s1 + 1
            sent = " ".join(text[s0:s1].split())
            dates = list(_DATE.finditer(sent))
            date = min(dates, key=lambda d: abs(d.start() - (m.start() - s0))).group(0) if dates else None
            out.append({"kind": kind, "divested": target, "buyer": buyer, "reported_date": date,
                        "evidence": sent[:600], "start_char": m.start(), "end_char": m.end()})
    return out


def scan_issuer(db_path: str, cik: str, text_reader) -> dict:
    db = sqlite3.connect(db_path)
    rows = db.execute("""select d.accession, d.filename, f.form, f.filing_date, d.source_url
                         from corpus_documents d join corpus_filings f using (cik, accession)
                         where d.cik=? and d.status='DOWNLOADED' and lower(d.filename) glob '*.htm*'""", (cik,)).fetchall()
    leads = []
    for acc, fn, form, fdate, url in rows:
        text = text_reader({"source": {"accession": acc, "filename": fn}})
        for lead in scan_text(text or ""):
            lead.update(form=form, filing_date=fdate, accession=acc, filename=fn, document_url=url)
            leads.append(lead)
    # group by divested name (token subset) -> one lead record per business
    groups: list[dict] = []
    for l in sorted(leads, key=lambda l: -len(name_tokens(l["divested"]))):
        t = name_tokens(l["divested"])
        g = next((g for g in groups if t <= g["tokens"] or g["tokens"] <= t), None)
        if g is None:
            g = {"tokens": set(t), "divested": l["divested"], "mentions": []}
            groups.append(g)
        g["tokens"] |= t
        g["mentions"].append(l)
    out = []
    for g in groups:
        ms = sorted(g["mentions"], key=lambda m: m["filing_date"])
        dated = sorted({m["reported_date"] for m in ms if m["reported_date"] and parse_date(m["reported_date"])},
                       key=lambda d: parse_date(d))
        buyers = sorted({m["buyer"] for m in ms if m["buyer"]})
        kinds = sorted({m["kind"] for m in ms})
        out.append({"divested": g["divested"], "kinds": kinds, "buyers": buyers,
                    "earliest_reported_date": dated[0] if dated else None,
                    "first_disclosed": ms[0]["filing_date"], "mention_count": len(ms),
                    "mentions": ms[:5], "review_status": "REVIEW", "asm_scope_change_authorized": False})
    out.sort(key=lambda g: g["first_disclosed"])
    return {"cik": cik, "documents_scanned": len(rows), "divestiture_leads": out,
            "note": "Pattern-based v0. Leads for review; not proof that a business left the group."}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("cik")
    ap.add_argument("--db", default="data/processed/sec_corpus.sqlite")
    ap.add_argument("--out")
    a = ap.parse_args()
    from helix_ma import _doc_text_reader
    cik = a.cik.zfill(10)
    res = scan_issuer(a.db, cik, _doc_text_reader(a.db, cik))
    for g in res["divestiture_leads"]:
        print(f"{g['first_disclosed']}  {g['divested'][:50]:50} {','.join(g['kinds']):24} "
              f"buyer={';'.join(g['buyers'])[:40]}  ({g['mention_count']})")
    if a.out:
        Path(a.out).write_text(json.dumps(res, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
