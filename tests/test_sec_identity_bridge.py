"""Offline safety checks for auditable LEI/CIK identity bridging."""
from __future__ import annotations

import csv
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))

from sec_identity_bridge import lookup_crosswalk, normalize_cik, resolve_sec_identity


class IdentityBridgeTests(unittest.TestCase):
    def write_csv(self, rows):
        temp = tempfile.TemporaryDirectory()
        path = Path(temp.name) / "bridge.csv"
        with path.open("w", newline="", encoding="utf-8") as fp:
            out = csv.DictWriter(fp, fieldnames=[
                "lei", "cik", "verification_status", "evidence_url",
            ])
            out.writeheader()
            out.writerows(rows)
        self.addCleanup(temp.cleanup)
        return str(path)

    def test_verified_leicik_with_evidence(self):
        path = self.write_csv([{
            "lei": "ABC", "cik": "1110783",
            "verification_status": "VERIFIED",
            "evidence_url": "https://www.sec.gov/example",
        }])
        result = lookup_crosswalk("abc", path)
        self.assertEqual(result["cik"], "0001110783")
        self.assertEqual(result["status"], "VERIFIED_CROSSWALK")

    def test_conflicting_cik_never_resolves(self):
        path = self.write_csv([
            {"lei": "ABC", "cik": "1110783", "verification_status": "VERIFIED",
             "evidence_url": "https://www.sec.gov/example"},
            {"lei": "ABC", "cik": "1000001", "verification_status": "CANDIDATE",
             "evidence_url": ""},
        ])
        result = resolve_sec_identity("Company", "ABC", "Agent",
                                      crosswalk_path=path,
                                      ticker_lookup=lambda n,a: "1110783")
        self.assertEqual(result["status"], "AMBIGUOUS_CROSSWALK")
        self.assertIsNone(result["cik"])

    def test_missing_evidence_stays_unverified(self):
        path = self.write_csv([{
            "lei": "ABC", "cik": "1110783",
            "verification_status": "VERIFIED", "evidence_url": "",
        }])
        self.assertEqual(lookup_crosswalk("ABC", path)["status"],
                         "UNVERIFIED_CROSSWALK")

    def test_ticker_lookup_candidate_not_verified(self):
        result = resolve_sec_identity("A Corp", "ABC", "Agent",
                                      ticker_lookup=lambda n,a: "2095096")
        self.assertEqual(result["cik"], "0002095096")
        self.assertFalse(result["identity_verified_lei_cik"])
        self.assertEqual(result["status"], "TICKER_EXACT_NAME_CANDIDATE")

    def test_no_match_is_not_fabricated(self):
        result = resolve_sec_identity("Missing", "ABC", "Agent",
                                      ticker_lookup=lambda n,a: None)
        self.assertEqual(result["status"], "NO_SEC_IDENTITY")
        self.assertIsNone(result["cik"])

    def registrant_csv(self, rows):
        temp = tempfile.TemporaryDirectory()
        path = Path(temp.name) / "registrants.csv"
        with path.open("w", newline="", encoding="utf-8") as fp:
            out = csv.DictWriter(fp, fieldnames=["cik", "name", "source_url"])
            out.writeheader()
            out.writerows(rows)
        self.addCleanup(temp.cleanup)
        return str(path)

    def test_unlisted_foreign_registrant_candidate_is_not_lei_verified(self):
        path = self.registrant_csv([{
            "cik": "1234567", "name": "Example Foreign AG",
            "source_url": "https://www.sec.gov/Archives/edgar/data/1234567/",
        }])
        result = resolve_sec_identity(
            "Example Foreign AG", "EXAMPLE-LEI", "Agent",
            registrant_index_path=path, ticker_lookup=lambda n, a: None,
        )
        self.assertEqual(result["status"], "REGISTRANT_NAME_CANDIDATE")
        self.assertEqual(result["cik"], "0001234567")
        self.assertFalse(result["identity_verified_lei_cik"])
        self.assertEqual(result["identity_method"], "SEC_REGISTRANT_INDEX_EXACT_NAME")

    def test_registrant_ambiguity_fails_closed(self):
        path = self.registrant_csv([
            {"cik": "1234567", "name": "Example Foreign AG",
             "source_url": "https://www.sec.gov/Archives/edgar/data/1234567/"},
            {"cik": "2345678", "name": "Example Foreign AG",
             "source_url": "https://www.sec.gov/Archives/edgar/data/2345678/"},
        ])
        result = resolve_sec_identity(
            "Example Foreign AG", "EXAMPLE-LEI", "Agent",
            registrant_index_path=path, ticker_lookup=lambda n, a: None,
        )
        self.assertEqual(result["status"], "AMBIGUOUS_SEC_REGISTRANT")
        self.assertIsNone(result["cik"])
        self.assertEqual(len(result["candidates"]), 2)

    def test_registrant_and_ticker_conflict_fails_closed(self):
        path = self.registrant_csv([{
            "cik": "1234567", "name": "Example Foreign AG",
            "source_url": "https://www.sec.gov/Archives/edgar/data/1234567/",
        }])
        result = resolve_sec_identity(
            "Example Foreign AG", "EXAMPLE-LEI", "Agent",
            registrant_index_path=path, ticker_lookup=lambda n, a: "2345678",
        )
        self.assertEqual(result["status"], "AMBIGUOUS_SEC_REGISTRANT")
        self.assertIsNone(result["cik"])

    def test_live_target_collision_retains_research_without_lei_verification(self):
        path = self.registrant_csv([
            {"cik": "27419", "name": "TARGET CORP",
             "source_url": "https://www.sec.gov/Archives/edgar/data/27419/a.txt"},
            {"cik": "1586554", "name": "Target Group Inc.",
             "source_url": "https://www.sec.gov/Archives/edgar/data/1586554/b.txt"},
        ])
        result = resolve_sec_identity(
            "Target Corporation", None, "Agent",
            registrant_index_path=path, ticker_lookup=lambda n, a: "27419"
        )
        self.assertEqual(result["cik"], "0000027419")
        self.assertEqual(result["status"], "TICKER_CANDIDATE_WITH_LOOSE_NAME_COLLISIONS")
        self.assertEqual(result["collision_ciks"], ["0001586554"])
        self.assertTrue(result["identity_review_required"])
        self.assertFalse(result["identity_verified_lei_cik"])
        self.assertEqual(len(result["candidates"]), 2)

    def test_two_strict_cik_name_matches_still_block(self):
        path = self.registrant_csv([
            {"cik": "27419", "name": "TARGET CORP",
             "source_url": "https://www.sec.gov/Archives/edgar/data/27419/a.txt"},
            {"cik": "1586554", "name": "Target Corporation",
             "source_url": "https://www.sec.gov/Archives/edgar/data/1586554/b.txt"},
        ])
        result = resolve_sec_identity(
            "Target Corporation", None, "Agent",
            registrant_index_path=path, ticker_lookup=lambda n, a: "27419"
        )
        self.assertEqual(result["status"], "AMBIGUOUS_SEC_REGISTRANT")
        self.assertIsNone(result["cik"])

    def test_no_ticker_strict_match_does_not_choose_from_ambiguity(self):
        path = self.registrant_csv([
            {"cik": "27419", "name": "TARGET CORP",
             "source_url": "https://www.sec.gov/Archives/edgar/data/27419/a.txt"},
            {"cik": "1586554", "name": "Target Group Inc.",
             "source_url": "https://www.sec.gov/Archives/edgar/data/1586554/b.txt"},
        ])
        result = resolve_sec_identity(
            "Target Corporation", None, "Agent",
            registrant_index_path=path, ticker_lookup=lambda n, a: None
        )
        self.assertEqual(result["status"], "AMBIGUOUS_SEC_REGISTRANT")
        self.assertIsNone(result["cik"])

    def test_verified_crosswalk_precedes_registrant_conflicts(self):
        crosswalk = self.write_csv([{
            "lei": "EXAMPLE", "cik": "1234567",
            "verification_status": "VERIFIED",
            "evidence_url": "https://www.sec.gov/Archives/edgar/data/1234567/",
        }])
        path = self.registrant_csv([{
            "cik": "2345678", "name": "Example Foreign AG",
            "source_url": "https://www.sec.gov/Archives/edgar/data/2345678/",
        }])
        result = resolve_sec_identity(
            "Example Foreign AG", "EXAMPLE", "Agent",
            crosswalk_path=crosswalk, registrant_index_path=path,
            ticker_lookup=lambda n, a: None,
        )
        self.assertEqual(result["status"], "VERIFIED_CROSSWALK")
        self.assertEqual(result["cik"], "0001234567")

    def test_invalid_registrant_source_not_accepted(self):
        path = self.registrant_csv([{
            "cik": "1234567", "name": "Example Foreign AG",
            "source_url": "https://example.com/not-sec",
        }])
        result = resolve_sec_identity(
            "Example Foreign AG", None, "Agent",
            registrant_index_path=path, ticker_lookup=lambda n, a: None,
        )
        self.assertEqual(result["status"], "NO_SEC_IDENTITY")

    def test_selected_registrant_still_preserves_research_inventory(self):
        path = self.registrant_csv([{
            "cik": "2074122", "name": "Constellation Software Inc./ADR",
            "source_url": "https://www.sec.gov/Archives/edgar/data/2074122/filing.txt",
        }])
        result = resolve_sec_identity(
            "Constellation Software", None, "Agent",
            registrant_index_path=path, ticker_lookup=lambda n, a: None,
        )
        self.assertEqual(result["cik"], "0002074122")
        self.assertEqual(result["candidates"][0]["cik"], "0002074122")
        self.assertFalse(result["identity_verified_lei_cik"])

    def test_selected_ticker_keeps_other_name_candidates_for_research(self):
        path = self.registrant_csv([{
            "cik": "27419", "name": "Target Corporation",
            "source_url": "https://www.sec.gov/Archives/edgar/data/27419/a.txt",
        }])
        result = resolve_sec_identity(
            "Target Corporation", None, "Agent",
            registrant_index_path=path, ticker_lookup=lambda n, a: "27419",
        )
        self.assertEqual(result["status"], "TICKER_EXACT_NAME_CANDIDATE")
        self.assertEqual(result["candidates"][0]["cik"], "0000027419")
        self.assertFalse(result["identity_verified_lei_cik"])

    def test_malformed_cik_rejected(self):
        for value in ["LEI-ABC", "0", "12345678901", "1a2"]:
            self.assertIsNone(normalize_cik(value))


if __name__ == "__main__":
    unittest.main()
