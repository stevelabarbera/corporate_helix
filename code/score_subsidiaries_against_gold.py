"""Score Exhibit 21 subsidiary extraction against a user gold list.

For each gold list (e.g. an older and a newer Exhibit 21 copy) the scorer finds the
archived EX-21 filing that matches it best, then reports:
  recall    - gold names found in that filing's parsed rows
  precision - parsed rows that are in the gold list (extras are reported, not dropped)
  union     - gold names found in ANY archived EX-21 for the company (history coverage)
Matching uses norm_name (case, punctuation, accents, f/k/a tails ignored).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from sec_exhibit21 import extract, norm_name


def score(gold: dict, extraction: dict) -> dict:
    filings = [f for f in extraction["exhibit21_filings"] if f["entities"]]
    union = {}
    for f in filings:
        for e in f["entities"]:
            union.setdefault(norm_name(e["name"]), (f["filing_date"], e["name"]))
    lists = []
    for gl in gold.get("subsidiaries", []):
        gkeys = {norm_name(e["name"]): e["name"] for e in gl["entities"] if norm_name(e["name"])}
        best = None
        for f in filings:
            fkeys = {norm_name(e["name"]) for e in f["entities"]}
            hit = len(set(gkeys) & fkeys)
            if best is None or hit > best[0]:
                best = (hit, f, fkeys)
        if best is None:
            lists.append({"list": gl["list"], "gold": len(gkeys), "matched_filing": None})
            continue
        hit, f, fkeys = best
        missing = sorted(gkeys[k] for k in set(gkeys) - fkeys)
        extra = sorted(e["name"] for e in f["entities"] if norm_name(e["name"]) not in gkeys)
        lists.append({
            "list": gl["list"], "gold": len(gkeys),
            "matched_filing": {k: f[k] for k in ("filing_date", "form", "accession", "filename", "source_url")},
            "parsed_rows": len(fkeys), "found": hit,
            "recall": round(hit / len(gkeys), 4) if gkeys else None,
            "precision": round(hit / len(fkeys), 4) if fkeys else None,
            "union_found": len(set(gkeys) & set(union)),
            "missing": missing, "extra_in_filing": extra,
        })
    return {"company": gold.get("company"), "ex21_filings_archived": len(extraction["exhibit21_filings"]),
            "ex21_filings_parsed": len(filings),
            "ex21_years": sorted({f["filing_date"][:4] for f in filings}),
            "not_archived": [f["filename"] for f in extraction["exhibit21_filings"] if not f["entities"]],
            "lists": lists}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("gold")
    ap.add_argument("--db", default="data/processed/sec_corpus.sqlite")
    ap.add_argument("--out")
    a = ap.parse_args()
    gold = json.loads(Path(a.gold).read_text())
    res = score(gold, extract(a.db, gold["ciks"]))
    for l in res["lists"]:
        mf = l.get("matched_filing") or {}
        print(f"{res['company']} [{l['list']}] gold={l['gold']} best={mf.get('filing_date')} "
              f"found={l.get('found')} recall={l.get('recall')} precision={l.get('precision')} union={l.get('union_found')}")
    if a.out:
        Path(a.out).write_text(json.dumps(res, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
