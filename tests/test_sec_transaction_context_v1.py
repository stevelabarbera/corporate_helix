"""Acceptance examples for experimental context extraction; no production changes."""
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from parsers.sec_transaction_context_v1 import context_observations


class ContextV1Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import spacy
            cls.nlp = spacy.load("en_core_web_sm")
        except (ImportError, OSError) as exc:
            raise unittest.SkipTest(f"spaCy model required: {exc}")

    def test_agreement_then_completion(self):
        agreement = ("On May 20, 2020, the Corporation entered into a binding agreement "
                     "with IJssel B.V. to purchase 100% of the shares of Topicus B.V.")
        text = agreement + " On January 5, 2021, the Corporation completed this transaction."
        prior = [{"start_char": 0, "end_char": len(agreement),
                  "primary_target": "Topicus B.V.", "signal_tier": "WEAK",
                  "reported_date": "May 20, 2020"}]
        rows = context_observations(text, candidates=prior, nlp=self.nlp)
        links = [x for x in rows if x["event_type"] == "LINKED_TRANSACTION_COMPLETION_OBSERVATION"]
        self.assertEqual(len(links), 1, rows)
        self.assertEqual(links[0]["details"]["target_surface"], "Topicus B.V.")
        self.assertIn("January 5, 2021", links[0]["details"]["closing_date"] or "")
        self.assertFalse(links[0]["pivot_eligible"])

    def test_completed_purchase_of_business_segment(self):
        text = ("On May 2, 2022, Constellation, through its wholly-owned subsidiary, "
                "N. Harris Computer Corporation, completed the purchase from Allscripts "
                "Healthcare Solutions of Allscripts' Hospitals and Large Physician Practices "
                "business segment. This business segment now operates under the name Altera.")
        rows = context_observations(text, candidates=[], nlp=self.nlp)
        purchases = [x for x in rows if x["event_type"] == "COMPLETED_BUSINESS_PURCHASE_OBSERVATION"]
        self.assertEqual(len(purchases), 1, rows)
        self.assertIn("business segment", purchases[0]["evidence"])
        self.assertFalse(purchases[0]["asm_scope_authorized"])

    def test_unrelated_completion_is_not_linked(self):
        text = ("The Company plans to purchase Acme Division. "
                "The Company completed its annual financial reporting.")
        prior = [{"start_char": 0, "end_char": 43, "primary_target": "Acme Division", "signal_tier": "WEAK"}]
        self.assertEqual(context_observations(text, candidates=prior, nlp=self.nlp), [])

    def test_option_alone_is_not_a_closing(self):
        text = "The Company holds an option to purchase Acme Division next year."
        self.assertEqual(context_observations(text, candidates=[], nlp=self.nlp), [])


if __name__ == "__main__":
    unittest.main()
