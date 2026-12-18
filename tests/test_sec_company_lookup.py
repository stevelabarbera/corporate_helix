import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from sec_company_lookup import SecCompanyIndex

TICKERS = {
    "0": {"cik_str": 27419, "ticker": "TGT", "title": "TARGET CORP"},
    "1": {"cik_str": 1586554, "ticker": "CBDY", "title": "Target Group Inc."},
    "2": {"cik_str": 1032208, "ticker": "SRE", "title": "SEMPRA"},
    "3": {"cik_str": 2139749, "ticker": "TGTH", "title": "TGT HOLDINGS INC."},
}
NAMES = "\n".join([
    "TARGET CORP:0000027419:", "DAYTON HUDSON CORP:0000027419:",
    "Target Group Inc.:0001586554:", "SEMPRA:0001032208:", "SEMPRA ENERGY:0001032208:",
    "SEMPRA ENERGY TRADING LLC:0001111111:", "NETSCALER INC:0001212801:",
    "MONSANTO CO /NEW/:0001110783:", "MONSANTO CO:0000067686:", "PHARMACIA CORP /DE/:0000067686:",
    ":0001036125:", "WEIRD: NAME WITH COLON:0000000042:",
])
IDX = SecCompanyIndex(TICKERS, NAMES)


def test_ticker_and_cik_are_exact():
    assert IDX.lookup("TGT")["candidates"][0]["cik"] == "0000027419"
    r = IDX.lookup("27419")
    assert (r["status"], r["rule"]) == ("MATCH", "cik")


def test_former_name_matches_exactly():
    r = IDX.lookup("Dayton Hudson Corp")
    assert (r["status"], r["rule"], r["candidates"][0]["cik"]) == ("MATCH", "exact_edgar_name", "0000027419")


def test_sempra_never_resolves_to_trading_subsidiary():
    for q in ("Sempra Energy", "Sempra"):
        r = IDX.lookup(q)
        assert r["status"] == "MATCH" and r["candidates"][0]["cik"] == "0001032208"


def test_ambiguous_name_returns_all_and_picks_none():
    r = IDX.lookup("Target")
    assert r["status"] == "AMBIGUOUS"
    assert {c["cik"] for c in r["candidates"]} == {"0000027419", "0001586554"}
    assert r["candidates"][0]["tickers"]  # listed registrant ranked first, still not chosen
    assert IDX.lookup("Monsanto")["status"] == "AMBIGUOUS"


def test_no_match_gives_suggestions_only():
    r = IDX.lookup("net scaler")
    assert r["status"] == "NO_MATCH" and r["candidates"] == []
    assert r["suggestions"][0]["cik"] == "0001212801"
    assert r["suggestions"][0]["matched_by"] == "suggestion_only"


def test_names_containing_colons_and_blank_lines_parse():
    assert IDX.lookup("WEIRD: NAME WITH COLON")["candidates"][0]["cik"] == "0000000042"
