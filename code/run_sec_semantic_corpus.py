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
from sec_corpus_fetch import non_text_reason
from sec_corpus_manifest import normalize_cik

SUPPORTED=(".htm",".html",".xhtml",".txt",".xml")

def form_yield(dispositions,candidates):
    """Per-form measured yield (ADR: optimize by measurement, never by
    pre-exclusion). Ordered by STRONG candidates, then documents."""
    out={}
    for d in dispositions:
        f=out.setdefault(d["form"],{"filings":set(),"documents":0,"analyzed":0,
                                    "STRONG":0,"ANNOUNCED":0,"CONDITIONAL":0,"WEAK":0,
                                    "strong_transactions":set()})
        f["filings"].add(d["accession"]); f["documents"]+=1
        f["analyzed"]+=d["disposition"]=="ANALYZED"
    for c in candidates:
        f=out[c["source"]["form"]]
        f[c["signal_tier"]]=f.get(c["signal_tier"],0)+1
        if c["signal_tier"]=="STRONG":
            f["strong_transactions"].add((c["reported_date"],c["primary_target"]))
    rows=[]
    for form,f in out.items():
        rows.append({"form":form,"filings":len(f["filings"]),"documents":f["documents"],
                     "analyzed":f["analyzed"],"strong":f["STRONG"],"announced":f["ANNOUNCED"],
                     "conditional":f["CONDITIONAL"],"weak":f["WEAK"],
                     "distinct_strong_date_target_pairs":len(f["strong_transactions"])})
    rows.sort(key=lambda r:(-r["strong"],-r["announced"],-r["documents"],r["form"]))
    return rows

CACHE_SCHEMA = """
CREATE TABLE IF NOT EXISTS corpus_semantic_analysis (
    cik TEXT NOT NULL, accession TEXT NOT NULL, filename TEXT NOT NULL,
    source_sha256 TEXT NOT NULL, extractor_key TEXT NOT NULL,
    disposition TEXT NOT NULL, reason TEXT, characters INTEGER,
    candidates_json TEXT NOT NULL, analyzed_at TEXT NOT NULL,
    PRIMARY KEY(cik, accession, filename, extractor_key)
);
"""

def extractor_key(model):
    """Changes whenever the extractor's code or model changes, so cached
    results are never reused across extractor revisions."""
    import hashlib
    import parsers.sec_semantic_dependency as m
    src = Path(m.__file__).read_bytes() + Path(__file__).with_name("run_sec_semantic_pilot.py").read_bytes()
    return f"{VERSION}|{model}|{hashlib.sha256(src).hexdigest()[:12]}"

