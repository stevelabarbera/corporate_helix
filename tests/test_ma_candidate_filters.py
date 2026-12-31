import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from ma_candidate_filters import apply_filters, clean_markup

OWN = ["SIGNET JEWELERS LTD", "Sterling Jewelers Inc.", "Zale Delaware, Inc."]


def cand(target, evidence, predicate="acquired", actor=None, tier="STRONG", form="10-K", date=None):
    return {"primary_target": target, "evidence": evidence, "predicate": predicate, "reported_date": date,
            "actor_candidates": [actor] if actor else [], "signal_tier": tier, "source": {"form": form}}


def test_markup_and_trailing_defined_term_cleaned():
    c = cand("Zale Corporation (&amp;#x201C;Zale&amp;#x201D;)",
             "On May 29, 2014, the Company acquired 100% of Zale Corporation (&amp;#x201C;Zale&amp;#x201D;).")
    apply_filters([c], OWN)
    assert c["primary_target"] == "Zale Corporation" and c["signal_tier"] == "STRONG"
    assert clean_markup('0px; COLOR: rgb(0,0,0)"&gt; &lt;font size="2"&gt;On February&amp;#xA0;19, 2014') == "On February 19, 2014"


def test_role_placeholder_resolved_to_defined_name():
    c = cand("Company Parent", "WHEREAS, Sterling Jewelers Inc., a Delaware corporation (“ Purchaser ”), Signet Jewelers Ltd., "
             "a Bermuda corporation (“ Purchaser Parent ”), R2Net Inc. (“ Company Parent ”) and other persons named therein "
             "have entered into an Agreement and Plan of Merger, dated August 23, 2017, whereby Purchaser acquired Company Parent at the closing",
             actor="Purchaser")
    apply_filters([c], OWN)
    assert c["primary_target"] == "R2Net Inc." and c["signal_tier"] == "STRONG"


def test_unresolved_role_term_is_weak():
    c = cand("Merger Sub", "Parent acquired Merger Sub on June 1, 2020.")
    apply_filters([c], OWN)
    assert c["signal_tier"] == "WEAK" and "role_term" in c["tier_note"]


def test_legal_boilerplate_targets_weak():
    for t in ("Liens", "Securities Exchange Act"):
        c = cand(t, f"the Purchaser agrees to purchase shares free and clear of any {t} on June 1, 2016")
        apply_filters([c], OWN)
        assert c["signal_tier"] == "WEAK", t


def test_own_securities_weak():
    c = cand("Smith", "a putative class of stockholders that acquired the Company’s securities between November 25, 2014, and August 25, 2016")
    apply_filters([c], OWN)
    assert c["signal_tier"] == "WEAK" and "own_securities" in c["tier_note"]


def test_third_party_buyer_weak_but_subsidiary_buyer_kept():
    c = cand("De Beers", "In November 2011, Anglo American plc (“Anglo American”) announced that it had agreed to acquire an additional 40% of the equity of De Beers",
             predicate="acquire", actor="it", tier="ANNOUNCED")
    apply_filters([c], OWN)
    assert c["signal_tier"] == "WEAK" and "Anglo American plc" in c["tier_note"]
    keep = cand("Ultra Stores, Inc.", "On October 29, 2012, Sterling Jewelers Inc. acquired substantially all of the assets of Ultra Stores, Inc.",
                actor="Sterling Jewelers Inc.")
    apply_filters([keep], OWN)
    assert keep["signal_tier"] == "STRONG"


def test_registrant_prose_untouched():
    c = cand("Zscaler", "On November 22, 2026, we entered into an agreement to acquire Zscaler, Inc.", predicate="acquire",
             actor="we", tier="ANNOUNCED")
    apply_filters([c], ["CROWDSTRIKE HOLDINGS, INC."])
    assert c["signal_tier"] == "ANNOUNCED"
    d = cand("Topicus.com", "On January 5, 2021, Constellation Software Inc. completed the acquisition, Constellation acquired Topicus.com",
             actor="Constellation")
    apply_filters([d], ["CONSTELLATION SOFTWARE INC."])
    assert d["signal_tier"] == "STRONG"


def test_period_end_dates_and_period_words_weak():
    c = cand("Sasmat Retail", "During the 13 weeks ended July 30, 2022, the Company acquired a 25 % interest in Sasmat Retail, S.L")
    c["reported_date"] = "July 30, 2022"
    apply_filters([c], OWN)
    assert c["signal_tier"] == "WEAK" and "period_date" in c["tier_note"]
    real = cand("Sasmat Retail", "On June 16, 2022, the Company acquired a 25 % interest in Sasmat Retail, S.L")
    real["reported_date"] = "June 16, 2022"
    apply_filters([real], OWN)
    assert real["signal_tier"] == "STRONG"
    f = cand("Fiscal", "made in the first quarter of Fiscal 2022")
    apply_filters([f], OWN)
    assert f["signal_tier"] == "WEAK"


