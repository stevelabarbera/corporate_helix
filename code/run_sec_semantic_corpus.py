#!/usr/bin/env python3
"""Run the semantic pilot over EVERY archived document for one CIK.

ADR_SEC_COMPLETE_CORPUS: no form/keyword pre-exclusion and no silent
omissions. Every corpus_documents row gets an explicit disposition:
ANALYZED, UNSUPPORTED_TYPE, NOT_ARCHIVED (fetch failed/pending) or ERROR.
Read-only against the corpus DB; writes one JSON report.
Candidates remain REVIEW-only research evidence.
"""
from __future__ import annotations
import argparse
import collections
import json
import sqlite3
from pathlib import Path

from parsers.sec_semantic_dependency import VERSION
from run_sec_semantic_pilot import analyze
from sec_corpus_manifest import normalize_cik

SUPPORTED=(".htm",".html",".xhtml",".txt",".xml")

def form_yield(dispositions,candidates):
    """Per-form measured yield (ADR: optimize by measurement, never by
    pre-exclusion). Ordered by STRONG candidates, then documents."""
    out={}
    for d in dispositions:
        f=out.setdefault(d["form"],{"filings":set(),"documents":0,"analyzed":0,
                                    "STRONG":0,"CONDITIONAL":0,"WEAK":0,
                                    "strong_transactions":set()})
        f["filings"].add(d["accession"]); f["documents"]+=1
        f["analyzed"]+=d["disposition"]=="ANALYZED"
    for c in candidates:
        f=out[c["source"]["form"]]
        f[c["signal_tier"]]+=1
        if c["signal_tier"]=="STRONG":
            f["strong_transactions"].add((c["reported_date"],c["primary_target"]))
    rows=[]
    for form,f in out.items():
        rows.append({"form":form,"filings":len(f["filings"]),"documents":f["documents"],
                     "analyzed":f["analyzed"],"strong":f["STRONG"],
                     "conditional":f["CONDITIONAL"],"weak":f["WEAK"],
                     "distinct_strong_date_target_pairs":len(f["strong_transactions"])})
    rows.sort(key=lambda r:(-r["strong"],-r["documents"],r["form"]))
    return rows

def run(db_path,cik,model="en_core_web_sm"):
    import spacy
    cik=normalize_cik(cik)
    nlp=spacy.load(model)
    with sqlite3.connect(db_path) as db:
        docs=db.execute(
            "SELECT d.accession,d.filename,d.status,f.form,f.filing_date,d.error_reason "
            "FROM corpus_documents d JOIN corpus_filings f "
            "ON d.cik=f.cik AND d.accession=f.accession WHERE d.cik=? "
            "ORDER BY f.filing_date,d.accession,d.filename",(cik,)).fetchall()
    dispositions=[]; candidates=[]
    for accession,filename,status,form,filing_date,err in docs:
        rec={"accession":accession,"filename":filename,"form":form,"filing_date":filing_date}
        if status!="DOWNLOADED":
            rec.update(disposition="NOT_ARCHIVED",reason=f"{status}: {err}")
        elif filename==f"{accession}.txt" and any(
                d[0]==accession and d[1]!=filename and d[2]=="DOWNLOADED" for d in docs):
            rec.update(disposition="CONTAINER_DUPLICATE",
                       reason="full-submission .txt; its individual documents are archived and analyzed separately")
        elif not filename.lower().endswith(SUPPORTED):
            rec.update(disposition="UNSUPPORTED_TYPE",reason="non-text document (image/pdf/archive)")
        else:
            try:
                out=analyze(db_path,cik,accession,filename,model=model,nlp=nlp)
                rec.update(disposition="ANALYZED",
                           characters=out["analysis"]["document_characters"],
                           candidate_count=out["analysis"]["candidate_count"])
                for c in out["candidates"]:
                    c=dict(c); c["source"]=out["source"]; candidates.append(c)
            except Exception as exc:  # recorded, never swallowed
                rec.update(disposition="ERROR",reason=f"{type(exc).__name__}: {exc}")
        dispositions.append(rec)
    return {
        "schema":VERSION+"_CORPUS",
        "form_yield":form_yield(dispositions,candidates),
        "cik":cik,
        "summary":{
            "documents":len(docs),
            "dispositions":dict(collections.Counter(d["disposition"] for d in dispositions)),
            "candidates":len(candidates),
            "candidate_tiers":dict(collections.Counter(c.get("signal_tier") for c in candidates)),
        },
        "documents":dispositions,
        "candidates":candidates,
        "warning":"Research candidates only. Coverage is limited to this CIK's archived SEC documents.",
    }

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db",default="data/processed/sec_corpus.sqlite")
    ap.add_argument("--cik",required=True)
    ap.add_argument("--model",default="en_core_web_sm")
    ap.add_argument("--out",required=True)
    a=ap.parse_args()
    report=run(a.db,a.cik,a.model)
    Path(a.out).parent.mkdir(parents=True,exist_ok=True)
    Path(a.out).write_text(json.dumps(report,indent=2,ensure_ascii=False))
    print(json.dumps(report["summary"],indent=2))
    print(f"\n{'form':14}{'filings':>8}{'docs':>6}{'analyzed':>9}{'strong':>7}{'cond':>6}{'weak':>6}")
    for r in report["form_yield"]:
        print(f"{r['form']:14}{r['filings']:>8}{r['documents']:>6}{r['analyzed']:>9}"
              f"{r['strong']:>7}{r['conditional']:>6}{r['weak']:>6}")

if __name__=="__main__":
    main()
