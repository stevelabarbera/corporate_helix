#!/usr/bin/env python3
"""Offline, read-only diagnostic for acquisition clauses missed by EDGAR parser.

This does NOT infer M&A transactions or mutate the corpus; it surfaces
literal clauses, target handoff text, and baseline entity-pattern matches.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
from pathlib import Path

from parsers.edgar_ma_extractor import ENT, ENT_LEGALFORM, ENT_LEGALFORM_UNDER_LAWS_OF
from providers.edgar_resolver import _decode_filing_bytes, strip_html
from sec_corpus_manifest import normalize_cik, validate_accession

SUBJECT = r"(?:we|the\s+company|(?:a|our)\s+wholly[- ]owned\s+subsidiary(?:\s+of\s+the\s+company)?)"
STAKE = (r"(?:(?:100\s*%|all)\s*of\s+the\s+"
         r"(?:issued\s+and\s+outstanding\s+)?"
         r"(?:equity\s+interests?|shares|capital\s+stock|stock|membership\s+interests?)\s+of\s+)?")
# Diagnostic-only: these deliberately replicate the existing done_re trigger.
EXISTING_DONE = re.compile(
    rf"\b{SUBJECT}\s+(?:acquired|completed\s+(?:its|our|the)\s+"
    rf"(?:previously\s+announced\s+)?acquisition\s+of)\s+{STAKE}", re.I)
ACQUISITION_VERB = re.compile(r"\b(acquired|acquire|acquisition|purchased|purchase|merged)\b", re.I)
DATE = re.compile(r"\b(?:on\s+)?(?:January|February|March|April|May|June|July|August|"
                  r"September|October|November|December)\s+\d{1,2},?\s+\d{4}\b", re.I)

def diagnostic(text, *, cap=50):
    if cap < 1:
        raise ValueError("cap must be positive")
    results = []
    all_verbs = list(ACQUISITION_VERB.finditer(text))
    for m in all_verbs[:cap]:
        # Keep individual bounded local contexts to avoid misleading
        # matches to names elsewhere in a large subsidiary table.
        before = text[max(0,m.start()-180):m.start()]
        after = text[m.end():min(len(text),m.end()+310)]
        # Match a trigger that ACTUALLY contains this acquisition verb,
        # not merely a different trigger located somewhere in the context.
        context_start = max(0, m.start() - 140)
        context = text[context_start:m.end()+110]
        verb_relative = m.start() - context_start
        trigger = next(
            (candidate for candidate in EXISTING_DONE.finditer(context)
             if candidate.start() <= verb_relative < candidate.end()),
            None,
        )
        # Regex match coordinates above are relative to 'context'; map
        # back to absolute document offsets before slicing the target.
        # The original implementation forgot context_start, so a match
        # at char ~33087 incorrectly sliced text near the table of contents.
        target_start = context_start + trigger.end() if trigger else None
        target_window = text[target_start:target_start+150] if target_start is not None else ""
        patterns = {
            "suffix_entity": bool(ENT.match(target_window)),
            "legal_form_entity": bool(ENT_LEGALFORM.match(target_window)),
            "under_laws_entity": bool(ENT_LEGALFORM_UNDER_LAWS_OF.match(target_window)),
        }
        results.append({
            "verb": m.group(0),
            "verb_start_char": m.start(),
            "before": " ".join(before.split()),
            "after": " ".join(after.split()),
            "existing_acquisition_trigger_nearby": bool(target_window),
            "target_window_after_trigger": " ".join(target_window.split()),
            "entity_pattern_matches_at_target_start": patterns,
            "date_in_context": (DATE.search(before[-95:]) or DATE.search(after[:90])).group(0)
                               if (DATE.search(before[-95:]) or DATE.search(after[:90])) else None,
        })
    return {"total_verb_occurrences": len(all_verbs), "returned": len(results),
            "clauses": results, "note": "Diagnostic signals only. No events or verified ownership."}

def inspect(db_path, cik, accession, filename, *, cap=50):
    cik = normalize_cik(cik)
    accession = validate_accession(accession)
    with sqlite3.connect(db_path) as db:
        row = db.execute("SELECT sha256,stored_path FROM corpus_documents WHERE "
                         "cik=? AND accession=? AND filename=?",
                         (cik,accession,filename)).fetchone()
    if not row or not row[0] or not row[1]:
        raise ValueError("Archived document not found")
    raw = Path(row[1]).read_bytes()
    if hashlib.sha256(raw).hexdigest() != row[0]:
        raise ValueError("Raw evidence SHA-256 mismatch")
    if not filename.lower().endswith((".htm",".html",".xhtml",".txt",".xml")):
        raise ValueError("Unsupported text type; raw bytes still preserved")
    text = _decode_filing_bytes(raw)
    if filename.lower().endswith((".htm",".html",".xhtml")):
        text = strip_html(text, unwrap_source_lines=True)
    result = diagnostic(text,cap=cap)
    result.update({"cik":cik,"accession":accession,"filename":filename,
                   "sha256":row[0],"normalized_chars":len(text)})
    return result

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db",default="data/processed/sec_corpus.sqlite")
    ap.add_argument("--cik",required=True)
    ap.add_argument("--accession",required=True)
    ap.add_argument("--filename",required=True)
    ap.add_argument("--cap",type=int,default=70)
    ap.add_argument("--out",default=None)
    args = ap.parse_args()
    result = inspect(args.db,args.cik,args.accession,args.filename,cap=args.cap)
    if args.out:
        p = Path(args.out)
        p.parent.mkdir(parents=True,exist_ok=True)
        p.write_text(json.dumps(result,indent=2,sort_keys=True),encoding="utf-8")
    print("Acquisition-related verb occurrences:",result["total_verb_occurrences"])
    print("Contexts displayed:",result["returned"])
    for i,row in enumerate(result["clauses"],1):
        if row["verb"].lower() not in ("acquired","acquire","purchased"):
            continue
        print(f"\n[{i}] char={row['verb_start_char']} word={row['verb']} "
              f"existing_trigger={row['existing_acquisition_trigger_nearby']}")
        print("Context:",(row["before"][-140:]+" "+row["verb"]+" "+row["after"][:230]))
        if row["target_window_after_trigger"]:
            print("Target starts:",row["target_window_after_trigger"][:130])
            print("Patterns:",row["entity_pattern_matches_at_target_start"])

if __name__=="__main__":
    main()
