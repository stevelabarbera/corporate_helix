#!/usr/bin/env python3
"""Read and analyze one SHA-verified archived SEC exhibit using semantic pilot.

No HTTP, no changes to corpus DB, no current-ownership assertions.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import sqlite3
from pathlib import Path

from parsers.sec_semantic_dependency import VERSION,extract_semantic_candidates
from providers.edgar_resolver import _decode_filing_bytes,strip_html
from sec_corpus_manifest import normalize_cik,validate_accession

def analyze(db_path,cik,accession,filename,model="en_core_web_sm"):
    import spacy
    cik=normalize_cik(cik)
    accession=validate_accession(accession)
    with sqlite3.connect(db_path) as db:
        row=db.execute(
            "SELECT f.form,f.filing_date,d.sha256,d.stored_path,d.source_url "
            "FROM corpus_documents d JOIN corpus_filings f "
            "ON d.cik=f.cik AND d.accession=f.accession "
            "WHERE d.cik=? AND d.accession=? AND d.filename=?",
            (cik,accession,filename)).fetchone()
    if not row or not row[2] or not row[3]:
        raise ValueError("Document missing archived bytes")
    form,filing_date,digest,path,url=row
    raw=Path(path).read_bytes()
    if hashlib.sha256(raw).hexdigest()!=digest:
        raise ValueError("Archived bytes failed SHA-256 verification")
    if filename.lower().endswith((".htm",".html",".xhtml")):
        text=strip_html(_decode_filing_bytes(raw),unwrap_source_lines=True)
    elif filename.lower().endswith((".txt",".xml")):
        text=_decode_filing_bytes(raw)
    else:
        raise ValueError("Unsupported document type for first semantic pilot")
    nlp=spacy.load(model)
    if "parser" not in nlp.pipe_names:
        raise ValueError("A spaCy dependency parser is required")
    if len(text)>nlp.max_length:
        nlp.max_length=len(text)+1
    candidates=extract_semantic_candidates(text,nlp=nlp)
    return {
        "schema":VERSION,
        "source":{"cik":cik,"accession":accession,"filename":filename,
                  "form":form,"filing_date":filing_date,"sha256":digest,
                  "document_url":url},
        "analysis":{"model":model,"document_characters":len(text),
                    "candidate_count":len(candidates),
                    "corpus_status_unchanged":True},
        "candidates":candidates,
        "warning":"Dependency-derived research candidates only; verify source roles and transaction state before promotion.",
    }

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db",default="data/processed/sec_corpus.sqlite")
    ap.add_argument("--cik",required=True)
    ap.add_argument("--accession",required=True)
    ap.add_argument("--filename",required=True)
    ap.add_argument("--model",default="en_core_web_sm")
    ap.add_argument("--out",required=True)
    args=ap.parse_args()
    result=analyze(args.db,args.cik,args.accession,args.filename,model=args.model)
    dest=Path(args.out)
    dest.parent.mkdir(parents=True,exist_ok=True)
    dest.write_text(json.dumps(result,indent=2,sort_keys=True),encoding="utf-8")
    print(json.dumps({"output":str(dest),"analysis":result["analysis"],
                      "sample_candidates":result["candidates"][:12]},
                     indent=2,sort_keys=True))

if __name__=="__main__":
    main()
