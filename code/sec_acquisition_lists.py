"""Acquisitions named in lists (v0), e.g. in Oracle's 10-Ks:

  'resulted from our acquisitions of Pillar Data Systems, Inc., Xsigo Systems,
   Inc., GreenBytes, Inc. and MICROS Systems, Inc.'
  'invested billions of dollars to acquire ... including MICROS Systems, Inc.
   (MICROS) in fiscal 2015, Responsys, Inc. (Responsys) and Tekelec Global, Inc.
   (Tekelec) in fiscal 2014'
  'via the acquisitions of Responsys, Inc., a leading provider of ..., and BlueKai, Inc.'

The acquisition parser reads one deal per sentence; large filers summarize
many deals in one list. Each listed name becomes a LISTED mention: weaker than
STRONG (often no exact date), used to confirm an existing transaction or add a
review-only LISTED record. Separate from the parser, so its cache is untouched.
"""
from __future__ import annotations

import re
import sqlite3

from reconcile_sec_semantic_transactions import name_tokens

_SUFFIX = r"(?:Inc|Corp|Corporation|Ltd|Limited|LLC|L\.P|plc|N\.V|S\.A|AG|GmbH|B\.V|Co)\.?"
_TRIGGER = re.compile(
    r"\b(?:(?:our|the|its|recent|prior|completed)\s+acquisitions?\s+of|we\s+(?:have\s+)?acquired|"
    r"(?:invested|spent)\s+[^.]{0,60}?\s+to\s+acquire\s+[^.]{0,120}?\s+including|"
    r"acquisitions?\s+(?:we\s+(?:have\s+)?(?:made|completed)\s+)?(?:including|such\s+as))\s+", re.I)
_NOT_PAST = re.compile(r"\b(?:potential|future|proposed|pending|possible|planned|any|other)\s+(?:acquisitions?|transactions?)\s*$", re.I)
_FISCAL = re.compile(r"\bin\s+(?:fiscal|calendar)?\s*(?:year\s+)?((?:19|20)\d{2})\b", re.I)
_ITEM = re.compile(r"^((?:[A-Z0-9][\w&'’.!-]*\s+){0,5}?[A-Z0-9][\w&'’.!-]*(?:,?\s+" + _SUFFIX + r")?)"
                   r"(?:\s*\(\s*(?:“|\")?([A-Z][\w&.' -]{1,30}?)(?:”|\")?\s*\))?")


def _items(segment: str):
    """Split 'A, Inc., B Corp. (B) and C' into names, keeping legal suffixes."""
    seg = re.sub(r",\s*(" + _SUFFIX + r")(?=[\s,(;]|$)", r" \1", segment)   # 'Xsigo Systems, Inc.' -> one item
    seg = re.split(r"[;:]|\s+(?:for|which|that|to|in order|among others|and other|as well as|during)\b", seg)[0]
    out = []
    for part in re.split(r",\s*(?:and\s+)?|\s+and\s+", seg):
        fiscal = _FISCAL.search(part)
        part = _FISCAL.sub("", part).strip(" ,")
        if part.endswith(".") and not re.search(r"\b" + _SUFFIX + r"$", part):
            part = part[:-1].strip()
        m = _ITEM.fullmatch(part)
        if not m:
            break                       # list ended ('a leading provider of ...')
        name, short = m.group(1).strip(), m.group(2)
        if not name[:1].isupper() or not name_tokens(name) or len(name) < 3:
            break
        out.append((name, short, fiscal.group(1) if fiscal else None))
    return out


def scan_text(text: str) -> list[dict]:
    text = " ".join((text or "").split())
    leads = []
    for m in _TRIGGER.finditer(text):
        if _NOT_PAST.search(text[max(0, m.start() - 40):m.start() + len(m.group(0).split()[0]) + 15]):
            continue
        # A person's career ('He played a key role in acquisitions including ...') is not the registrant's list.
        if re.search(r"\b(?:He|She|Mr\.|Ms\.|Mrs\.|Dr\.|his|her)\b", text[max(0, m.start() - 160):m.start()]):
            continue
        seg = text[m.end(): m.end() + 500]
        # Sentence end = '. ' before a capital ('Inc. and' / 'Inc. (MICROS)' continue the list).
        end = re.search(r"\.\s+(?=[A-Z])", seg)
        seg = seg[: end.start() + 1 if end else len(seg)]
        items = _items(seg)
        # One bare name after 'we acquired' is the parser's job; lists only.
        if len(items) < 2 and not any(f for _, _, f in items):
            continue
        last_fy = None
        for name, short, fy in reversed(items):       # 'A and B in fiscal 2014': the year applies back to A
            last_fy = fy or last_fy
            leads.append({"listed_name": name, "short_name": short, "fiscal_year": fy or last_fy,
                          "evidence": text[max(0, m.start() - 120): m.end() + len(seg) + 1][:700],
                          "start_char": m.start()})
    return leads


