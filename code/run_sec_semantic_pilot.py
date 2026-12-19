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

CHUNK_CHARS=100_000
_OWNERSHIP_FORMS = {"3","4","5","144"}

def _ownership_form(form):
    f=(form or "").upper().replace("/A","")
    return f in _OWNERSHIP_FORMS or f.startswith(("SC 13D","SC 13G","SCHEDULE 13D","SCHEDULE 13G"))

def _paragraph_chunks(text,limit=CHUNK_CHARS):
    """Split at paragraph breaks into <=limit pieces (bounded memory).

    Yields (absolute_offset, chunk). Every character is covered exactly
    once; a paragraph longer than the limit is split at the last sentence
    end before the limit, else hard-split.
    """
    i=0; n=len(text)
    while i<n:
        j=min(i+limit,n)
        if j<n:
            k=text.rfind("\n\n",i,j)
            if k<=i:
                k=text.rfind(". ",i,j)
                k=k+1 if k>i else j
            j=k
        yield i,text[i:j]
        i=j

def analyze(db_path,cik,accession,filename,model="en_core_web_sm",nlp=None):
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
    if nlp is None:
        nlp=spacy.load(model)
    if "parser" not in nlp.pipe_names:
        raise ValueError("A spaCy dependency parser is required")
    candidates=[]
    for base,chunk in _paragraph_chunks(text):
        if len(chunk)>nlp.max_length:
            nlp.max_length=len(chunk)+1
        for c in extract_semantic_candidates(chunk,nlp=nlp):
            c["start_char"]+=base; c["end_char"]+=base
            if _ownership_form(form) and c.get("signal_tier") in ("STRONG","ANNOUNCED"):
                # Insider/beneficial-ownership reports describe personal
                # securities trades, not the issuer acquiring a company.
                c["signal_tier"]="WEAK"; c["tier_note"]=f"ownership report ({form})"
            candidates.append(c)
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
