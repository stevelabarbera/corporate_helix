import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"code"))
from run_sec_semantic_corpus import form_yield

def test_form_yield_counts_and_orders_by_strong():
    disp=[{"form":"4","accession":"a1","disposition":"ANALYZED"},
          {"form":"4","accession":"a1","disposition":"UNSUPPORTED_TYPE"},
          {"form":"F-7","accession":"b1","disposition":"ANALYZED"}]
    cands=[{"source":{"form":"F-7"},"signal_tier":"STRONG","reported_date":"May 31, 2013","primary_target":"X"},
           {"source":{"form":"F-7"},"signal_tier":"STRONG","reported_date":"May 31, 2013","primary_target":"X"},
           {"source":{"form":"4"},"signal_tier":"WEAK","reported_date":None,"primary_target":None}]
    rows=form_yield(disp,cands)
    assert [r["form"] for r in rows]==["F-7","4"]
    assert rows[0]["strong"]==2 and rows[0]["distinct_strong_date_target_pairs"]==1
    assert rows[1]["documents"]==2 and rows[1]["analyzed"]==1 and rows[1]["weak"]==1
