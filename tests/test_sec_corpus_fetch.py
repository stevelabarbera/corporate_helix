"""Network-free regression tests for SEC archive downloader."""
from __future__ import annotations

import io
import json
import sqlite3
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from sec_corpus_fetch import SecFetcher, fetch_accession
from sec_corpus_manifest import initialize, coverage

CIK = "0001113678"
ACCESSION = "0001193125-23-205060"
ROOT = "https://www.sec.gov/Archives/edgar/data/1113678/000119312523205060"

class DummyResponse:
    def __init__(self, payload):
        self.obj = io.BytesIO(payload)
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def read(self, n=-1): return self.obj.read(n)

class SecArchiveFetchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = self.root / "corpus.sqlite"
        self.archive = self.root / "archive"
        self.listing = json.dumps({"directory":{"item":[
            {"name":"d484096dex21.htm","type":"text/html","size":"40"},
            {"name":"primary.htm","type":"text/html","size":"15"},
            {"name":"index.json","type":"application/json","size":"100"},
        ]}}).encode()
        self.urls = {
            ROOT + "/index.json": self.listing,
            ROOT + "/d484096dex21.htm": b"<html>WideOrbit acquisition</html>",
            ROOT + "/primary.htm": b"Main document",
        }
        self.calls = []
        self.fail = set()
        def transport(req, timeout):
            self.calls.append(req.full_url)
            if req.full_url in self.fail:
                raise urllib.error.HTTPError(req.full_url, 404, "not found", {}, None)
            if req.full_url not in self.urls:
                raise urllib.error.HTTPError(req.full_url, 404, "not found", {}, None)
            return DummyResponse(self.urls[req.full_url])
        self.fetcher = SecFetcher("CorporateHelix_Research contact@valid.test",
                                  transport=transport, sleeper=lambda s:None)
        with sqlite3.connect(self.db) as conn:
            initialize(conn)
            conn.execute("INSERT INTO corpus_filings(cik,accession,form,filing_date,"
                         "source_url,source_index_url) VALUES(?,?,?,?,?,?)",
                         (CIK, ACCESSION, "F-7", "2023-08-07",
                          ROOT + "/index.json", "https://data.sec.gov/submissions/CIK0001113678.json"))

    def test_full_manifest_and_restart_without_duplicate_download(self):
        result = fetch_accession(self.db, CIK, ACCESSION, self.archive, self.fetcher)
        self.assertEqual(result["listing"], "FETCHED")
        self.assertEqual(result["documents_downloaded"], 2)
        self.assertEqual(len(result["document_errors"]), 0)
        self.assertEqual(result["documents_reused"], 1)
        self.assertEqual(self.calls.count(ROOT + "/index.json"), 1)
        self.assertEqual(coverage(self.db, CIK)["documents"], 3)
        self.assertEqual(coverage(self.db, CIK)["document_states"],
                         {"DOWNLOADED": 3})
        again = fetch_accession(self.db, CIK, ACCESSION, self.archive, self.fetcher)
        self.assertEqual(again["listing"], "REUSED")
        self.assertEqual(again["documents_reused"], 3)
        self.assertEqual(again["document_errors"], [])
        self.assertEqual(self.calls.count(ROOT + "/index.json"), 1)
        self.assertEqual(self.calls.count(ROOT + "/primary.htm"), 1)
        self.assertFalse(coverage(self.db, CIK)["complete"])

    def test_budget_preserves_pending_evidence(self):
        result = fetch_accession(self.db, CIK, ACCESSION, self.archive,
                                 self.fetcher, max_documents=1)
        self.assertEqual(result["documents_downloaded"], 1)
        self.assertEqual(result["documents_reused"], 1)
        self.assertEqual(result["deferred_budget"], 1)
        self.assertEqual(coverage(self.db, CIK)["document_states"],
                         {"DOWNLOADED": 2, "PENDING": 1})

    def test_zero_new_document_budget_still_preserves_listing_once(self):
        result = fetch_accession(self.db, CIK, ACCESSION, self.archive,
                                 self.fetcher, max_documents=0)
        self.assertEqual(result["documents_downloaded"], 0)
        self.assertEqual(result["documents_reused"], 1)
        self.assertEqual(result["deferred_budget"], 2)
        self.assertEqual(self.calls, [ROOT + "/index.json"])
        with sqlite3.connect(self.db) as db:
            stored = db.execute(
                "SELECT stored_path FROM corpus_documents WHERE cik=? "
                "AND accession=? AND filename='index.json'",
                (CIK, ACCESSION)).fetchone()[0]
        self.assertEqual(Path(stored).read_bytes(), self.listing)

    def test_failure_on_listing_is_visible_and_retryable(self):
        self.fail.add(ROOT + "/index.json")
        result = fetch_accession(self.db, CIK, ACCESSION, self.archive, self.fetcher)
        self.assertEqual(result["listing"], "FAILED")
        self.assertEqual(coverage(self.db, CIK)["filing_listing_states"], {"FAILED": 1})
        self.fail.clear()
        result = fetch_accession(self.db, CIK, ACCESSION, self.archive, self.fetcher,
                                 max_documents=0)
        self.assertEqual(result["listing"], "FETCHED")
        self.assertEqual(coverage(self.db, CIK)["filing_listing_states"], {"ENUMERATED": 1})

    def test_404_document_retained_without_blocking_resume(self):
        missing = ROOT + "/primary.htm"
        self.fail.add(missing)
        result = fetch_accession(self.db, CIK, ACCESSION, self.archive, self.fetcher)
        self.assertEqual(len(result["document_errors"]), 1)
        with sqlite3.connect(self.db) as db:
            status = db.execute(
                "SELECT status FROM corpus_documents WHERE filename='primary.htm'"
            ).fetchone()[0]
        self.assertEqual(status, "NOT_FOUND")
        calls_before = self.calls.count(missing)
        resumed = fetch_accession(self.db, CIK, ACCESSION, self.archive, self.fetcher)
        self.assertEqual(resumed["document_not_found_retained"], 1)
        self.assertEqual(self.calls.count(missing), calls_before)
        self.fail.clear()
        explicit = fetch_accession(self.db, CIK, ACCESSION, self.archive,
                                   self.fetcher, retry_not_found=True)
        self.assertEqual(explicit["documents_downloaded"], 1)
        with sqlite3.connect(self.db) as db:
            status = db.execute(
                "SELECT status FROM corpus_documents WHERE filename='primary.htm'"
            ).fetchone()[0]
        self.assertEqual(status, "DOWNLOADED")

    def test_transient_failure_is_preserved_without_loop_and_explicitly_retryable(self):
        missing = ROOT + "/primary.htm"
        original_transport = self.fetcher.transport
        self.fail.add(missing)
        def gateway_timeout(req, timeout):
            if req.full_url == missing and req.full_url in self.fail:
                self.calls.append(req.full_url)
                raise urllib.error.HTTPError(req.full_url, 504, "gateway timeout", {}, None)
            return original_transport(req, timeout)
        self.fetcher.transport = gateway_timeout
        first = fetch_accession(self.db, CIK, ACCESSION, self.archive, self.fetcher)
        self.assertEqual(len(first["document_errors"]), 1)
        with sqlite3.connect(self.db) as db:
            status = db.execute("SELECT status FROM corpus_documents "
                                "WHERE filename='primary.htm'").fetchone()[0]
        self.assertEqual(status, "FAILED")
        previous_calls = self.calls.count(missing)
        second = fetch_accession(self.db, CIK, ACCESSION, self.archive,
                                 self.fetcher, retry_failed=False)
        self.assertEqual(second["document_failed_retained"], 1)
        self.assertEqual(self.calls.count(missing), previous_calls)
        self.fail.clear()
        third = fetch_accession(self.db, CIK, ACCESSION, self.archive,
                                self.fetcher, retry_failed=True)
        self.assertEqual(third["documents_downloaded"], 1)

    def test_refuses_unofficial_url_and_missing_identity(self):
        with self.assertRaisesRegex(ValueError, "SEC archive URL"):
            self.fetcher.get("https://malicious.invalid/attack")
        with self.assertRaisesRegex(ValueError, "Unknown filing"):
            fetch_accession(self.db, CIK, "0001193125-23-999999",
                            self.archive, self.fetcher)

    def test_invalid_user_agent_and_rate(self):
        with self.assertRaises(ValueError): SecFetcher("YOUR_REAL_EMAIL")
        with self.assertRaises(ValueError): SecFetcher("test@example.com")
        with self.assertRaises(ValueError): SecFetcher("my contact", delay=0.01)


if __name__ == "__main__":
    unittest.main()
