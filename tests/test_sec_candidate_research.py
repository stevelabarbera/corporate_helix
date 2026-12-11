"""Offline regression tests: branch every plausible SEC CIK, keep trust separate."""
from __future__ import annotations
import sys
import unittest
import sqlite3
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from sec_candidate_research import plan_candidates, research_candidates, enrich_form_evidence
from iterative_expansion import HelixFact


class CandidateResearchTests(unittest.TestCase):
    def test_cvc_branches_even_when_resolver_refuses_cik(self):
        probe = {
            "status": "NO_SEC_IDENTITY", "cik": None,
            "ticker_candidate_cik": "2120046",
            "identity_candidates": [{
                "cik": "2093695", "registrant_name": "CVC Capital Partners plc",
                "source": "SEC_SQLITE_INDEX", "evidence_url": "https://www.sec.gov/cvc",
            }],
        }
        called = []
        def fetch(cik):
            called.append(cik)
            return {"filings": [{"accession": cik, "sections": [{"text": "x"}]}]}
        def extract(name, payload):
            return [HelixFact(fact_type="LEGAL_ENTITY", value="Research lead",
                              source="EDGAR_MA", status="REVIEW",
                              pivot_eligible=False, evidence=[{"accession": payload["filings"][0]["accession"]}])]
        result = research_candidates("CVC Capital Partners", probe, max_additional=3,
                                     fetch_fn=fetch, extract_fn=extract)
        self.assertEqual(set(called), {"0002120046", "0002093695"})
        self.assertEqual(result["investigated_additional"], 2)
        self.assertTrue(result["policy"]["research_leads_not_graph_facts"])
        for c in result["candidates"]:
            self.assertEqual(c["ma_leads"][0]["source_cik"], c["cik"])
            self.assertEqual(c["ma_leads"][0]["status"], "REVIEW")
            self.assertFalse(c["ma_leads"][0]["pivot_eligible"])

    def test_primary_reused_without_second_fetch_and_alternates_still_researched(self):
        probe = {
            "status": "FILINGS_RETRIEVED", "cik": "27419",
            "filings_retrieved": 23, "sections_retrieved": 107,
            "identity_candidates": [{"cik": "27419", "source": "SEC_SQLITE_INDEX"},
                                    {"cik": "1586554", "source": "SEC_SQLITE_INDEX"}],
        }
        called = []
        result = research_candidates("Target Corporation", probe,
                                     max_additional=1,
                                     fetch_fn=lambda cik: (called.append(cik) or {"filings": []}))
        self.assertEqual(called, ["0001586554"])
        self.assertEqual(result["candidates"][0]["research_status"], "REUSED_PRIMARY")
        self.assertEqual(result["candidates"][0]["sections_retrieved"], 107)

    def test_budget_defers_without_discard_and_deduplicates(self):
        probe = {
            "cik": None, "status": "NO_SEC_IDENTITY",
            "ticker_candidate_cik": "111",
            "identity_candidates": [{"cik": "111", "source": "SEC_NAME"},
                                    {"cik": "222", "source": "SEC_NAME"},
                                    {"cik": "333", "source": "SEC_NAME"}],
        }
        result = research_candidates("Company", probe, max_additional=1,
                                     fetch_fn=lambda cik: {"filings": []})
        self.assertEqual(len(result["candidates"]), 3)
        self.assertEqual(result["investigated_additional"], 1)
        self.assertEqual(result["deferred"], 2)
        self.assertEqual(result["candidates"][0]["sources"],
                         ["SEC_TICKER_CANDIDATE", "SEC_NAME"])

    def test_error_one_cik_does_not_stop_other(self):
        probe = {"status": "NO_SEC_IDENTITY", "identity_candidates": [
            {"cik": "111"}, {"cik": "222"},
        ]}
        def fetch(cik):
            if cik == "0000000111":
                raise RuntimeError("synthetic SEC failure")
            return {"filings": []}
        result = research_candidates("Company", probe, max_additional=2,
                                     fetch_fn=fetch)
        self.assertEqual([r["research_status"] for r in result["candidates"]],
                         ["RESEARCH_ERROR", "NO_QUALIFYING_MA_FILINGS"])

    def test_form_evidence_separates_adr_and_issuer_reporting(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sec.sqlite"
            with sqlite3.connect(path) as conn:
                conn.execute("CREATE TABLE sec_filing_refs(cik TEXT, form TEXT)")
                conn.executemany(
                    "INSERT INTO sec_filing_refs(cik,form) VALUES (?,?)",
                    [("0002074122", "F-6"), ("0001113678", "20-F"),
                     ("0002093695", "D")],
                )
            candidates = [
                {"cik": "0002074122", "registrant_names": ["Constellation Software Inc./ADR"]},
                {"cik": "0001113678", "registrant_names": ["Constellation Software Inc"]},
                {"cik": "0002093695", "registrant_names": ["CVC Capital Partners plc"]},
            ]
            result = enrich_form_evidence(candidates, str(path))
            self.assertEqual(result[0]["filing_role_evidence"],
                             "ADR_DEPOSITARY_PROGRAM_CANDIDATE")
            self.assertEqual(result[1]["filing_role_evidence"],
                             "ISSUER_REPORTING_FORMS_OBSERVED")
            self.assertEqual(result[2]["filing_role_evidence"],
                             "FORM_D_OFFERING_ONLY_OBSERVED")

    def test_zero_budget_preserves_all_leads(self):
        probe = {"cik": None, "ticker_candidate_cik": "111",
                 "identity_candidates": [{"cik": "222"}]}
        planned = plan_candidates(probe, max_additional=0)
        self.assertEqual([r["research_status"] for r in planned],
                         ["DEFERRED_BUDGET", "DEFERRED_BUDGET"])


if __name__ == "__main__":
    unittest.main()
