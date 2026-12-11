"""Offline SEC corpus-manifest regression tests. No SEC requests."""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from sec_corpus_manifest import (
    archive_document, coverage, document_url, enumerate_documents,
    safe_filename, seed_filings,
)


class CorpusManifestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.identity = root / "identity.sqlite"
        self.corpus = root / "corpus.sqlite"
        self.raw = root / "raw"
        with sqlite3.connect(self.identity) as db:
            db.execute("CREATE TABLE sec_filing_refs (cik TEXT,accession TEXT,"
                       "form TEXT,filing_date TEXT,source_url TEXT,"
                       "source_index_url TEXT)")
            db.executemany("INSERT INTO sec_filing_refs VALUES (?,?,?,?,?,?)", [
                ("0001113678", "0001193125-23-205060", "F-7", "2023-08-08",
                 "https://www.sec.gov/Archives/edgar/data/1113678/000119312523205060/d484096df7.htm",
                 "https://www.sec.gov/Archives/edgar/full-index/2023/QTR3/master.idx"),
                ("0001113678", "0001113678-12-000001", "10-K", "2012-01-01",
                 "https://www.sec.gov/Archives/edgar/data/1113678/000111367812000001.txt",
                 "https://www.sec.gov/Archives/edgar/full-index/2012/QTR1/master.idx"),
                ("0002074122", "0002074122-25-000001", "F-6EF", "2025-01-01",
                 "https://www.sec.gov/Archives/edgar/data/2074122/000207412225000001.txt",
                 "https://www.sec.gov/Archives/edgar/full-index/2025/QTR1/master.idx"),
            ])
        self.accession = "0001193125-23-205060"
        self.cik = "0001113678"
        self.listing = root / "index.json"
        self.listing.write_text(json.dumps({"directory": {"item": [
            {"name": "d484096dex21.htm", "type": "text/html", "size": "183000"},
            {"name": "primary.htm", "type": "text/html", "size": "7900"},
            {"name": "index.json", "type": "application/json", "size": "500"},
        ]}}), encoding="utf-8")

    def test_seed_keeps_all_forms_and_dates_and_cik_separation(self):
        self.assertEqual(seed_filings(self.corpus, self.identity, self.cik)["filings_in_source_index"], 2)
        seed_filings(self.corpus, self.identity, self.cik)
        report = coverage(self.corpus, self.cik)
        self.assertEqual(report["filings"], 2)
        self.assertEqual(report["filing_listing_states"], {"PENDING": 2})
        self.assertFalse(report["complete"])
        self.assertEqual(seed_filings(self.corpus, self.identity, "2074122")["filings_in_source_index"], 1)
        self.assertEqual(coverage(self.corpus, "2074122")["filings"], 1)

    def test_list_every_item_without_filtering_exhibit_or_index(self):
        seed_filings(self.corpus, self.identity, self.cik)
        res = enumerate_documents(self.corpus, self.cik, self.accession, self.listing, self.raw)
        self.assertEqual(res["documents"], 3)
        enumerate_documents(self.corpus, self.cik, self.accession, self.listing, self.raw)
        report = coverage(self.corpus, self.cik)
        self.assertEqual(report["documents"], 3)
        self.assertEqual(report["document_states"], {"PENDING": 3})
        self.assertEqual(report["filing_listing_states"], {"ENUMERATED": 1, "PENDING": 1})
        with sqlite3.connect(self.corpus) as db:
            names = {r[0] for r in db.execute("SELECT filename FROM corpus_documents")}
            self.assertIn("d484096dex21.htm", names)

    def test_archive_preserves_exact_bytes_and_never_marks_analysis_complete(self):
        seed_filings(self.corpus, self.identity, self.cik)
        enumerate_documents(self.corpus, self.cik, self.accession, self.listing, self.raw)
        file_path = Path(self.tmp.name) / "exhibit.htm"
        evidence = b"<html>WideOrbit \xff\x00</html>"
        file_path.write_bytes(evidence)
        saved = archive_document(self.corpus, self.cik, self.accession,
                                 "d484096dex21.htm", file_path, self.raw)
        self.assertEqual(Path(saved["stored_path"]).read_bytes(), evidence)
        self.assertEqual(archive_document(self.corpus, self.cik, self.accession,
                                          "d484096dex21.htm", file_path, self.raw),
                         saved)
        self.assertEqual(coverage(self.corpus, self.cik)["document_states"],
                         {"DOWNLOADED": 1, "PENDING": 2})
        self.assertFalse(coverage(self.corpus, self.cik)["complete"])

    def test_mutated_listing_and_bytes_refused(self):
        seed_filings(self.corpus, self.identity, self.cik)
        enumerate_documents(self.corpus, self.cik, self.accession, self.listing, self.raw)
        self.listing.write_text('{"directory":{"item":[]}}')
        with self.assertRaisesRegex(ValueError, "changed"):
            enumerate_documents(self.corpus, self.cik, self.accession, self.listing, self.raw)
        file_path = Path(self.tmp.name) / "a.htm"
        file_path.write_bytes(b"first")
        archive_document(self.corpus, self.cik, self.accession, "primary.htm", file_path, self.raw)
        file_path.write_bytes(b"second")
        with self.assertRaisesRegex(ValueError, "differ"):
            archive_document(self.corpus, self.cik, self.accession, "primary.htm", file_path, self.raw)

    def test_rejects_path_traversal_and_nonmanifest_files(self):
        for name in ["../payload", "dir/file", "x\\y", "..", "a%2fb"]:
            with self.assertRaises(ValueError):
                safe_filename(name)
        self.assertEqual(
            document_url(self.cik, self.accession, "d484096dex21.htm"),
            "https://www.sec.gov/Archives/edgar/data/1113678/"
            "000119312523205060/d484096dex21.htm")
        seed_filings(self.corpus, self.identity, self.cik)
        file_path = Path(self.tmp.name) / "fake"
        file_path.write_bytes(b"abc")
        with self.assertRaisesRegex(ValueError, "not in accession"):
            archive_document(self.corpus, self.cik, self.accession, "unknown.htm",
                             file_path, self.raw)


if __name__ == "__main__":
    unittest.main()
