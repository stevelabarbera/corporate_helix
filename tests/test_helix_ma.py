import sqlite3
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from helix_ma import form_tier, gleif_leads


def _lei_db(tmp_path, rows):
    p = tmp_path / "lei.sqlite"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE lei_entities (lei, legal_name, legal_name_normalized, legal_jurisdiction,"
              " entity_status, legal_address_country)")
    c.executemany("INSERT INTO lei_entities VALUES (?,?,?,?,?,?)",
                  [(l, n, n.casefold(), j, s, ctry) for l, n, j, s, ctry in rows])
    c.commit(); c.close()
    return str(p)


def test_form_tiers_order_but_exclude_nothing():
    assert form_tier("8-K") == form_tier("F-7") == form_tier("DEFM14A") == 1
    assert form_tier("4") == form_tier("SC 13G/A") == 3
    assert form_tier("SOMETHING-NEW") == 2


def test_gleif_exact_then_core_name_with_split_abbreviation(tmp_path):
    db = _lei_db(tmp_path, [("L1", "SYGNITY SPÓŁKA AKCYJNA", "PL", "ACTIVE", "PL"),
                            ("L2", "Adapt IT Holdings Limited", "ZA", "ACTIVE", "ZA")])
    assert gleif_leads("Adapt IT Holdings Limited", db)["rule"] == "exact_legal_name"
    r = gleif_leads("Sygnity S.A.", db)
    assert (r["status"], r["rule"], r["candidates"][0]["lei"]) == ("SINGLE_LEAD", "same_core_name_any_legal_form", "L1")


def test_gleif_never_claims_a_lead_from_short_or_missing_names(tmp_path):
    db = _lei_db(tmp_path, [("L3", "ABC TRADING LTD", "GB", "ACTIVE", "GB")])
    assert gleif_leads("ABC Inc.", db)["status"] == "NO_LEAD"   # core 'abc' too short to search
    assert gleif_leads("WideOrbit", db)["status"] == "NO_LEAD"
    assert gleif_leads("X", str(tmp_path / "missing.sqlite"))["status"] == "GLEIF_INDEX_MISSING"


def test_gleif_multiple_leads_are_reported_not_chosen(tmp_path):
    db = _lei_db(tmp_path, [("A", "ACME WIDGETS LLC", "US", "ACTIVE", "US"),
                            ("B", "ACME WIDGETS GMBH", "DE", "ACTIVE", "DE")])
    assert gleif_leads("Acme Widgets Inc.", db)["status"] == "MULTIPLE_LEADS"


def test_non_text_reason_defers_only_files_without_own_text():
    from sec_corpus_fetch import non_text_reason
    acc = "0001660280-26-000046"
    assert non_text_reason(acc, "slide-01.jpg")
    assert non_text_reason(acc, f"{acc}.txt")
    assert non_text_reason(acc, f"{acc}-index-headers.html")
    assert non_text_reason(acc, f"{acc}-xbrl.zip")
    for keep in ("a10132026pressrelease.htm", "ex99-1.txt", "d1234dex21.htm"):
        assert non_text_reason(acc, keep) is None


def test_xbrl_derivatives_are_deferred_but_primary_documents_kept():
    from sec_corpus_fetch import non_text_reason
    acc = "0001660280-26-000001"
    for derived in ("R12.htm", "FilingSummary.xml", "tenb-20251231_lab.xml", "tenb-20251231.xsd",
                    "tenb-20251231_htm.xml"):
        assert non_text_reason(acc, derived), derived
    for keep in ("tenb-20251231.htm", "wk-form4_1700000000.xml", "primary_doc.xml", "ex21.htm"):
        assert non_text_reason(acc, keep) is None, keep


def test_issuer_itself_is_a_self_reference_not_a_deal():
    from helix_ma import split_self_references
    tx = [{"target": "CrowdStrike, Inc."}, {"target": "CrowdStrike"}, {"target": "Humio Limited"}]
    keep, selfs = split_self_references(tx, ["CrowdStrike Holdings, Inc."])
    assert [t["target"] for t in keep] == ["Humio Limited"]
    assert len(selfs) == 2
