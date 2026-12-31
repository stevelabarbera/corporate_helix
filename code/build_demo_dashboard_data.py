"""Build the multi-company demo dashboard's data files from helix_ma reports.

One JSON file per section, rows for every demo company, keyed by `company`:
companies, deals, subsidiaries, ex21_history, divestitures, lineage, bench.
Each file is {rows, meta}; meta carries this script's own text so the numbers
can be rebuilt (python3 code/build_demo_dashboard_data.py).

Inputs: data/eval/helix_ma/<cik>/report.json (run helix_ma.py first),
data/eval_gold/*.json and data/eval/bench/*_subs.json for the benchmark panel.
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from build_ma_report_data import best_evidence, display_clause  # noqa: E402
from score_ma_against_gold import score  # noqa: E402

ROOT = HERE.parent
REPORTS = ROOT / "data/eval/helix_ma"
OUT = ROOT / "data/eval/demo_dashboard"

# company key -> (display name, ticker, [CIKs]); Oracle Systems (pre-2006) folds into Oracle.
COMPANIES = {
    "ORCL": ("Oracle", "ORCL", ["0001341439", "0000777676"]),
    "SIG": ("Signet Jewelers", "SIG", ["0000832988"]),
    "YUM": ("Yum! Brands", "YUM", ["0001041061"]),
    "HLT": ("Hilton", "HLT", ["0001585689"]),
    "CRWD": ("CrowdStrike", "CRWD", ["0001535527"]),
    "TENB": ("Tenable", "TENB", ["0001660280"]),
    "CSU": ("Constellation Software", "CNSWF", ["0001113678"]),
}
GOLD_MA = {"ORCL": "bench_oracle.json", "SIG": "bench_signet.json", "YUM": "bench_yum.json",
           "CRWD": "crowdstrike.json", "TENB": "tenable.json"}
GOLD_SUBS = {"ORCL": "oracle", "SIG": "signet", "YUM": "yum", "HLT": "hilton"}
_LIST_TITLE = {"exhibit21_user_copy": "Exhibit 21 list", "exhibit21_older_user_copy": "Older Exhibit 21 list",
               "exhibit21_newer_user_copy": "Newer Exhibit 21 list"}


def _clause(evidence, date, target):
    """display_clause, without a leading or trailing broken word."""
    c = display_clause(evidence, date, target).strip()
    c = re.sub(r"^(?:… )?[^\s…]*[a-z]\s", lambda m: "… " if m.group(0)[0:1] != c[:1] or not c[:1].isupper() else m.group(0), c, count=1) if c and not c[:1].isupper() and not c.startswith("…") else c
    return c


def _fold_registrants(lists):
    """One company filing under two CIKs (Oracle, Oracle Systems) reports some deals
    in both. Same name (word subset) and dates within 120 days, or the same
    undated name: keep one record, with the other's mentions and filings added."""
    from reconcile_sec_semantic_transactions import name_tokens, parse_date
    out = list(lists[0])
    for extra in lists[1:]:
        for t in extra:
            tt, td = name_tokens(t["target"]), parse_date((t.get("transaction_date") or "").replace("FY", "") or None)
            host = None
            for h in out:
                ht = name_tokens(h["target"])
                if not (tt and ht and (tt <= ht or ht <= tt)):
                    continue
                hd = parse_date((h.get("transaction_date") or "").replace("FY", "") or None)
                if (td is None and hd is None) or (td and hd and abs((td.date - hd.date).days) <= 120):
                    host = h
                    break
            if host is None:
                out.append(t)
                continue
            if host["status"] != "COMPLETED" and t["status"] == "COMPLETED":
                host.update(status="COMPLETED", transaction_date=t["transaction_date"], date_precision=t.get("date_precision"))
            host["mentions"] = host["mentions"] + t["mentions"]
            host["mention_count"] = host.get("mention_count", 0) + t.get("mention_count", 0)
            host["filings"] = host.get("filings", []) + t.get("filings", [])
    return out


