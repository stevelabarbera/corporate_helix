"""Targeted regression cases drawn from real Constellation SEC exhibit structure."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"code"))
from parsers.sec_dated_share_purchase import detect_dated_corporate_share_purchases as detect

TSS = ("On December 31, 2013, the Company acquired 100% of the shares of "
       "Netherlands based Total Specific Solutions (TSS) B.V. (“TSS”).")
WIDEORBIT = ("On February 23, 2023, the Company purchased 100% of the shares "
             "of WideOrbit, a US-based vertical market software provider.")

class DatedSharePurchaseTests(unittest.TestCase):
    def test_real_constellation_grammar(self):
        rows = detect("Annual information form. " + TSS + " Next paragraph. " + WIDEORBIT)
        self.assertEqual(len(rows),2)
        self.assertEqual(rows[0]["reported_date"],"December 31, 2013")
        self.assertEqual(rows[0]["target_name_candidate"],"Total Specific Solutions (TSS) B.V")
        self.assertEqual(rows[1]["reported_date"],"February 23, 2023")
        self.assertEqual(rows[1]["target_name_candidate"],"WideOrbit")
        for row in rows:
            self.assertEqual(row["review_status"],"REVIEW")
            self.assertFalse(row["pivot_eligible"])
            self.assertFalse(row["asm_scope_authorized"])
            self.assertFalse(row["ownership_current_verified"])
            self.assertEqual(row["evidence"],
                             ("Annual information form. " + TSS + " Next paragraph. " + WIDEORBIT)[row["start_char"]:row["end_char"]])
    def test_generic_strategy_subsidiary_table_debentures_and_stock_are_not_events(self):
        text = (
            "We seek acquisitions and acquire software businesses. "
            "WideOrbit LLC USA (Delaware). "
            "acQuire Technology Solutions Pty Ltd Australia. "
            "On October 1, 2014 the Company purchased C$96 million of debentures. "
            "On January 12, 2020, the Company purchased 100% of the shares of common shares. "
            "The Company purchased shares on the open market."
        )
        self.assertEqual(detect(text),[])
    def test_minority_share_transaction_not_mislabeled_without_explicit_grammar(self):
        text = ("The Minority Owners acquired 33.29% of the voting interests in "
                "Constellation Software Netherlands Holdings Cooperatief U.A.")
        self.assertEqual(detect(text),[])
    def test_future_proposal_and_undated_acquisition_are_not_completed(self):
        text = ("On May 1, 2025, the Company will purchase 100% of the shares of Future Inc. "
                "The Company purchased 100% of the shares of Legacy Inc.")
        self.assertEqual(detect(text),[])
if __name__=="__main__":
    unittest.main()
