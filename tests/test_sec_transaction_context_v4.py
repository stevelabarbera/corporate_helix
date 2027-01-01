"""V4 closing links, from real SEC sentences (Constellation, CrowdStrike, Signet)."""
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))

try:
    import spacy
    NLP = spacy.load("en_core_web_sm")
except Exception:  # pragma: no cover
    NLP = None

from parsers.sec_transaction_context_v4 import link_completions, as_completion_candidate


def _obs(text, target, date, anchor):
    s = text.index(anchor)
    c = {"signal_tier": "ANNOUNCED", "primary_target": target, "reported_date": date,
         "start_char": s, "end_char": s + len(anchor), "evidence": anchor, "source": {"form": "10-Q"}}
    return link_completions(text, [c], NLP)


@unittest.skipIf(NLP is None, "en_core_web_sm not installed")
class V4(unittest.TestCase):
    def test_topicus_closing_linked(self):
        a = ("On May 20, 2020, the Corporation entered into a binding agreement, subject to certain closing conditions, "
             "with IJssel B.V. (the “Seller”) to purchase 100% of the shares of Topicus B.V.")
        o = _obs(a + " On January 5, 2021, the transaction closed.", "Topicus B.V.", "May 20, 2020", a)
        self.assertEqual((o[0]["status"], o[0]["closing_date"]), ("COMPLETED", "January 5, 2021"))
        m = as_completion_candidate(o[0])
        self.assertEqual((m["signal_tier"], m["reported_date"]), ("STRONG", "January 5, 2021"))

    def test_dreadnode_closing_linked(self):
        a = ("On October 28, 2026, we entered into a definitive agreement to acquire 100% of the equity interest "
             "of Dreadnode, Inc., a leader in automated AI security testing.")
        o = _obs(a + " The acquisition closed on November 20, 2026.", "Dreadnode, Inc.", "October 28, 2026", a)
        self.assertEqual((o[0]["status"], o[0]["closing_date"]), ("COMPLETED", "November 20, 2026"))

    def test_expected_closing_is_pending_not_completed(self):
        a = "On October 29, 2026, the Company entered into a definitive agreement to acquire Fiddler Labs, Inc."
        o = _obs(a + " The acquisition is expected to close in the fourth quarter of fiscal 2027, subject to customary "
                 "closing conditions.", "Fiddler Labs, Inc.", "October 29, 2026", a)
        self.assertEqual(o[0]["status"], "PENDING")
        self.assertIsNone(o[0]["closing_date"])
        self.assertIsNone(as_completion_candidate(o[0]))
        o = _obs(a + " We anticipate that the transaction will close in the second half of fiscal 2028.",
                 "Fiddler Labs, Inc.", "October 29, 2026", a)
        self.assertEqual(o[0]["status"], "PENDING")

    def test_closing_before_agreement_flagged(self):
        a = "On August 19, 2022, Sterling Jewelers Inc. entered into an agreement to acquire Blue Nile."
        o = _obs(a + " The transaction was completed on August 5, 2022.", "Blue Nile", "August 19, 2022", a)
        self.assertEqual(o[0]["status"], "DATE_ORDER_CONFLICT")
        self.assertIsNone(as_completion_candidate(o[0]))

    def test_other_company_acquisition_does_not_link(self):
        a = "On March 1, 2025, we entered into an agreement to acquire Alpha Corp."
        o = _obs(a + " The acquisition of Beta Inc. closed on April 2, 2025.", "Alpha Corp.", "March 1, 2025", a)
        self.assertEqual(o, [])

    def test_vague_period_is_undated(self):
        a = "On March 1, 2025, we entered into an agreement to acquire Alpha Corp."
        o = _obs(a + " The acquisition closed during the second quarter.", "Alpha Corp.", "March 1, 2025", a)
        self.assertEqual(o[0]["status"], "COMPLETED_UNDATED")

    def test_past_closing_with_post_closing_adjustments_is_completed(self):
        a = "On October 29, 2021, the Company entered into an agreement to acquire Secure Circle LLC."
        o = _obs(a + " The acquisition of Secure Circle closed on November 29, 2021 and the Company paid approximately "
                 "$60.8 million in cash subject to customary net working capital and purchase price adjustments.",
                 "Secure Circle LLC", "October 29, 2021", a)
        self.assertEqual((o[0]["status"], o[0]["closing_date"]), ("COMPLETED", "November 29, 2021"))
        o = _obs(a + " The transaction is subject to regulatory approval and closing conditions.", "Secure Circle LLC", "October 29, 2021", a)
        self.assertEqual(o, []) if not o else self.assertNotEqual(o[0]["status"], "COMPLETED")

    def test_negated(self):
        a = "On March 1, 2025, we entered into an agreement to acquire Alpha Corp."
        o = _obs(a + " The transaction did not close.", "Alpha Corp.", "March 1, 2025", a)
        self.assertEqual(o[0]["status"], "NOT_COMPLETED")


if __name__ == "__main__":
    unittest.main()
