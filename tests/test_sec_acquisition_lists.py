import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from sec_acquisition_lists import scan_text, attach


def names(t):
    return sorted((l["listed_name"], l["fiscal_year"]) for l in scan_text(t))


def test_oracle_list_shapes():
    assert names("The impaired goodwill resulted from our acquisitions of Pillar Data Systems, Inc., Xsigo Systems, Inc., "
                 "GreenBytes, Inc. and MICROS Systems, Inc. Such impairment loss was recorded") == sorted([
        ("Pillar Data Systems Inc.", None), ("Xsigo Systems Inc.", None), ("GreenBytes Inc.", None), ("MICROS Systems Inc.", None)])
    got = names("we have invested billions of dollars to acquire a number of complementary companies, products, services and "
                "technologies including MICROS Systems, Inc. (MICROS) in fiscal 2015, Responsys, Inc. (Responsys) and "
                "Tekelec Global, Inc. (Tekelec) in fiscal 2014, and Acme Packet, Inc. (Acme Packet) in fiscal 2013, among others.")
    assert ("Tekelec Global Inc.", "2014") in got and ("Responsys Inc.", "2014") in got and ("MICROS Systems Inc.", "2015") in got
    assert ("Acme Packet Inc.", "2013") in got


def test_future_and_single_names_ignored():
    assert names("we may pursue potential acquisitions of Alpha Corp. and Beta Inc. in the future") == []
    assert names("we acquired Gamma Inc. for cash") == []


def test_attach_confirms_and_adds_listed():
    tx = [{"target": "Responsys, Inc.", "name_variants": []}]
    leads = [dict(l, form="10-K", filing_date="2015-06-25", accession="a", filename="f", document_url="u")
             for l in scan_text("our acquisitions of Responsys, Inc. (Responsys) and Tekelec Global, Inc. (Tekelec) in fiscal 2014.")]
    r = attach(tx, leads, ["ORACLE CORP"])
    assert r["confirmed_mentions"] == 1 and tx[0]["list_mentions"]
    assert [x["target"] for x in r["listed_only"]] == ["Tekelec Global Inc."] and r["listed_only"][0]["transaction_date"] == "FY2014"


def test_attach_plural_and_acronym_variants():
    tx = [{"target": "Service Jewelry & Repair, Inc.", "name_variants": []}]
    base = dict(form="10-K", filing_date="2024-03-21", accession="a", filename="f", document_url="u", fiscal_year="2024", evidence="")
    r = attach(tx, [dict(base, listed_name="Services Jewelry Repair"), dict(base, listed_name="SJR")], ["SIGNET JEWELERS LTD"])
    assert r["confirmed_mentions"] == 2 and r["listed_only"] == []


def test_biography_lists_ignored():
    assert names("Mr. Kurtze has been involved in over $50 billion of real estate investments. He played a key role in "
                 "acquisitions including Wyndham International, La Quinta and Motel 6.") == []
