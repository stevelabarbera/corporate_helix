"""Experimental V2 enrichment acceptance tests; require spaCy dependency model."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from parsers.sec_transaction_context_v2 import enrich_context


class TransactionRoleV2Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import spacy
            cls.nlp = spacy.load("en_core_web_sm")
        except (ImportError, OSError) as exc:
            raise unittest.SkipTest(f"spaCy model required: {exc}")

    def test_allscripts_roles_are_source_grounded_candidates(self):
        text = (
            "On May 2, 2022, Constellation, through its wholly-owned subsidiary, "
            "N. Harris Computer Corporation, completed the purchase from Allscripts "
            "Healthcare Solutions of Allscripts' Hospitals and Large Physician "
            "Practices business segment."
        )
        rows = enrich_context(text, candidates=[], nlp=self.nlp)
        purchases = [r for r in rows if r["event_type"] == "COMPLETED_BUSINESS_PURCHASE_OBSERVATION"]
        self.assertEqual(len(purchases), 1, rows)
        details = purchases[0]["details"]
        self.assertEqual(purchases[0]["detector_version"], "SEC_TRANSACTION_CONTEXT_V2")
        # The source names Constellation as parent and N. Harris as the
        # acquiring subsidiary. spaCy's grammatical subject may be the
        # subsidiary, which is valid evidence; do NOT force the parent
        # name into the direct-buyer field just to satisfy a test.
        self.assertIn("N. Harris Computer Corporation", details["buyer_surface"] or "",
                      "Acquiring subsidiary not recovered from source syntax")
        self.assertIn("Constellation", purchases[0]["evidence"],
                      "Parent context must survive in original source evidence")
        self.assertTrue(
            any("Allscripts" in n for n in details["seller_surfaces"]), details
        )
        self.assertTrue(
            any("Allscripts' Hospitals and Large Physician Practices business segment" in n
                for n in details["asset_candidate_surfaces"]), details
        )
        self.assertFalse(details["roles_verified"])
        self.assertFalse(purchases[0]["pivot_eligible"])

    def test_table_before_actual_purchase_does_not_bleed_into_evidence(self):
        text = (
            "For the three months ended March 31, 2023 \\n"
            " Revenue 3% 8% 1% 5% \\n"
            " Acquisition of business segment from Newline Software \\n"
            " On May 2, 2022, Parent Corporation, through its subsidiary, "
            "Delivery Systems Inc., completed the purchase from Newline Software "
            "of Newline Software's Hospitals and Large Physician Practices business segment."
        )
        rows = enrich_context(text, candidates=[], nlp=self.nlp)
        purchases = [r for r in rows if r["event_type"] == "COMPLETED_BUSINESS_PURCHASE_OBSERVATION"]
        self.assertEqual(len(purchases), 1, rows)
        row = purchases[0]
        self.assertNotIn("Revenue 3%", row["evidence"])
        self.assertIn("May 2, 2022", row["evidence"])
        self.assertIn("Newline Software's Hospitals and Large Physician Practices business segment",
                      row["details"]["asset_candidate_surfaces"])

    def test_topicus_link_remains_review_only(self):
        agreement = ("On May 20, 2020, the Corporation entered into a binding agreement "
                     "with IJssel B.V. to purchase 100% of Topicus B.V.")
        text = agreement + " On January 5, 2021, the Corporation completed this transaction."
        candidates = [{"start_char": 0, "primary_target": "Topicus B.V.",
                       "signal_tier": "WEAK", "reported_date": "May 20, 2020"}]
        rows = enrich_context(text, candidates=candidates, nlp=self.nlp)
        self.assertEqual(len(rows), 1, rows)
        self.assertEqual(rows[0]["details"]["closing_date"], "January 5, 2021")
        self.assertFalse(rows[0]["details"]["roles_verified"])

    def test_non_purchase_completion_does_not_become_business_acquisition(self):
        text = "Allscripts completed its financial report for the acquired business segment."
        self.assertEqual(enrich_context(text, candidates=[], nlp=self.nlp), [])


if __name__ == "__main__":
    unittest.main()
