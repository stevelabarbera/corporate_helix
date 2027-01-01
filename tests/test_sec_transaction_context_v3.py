"""V3 focused-clause role extraction; preserves full original evidence."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from parsers.sec_transaction_context_v3 import enrich_focused_context


class ContextV3Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import spacy
            cls.nlp = spacy.load("en_core_web_sm")
        except (ImportError, OSError) as exc:
            raise unittest.SkipTest(f"Model unavailable: {exc}")

    def test_original_sec_table_bleed_does_not_erase_acquirer(self):
        # Preserve the observed real SEC sentence shape, including the
        # preceding table and curly-quoted Allscripts alias.
        text = (
            "For the three months ended March 31, 2023 \n"
            " Constellation\nSoftware Inc.\n(excluding Topicus\n& Lumine) "
            "Topicus Lumine Consolidated \n Licenses\n -7 % -12 % 0 % -7 % \n"
            " Professional services\n -4 % 7 % -5 % 3 % \n"
            " Hardware and other\n 2 % -29 % 33 % 2 % \n"
            " Maintenance and other recurring\n 6 % 10 % 1 % 6 % \n"
            " Revenue\n 3 % 8 % 1 % 5 % \n"
            " Acquisition of business segment from Allscripts Healthcare Solutions \n"
            " On May 2, 2022, Constellation, through its wholly-owned subsidiary, "
            "N. Harris Computer Corporation, completed the purchase from "
            "Allscripts Healthcare Solutions (“Allscripts”) of Allscripts’ "
            "Hospitals and Large Physician Practices business segment."
        )
        rows = enrich_focused_context(text, candidates=[], nlp=self.nlp)
        purchases = [
            r for r in rows
            if r["event_type"] == "COMPLETED_BUSINESS_PURCHASE_OBSERVATION"
        ]
        self.assertEqual(len(purchases), 1, rows)
        row = purchases[0]
        details = row["details"]
        self.assertEqual(details["focus_parse_status"], "PARSED")
        self.assertEqual(details["buyer_surface"], "N. Harris Computer Corporation")
        self.assertIn("Allscripts Healthcare Solutions", details["seller_surfaces"])
        self.assertIn(
            "Allscripts’ Hospitals and Large Physician Practices business segment",
            details["asset_candidate_surfaces"],
        )
        self.assertIn("Revenue", details["source_context_evidence"])
        self.assertNotIn("Revenue", details["source_focus_evidence"])
        self.assertTrue(
            text[details["source_context_start_char"]:details["source_context_end_char"]]
            == details["source_context_evidence"]
        )
        self.assertEqual(text[row["start_char"]:row["end_char"]], row["evidence"])
        self.assertFalse(row["roles_verified"] if "roles_verified" in row else details["roles_verified"])
        self.assertFalse(row["asm_scope_authorized"])
        self.assertFalse(row["pivot_eligible"])

    def test_negated_purchase_is_preserved_but_not_closed(self):
        text = (
            "On March 5, 2020, Acme did not complete the purchase from Beta "
            "of Beta's software business segment."
        )
        rows = enrich_focused_context(text, candidates=[], nlp=self.nlp)
        self.assertEqual(len(rows), 1, rows)
        self.assertEqual(
            rows[0]["event_type"],
            "NEGATED_BUSINESS_PURCHASE_COMPLETION_OBSERVATION",
        )
        self.assertTrue(rows[0]["details"]["negated_completion"])
        self.assertEqual(rows[0]["evidence"], text)
        self.assertFalse(rows[0]["pivot_eligible"])
        self.assertFalse(rows[0]["ownership_current_verified"])

    def test_option_does_not_become_purchase(self):
        text = "Constellation may buy the Hospitals division after 2029."
        self.assertEqual(enrich_focused_context(text, candidates=[], nlp=self.nlp), [])


if __name__ == "__main__":
    unittest.main()
