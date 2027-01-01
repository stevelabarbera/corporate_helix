#!/usr/bin/env python3
"""Read-only side-by-side semantic extraction on frozen Constellation SEC evidence.

This is an experiment, not a production parser replacement or ownership verdict.
Runs the *existing* spaCy dependency pilot on exact archived source documents,
reports all resulting candidates, and records the current batch-ledger disposition.
Keyword matches below are only review-navigation aids, NOT precision/recall scores.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from run_sec_semantic_pilot import analyze

CASES = (
    ("TSS control", "0001193125-23-205060", "d484096dex21.htm", ("total specific solutions", "tss")),
    ("WideOrbit control", "0001193125-23-205060", "d484096dex26.htm", ("wideorbit",)),
    ("Topicus exhibit 2.2", "0001193125-23-205060", "d484096dex22.htm", ("topicus",)),
    ("Topicus exhibit 2.3", "0001193125-23-205060", "d484096dex23.htm", ("topicus",)),
    ("Topicus and Allscripts exhibit 2.7", "0001193125-23-205060", "d484096dex27.htm", ("topicus", "allscripts", "altera")),
    ("HTE minority stake", "0000895345-01-500612", "exhibitc.txt", ("hte",)),
)


def baseline_disposition(db, cik, accession, filename):
    """Ledger comparison only; no claim that prior outcome was correct."""
    with sqlite3.connect(db) as conn:
        try:
            rows = conn.execute(
                "SELECT analysis_key, disposition, analyzed_at "
                "FROM corpus_document_analysis "
                "WHERE cik=? AND accession=? AND filename=? "
                "ORDER BY analyzed_at DESC, analysis_key DESC",
                (cik, accession, filename),
            ).fetchall()
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc):
                return []
            raise
    return [{"analysis_key": k, "disposition": d, "analyzed_at": t}
            for k, d, t in rows]


def candidate_search_text(candidate):
    parts = [
        str(candidate.get("primary_target") or ""),
        str(candidate.get("evidence") or ""),
        str(candidate.get("sentence") or ""),
        str(candidate.get("source_text") or ""),
    ]
    parts.extend(str(v) for v in candidate.get("target_candidates", []))
    return " ".join(parts).casefold()


def evaluate(db_path, cik, cases=CASES, analyzer=analyze):
    documents = []
    for label, accession, filename, terms in cases:
        record = {
            "case": label, "accession": accession, "filename": filename,
            "review_terms": list(terms),
            "baseline_analysis": baseline_disposition(db_path, cik, accession, filename),
        }
        try:
            result = analyzer(db_path, cik, accession, filename)
            candidates = result["candidates"]
            matched = [
                {"candidate_index": i, "candidate": c,
                 "matched_terms": [t for t in terms if t in candidate_search_text(c)]}
                for i, c in enumerate(candidates)
                if any(t in candidate_search_text(c) for t in terms)
            ]
            record.update({
                "status": "ANALYZED",
                "semantic_candidate_count": len(candidates),
                "review_match_count": len(matched),
                "review_matches": matched,
                # Keep every candidate, including those not matching our known labels:
                "all_candidates": candidates,
                "source": result.get("source"),
                "analysis": result.get("analysis"),
            })
        except (ValueError, OSError) as exc:
            record.update({"status": "ERROR", "error": f"{type(exc).__name__}: {exc}"})
        documents.append(record)
    return {
        "experiment": "SEC_SEMANTIC_RECALL_COMPARISON_V1",
        "cik": cik, "documents": documents,
        "limitations": [
            "This is a candidate discovery experiment, not verified M&A recall.",
            "Text-token matches are navigation aids, not verified transactions.",
            "Do not infer current ownership, legal identity, or ASM scope.",
            "Source corpus, existing analysis ledger and parser logic remain unchanged.",
        ],
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default="data/processed/sec_corpus.sqlite")
    ap.add_argument("--cik", default="0001113678")
    ap.add_argument("--out", default="data/eval/sec_corpus/constellation_semantic_recall_comparison.json")
    args = ap.parse_args()
    result = evaluate(args.db, args.cik)
    path = Path(args.out)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({
        "output": str(path), "documents": [
            {"case": r["case"], "status": r["status"],
             "baseline": [x["disposition"] for x in r["baseline_analysis"]],
             "semantic_candidates": r.get("semantic_candidate_count"),
             "review_matches": r.get("review_match_count"),
             "error": r.get("error")}
            for r in result["documents"]],
    }, indent=2))


if __name__ == "__main__":
    main()
