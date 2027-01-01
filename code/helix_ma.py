#!/usr/bin/env python3
"""Helix M&A: one command from a company to an evidence-backed acquisition report.

    python3 code/helix_ma.py "Tenable"            # name, ticker or CIK
    python3 code/helix_ma.py TENB --fetch-minutes 20 --analyze-minutes 20

Steps (each resumable; rerun to continue where a time budget stopped):
  1. Front door: SEC company lists -> exactly one CIK, or stop and show the
     candidates (sec_company_lookup). Never guesses.
  2. Inventory: download the issuer's full SEC submissions history (recent +
     every older shard) and register every filing (sec_submissions_bootstrap).
  3. Fetch: archive every document of every filing, highest-yield forms first
     (annual/current reports, merger filings), insider/ownership forms last
     (sec_corpus_fetch.fetch_accession). Nothing is excluded; order only.
  4. Analyze: semantic extractor over every archived text document, cached per
     document hash + extractor revision (run_sec_semantic_corpus).
  5. Reconcile: mentions -> one record per transaction, conflicts kept
     (reconcile_sec_semantic_transactions).
  6. Enrich: look each acquired company up in the local GLEIF index as an
     exploratory LEI lead (never an identity verification).
  7. Write report JSON + the data files for the report page.

Everything stays REVIEW-only; no output authorizes ASM scope.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from providers.edgar_resolver import identity_key  # noqa: E402
from sec_company_lookup import SecCompanyIndex  # noqa: E402

# Ordering only: every form is fetched eventually. Tier 1 is where completed
# acquisitions are reported (measured: Constellation F-7 = 100% of STRONG).
TIER1 = {
    "8-K", "8-K/A", "8-K12B", "10-K", "10-K/A", "10-K405", "10-KT", "10-Q", "10-Q/A",
    "20-F", "20-F/A", "40-F", "40-F/A", "6-K", "6-K/A", "F-7", "F-7 POS", "F-10", "F-10/A",
    "S-4", "S-4/A", "F-4", "F-4/A", "S-1", "S-1/A", "F-1", "F-1/A", "10-12B", "10-12B/A", "10-12G", "425", "DEFM14A", "PREM14A", "DEFA14A", "DEFM14C",
    "SC TO-T", "SC TO-T/A", "SC 14D9", "SC 14D9/A", "SC TO-C",
}
TIER3 = {
    "3", "3/A", "4", "4/A", "5", "5/A", "144", "144/A", "13F-HR", "13F-HR/A", "13F-NT",
    "SC 13G", "SC 13G/A", "SCHEDULE 13G", "SCHEDULE 13G/A", "D", "D/A", "S-8", "S-8 POS",
    "11-K", "11-K/A", "FWP", "424B2", "424B3", "424B5", "CERT", "UPLOAD", "CORRESP",
}


def form_tier(form: str) -> int:
    f = (form or "").upper()
    return 1 if f in TIER1 else 3 if f in TIER3 else 2


def log(msg: str):
    print(f"[helix-ma {datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


# ---------------------------------------------------------------- 2. inventory
def _get(url: str, ua: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept-Encoding": "identity"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def refresh_inventory(db: str, cik: str, ua: str, archive_dir: str) -> dict:
    from sec_submissions_bootstrap import import_submissions
    sub_dir = Path("data/raw/sec_submissions") / cik
    sub_dir.mkdir(parents=True, exist_ok=True)
    main_path = sub_dir / f"CIK{cik}.json"
    main_path.write_bytes(_get(f"https://data.sec.gov/submissions/CIK{cik}.json", ua))
    main = json.loads(main_path.read_text())
    for shard in main.get("filings", {}).get("files", []):
        p = sub_dir / shard["name"]
        if not p.exists():
            time.sleep(0.15)
            p.write_bytes(_get(f"https://data.sec.gov/submissions/{shard['name']}", ua))
    result = import_submissions(db, cik, str(main_path), str(sub_dir), archive_dir)
    return {"sec_name": main.get("name"), "tickers": main.get("tickers", []),
            "former_names": [f.get("name") for f in main.get("formerNames", [])],
            "import": result}


# -------------------------------------------------------------------- 3. fetch
def fetch_prioritized(db: str, cik: str, ua: str, archive_dir: str, minutes: float, delay: float, *, fast_fetch: bool = False) -> dict:
    from sec_corpus_fetch import SecFetcher, fetch_accession
    from sec_corpus_issuer import fetch_resolved, inventory
    rows = inventory(db, cik)
    todo = [r for r in rows if not fetch_resolved(r, include_deferred=fast_fetch)]
    # Highest-yield tier first; newest first within a tier.
    tiers: dict[int, list] = {}
    for r in todo:
        tiers.setdefault(form_tier(r["form"]), []).append(r)
    ordered = [r for t in sorted(tiers) for r in sorted(tiers[t], key=lambda r: r["filing_date"] or "", reverse=True)]
    fetcher = SecFetcher(ua, delay=delay)
    deadline = time.monotonic() + minutes * 60
    done = errors = 0
    for r in ordered:
        if time.monotonic() > deadline:
            break
        try:
            fetch_accession(db, cik, r["accession"], archive_dir, fetcher, retry_failed=False,
                            defer_non_text=fast_fetch)
            done += 1
        except Exception as exc:  # recorded by fetch_accession where possible
            errors += 1
            log(f"fetch error {r['accession']} ({r['form']}): {type(exc).__name__}: {exc}")
        if done and done % 25 == 0:
            log(f"fetched {done}/{len(ordered)} pending filings")
    after = inventory(db, cik)
    pending = [r for r in after if not fetch_resolved(r, include_deferred=fast_fetch)]
    by_tier = {f"tier{t}_pending": sum(1 for r in pending if form_tier(r["form"]) == t) for t in (1, 2, 3)}
    return {"filings": len(after), "fetched_this_run": done, "errors": errors,
            "fetch_mode": "FAST_DEFER_NON_TEXT" if fast_fetch else "COMPLETE_ARCHIVE",
            "deferred_documents": sum(r["document_states"].get("DEFERRED_NON_TEXT", 0) for r in after),
            "pending_filings": len(pending), **by_tier}


# ------------------------------------------------------------------- 6. enrich
_GLEIF_SUFFIX = {"inc", "corp", "corporation", "co", "ltd", "limited", "llc", "plc", "sa", "ag",
                 "gmbh", "bv", "nv", "ab", "oy", "as", "spa", "srl", "holdings", "the"}


def gleif_leads(target: str, lei_db: str, limit: int = 5) -> dict:
    """Exploratory LEI leads for an acquired company. Exact legal-name first,
    then same distinctive name with any legal form. Never a verification."""
    if not Path(lei_db).is_file():
        return {"status": "GLEIF_INDEX_MISSING", "candidates": []}
    con = sqlite3.connect(lei_db)
    con.row_factory = sqlite3.Row
    cols = "lei, legal_name, legal_jurisdiction, entity_status, legal_address_country"
    exact = con.execute(f"SELECT {cols} FROM lei_entities WHERE legal_name_normalized=? "
                        "ORDER BY entity_status!='ACTIVE' LIMIT ?", (target.casefold().strip(), limit + 1)).fetchall()
    rule = "exact_legal_name"
    rows = exact
    if not rows:
        # Single letters are split abbreviations ("S.A." -> "s a"), not name words.
        words = [w for w in identity_key(target).split() if w not in _GLEIF_SUFFIX and len(w) > 1]
        core = " ".join(words)
        if len(core) >= 4:
            rule = "same_core_name_any_legal_form"
            # Index range scan on the lowercase column: 'core' or 'core <anything>'.
            rows = con.execute(
                f"SELECT {cols} FROM lei_entities WHERE legal_name_normalized=? OR "
                "(legal_name_normalized>=? AND legal_name_normalized<?) "
                "ORDER BY entity_status!='ACTIVE', length(legal_name) LIMIT ?",
                (core, core + " ", core + "!", limit + 1)).fetchall()
    con.close()
    cands = [dict(r) for r in rows[:limit]]
    status = "NO_LEAD" if not cands else ("SINGLE_LEAD" if len(rows) == 1 else "MULTIPLE_LEADS")
    return {"status": status, "rule": rule if cands else None, "candidates": cands,
            "more_available": len(rows) > limit,
            "note": "Exploratory lead only; a name match never proves the acquired entity's identity."}


def split_self_references(transactions: list, issuer_names: list) -> tuple[list, list]:
    """A 'target' that is the issuer itself (current or former name, e.g.
    'CrowdStrike Holdings acquired all shares of CrowdStrike, Inc.') is a
    reorganization or a misattributed name, not an acquisition. Kept in the
    report as self_references for review, not listed as deals."""
    from reconcile_sec_semantic_transactions import name_tokens
    own = [name_tokens(n) for n in issuer_names if n]
    own = [t for t in own if t]
    keep, selfs = [], []
    for t in transactions:
        toks = name_tokens(t["target"])
        (selfs if toks and any(toks <= o for o in own) else keep).append(t)
    return keep, selfs


def _doc_text_reader(db_path: str, cik: str):
    """candidate -> archived document text (html stripped), cached per document."""
    import sqlite3
    from providers.edgar_resolver import _decode_filing_bytes, strip_html
    paths = {(acc, fn): p for acc, fn, p in sqlite3.connect(db_path).execute(
        "select accession, filename, stored_path from corpus_documents where cik=? and stored_path is not null", (cik,))}
    cache: dict = {}

    def read(c):
        key = ((c.get("source") or {}).get("accession"), (c.get("source") or {}).get("filename"))
        if key not in cache:
            p = paths.get(key)
            try:
                raw = Path(p).read_bytes() if p else b""
                txt = _decode_filing_bytes(raw)
                cache[key] = strip_html(txt) if key[1] and key[1].lower().endswith((".htm", ".html")) else txt
            except OSError:
                cache[key] = None
        return cache[key]
    return read


def _semantic_text(path: str, filename: str, digest: str | None) -> str | None:
    """Document text exactly as run_sec_semantic_pilot.analyze normalizes it,
    so candidate offsets line up. None if the bytes fail their SHA-256."""
    import hashlib
    from providers.edgar_resolver import _decode_filing_bytes, strip_html
    raw = Path(path).read_bytes()
    if digest and hashlib.sha256(raw).hexdigest() != digest:
        return None
    low = filename.lower()
    if low.endswith((".htm", ".html", ".xhtml")):
        return strip_html(_decode_filing_bytes(raw), unwrap_source_lines=True)
    if low.endswith((".txt", ".xml")):
        return _decode_filing_bytes(raw)
    return None


def link_closings(db_path: str, cik: str, candidates: list, model: str) -> dict:
    import sqlite3
    import spacy
    from parsers.sec_transaction_context_v4 import as_completion_candidate, link_completions
    by_doc: dict = {}
    for c in candidates:
        if c.get("signal_tier") == "ANNOUNCED" and c.get("source"):
            by_doc.setdefault((c["source"]["accession"], c["source"]["filename"]), []).append(c)
    rows = {(acc, fn): (p, h) for acc, fn, p, h in sqlite3.connect(db_path).execute(
        "select accession, filename, stored_path, sha256 from corpus_documents where cik=? and stored_path is not null", (cik,))}
    nlp = spacy.load(model)
    observations, added, skipped = [], 0, 0
    for key, cs in by_doc.items():
        p, h = rows.get(key, (None, None))
        text = _semantic_text(p, key[1], h) if p else None
        if text is None:
            skipped += 1
            continue
        for obs in link_completions(text, cs, nlp):
            observations.append(obs)
            m = as_completion_candidate(obs)
            if m is not None:
                candidates.append(m)
                added += 1
    by_status: dict = {}
    for o in observations:
        by_status[o["status"]] = by_status.get(o["status"], 0) + 1
    return {"_pending_all": [o for o in observations if o["status"] == "PENDING"],
            "documents": len(by_doc), "documents_unreadable": skipped, "observations": len(observations),
            "by_status": by_status, "completion_mentions_added": added,
            "pending": [{k: o[k] for k in ("target_surface", "agreement_date", "expected_timing", "modality")}
                        | {"filing_date": (o.get("source") or {}).get("filing_date")}
                        for o in observations if o["status"] == "PENDING"][:50]}


def inherited_lineage(candidates: list) -> list:
    """Deals of companies the registrant later absorbed (their own filings or
    statements re-filed by the registrant). Lineage leads for review, never the
    registrant's own transactions."""
    from reconcile_sec_semantic_transactions import name_tokens
    groups: dict = {}
    for c in candidates:
        if not set(c.get("review_filters", [])) & {"tender_subject", "acquiree_financials"}:
            continue
        if c.get("original_signal_tier") != "STRONG" or not name_tokens(c.get("primary_target")):
            continue
        key = frozenset(name_tokens(c["primary_target"]))
        g = next((v for k, v in groups.items() if k <= key or key <= k), None)
        if g is None:
            g = groups[key] = {"target": c["primary_target"], "via": c.get("inherited_via"), "dates": set(), "mentions": 0,
                               "evidence": c["evidence"][:400], "source": c.get("source")}
        if len(c["primary_target"]) > len(g["target"]):
            g["target"] = c["primary_target"]
        g["via"] = g["via"] or c.get("inherited_via")
        if c.get("reported_date"):
            g["dates"].add(c["reported_date"])
        g["mentions"] += 1
    return [dict(v, dates=sorted(v["dates"])) for v in groups.values()]