def _year(d):
    m = re.match(r"(?:FY)?(\d{4})", d or "")
    return int(m.group(1)) if m else None


def _sentence(text: str | None, limit: int = 420) -> str:
    t = " ".join((text or "").split())
    return t if len(t) <= limit else t[: limit - 1].rsplit(" ", 1)[0] + " …"


def build() -> dict:
    out = {k: [] for k in ("companies", "deals", "subsidiaries", "ex21_history", "divestitures", "lineage", "bench")}
    for key, (name, ticker, ciks) in COMPANIES.items():
        reps = [json.loads((REPORTS / c / "report.json").read_text()) for c in ciks if (REPORTS / c / "report.json").exists()]
        if not reps:
            continue
        tx = _fold_registrants([r["transactions"] for r in reps])
        status = lambda s: sum(1 for t in tx if t["status"] == s)
        fetch = [r["run"].get("fetch", {}) for r in reps]
        ex = reps[0]["exhibit21"]
        latest = next((f for f in reversed(ex["filings"]) if f["entity_count"]), None)
        lin = [l for r in reps for l in r["inherited_lineage"]]
        div = [d for r in reps for d in r["divestiture_leads"]]
        out["companies"].append({
            "company": key, "name": name, "ticker": ticker,
            "sec_name": reps[0]["issuer"]["sec_name"], "ciks": ", ".join(c.lstrip("0") for c in ciks),
            "filings": sum(f.get("filings", 0) for f in fetch),
            "documents_read": sum(r["corpus_summary"]["dispositions"].get("ANALYZED", 0) for r in reps),
            "deals_completed": status("COMPLETED"), "deals_announced": status("ANNOUNCED"), "deals_listed": status("LISTED"),
            "deals_total": len(tx),
            "earliest_deal_year": min((y for y in (_year(t.get("transaction_date")) for t in tx) if y), default=None),
            "subsidiaries": len(ex["latest_entities"]), "subsidiaries_as_of": latest["filing_date"] if latest else None,
            "ex21_filings": sum(1 for f in ex["filings"] if f["entity_count"]),
            "divestitures": len(div), "lineage": len(lin),
            "pending_closings": sum(1 for t in tx if t.get("expected_closing")),
            "deal_forms_complete": all(r.get("complete_for_deal_forms") for r in reps),
            "low_yield_filings_not_fetched": sum(f.get("tier3_pending", 0) for f in fetch),
        })
        def _sort_key(t):
            d = t.get("transaction_date") or ""
            if d.startswith("FY"):
                d = d[2:] + "-06-30"                       # fiscal-year-only: mid-year
            return d or t.get("first_disclosed") or ""
        for i, t in enumerate(sorted(tx, key=_sort_key, reverse=True)):
            ev = best_evidence(t) if (t["mentions"] or t.get("announcement_mentions") or t.get("list_mentions")) else {}
            linked = any(m.get("derived_from") == "linked_closing" for m in t["mentions"])
            exp = t.get("expected_closing") or {}
            lei = next(iter(t.get("gleif") or []), None)
            out["deals"].append({
                "id": f"{key}-{i:04d}", "company": key, "target": t["target"],
                "date": t.get("transaction_date"), "year": _year(t.get("transaction_date")) or _year(t.get("first_disclosed")),
                "status": t["status"].title(), "date_precision": t.get("date_precision"),
                "stake": t.get("ownership_percentage"),
                "mentions": t["mention_count"] + len(t.get("announcement_mentions", [])) + len(t.get("list_mentions", [])),
                "filings": len(t.get("filings", [])), "first_disclosed": t.get("first_disclosed"),
                "date_conflict": any(c["field"] == "reported_date" for c in t.get("conflicts", [])),
                "closing_linked": linked,
                "expected_closing": exp.get("timing"),
                "source_form": ev.get("form"), "source_filing_date": ev.get("filing_date"), "source_url": ev.get("document_url"),
                "evidence": _clause(ev.get("evidence") or "", ev.get("reported_date"), t["target"]) if ev else "",
                "lei_lead": (lei or {}).get("legal_name") if isinstance(lei, dict) else None,
            })
        if latest:
            for j, e in enumerate(ex["latest_entities"]):
                out["subsidiaries"].append({"id": f"{key}-s{j:04d}", "company": key, "name": e["name"],
                                            "jurisdiction": e.get("jurisdiction"), "as_of": latest["filing_date"],
                                            "source_url": latest["source_url"]})
        for f in ex["filings"]:
            if f["entity_count"]:
                out["ex21_history"].append({"id": f"{key}-{f['accession']}-{f['filename']}", "company": key,
                                            "filing_date": f["filing_date"], "form": f["form"],
                                            "subsidiaries": f["entity_count"], "source_url": f["source_url"]})
        for j, d in enumerate(div):
            m = d["mentions"][0]
            out["divestitures"].append({"id": f"{key}-d{j:03d}", "company": key, "divested": d["divested"],
                                        "kind": ", ".join(k.replace("_", " ") for k in d["kinds"]),
                                        "buyer": "; ".join(d["buyers"]) or None,
                                        "reported_date": d["earliest_reported_date"], "first_disclosed": d["first_disclosed"],
                                        "mentions": d["mention_count"], "source_form": m["form"], "source_url": m["document_url"],
                                        "evidence": _sentence(m["evidence"])})
        for j, l in enumerate(lin):
            src = l.get("source") or {}
            out["lineage"].append({"id": f"{key}-l{j:03d}", "company": key, "via": (l.get("via") or "").title() or None,
                                   "target": l["target"], "dates": ", ".join(l["dates"][:3]), "mentions": l["mentions"],
                                   "source_form": src.get("form"), "source_url": src.get("document_url"),
                                   "evidence": _sentence(l.get("evidence"))})
        # Benchmark against the user's gold lists
        if key in GOLD_MA:
            g = json.loads((ROOT / "data/eval_gold" / GOLD_MA[key]).read_text())
            r = score({"transactions": tx}, g)
            note = {"ORCL": "71 of the 139 never appear in Oracle's SEC filings (small private deals)",
                    "CRWD": "The miss is a name variant: gold 'Seraphic Security', filings 'Seraphic Algorithms Ltd.'"}.get(key)
            out["bench"].append({"id": f"{key}-ma", "company": key, "test": "Acquisitions on your gold list",
                                 "gold": r["gold_events"], "found": r["found"],
                                 "pct": round(100 * r["found"] / r["gold_events"]) if r["gold_events"] else None, "note": note})
        if key in GOLD_SUBS:
            s = json.loads((ROOT / "data/eval/bench" / f"{GOLD_SUBS[key]}_subs.json").read_text())
            for l in s["lists"]:
                found = l.get("union_found") if l.get("union_found") is not None else l.get("found")
                note = "One miss is a paste artifact ('nGate' for 'GoldenGate')" if key == "ORCL" and found < l["gold"] else None
                out["bench"].append({"id": f"{key}-{l['list']}", "company": key, "test": f"Subsidiaries: {_LIST_TITLE.get(l['list'], l['list'])}",
                                     "gold": l["gold"], "found": found,
                                     "pct": round(100 * found / l["gold"]) if l["gold"] else None, "note": note})
    return out


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    data = build()
    code = Path(__file__).read_text()
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for name, rows in data.items():
        meta = [{"label": "build_demo_dashboard_data.py", "value": code, "type": "code", "lang": "python"},
                {"label": "Input", "value": "data/eval/helix_ma/<cik>/report.json (Corporation Helix)"},
                {"label": "Built", "value": stamp}]
        (OUT / f"{name}.json").write_text(json.dumps({"rows": rows, "meta": meta}, ensure_ascii=False))
        print(f"{name:14} {len(rows):5} rows  {(OUT / f'{name}.json').stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
