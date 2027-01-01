#!/usr/bin/env python3
"""Score a helix_ma report against an independent gold list.

A gold event counts as FOUND when some reported transaction's target shares
its distinctive name tokens (subset either way, after the same folding the
reconciler uses). Dates are reported for review, not required to match: gold
dates are often approximate. Extra transactions are listed, not called wrong:
a gold list may be incomplete (Tenable's predates 2024-25 deals).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from reconcile_sec_semantic_transactions import name_tokens  # noqa: E402


def score(report: dict, gold: dict) -> dict:
    tx = report["transactions"]
    found, missed, used = [], [], set()
    for e in gold["events"]:
        g = name_tokens(e["counterparty"])

        def same(n):
            t = name_tokens(n)
            if not (g and t):
                return False
            # 'SecureCircle' vs 'Secure Circle': compare with spaces removed too.
            return g <= t or t <= g or "".join(sorted(g)) == "".join(sorted(t)) or \
                "".join(w for w in n.lower() if w.isalnum()).startswith("".join(sorted(g, key=e["counterparty"].lower().find)))
        hits = [i for i, t in enumerate(tx) if any(same(n) for n in [t["target"], *t["name_variants"]])]
        if hits:
            used.update(hits)
            t = tx[hits[0]]
            found.append({"gold": e["counterparty"], "gold_date": e.get("approx_date"),
                          "helix_target": t["target"], "helix_date": t["transaction_date"],
                          "status": t.get("status", "COMPLETED")})
        else:
            missed.append({"gold": e["counterparty"], "gold_date": e.get("approx_date")})
    extra = [{"target": t["target"], "date": t["transaction_date"], "status": t.get("status", "COMPLETED")}
             for i, t in enumerate(tx) if i not in used]
    n = len(gold["events"])
    return {"company": gold.get("company"), "gold_events": n, "found": len(found),
            "recall": round(len(found) / n, 3) if n else None,
            "found_events": found, "missed_events": missed, "not_in_gold": extra}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", required=True)
    ap.add_argument("--gold", required=True)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    r = score(json.loads(Path(a.report).read_text()), json.loads(Path(a.gold).read_text()))
    if a.json:
        print(json.dumps(r, indent=2)); return
    print(f"{r['company']}: {r['found']}/{r['gold_events']} gold events found (recall {r['recall']})")
    for f in r["found_events"]:
        print(f"  FOUND   {f['gold']:30} gold {f['gold_date'] or '?':10} helix {f['helix_date'] or '?':10} ({f['status'].lower()})")
    for m in r["missed_events"]:
        print(f"  MISSED  {m['gold']:30} gold {m['gold_date'] or '?'}")
    for x in r["not_in_gold"]:
        print(f"  EXTRA   {x['target'][:30]:30} helix {x['date'] or '?':10} ({x['status'].lower()}) — check: real deal missing from gold, or noise?")


if __name__ == "__main__":
    main()
