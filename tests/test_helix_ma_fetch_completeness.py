"""Merge gate: comprehensive archival is default and deferred files remain resumable."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from sec_corpus_issuer import fetch_resolved
from helix_ma import fetch_prioritized


def filing(deferred=1):
    return {
        "accession": "0001113678-23-001234",
        "form": "10-K",
        "filing_date": "2023-08-07",
        "listing_status": "ENUMERATED",
        "documents": 2,
        "ready_documents": 2 - deferred,
        "document_states": {"DOWNLOADED": 2 - deferred, "DEFERRED_NON_TEXT": deferred},
    }


class ComprehensiveFetchGate(unittest.TestCase):
    def test_deferred_is_not_resolved_in_complete_mode(self):
        self.assertTrue(fetch_resolved(filing(), include_deferred=True))
        self.assertFalse(fetch_resolved(filing(), include_deferred=False))
        self.assertTrue(fetch_resolved(filing(0), include_deferred=False))

    def test_complete_revisits_deferred_document(self):
        f = filing()
        with patch("sec_corpus_issuer.inventory", side_effect=[[f], [filing(0)]]), \
             patch("sec_corpus_fetch.SecFetcher") as fetcher, \
             patch("sec_corpus_fetch.fetch_accession", return_value={"documents_downloaded": 1}) as fetch:
            result = fetch_prioritized("unused.sqlite", "0001113678", "Test mail@test.invalid",
                                       "unused", 1, 0.1)
        self.assertEqual(result["fetch_mode"], "COMPLETE_ARCHIVE")
        self.assertEqual(result["deferred_documents"], 0)
        self.assertEqual(result["pending_filings"], 0)
        fetch.assert_called_once()
        self.assertFalse(fetch.call_args.kwargs["defer_non_text"])
        fetcher.assert_called_once()

    def test_fast_mode_preserves_deferral_for_explicit_choice(self):
        f = filing()
        with patch("sec_corpus_issuer.inventory", return_value=[f]), \
             patch("sec_corpus_fetch.SecFetcher"), \
             patch("sec_corpus_fetch.fetch_accession") as fetch:
            result = fetch_prioritized("unused.sqlite", "0001113678", "Test mail@test.invalid",
                                       "unused", 1, 0.1, fast_fetch=True)
        self.assertEqual(result["fetch_mode"], "FAST_DEFER_NON_TEXT")
        self.assertEqual(result["deferred_documents"], 1)
        self.assertEqual(result["pending_filings"], 0)
        fetch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
