#!/usr/bin/env python3
"""Read-only research run: existing semantic candidates plus paragraph context."""
from __future__ import annotations
import argparse
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from run_sec_semantic_pilot import analyze
from parsers.sec_transaction_context_v1 import context_observations, VERSION
from providers.edgar_resolver import _decode_filing_bytes, strip_html


def run(db_path, cik, accession, filename, model="en_core_web_sm"):
    import spacy
    nlp = spacy.load(model)
    # Reuse the existing SHA-verified semantic pass and its exact source offsets.
    baseline = analyze(db_path, cik, accession, filename, model=model, nlp=nlp)
    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            "SELECT sha256, stored_path FROM corpus_documents "
            "WHERE cik=? AND accession=? AND filename=?",
            (cik, accession, filename),
        ).fetchone()
    if not row or not row[0] or not row[1]:
        raise ValueError("Archived source unavailable")
    digest, path = row
    raw = Path(path).read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("Archived source failed SHA-256")
    lower = filename.casefold()
    if lower.endswith((".htm", ".html", ".xhtml")):
        text = strip_html(_decode_filing_bytes(raw), unwrap_source_lines=True)
    elif lower.endswith((".txt", ".xml")):
        text = _decode_filing_bytes(raw)
    else:
        raise ValueError("Unsupported document type")
    if len(text) != baseline["analysis"]["document_characters"]:
        raise ValueError("Semantic candidate offsets do not match normalized source")
    context = context_observations(text, candidates=baseline["candidates"], nlp=nlp)
    return {
        "version": VERSION,
        "source": baseline["source"],
        "analysis": {
            "semantic_candidate_count": len(baseline["candidates"]),
            "context_observation_count": len(context),
            "source_sha256_verified": True,
            "ledger_unchanged": True,
        },
        "context_observations": context,
        "warnings": [
            "Research observations only; not independently confirmed acquisitions.",
            "Parties and dates may require additional source context.",
            "No identity, ownership, or ASM scope authorization.",
        ],
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", default="data/processed/sec_corpus.sqlite")
    p.add_argument("--cik", default="0001113678")
    p.add_argument("--accession", default="0001193125-23-205060")
    p.add_argument("--filename", required=True)
    p.add_argument("--out", required=True)
    args = p.parse_args()
    result = run(args.db, args.cik, args.accession, args.filename)
    dst = Path(args.out)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({"output": str(dst), "analysis": result["analysis"],
                      "observations": result["context_observations"]}, indent=2,
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