def scan_issuer(db_path: str, cik: str, text_reader, forms=("10-K", "10-K405", "10-KT", "10-Q", "20-F", "40-F", "S-4", "DEF 14A")) -> list[dict]:
    db = sqlite3.connect(db_path)
    rows = db.execute("""select d.accession, d.filename, f.form, f.filing_date, d.source_url
                         from corpus_documents d join corpus_filings f using (cik, accession)
                         where d.cik=? and d.status='DOWNLOADED'""", (cik,)).fetchall()
    out = []
    for acc, fn, form, fdate, url in rows:
        if not (form or "").upper().startswith(forms) or not fn.lower().endswith((".htm", ".html", ".txt")):
            continue
        for lead in scan_text(text_reader({"source": {"accession": acc, "filename": fn}}) or ""):
            lead.update(form=form, filing_date=fdate, accession=acc, filename=fn, document_url=url)
            out.append(lead)
    return out


def _stem(toks) -> frozenset:
    return frozenset(t[:-1] if len(t) > 3 and t.endswith("s") else t for t in toks)


def _acronym(name: str) -> str:
    words = [w for w in re.findall(r"[A-Za-z]+", name) if w.lower() not in
             {"inc", "corp", "corporation", "ltd", "limited", "llc", "plc", "co", "the", "and", "of", "sa", "ag", "nv", "bv"}]
    return "".join(w[0] for w in words).upper()


def _same(listed: str, t: dict) -> bool:
    lt = _stem(name_tokens(listed))
    for n in [t["target"], *t.get("name_variants", [])]:
        tt = _stem(name_tokens(n))
        if lt and tt and (lt <= tt or tt <= lt):
            return True
        bare = re.sub(r"[^A-Za-z]", "", listed)
        if bare.isupper() and 2 <= len(bare) <= 6 and bare == _acronym(n):
            return True
    return False


def attach(transactions: list[dict], leads: list[dict], issuer_names: list[str]) -> dict:
    """Confirm existing transactions with list mentions; add LISTED records for the rest."""
    own = [name_tokens(n) for n in issuer_names if name_tokens(n)]
    added: dict = {}
    confirmed = 0
    for l in leads:
        toks = name_tokens(l["listed_name"])
        if not toks or any(toks <= o for o in own):
            continue
        hit = next((t for t in transactions if _same(l["listed_name"], t)), None)
        if hit is not None:
            hit.setdefault("list_mentions", []).append(l)
            confirmed += 1
            continue
        key = next((k for k in added if k <= toks or toks <= k), None)
        if key is None:
            key = frozenset(toks)
            added[key] = {"target": l["listed_name"], "name_variants": [], "status": "LISTED",
                          "transaction_date": l["fiscal_year"] and f"FY{l['fiscal_year']}", "date_precision": "fiscal_year" if l["fiscal_year"] else None,
                          "announcement_mentions": [], "reported_dates": [], "ownership_percentage": None, "conflicts": [],
                          "mention_count": 0, "filings": [], "first_disclosed": l["filing_date"], "mentions": [],
                          "list_mentions": [], "review_status": "REVIEW", "identity_verified": False, "asm_scope_authorized": False,
                          "note": "Named only in a list of past acquisitions; no deal sentence found. Verify date and identity."}
        rec = added[key]
        if len(l["listed_name"]) > len(rec["target"]):
            rec["target"] = l["listed_name"]
        rec["list_mentions"].append(l)
        if l["fiscal_year"] and not rec["transaction_date"]:
            rec["transaction_date"], rec["date_precision"] = f"FY{l['fiscal_year']}", "fiscal_year"
        rec["first_disclosed"] = min(rec["first_disclosed"], l["filing_date"])
    for rec in added.values():
        rec["list_mentions"].sort(key=lambda l: l["filing_date"])
        rec["filings"] = sorted({(l["accession"], l["form"], l["filing_date"]) for l in rec["list_mentions"]}, key=lambda f: f[2])
        rec["filings"] = [{"accession": a, "form": f, "filing_date": d} for a, f, d in rec["filings"]]
        rec["list_mentions"] = rec["list_mentions"][:5]
    for t in transactions:
        if "list_mentions" in t:
            t["list_mentions"] = sorted(t["list_mentions"], key=lambda l: l["filing_date"])[:5]
    return {"confirmed_mentions": confirmed, "listed_only": list(added.values())}
