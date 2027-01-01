"""Offline full-pipeline smoke test: archived issuer -> report and page data.

Uses a deterministic SEC-style fixture, not real-issuer accuracy gold.
Only the network-dependent SEC reference lookup is replaced; actual corpus
analysis, closing link, review filters, reconciliation, Exhibit 21, and report
writer execute unchanged.
"""
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from sec_corpus_manifest import initialize, document_url


def test_archived_company_to_review_only_demo_report(tmp_path, monkeypatch, capsys):
    import helix_ma

    cik = "0001113678"
    accession = "0001193125-23-205060"
    dbpath = tmp_path / "sec_corpus.sqlite"
    out = tmp_path / "output"
    archive = tmp_path / "archive"
    archive.mkdir()

    # A short, deterministic SEC-style example. All bytes are archived,
    # SHA-256 hashed, and processed by the real extraction code.
    fixture = {
        "demo.htm": (
            "<html><body><p>On December 31, 2013, Constellation Software "
            "acquired 100% of the shares of Total Specific Solutions B.V.</p>"
            "<p>On May 2, 2022, Constellation, through its wholly-owned "
            "subsidiary, N. Harris Computer Corporation, completed the "
            "purchase from Allscripts Healthcare Solutions of Allscripts' "
            "Hospitals and Large Physician Practices business segment.</p>"
            "</body></html>"
        ).encode(),
        "ex21.htm": (
            "<html><body><h2>Subsidiaries of the registrant</h2>"
            "<table><tr><th>Name</th><th>Jurisdiction</th></tr>"
            "<tr><td>Demo Subsidiary LLC</td><td>Delaware</td></tr>"
            "</table></body></html>"
        ).encode(),
    }

    with sqlite3.connect(dbpath) as db:
        initialize(db)
        db.execute(
            "INSERT INTO corpus_filings(cik,accession,form,filing_date,"
            "source_url,source_index_url,listing_status) VALUES(?,?,?,?,?,?,?)",
            (cik, accession, "10-K", "2023-08-07",
             "https://www.sec.gov/Archives/edgar/data/1113678/",
             "https://www.sec.gov/Archives/edgar/data/1113678/index.json",
             "ENUMERATED"),
        )
        for filename, raw in fixture.items():
            p = archive / filename
            p.write_bytes(raw)
            db.execute(
                "INSERT INTO corpus_documents(cik,accession,filename,source_url,"
                "status,sha256,stored_path) VALUES(?,?,?,?,?,?,?)",
                (cik, accession, filename, document_url(cik, accession, filename),
                 "DOWNLOADED", hashlib.sha256(raw).hexdigest(), str(p)),
            )

    class LocalIndex:
        def lookup(self, query):
            assert query == "0001113678"
            return {
                "status": "MATCH",
                "rule": "CIK",
                "candidates": [{
                    "cik": cik, "sec_name": "CONSTELLATION SOFTWARE INC.",
                    "tickers": [], "other_edgar_names": [],
                }],
            }

    monkeypatch.setattr(helix_ma.SecCompanyIndex, "load",
                        lambda **kwargs: LocalIndex())
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", [
        "helix_ma.py", cik, "--skip-fetch", "--db", str(dbpath),
        "--archive-dir", str(archive), "--out-dir", str(out),
        "--lei-index", str(tmp_path / "absent_lei.sqlite"),
        "--analyze-minutes", "2",
    ])
    helix_ma.main()

    report_path = out / cik / "report.json"
    assert report_path.is_file(), "Complete pipeline did not write a report"
    report = json.loads(report_path.read_text())
    assert report["schema"] == "HELIX_MA_REPORT_V1"
    assert report["issuer"]["cik"] == cik
    assert report["run"]["fetch"]["fetch_mode"] == "COMPLETE_ARCHIVE"
    assert report["run"]["fetch"]["pending_filings"] == 0
    assert report["run"]["fetch"]["deferred_documents"] == 0
    assert report["corpus_summary"]["dispositions"].get("ANALYZED") == 2
    assert report["corpus_summary"]["candidate_tiers"], (
        "Expected some extraction from the archived purchase sentence"
    )
    assert report["transactions"], "Expected at least one research acquisition"
    assert all(t.get("status") for t in report["transactions"])
    assert report["complete"]
    assert "not" in report["completeness_definition"].lower()
    assert "acquisition recall" not in report["completeness_definition"].lower() or "not" in report["completeness_definition"].lower()
    assert not report.get("asm_scope_authorized", False)
    assert all(not m.get("asm_scope_authorized", False)
               for t in report["transactions"] for m in t["mentions"])
    assert "exhibit21" in report and "latest_entities" in report["exhibit21"]
    for name in ("summary", "transactions", "mentions", "coverage", "form_yield"):
        p = out / cik / "report_data" / f"{name}.json"
        assert p.is_file(), name
        assert "rows" in json.loads(p.read_text()), name
    stdout = capsys.readouterr().out
    assert "CORPUS COMPLETE (not acquisition recall)" in stdout
    assert "report:" in stdout
    print("HELIX_SMOKE_REPORT " + json.dumps({
        "issuer": report["issuer"]["sec_name"],
        "archived_documents": report["corpus_summary"]["documents"],
        "dispositions": report["corpus_summary"]["dispositions"],
        "candidate_tiers": report["corpus_summary"]["candidate_tiers"],
        "transactions": [{"target": t["target"], "status": t["status"],
                          "date": t["transaction_date"]}
                         for t in report["transactions"]],
        "complete": report["complete"],
        "exhibit21_entities": len(report["exhibit21"]["latest_entities"]),
    }, ensure_ascii=False))