def run(db_path,cik,model="en_core_web_sm",max_seconds=None,use_cache=True):
    """Analyze every archived document; reuse cached per-document results.

    max_seconds bounds NEW analysis only; documents not reached are reported
    as PENDING_ANALYSIS (never silently missing) and are picked up next run.
    """
    import time
    from datetime import datetime, timezone
    t0=time.monotonic()
    cik=normalize_cik(cik)
    key=extractor_key(model)
    nlp=None
    with sqlite3.connect(db_path) as db:
        db.executescript(CACHE_SCHEMA)
        docs=db.execute(
            "SELECT d.accession,d.filename,d.status,f.form,f.filing_date,d.error_reason,d.sha256 "
            "FROM corpus_documents d JOIN corpus_filings f "
            "ON d.cik=f.cik AND d.accession=f.accession WHERE d.cik=? "
            "ORDER BY f.filing_date,d.accession,d.filename",(cik,)).fetchall()
        cache={(a,f,h):(disp,reason,chars,json.loads(cj)) for a,f,h,disp,reason,chars,cj in db.execute(
            "SELECT accession,filename,source_sha256,disposition,reason,characters,candidates_json "
            "FROM corpus_semantic_analysis WHERE cik=? AND extractor_key=?",(cik,key))} if use_cache else {}
    downloaded_by_acc=collections.defaultdict(set)
    for d in docs:
        if d[2]=="DOWNLOADED": downloaded_by_acc[d[0]].add(d[1])
    dispositions=[]; candidates=[]; newly=0; cached=0
    for accession,filename,status,form,filing_date,err,sha in docs:
        rec={"accession":accession,"filename":filename,"form":form,"filing_date":filing_date}
        if status=="DEFERRED_NON_TEXT":
            rec.update(disposition="DEFERRED_NON_TEXT",reason=err)
            dispositions.append(rec); continue
        if status!="DOWNLOADED":
            rec.update(disposition="NOT_ARCHIVED",reason=f"{status}: {err}")
            dispositions.append(rec); continue
        if filename==f"{accession}.txt" and downloaded_by_acc[accession]-{filename}:
            rec.update(disposition="CONTAINER_DUPLICATE",
                       reason="full-submission .txt; its individual documents are archived and analyzed separately")
            dispositions.append(rec); continue
        if not filename.lower().endswith(SUPPORTED):
            rec.update(disposition="UNSUPPORTED_TYPE",reason="non-text document (image/pdf/archive)")
            dispositions.append(rec); continue
        derived=non_text_reason(accession,filename)
        if derived:
            rec.update(disposition="DEFERRED_NON_TEXT",reason=derived)
            dispositions.append(rec); continue
        hit=cache.get((accession,filename,sha))
        if hit:
            disp,reason,chars,cands=hit; cached+=1
            rec.update(disposition=disp,reason=reason,characters=chars,candidate_count=len(cands))
            candidates.extend(cands); dispositions.append(rec); continue
        if max_seconds is not None and time.monotonic()-t0>max_seconds:
            rec.update(disposition="PENDING_ANALYSIS",reason="time budget reached; analyzed on next run")
            dispositions.append(rec); continue
        if nlp is None:
            import spacy
            nlp=spacy.load(model)
        cands=[]; chars=None; reason=None
        try:
            out=analyze(db_path,cik,accession,filename,model=model,nlp=nlp)
            disp="ANALYZED"; chars=out["analysis"]["document_characters"]
            for c in out["candidates"]:
                c=dict(c); c["source"]=out["source"]; cands.append(c)
        except Exception as exc:  # recorded, never swallowed
            disp="ERROR"; reason=f"{type(exc).__name__}: {exc}"
        newly+=1
        if disp=="ANALYZED":
            with sqlite3.connect(db_path) as db:
                db.execute("INSERT OR REPLACE INTO corpus_semantic_analysis VALUES (?,?,?,?,?,?,?,?,?,?)",
                           (cik,accession,filename,sha,key,disp,reason,chars,json.dumps(cands),
                            datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")))
        rec.update(disposition=disp,reason=reason,characters=chars,candidate_count=len(cands))
        candidates.extend(cands); dispositions.append(rec)
    return {
        "schema":VERSION+"_CORPUS",
        "cik":cik,
        "extractor_key":key,
        "form_yield":form_yield(dispositions,candidates),
        "summary":{
            "documents":len(docs),
            "dispositions":dict(collections.Counter(d["disposition"] for d in dispositions)),
            "candidates":len(candidates),
            "candidate_tiers":dict(collections.Counter(c.get("signal_tier") for c in candidates)),
            "analyzed_this_run":newly,
            "reused_from_cache":cached,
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
    ap.add_argument("--max-seconds",type=float,help="bound NEW analysis time; rest is PENDING_ANALYSIS")
    ap.add_argument("--no-cache",action="store_true")
    a=ap.parse_args()
    report=run(a.db,a.cik,a.model,max_seconds=a.max_seconds,use_cache=not a.no_cache)
    Path(a.out).parent.mkdir(parents=True,exist_ok=True)
    Path(a.out).write_text(json.dumps(report,indent=2,ensure_ascii=False))
    print(json.dumps(report["summary"],indent=2))
    print(f"\n{'form':14}{'filings':>8}{'docs':>6}{'analyzed':>9}{'strong':>7}{'cond':>6}{'weak':>6}")
    for r in report["form_yield"]:
        print(f"{r['form']:14}{r['filings']:>8}{r['documents']:>6}{r['analyzed']:>9}"
              f"{r['strong']:>7}{r['conditional']:>6}{r['weak']:>6}")

if __name__=="__main__":
    main()
