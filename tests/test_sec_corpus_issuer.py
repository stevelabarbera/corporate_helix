"""Issuer-wide scheduling: no filing exclusions, bounded work, safe resumption."""
import hashlib
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from sec_corpus_manifest import initialize
from sec_corpus_analyze_batch import SCHEMA, analysis_key
from sec_corpus_issuer import inventory, run_issuer

CIK = "0001113678"
ACC1 = "0001193125-23-205060"
ACC2 = "0001193125-22-000001"
ACC3 = "0001193125-21-000001"

class IssuerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = self.root / "corpus.sqlite"
        self.key = analysis_key("en_core_web_sm", False, 11000, 350)
        with sqlite3.connect(self.db) as db:
            initialize(db)
            db.executescript(SCHEMA)
            for accession, year, form, status in [
                (ACC1, "2023", "F-7", "ENUMERATED"),
                (ACC2, "2022", "4", "PENDING"),
                (ACC3, "2021", "F-X", "PENDING")]:
                db.execute(
                    "INSERT INTO corpus_filings (cik,accession,form,filing_date,"
                    "source_url,source_index_url,listing_status)"
                    " VALUES(?,?,?,?,?,?,?)",
                    (CIK, accession, form, year+"-08-07", "url", "index", status))
            for filename, state in [("text.htm", "DOWNLOADED"),
                                    ("image.jpg", "DOWNLOADED"),
                                    ("yet.txt", "PENDING")]:
                db.execute(
                    "INSERT INTO corpus_documents "
                    "(cik,accession,filename,source_url,status,sha256,stored_path) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (CIK, ACC1, filename, "url", state,
                     hashlib.sha256(filename.encode()).hexdigest(), "placeholder"))

    def test_status_includes_all_filings_and_unfinished_documents(self):
        result = run_issuer(self.db, CIK, mode="status")
        self.assertEqual(result["total_filing_inventory"], 3)
        self.assertEqual(result["document_count_in_inventory"], 3)
        self.assertEqual(result["ready_documents"], 2)
        self.assertEqual(result["filing_listing_states"], {"PENDING": 2, "ENUMERATED": 1})
        self.assertEqual(len(result["filings"]), 3)

    def test_fetch_works_on_filing_including_non_ma_forms_and_is_bounded(self):
        observed = []
        def fake_fetch(db, cik, accession, archive, fetcher, **kwargs):
            observed.append((accession, kwargs["max_documents"]))
            return {"accession": accession}
        with patch("sec_corpus_issuer.SecFetcher") as factory, patch(
                "sec_corpus_issuer.fetch_accession", side_effect=fake_fetch):
            result = run_issuer(self.db, CIK, mode="fetch", sec_user_agent="Agent researcher@sample.org",
                                max_accessions=2, max_documents_per_accession=3)
            self.assertEqual(factory.call_count, 1)
        self.assertEqual(len(observed), 2)
        self.assertEqual(observed[0][0], ACC3)
        self.assertEqual(observed[1][0], ACC2)
        self.assertTrue(all(x[1] == 3 for x in observed))
        self.assertEqual(result["remaining_accessions_to_visit"], 1)

    def test_analysis_schedules_only_ready_and_retries_failed(self):
        with sqlite3.connect(self.db) as db:
            db.execute(
                "INSERT INTO corpus_document_analysis "
                "(cik,accession,filename,analysis_key,source_sha256,"
                "disposition,analyzed_at) VALUES(?,?,?,?,?,?,?)",
                (CIK, ACC1, "text.htm", self.key, "a"*64,
                 "FAILED", "2026-12-17"))
        with patch("sec_corpus_issuer.run_batch", return_value={"ok": True}) as fn:
            result = run_issuer(self.db, CIK, mode="analyze",
                                max_accessions=1, max_documents_per_accession=2)
        fn.assert_called_once()
        self.assertEqual(result["accessions_visited"], 1)
        self.assertEqual(result["remaining_accessions_to_visit"], 0)
        self.assertEqual(fn.call_args.kwargs["max_documents"], 2)

    def test_successful_analysis_does_not_need_reprocessing(self):
        with sqlite3.connect(self.db) as db:
            for name, status in [("text.htm", "ANALYZED_NO_MA"),
                                 ("image.jpg", "UNSUPPORTED")]:
                db.execute(
                    "INSERT INTO corpus_document_analysis "
                    "(cik,accession,filename,analysis_key,source_sha256,"
                    "disposition,analyzed_at) VALUES(?,?,?,?,?,?,?)",
                    (CIK, ACC1, name, self.key, "a"*64, status, "2026-12-17"))
        with patch("sec_corpus_issuer.run_batch") as fn:
            result = run_issuer(self.db, CIK, mode="analyze")
        fn.assert_not_called()
        self.assertEqual(result["accessions_visited"], 0)

    def test_preserved_not_found_does_not_starve_later_filings(self):
        with sqlite3.connect(self.db) as db:
            db.execute(
                "UPDATE corpus_documents SET status='NOT_FOUND' "
                "WHERE cik=? AND accession=? AND filename='yet.txt'",
                (CIK, ACC1))
            db.execute(
                "UPDATE corpus_documents SET status='DOWNLOADED' "
                "WHERE cik=? AND accession=? AND filename IN ('text.htm','image.jpg')",
                (CIK, ACC1))
        with patch("sec_corpus_issuer.SecFetcher"), patch(
                "sec_corpus_issuer.fetch_accession", return_value={"listing": "FETCHED"}) as fn:
            result = run_issuer(self.db, CIK, mode="fetch",
                                sec_user_agent="Agent researcher@sample.org",
                                max_accessions=2)
        accessions = [call.args[2] for call in fn.call_args_list]
        self.assertEqual(accessions, [ACC3, ACC2])
        self.assertEqual(result["remaining_accessions_to_visit"], 0)

    def test_post_run_metrics_reflect_changes_not_pre_run_snapshot(self):
        def fake_fetch(db_path, cik, accession, archive, fetcher, **kwargs):
            with sqlite3.connect(db_path) as db:
                db.execute(
                    "UPDATE corpus_filings SET listing_status='ENUMERATED' "
                    "WHERE cik=? AND accession=?", (cik, accession))
                db.execute(
                    "INSERT INTO corpus_documents "
                    "(cik,accession,filename,source_url,status,sha256,stored_path)"
                    " VALUES(?,?,?,?,?,?,?)",
                    (cik, accession, "new.htm", "source", "DOWNLOADED",
                     "a"*64, "saved-file"))
            return {"accession": accession, "documents_downloaded": 1}
        with patch("sec_corpus_issuer.SecFetcher"), patch(
                "sec_corpus_issuer.fetch_accession", side_effect=fake_fetch):
            result = run_issuer(self.db, CIK, mode="fetch",
                                max_accessions=1, sec_user_agent="Agent researcher@sample.org")
        self.assertEqual(result["before"]["document_count_in_inventory"], 3)
        self.assertEqual(result["after"]["document_count_in_inventory"], 4)
        self.assertEqual(result["document_count_in_inventory"], 4)
        self.assertEqual(result["before"]["ready_documents"], 2)
        self.assertEqual(result["after"]["ready_documents"], 3)
        self.assertEqual(result["before"]["filing_listing_states"]["PENDING"], 2)
        self.assertEqual(result["after"]["filing_listing_states"]["PENDING"], 1)
        self.assertEqual(result["unfinished_accessions_after"], 2)
        self.assertEqual(result["remaining_accessions_to_visit"], 2)

    def test_failed_only_filing_does_not_starve_new_collection(self):
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE corpus_documents SET status='FAILED' "
                       "WHERE cik=? AND accession=? AND filename='yet.txt'",
                       (CIK, ACC1))
        with patch("sec_corpus_issuer.SecFetcher"), patch(
                "sec_corpus_issuer.fetch_accession", return_value={"ok": True}) as fn:
            result = run_issuer(self.db, CIK, mode="fetch", max_accessions=2,
                                sec_user_agent="Research contact@valid.test")
        self.assertEqual([c.args[2] for c in fn.call_args_list], [ACC3, ACC2])
        self.assertEqual(result["unfinished_accessions_after"], 2)
        self.assertEqual(result["after"]["document_states"]["FAILED"], 1)

    def test_retry_failed_explicitly_revisits_accession(self):
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE corpus_documents SET status='FAILED' "
                       "WHERE cik=? AND accession=? AND filename='yet.txt'",
                       (CIK, ACC1))
        with patch("sec_corpus_issuer.SecFetcher"), patch(
                "sec_corpus_issuer.fetch_accession", return_value={"ok": True}) as fn:
            result = run_issuer(self.db, CIK, mode="fetch",
                                max_accessions=3, retry_failed=True,
                                sec_user_agent="Research contact@valid.test")
        self.assertEqual([c.args[2] for c in fn.call_args_list],
                         [ACC3, ACC2, ACC1])
        self.assertTrue(fn.call_args_list[-1].kwargs["retry_failed"])
        self.assertEqual(result["unfinished_accessions_after"], 3)

    def test_budget_validation(self):
        with self.assertRaisesRegex(ValueError, "max_accessions"):
            run_issuer(self.db, CIK, mode="fetch", max_accessions=0)
        with self.assertRaisesRegex(ValueError, "max_documents"):
            run_issuer(self.db, CIK, mode="analyze", max_documents_per_accession=0)

if __name__ == "__main__":
    unittest.main()
