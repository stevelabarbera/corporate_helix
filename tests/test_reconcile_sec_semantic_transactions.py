import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from reconcile_sec_semantic_transactions import name_tokens, reconcile


def _c(target, date, pct="100%", acc="a1", fn="d.htm"):
    return {"signal_tier": "STRONG", "primary_target": target, "reported_date": date,
            "ownership_percentage": pct, "predicate": "acquired", "evidence": "x",
            "start_char": 0, "end_char": 1,
            "source": {"form": "F-7", "filing_date": "2023-07-01", "accession": acc,
                       "filename": fn, "document_url": "u", "sha256": "s"}}


def _report(cands):
    return {"cik": "1", "summary": {}, "documents": [], "candidates": cands}


def test_name_tokens_fold_suffixes_and_diacritics():
    assert name_tokens("Coöperatief U.A.") == {"cooperatief"}
    assert name_tokens("Total Specific Solutions (TSS) B.V.") == {"total", "specific", "solutions", "tss"}
    assert name_tokens("B.V.") == frozenset()


def test_variants_merge_and_fragment_attaches():
    r = reconcile(_report([_c("TSS", "December 31, 2013"),
                           _c("Total Specific Solutions (TSS) B.V.", "December 31, 2013"),
                           _c("B.V.", "December 31, 2013"),
                           _c("QuadraMed Corporation", "May 31, 2013")]))
    assert [t["target"] for t in r["transactions"]] == ["QuadraMed Corporation",
                                                         "Total Specific Solutions (TSS) B.V."]
    assert r["transactions"][1]["mention_count"] == 3
    assert r["unresolved_mentions"] == []


def test_near_dates_merge_with_conflict_far_dates_do_not():
    r = reconcile(_report([_c("WideOrbit", "February 22, 2023"),
                           _c("WideOrbit", "February 23, 2023"),
                           _c("WideOrbit", "June 1, 2024")]))
    assert len(r["transactions"]) == 2
    assert r["transactions"][0]["conflicts"][0]["field"] == "reported_date"


def test_ambiguous_fragment_is_kept_unresolved_not_dropped():
    r = reconcile(_report([_c("Alpha Corp", "May 1, 2020"), _c("Beta Inc", "May 2, 2020"),
                           _c("B.V.", "May 1, 2020")]))
    assert len(r["unresolved_mentions"]) == 1
    assert all(not t["asm_scope_authorized"] for t in r["transactions"])