def test_tender_offer_narratives_about_other_companies_weak():
    ORCL = ["ORACLE CORP", "ORACLE SYSTEMS CORP"]
    cases = [
        cand("J.D. Edwards", "On July 18, 2003, PeopleSoft announced that it had successfully acquired over 88% of the outstanding shares of J.D. Edwards",
             actor="it", form="SC TO-T/A"),
        cand("Fleet", "In April 2004, BA acquired Fleet.", actor="BA", form="SC TO-T/A"),
        cand("Software HOLDRS", "Mr. Scarborough purchased his 100 Software HOLDRS on April 2, 2002.", predicate="purchased",
             actor="Mr. Scarborough", form="PREC14A"),
    ]
    apply_filters(cases, ORCL)
    assert all(c["signal_tier"] == "WEAK" and "third_party" in c["tier_note"] for c in cases), [c.get("tier_note") for c in cases]
    own = cand("MySQL", "On February 25, 2008, we acquired all of the outstanding shares of MySQL, a company based in Uppsala, Sweden", actor="we")
    orcl = cand("Hyperion", "On April 20, 2007, Oracle acquired Hyperion Solutions Corporation", actor="Oracle")
    apply_filters([own, orcl], ORCL)
    assert own["signal_tier"] == "STRONG" and orcl["signal_tier"] == "STRONG"


def test_page_header_geo_and_real_estate():
    ORCL = ["ORACLE CORP"]
    h = cand("Contents ORACLE CORPORATION", "combined results for Oracle, Taleo and certain other companies that we acquired since")
    g = cand("Columbia", "Oracle yesterday said it agreed to buy Columbia, Maryland-based Micros in a transaction valued at $4.6 billion",
             predicate="buy", tier="ANNOUNCED", actor="it")
    land = cand("Pleasanton", "In September 1998, the Company purchased two parcels of land in Pleasanton, California for $50 million",
                predicate="purchased", actor="Company")
    india = cand("India", "we acquired interests in i-flex solutions limited, India")
    apply_filters([h, g, land, india], ORCL)
    assert h["primary_target"] == "ORACLE CORPORATION"
    assert g["primary_target"] == "Micros" and g["signal_tier"] == "ANNOUNCED", g.get("tier_note")
    assert land["signal_tier"] == "WEAK" and india["signal_tier"] == "WEAK"


def test_subsidiaries_acronyms_and_sellers_are_not_third_party():
    CSI = ["CONSTELLATION SOFTWARE INC"]
    topicus = cand("Topicus B.V.", "On May 20, 2020, the Company acquired 100% of Topicus B.V.", date="May 20, 2020", form="40-F")
    sygnity = cand("Sygnity S.A.", "On May 16, 2022, Topicus acquired a controlling interest of 72.68% in Sygnity S.A.",
                   actor="Topicus", date="May 16, 2022", form="40-F")
    tss = cand("TSS", "Mr. Van Poelje has been with CSI since January 2014 when CSI acquired TSS.", actor="CSI", form="DEF 14A")
    seller = cand("Topicus B.V.", "On May 20, 2020, the Corporation entered into a binding agreement with IJssel B.V. (the “Seller”) "
                  "pursuant to which it acquired 100% of the shares of Topicus B.V.", actor="it", date="May 20, 2020", form="6-K")
    apply_filters([topicus, sygnity, tss, seller], CSI)
    assert [c["signal_tier"] for c in (topicus, sygnity, tss, seller)] == ["STRONG"] * 4, [c.get("tier_note") for c in (sygnity, tss, seller)]


def test_tender_offer_subject_company_and_quoted_speech():
    ORCL = ["ORACLE CORP"]
    jde = cand("J.D. Edwards", "On June 2, 2003, the Company and J.D. Edwards announced that they had entered into a definitive "
               "agreement for the Company to acquire J.D. Edwards.", predicate="acquire", actor="the Company", tier="ANNOUNCED", form="SC TO-T")
    sap = cand("SAP", "Bill Gates wrote to Steve Ballmer and suggested that “its time we bought SAP.”", predicate="bought",
               actor="we", form="SC TO-T/A", date="June 7, 2003")
    apply_filters([jde, sap], ORCL)
    assert "tender_subject" in jde["tier_note"] and "quoted_speech" in sap["tier_note"]


