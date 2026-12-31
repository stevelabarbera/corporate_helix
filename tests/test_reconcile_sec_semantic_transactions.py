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


def test_month_precision_dates_merge_with_nearby_exact_dates():
    r = reconcile(_report([_c("Total Specific Solutions (TSS) B.V.", "December 31, 2013"),
                           _c("TSS", "January 2014")]))
    assert len(r["transactions"]) == 1
    t = r["transactions"][0]
    assert t["transaction_date"] == "2013-12-31" and t["conflicts"] == []


def test_announcement_attaches_to_later_completed_deal_or_stands_alone():
    ann = _c("Ermetic Ltd.", None); ann["signal_tier"] = "ANNOUNCED"
    ann["source"]["filing_date"] = "2023-09-07"
    lone = _c("Example Target Inc.", None); lone["signal_tier"] = "ANNOUNCED"
    r = reconcile(_report([_c("Ermetic", "October 2023"), ann, lone]))
    by = {t["target"]: t for t in r["transactions"]}
    assert by["Ermetic Ltd."]["status"] == "COMPLETED" and len(by["Ermetic Ltd."]["announcement_mentions"]) == 1
    assert by["Example Target Inc."]["status"] == "ANNOUNCED"


def test_single_misdated_restatement_folds_into_main_record_as_conflict():
    r = reconcile(_report([_c("Eureka Security, Inc.", "June 2024"), _c("Eureka Security, Inc.", "June 2024", acc="a2"),
                           _c("Eureka Security, Inc.", "January 2025", acc="a3")]))
    assert len(r["transactions"]) == 1
    t = r["transactions"][0]
    assert t["transaction_date"] == "2024-06" and t["mention_count"] == 3
    assert t["conflicts"][0]["values"] == ["June 2024", "January 2025"]


def test_announcement_restated_after_closing_attaches_by_its_own_date():
    ann = _c("Secure Circle LLC", "October 29, 2021"); ann["signal_tier"] = "ANNOUNCED"
    ann["source"]["filing_date"] = "2021-12-02"
    r = reconcile(_report([_c("Secure Circle, LLC", "November 29, 2021"), ann]))
    assert len(r["transactions"]) == 1 and r["transactions"][0]["status"] == "COMPLETED"


def test_transaction_date_is_the_one_most_mentions_agree_on():
    r = reconcile(_report([_c("Vulcan Cyber Ltd.", "February 2025"), _c("Vulcan Cyber Ltd.", "February 2025", acc="b"),
                           _c("Vulcan Cyber Ltd.", "January 2025", acc="c")]))
    assert r["transactions"][0]["transaction_date"] == "2025-02"


def test_signing_and_closing_fold_into_one_deal_with_conflict():
    r = reconcile(_report([_c("R2Net Inc.", "August 23, 2017"),
                           _c("R2Net", "September 12, 2017"), _c("R2Net", "September 12, 2017"),
                           _c("R2Net", "September 12, 2018")]))
    assert len(r["transactions"]) == 2
    deal = r["transactions"][0]
    assert deal["transaction_date"] == "2017-09-12" and deal["mention_count"] == 3
    assert any(c["field"] == "reported_date" for c in deal["conflicts"])


def test_display_name_prefers_clean_common_name_over_clause():
    r = reconcile(_report([_c("Company acquired all of the outstanding shares of Diamonds Direct USA, Inc.", "November 17, 2021"),
                           _c("Diamonds Direct", "November 17, 2021"), _c("Diamonds Direct USA, Inc.", "November 17, 2021")]))
    assert r["transactions"][0]["target"] == "Diamonds Direct USA, Inc."


def test_undated_announcement_restated_after_closing_attaches():
    late = _c("Zale Corporation", None)
    late.update(signal_tier="ANNOUNCED")
    late["source"] = dict(late["source"], filing_date="2016-03-24")
    r = reconcile(_report([_c("Zale Corporation", "May 29, 2014"), late]))
    assert len(r["transactions"]) == 1 and len(r["transactions"][0]["announcement_mentions"]) == 1


def test_same_day_shared_distinctive_word_merges_but_generic_word_does_not():
    r = reconcile(_report([_c("Habit Burger Grill", "March 18, 2020"), _c("The Habit Restaurants, Inc.", "March 18, 2020"),
                           _c("Acme Restaurants", "March 18, 2020")]))
    assert sorted(len(t["mentions"]) for t in r["transactions"]) == [1, 2]


def test_undated_mention_folded_into_dated_deal_does_not_crash():
    r = reconcile(_report([_c("Aconex Limited", "May 2, 2018"), _c("Aconex Limited", "May 2, 2018"), _c("Aconex", None)]))
    assert any(t["target"].startswith("Aconex") for t in r["transactions"])
