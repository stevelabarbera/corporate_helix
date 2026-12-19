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
    "NOT_ARCHIVED": "Listed by EDGAR but not downloaded (404, error or not yet fetched); recorded, not hidden",
    "PENDING_ANALYSIS": "Downloaded, not yet analyzed (time budget); next run continues",
    "ERROR": "Extractor failed on this document; recorded with its error",
}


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
        first = t["mentions"][0]
        g = t.get("gleif") or {}
        lead = g.get("candidates", [{}])[0] if g.get("status") == "SINGLE_LEAD" else {}
        tx.append({
            "id": f"T{i}", "transaction_date": t["transaction_date"], "target": t["target"],
            "also_written_as": "; ".join(t["name_variants"]) or None,
            "stake": t["ownership_percentage"], "mentions": t["mention_count"], "filings": len(t["filings"]),
            "first_disclosed": t["first_disclosed"],
            "conflict": "; ".join(f"{c['field'].replace('_', ' ')}: {' vs '.join(c['values'])}"
                                  for c in t["conflicts"]) or None,
            "source_form": first["form"], "source_filing_date": first["filing_date"],
            "source_url": first["document_url"], "evidence": first["evidence"],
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
        "conditional": tiers.get("CONDITIONAL", 0), "weak": tiers.get("WEAK", 0),
        "transactions": len(tx), "conflicts": sum(1 for t in tx if t["conflict"]),
        "lei_leads": sum(1 for t in tx if t["lei_lead"]),
        "strong_forms": ", ".join(strong_forms) or None,
        "complete": "Complete" if report.get("complete") else "Partial (run continues)",
        "generated_at": report["generated_at"],
    }]
    yield_rows = [{k: r[k] for k in ("form", "filings", "documents", "analyzed", "strong", "conditional", "weak")}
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