# --------------------------------------------------------------------- driver
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("company", help="Company name, ticker or CIK")
    ap.add_argument("--db", default="data/processed/sec_corpus.sqlite")
    ap.add_argument("--archive-dir", default="data/raw/sec_corpus")
    ap.add_argument("--lei-index", default="data/processed/gleif_lei.sqlite")
    ap.add_argument("--out-dir", default="data/eval/helix_ma")
    ap.add_argument("--fetch-minutes", type=float, default=15)
    ap.add_argument("--analyze-minutes", type=float, default=15)
    ap.add_argument("--delay", type=float, default=0.12, help="seconds between SEC requests (SEC limit is 10/s)")
    ap.add_argument("--skip-fetch", action="store_true", help="analyze what is already archived")
    ap.add_argument("--fast-fetch", action="store_true", help="opt-in: inventory but defer non-text and XBRL derivatives; not a complete archive")
    ap.add_argument("--user-agent", default=os.environ.get("SEC_USER_AGENT"))
    ap.add_argument("--model", default="en_core_web_sm")
    a = ap.parse_args()
    if not a.user_agent and not a.skip_fetch:
        sys.exit("Set SEC_USER_AGENT (e.g. 'YourOrg you@example.com') or use --skip-fetch")

    # 1. front door
    look = SecCompanyIndex.load(user_agent=a.user_agent).lookup(a.company)
    if look["status"] != "MATCH":
        print(f"{look['status']}: cannot pick one SEC registrant for {a.company!r}. Rerun with a ticker or CIK:")
        for c in look["candidates"] or look.get("suggestions", []):
            print(f"  CIK {c['cik']}  {c['sec_name']}  {','.join(c['tickers']) or '(no ticker)'}")
        sys.exit(2)
    issuer = look["candidates"][0]
    cik = issuer["cik"]
    log(f"resolved {a.company!r} -> CIK {cik} {issuer['sec_name']} (by {look['rule']})")

    from run_sec_semantic_corpus import run as analyze_corpus
    from reconcile_sec_semantic_transactions import reconcile

    stats = {}
    if not a.skip_fetch:
        log("refreshing SEC submissions inventory")
        stats["inventory"] = refresh_inventory(a.db, cik, a.user_agent, a.archive_dir)
        log(f"fetching documents (budget {a.fetch_minutes:g} min, high-yield forms first)")
        stats["fetch"] = fetch_prioritized(a.db, cik, a.user_agent, a.archive_dir, a.fetch_minutes, a.delay, fast_fetch=a.fast_fetch)
        log(f"fetch: {stats['fetch']}")
    else:
        # Not fetching this run: still report what was never downloaded, so a
        # report is never labelled complete while filings are missing.
        from sec_corpus_issuer import fetch_resolved, inventory
        rows = inventory(a.db, cik)
        pend = [r for r in rows if not fetch_resolved(r, include_deferred=a.fast_fetch)]
        stats["fetch"] = {"filings": len(rows), "fetched_this_run": 0, "pending_filings": len(pend),
                          "fetch_mode": "FAST_DEFER_NON_TEXT" if a.fast_fetch else "COMPLETE_ARCHIVE",
                          "deferred_documents": sum(r["document_states"].get("DEFERRED_NON_TEXT", 0) for r in rows),
                          **{f"tier{t}_pending": sum(1 for r in pend if form_tier(r["form"]) == t) for t in (1, 2, 3)}}
    log(f"analyzing documents (budget {a.analyze_minutes:g} min for new documents)")
    corpus = analyze_corpus(a.db, cik, a.model, max_seconds=a.analyze_minutes * 60)
    log(f"analysis: {corpus['summary']}")
    # Closings stated a sentence or two after the agreement ('On May 20, 2020
    # ... agreement to purchase Topicus B.V. ... On January 5, 2021, the
    # transaction closed.'): COMPLETED links become dated STRONG mentions.
    stats["closing_links"] = link_closings(a.db, cik, corpus["candidates"], a.model)
    log(f"closing links: {stats['closing_links']['by_status']}")
    issuer_names = [issuer["sec_name"], *issuer["other_edgar_names"],
                    *stats.get("inventory", {}).get("former_names", []), *issuer.get("tickers", [])]
    # Exhibit 21 subsidiaries: the registrant's own group, used to tell a
    # subsidiary buyer ('Sterling Jewelers Inc. acquired ...') from an
    # outside one ('Anglo American plc agreed to acquire ...').
    from sec_exhibit21 import extract as extract_ex21
    ex21 = extract_ex21(a.db, [cik])
    group_names = sorted({e["name"] for f in ex21["exhibit21_filings"] for e in f["entities"]})
    from ma_candidate_filters import apply_filters
    stats["review_filters"] = apply_filters(corpus["candidates"], issuer_names + group_names,
                                            doc_text=_doc_text_reader(a.db, cik), issuer_names=issuer_names)
    log(f"review filters: {stats['review_filters']}")
    lineage = inherited_lineage(corpus["candidates"])
    pending_links = stats["closing_links"].pop("_pending_all", [])
    from sec_divestiture_leads import scan_issuer as scan_divestitures
    divest = scan_divestitures(a.db, cik, _doc_text_reader(a.db, cik))
    log(f"divestiture leads: {len(divest['divestiture_leads'])}")
    tx = reconcile(corpus)
    tx["transactions"], self_refs = split_self_references(tx["transactions"], issuer_names)
    # Acquisitions named only in lists ('our acquisitions of A, B and C'):
    # confirm existing records, add LISTED review records for the rest.
    from sec_acquisition_lists import scan_issuer as scan_lists, attach as attach_lists
    listed = attach_lists(tx["transactions"], scan_lists(a.db, cik, _doc_text_reader(a.db, cik)),
                          issuer_names)
    tx["transactions"].extend(listed["listed_only"])
    stats["acquisition_lists"] = {"confirmed_mentions": listed["confirmed_mentions"],
                                  "listed_only_records": len(listed["listed_only"])}
    log(f"acquisition lists: {stats['acquisition_lists']}")
    from reconcile_sec_semantic_transactions import name_tokens
    for t in tx["transactions"]:
        if t["status"] == "ANNOUNCED":
            tt = name_tokens(t["target"])
            exp = sorted((p for p in pending_links if tt and name_tokens(p["target_surface"]) and
                          (name_tokens(p["target_surface"]) <= tt or tt <= name_tokens(p["target_surface"]))),
                         key=lambda p: (p.get("source") or {}).get("filing_date") or "")
            if exp:
                t["expected_closing"] = {"timing": exp[-1]["expected_timing"], "wording": exp[-1]["modality"],
                                         "stated_in": (exp[-1].get("source") or {}).get("filing_date"),
                                         "evidence": exp[-1]["closing_evidence"][:400]}
    for t in tx["transactions"]:
        t["gleif"] = gleif_leads(t["target"], a.lei_index)

    out = Path(a.out_dir) / cik
    out.mkdir(parents=True, exist_ok=True)
    report = {
        "schema": "HELIX_MA_REPORT_V1",
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "query": a.company,
        "issuer": {"cik": cik, "sec_name": issuer["sec_name"], "tickers": issuer["tickers"],
                   "former_names": issuer["other_edgar_names"], "resolved_by": look["rule"]},
        "run": stats,
        "completeness_definition": "Archived SEC filing/document processing coverage only; does not measure whether all M&A transactions were discovered or verified.",
        "complete": (corpus["summary"]["dispositions"].get("PENDING_ANALYSIS", 0) == 0
                     and stats.get("fetch", {}).get("pending_filings", 0) == 0
                     and stats.get("fetch", {}).get("deferred_documents", 0) == 0),
        # Deal-bearing forms (tier 1-2) all fetched and analyzed; only low-yield
        # forms (insider Form 4s, 13F, S-8 ...) may remain.
        "complete_for_deal_forms": (corpus["summary"]["dispositions"].get("PENDING_ANALYSIS", 0) == 0
                                    and stats.get("fetch", {}).get("tier1_pending", 0) == 0
                                    and stats.get("fetch", {}).get("tier2_pending", 0) == 0
                                    and stats.get("fetch", {}).get("deferred_documents", 0) == 0),
        **{k: tx[k] for k in ("merge_rule", "transactions", "unresolved_mentions", "non_strong_counts", "warning")},
        "self_references": self_refs,
        "inherited_lineage": lineage,
        "divestiture_leads": divest["divestiture_leads"],
        "exhibit21": {"filings": [{k: f[k] for k in ("filing_date", "form", "accession", "filename", "source_url", "disposition")} | {"entity_count": len(f["entities"])} for f in ex21["exhibit21_filings"]],
                      "latest_entities": next((f["entities"] for f in reversed(ex21["exhibit21_filings"]) if f["entities"]), []),
                      "note": "Significant subsidiaries as disclosed at one fiscal year end; disclosure evidence, not proof of current ownership."},
        "corpus_summary": corpus["summary"],
        "form_yield": corpus["form_yield"],
        "documents": corpus["documents"],
    }
    (out / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    from build_ma_report_data import build
    build(report, out / "report_data")

    print()
    state = ("CORPUS COMPLETE (not acquisition recall)" if report["complete"] else
             f"CORPUS COMPLETE for deal-bearing forms ({stats['fetch']['tier3_pending']} low-yield filings, e.g. Form 4, not fetched; recall unverified)"
             if report["complete_for_deal_forms"] else "PARTIAL: rerun to continue")
    print(f"{issuer['sec_name']} (CIK {cik})  —  {state}")
    s = corpus["summary"]
    print(f"  documents {s['documents']} | {s['dispositions']}")
    print(f"  mentions: {s['candidate_tiers']}  ->  {len(tx['transactions'])} transactions")
    for t in tx["transactions"]:
        g = t["gleif"]
        lead = f"  LEI lead: {g['candidates'][0]['lei']}" if g["status"] == "SINGLE_LEAD" else f"  ({g['status'].lower().replace('_', ' ')})"
        flag = "  [date conflict]" if t["conflicts"] else ""
        st = "" if t.get("status", "COMPLETED") == "COMPLETED" else "  [announced only]"
        print(f"  {t['transaction_date'] or '?':10}  {t['target'][:55]:55} {t['ownership_percentage'] or '':>7}{lead}{flag}{st}")
    print(f"  report: {out / 'report.json'}")


if __name__ == "__main__":
    main()
