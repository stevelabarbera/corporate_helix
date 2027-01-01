#!/usr/bin/env python3
"""Turn a helix_ma report into the data files the report page reads.

Writes {rows, meta} JSON files: issuer, summary, transactions, mentions,
coverage, form_yield. Company-agnostic: every company-specific word on the
page comes from these files, not from the page.
"""
from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

MEANING = {
    "ANALYZED": "Read in full by the extractor",
    "CONTAINER_DUPLICATE": "Full-submission bundle; its parts were read individually",
    "UNSUPPORTED_TYPE": "Image or PDF, no text to read",
    "DEFERRED_NON_TEXT": "Image, archive or index page: inventoried with its reason, not downloaded",
    "NOT_ARCHIVED": "Listed by EDGAR but not downloaded (404, error or not yet fetched); recorded, not hidden",
    "PENDING_ANALYSIS": "Downloaded, not yet analyzed (time budget); next run continues",
    "ERROR": "Extractor failed on this document; recorded with its error",
}


def display_clause(evidence: str, date: str | None, target: str | None, limit: int = 420) -> str:
    """Short exact excerpt for display: from the reported date (or target) to
    the end of that sentence. The full sentence stays in the mentions file."""
    if len(evidence) <= limit:
        return evidence
    anchor = evidence.find(date) if date and date in evidence else -1
    if anchor < 0 and target:
        anchor = evidence.lower().find(target.split()[0].lower())
    if anchor < 0:
        return evidence[:limit].rstrip() + " …"
    start = max(evidence.rfind(". ", 0, anchor) + 2, anchor - 12, 0)
    end = evidence.find(". ", anchor)
    end = len(evidence) if end < 0 else end + 1
    clip = evidence[start:min(end, start + limit)].strip()
    return ("… " if start > 0 else "") + clip + (" …" if end > start + limit or end < len(evidence) else "")


def best_evidence(t: dict) -> dict:
    """The mention a reader should see first: one whose sentence names the
    target and states the date, shortest first (tables merged into one
    'sentence' are long). Falls back to the earliest mention."""
    pool = t["mentions"] or t.get("announcement_mentions") or t.get("list_mentions") or [{}]
    words = [w for w in (t["target"] or "").split()[:2] if len(w) > 2]

    def score(m):
        ev = m.get("evidence") or ""
        names = all(w.lower() in ev.lower() for w in words) if words else False
        dated = bool(m.get("reported_date")) and m["reported_date"] in ev
        return (not names, not dated, len(ev) > 600, len(ev))
    return min(pool, key=score)


def build(report: dict, out_dir: Path) -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    meta = [
        {"label": "build_ma_report_data.py", "value": Path(__file__).read_text(), "type": "code", "lang": "python"},
        {"label": "Issuer", "value": f"{report['issuer']['sec_name']}, SEC CIK {report['issuer']['cik']}"},
        {"label": "Generated", "value": report["generated_at"]},
        {"label": "Merge rule", "value": report["merge_rule"]},
    ]
    tx, mentions = [], []
    for i, t in enumerate(report["transactions"], 1):
        first = best_evidence(t)
        g = t.get("gleif") or {}
        lead = g.get("candidates", [{}])[0] if g.get("status") == "SINGLE_LEAD" else {}
        tx.append({
            "id": f"T{i}", "transaction_date": t["transaction_date"], "target": t["target"],
            "deal_status": (t.get("status") or "COMPLETED").capitalize(),
            "date_precision": t.get("date_precision"),
            "announcements": len(t.get("announcement_mentions", [])),
            "also_written_as": "; ".join(t["name_variants"]) or None,
            "stake": t["ownership_percentage"], "mentions": t["mention_count"], "filings": len(t["filings"]),
            "first_disclosed": t["first_disclosed"],
            "conflict": "; ".join(f"{c['field'].replace('_', ' ')}: {' vs '.join(c['values'])}"
                                  for c in t["conflicts"]) or None,
            "source_form": first.get("form"), "source_filing_date": first.get("filing_date"),
            "source_url": first.get("document_url"),
            "evidence": display_clause(first.get("evidence") or "", first.get("reported_date"), t["target"]),
            "lei_lead": lead.get("lei"), "lei_lead_name": lead.get("legal_name"),
            "lei_lead_country": lead.get("legal_address_country"),
            "lei_status": (g.get("status") or "NOT_CHECKED").replace("_", " ").capitalize(),
            "status": "Review",
        })
        for j, m in enumerate(t["mentions"], 1):
            mentions.append({"mention_id": f"T{i}-{j}", "transaction": t["target"],
                             "as_written": m["target_as_written"], "reported_date": m["reported_date"],
                             "stake": m["ownership_percentage"], "form": m["form"],
                             "filing_date": m["filing_date"], "document": m["filename"],
                             "accession": m["accession"], "url": m["document_url"],
                             "evidence": m["evidence"], "sha256": m["sha256"]})
    docs = report["documents"]
    cnt = collections.Counter(d["disposition"] for d in docs)
    coverage = [{"disposition": k.replace("_", " ").capitalize(), "documents": cnt[k], "meaning": MEANING.get(k, "")}
                for k in MEANING if cnt.get(k)]
    s = report["corpus_summary"]
    tiers = s.get("candidate_tiers", {})
    strong_forms = [r["form"] for r in report["form_yield"] if r["strong"]]
    summary = [{
        "issuer": report["issuer"]["sec_name"], "cik": report["issuer"]["cik"],
        "tickers": ", ".join(report["issuer"]["tickers"]) or None,
        "filings": len({d["accession"] for d in docs}), "documents": len(docs),
        "analyzed": cnt.get("ANALYZED", 0), "strong_mentions": tiers.get("STRONG", 0),
        "announced_mentions": tiers.get("ANNOUNCED", 0),
        "conditional": tiers.get("CONDITIONAL", 0), "weak": tiers.get("WEAK", 0),
        "transactions": len(tx), "conflicts": sum(1 for t in tx if t["conflict"]),
        "lei_leads": sum(1 for t in tx if t["lei_lead"]),
        "strong_forms": ", ".join(strong_forms) or None,
        "complete": "Complete" if report.get("complete") else "Partial (run continues)",
        "generated_at": report["generated_at"],
    }]
    yield_rows = [{k: r.get(k, 0) for k in ("form", "filings", "documents", "analyzed", "strong", "announced", "conditional", "weak")}
                  for r in report["form_yield"]]
    files = {"summary": summary, "transactions": tx, "mentions": mentions,
             "coverage": coverage, "form_yield": yield_rows}
    for name, rows in files.items():
        (out_dir / f"{name}.json").write_text(json.dumps({"rows": rows, "meta": meta}, ensure_ascii=False))
    return {k: len(v) for k, v in files.items()}


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: build_ma_report_data.py REPORT.json OUT_DIR")
    print(build(json.loads(Path(sys.argv[1]).read_text()), Path(sys.argv[2])))
