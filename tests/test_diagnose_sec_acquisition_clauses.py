"""Acquisition-clause diagnostics are source-preserving and non-inferential."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"code"))
from diagnose_sec_acquisition_clauses import diagnostic

class AcquisitionClauseDiagnosticTests(unittest.TestCase):
    def test_witnesses_country_descriptor_and_legal_name_handoff(self):
        text = ("On December 31, 2013, the Company acquired 100% of the shares "
                "of Netherlands based Total Specific Solutions (TSS) B.V. "
                "The material subsidiaries are listed separately.")
        result = diagnostic(text)
        self.assertEqual(result["total_verb_occurrences"],1)
        row = result["clauses"][0]
        self.assertTrue(row["existing_acquisition_trigger_nearby"])
        self.assertTrue(row["target_window_after_trigger"].startswith("Netherlands based"))
        self.assertEqual(row["date_in_context"],"On December 31, 2013")
        self.assertFalse(any(row["entity_pattern_matches_at_target_start"].values()))
    def test_target_offset_after_long_document_prefix(self):
        text = "TABLE OF CONTENTS " + "Z" * 33000 + (
            "On December 31, 2013, the Company acquired 100% of the shares "
            "of Netherlands based Total Specific Solutions (TSS) B.V.")
        result = diagnostic(text)
        self.assertEqual(result["total_verb_occurrences"], 1)
        row = result["clauses"][0]
        self.assertTrue(row["existing_acquisition_trigger_nearby"])
        self.assertTrue(row["target_window_after_trigger"].startswith(
            "Netherlands based Total Specific Solutions"))
        self.assertNotIn("TABLE OF CONTENTS", row["target_window_after_trigger"])

    def test_trigger_must_contain_the_target_verb(self):
        text = ("The Company acquired Alpha Inc. In a separate matter, "
                "we purchased assets for cash.")
        rows = diagnostic(text)["clauses"]
        self.assertTrue(rows[0]["existing_acquisition_trigger_nearby"])
        self.assertFalse(rows[1]["existing_acquisition_trigger_nearby"])

    def test_does_not_infer_transaction_from_subsidiary_listing(self):
        result = diagnostic("WideOrbit LLC USA (Delaware). Total Specific Solutions B.V.")
        self.assertEqual(result["total_verb_occurrences"],0)
        self.assertEqual(result["clauses"],[])
    def test_limits_output_but_retains_full_occurrence_count(self):
        result = diagnostic("The Company acquired X. " * 8,cap=2)
        self.assertEqual(result["total_verb_occurrences"],8)
        self.assertEqual(result["returned"],2)
        with self.assertRaises(ValueError): diagnostic("acquired",cap=0)

if __name__=="__main__":
    unittest.main()