def test_statement_issuers_and_acquiree_financials():
    from ma_candidate_filters import statement_issuers
    doc = "15 PEOPLESOFT, INC. \n\n NOTES TO CONSOLIDATED FINANCIAL\nSTATEMENTS — (Continued) ..."
    assert statement_issuers(doc) == ["PEOPLESOFT, INC"]
    c = cand("SkillsVillage", "On May 31, 2001, the Company acquired the assets of SkillsVillage", actor="the Company", form="8-K/A")
    own = cand("Hyperion", "On April 20, 2007, we acquired Hyperion", actor="we", form="10-K")
    texts = {id(c): doc, id(own): "ORACLE CORPORATION NOTES TO CONSOLIDATED FINANCIAL STATEMENTS"}
    c["source"]["accession"], own["source"]["accession"] = "a", "b"
    apply_filters([c, own], ["ORACLE CORP", "PeopleSoft, Inc."], doc_text=lambda x: texts[id(x)], issuer_names=["ORACLE CORP"])
    assert c["signal_tier"] == "WEAK" and c["inherited_via"] == "PEOPLESOFT, INC"
    assert own["signal_tier"] == "STRONG"


def test_name_tidy():
    a = cand("Siebel Systems, Inc (Nasdaq", "Oracle agreed to acquire Siebel Systems, Inc (Nasdaq: SEBL)", tier="ANNOUNCED", actor="Oracle")
    b = cand("PeopleSoft, Inc. (PeopleSoft)", "we acquired PeopleSoft, Inc. (PeopleSoft) on December 29, 2004", actor="we")
    keep = cand("Total Specific Solutions (TSS) B.V.", "acquired Total Specific Solutions (TSS) B.V.", actor="we")
    apply_filters([a, b, keep], ["ORACLE CORP"])
    assert (a["primary_target"], b["primary_target"], keep["primary_target"]) == (
        "Siebel Systems, Inc", "PeopleSoft, Inc.", "Total Specific Solutions (TSS) B.V.")


def test_holder_buying_registrant_stock_weak():
    c = cand("Blackstone Group L.P.", "In March 2017, HNA acquired 82.5 million shares of Hilton common stock from Blackstone",
             actor="HNA", date="March 2017")
    keep = cand("Odawara Hilton Co., LTD", "In December 2012, we purchased the remaining 53.5 percent ownership interest in Odawara Hilton Co., LTD",
                actor="we", predicate="purchased")
    apply_filters([c, keep], ["Hilton Worldwide Holdings Inc."])
    assert c["signal_tier"] == "WEAK" and keep["signal_tier"] == "STRONG"


def test_named_outside_buyer_without_registrant_voice_weak():
    c = cand("AmeriServe", "Operations under the TDPP ceased on November 30, 2000, the date on which McLane purchased "
             "AmeriServe's U.S. distribution business.", predicate="purchased", actor="McLane", date="November 30, 2000")
    apply_filters([c], ["YUM BRANDS INC", "TRICON GLOBAL RESTAURANTS INC"])
    assert c["signal_tier"] == "WEAK"


def test_statement_headers_procurement_and_announced_that_it():
    ORCL = ["ORACLE CORP"]
    h = cand("PeopleSoft, Inc.", "May 31, 2007 Fiscal 2005 Acquisitions PeopleSoft, Inc. We acquired approximately 75% of PeopleSoft",
             date="May 31, 2007", actor="We")
    a = cand("Aconex", "(Continued) February 28, 2019 (Unaudited) The unaudited pro forma financial information ... as if we had acquired Aconex",
             date="February 28, 2019", actor="we")
    k = cand("Koplovitz", "In addition, the Company purchased approximately $1,205,000 of property and services from Koplovitz",
             predicate="purchased", actor="the Company", date="July 2001")
    j = cand("J.D. Edwards", "On July 18, 2003, PeopleSoft announced that it had successfully acquired over 88% of J.D. Edwards",
             actor="it", form="8-K/A", date="July 18, 2003")
    keep = cand("NetSuite Inc.", "On November 7, 2016, we acquired NetSuite Inc. (NetSuite).", actor="we", date="November 7, 2016")
    apply_filters([h, a, k, j, keep], ORCL)
    assert [x["signal_tier"] for x in (k, j)] == ["WEAK"] * 2, [x.get("tier_note") for x in (k, j)]
    assert (h["signal_tier"], h["reported_date"], a["signal_tier"], a["reported_date"]) == ("STRONG", None, "STRONG", None)
    assert keep["signal_tier"] == "STRONG"
