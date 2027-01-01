import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from sec_exhibit21 import is_ex21_filename, norm_name, parse_ex21


def test_filename_patterns():
    for fn in ("crwd-20260131xexx211.htm", "q42025exhibit211.htm", "d548092dex211.htm",
               "a2238881zex-21_1.htm", "orcl-ex21_1.htm", "ex21.htm", "EX-21.txt"):
        assert is_ex21_filename(fn), fn
    for fn in ("crwd-20190430ex32199d284.htm", "ex211234.htm", "index.json", "ex31.htm"):
        assert not is_ex21_filename(fn), fn


def test_table_rows_skip_headers_and_keep_jurisdiction():
    html = """<table><tr><td>Name of Subsidiary</td><td>Jurisdiction</td></tr>
    <tr><td>Acme Holdings, Inc.</td><td></td><td>Delaware</td></tr>
    <tr><td>Acme GmbH</td><td>100%</td><td>Germany</td></tr>
    <tr><td>- 2 -</td></tr></table>"""
    rows = parse_ex21(html)
    assert [(r["name"], r["jurisdiction"]) for r in rows] == [("Acme Holdings, Inc.", "Delaware"), ("Acme GmbH", "Germany")]


def test_text_layout_fallback():
    rows = parse_ex21("<pre>SUBSIDIARIES OF THE REGISTRANT\nAcme Ltd.      England\nBeta LLC (Delaware)\n</pre>")
    assert [(r["name"], r["jurisdiction"]) for r in rows] == [("Acme Ltd.", "England"), ("Beta LLC", "Delaware")]


def test_norm_name_folds_fka_accents_punctuation():
    assert norm_name("KFC International Holdings I S.à r.l. f/k/a Yum! Finance") == norm_name("KFC International Holdings I S.a r.l.")
    assert norm_name("Smith & Co.") == "smith and co"
