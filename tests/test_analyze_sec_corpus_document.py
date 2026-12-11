"""Offline tests: every text chunk is analyzed, evidence unchanged, trust gated."""
from __future__ import annotations
import hashlib
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from analyze_sec_corpus_document import inspect_document, iter_chunks
from sec_corpus_manifest import initialize

class FakeExtractor:
    mode = "TEST_BACKEND"
    degraded_reason = None
    calls = []
    def __init__(self, *args, **kwargs): pass
    def parse_section(self, text, item):
        self.calls.append(text)
        return {
            "fused": {"orgs": [], "aliases": {}, "org_votes": {}},
            "raw_events": ([{"event_type":"ACQUIRED", "subject":"Company",
                            "object":"Target Inc.", "status":"COMPLETED",
                            "evidence":"synthetic"}] if "ACQUIRED" in text else []),
            "completed_events": ([{}] if "ACQUIRED" in text else []),
        }

class FullDocumentPilotTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = self.root / "corpus.sqlite"
        self.file = self.root / "evidence"
        self.cik = "0001113678"
        self.accession = "0001193125-23-205060"
        self.filename = "d484096dex21.htm"
        self.raw = ("<html>" + "X"*1200 + "ACQUIRED" + "Y"*1200 + "</html>").encode()
        self.file.write_bytes(self.raw)
        with sqlite3.connect(self.db) as db:
            initialize(db)
            db.execute("INSERT INTO corpus_filings(cik,accession,form,filing_date,"
                       "source_url,source_index_url) VALUES(?,?,?,?,?,?)",
                       (self.cik, self.accession, "F-7", "2023-08-07",
                        "https://www.sec.gov/Archives/edgar/data/test",
                        "https://data.sec.gov/submissions/test"))
            db.execute("INSERT INTO corpus_documents(cik,accession,filename,source_url,"
                       "status,sha256,stored_path) VALUES(?,?,?,?,?,?,?)",
                       (self.cik,self.accession,self.filename,
                        "https://www.sec.gov/Archives/edgar/data/test/doc",
                        "DOWNLOADED",hashlib.sha256(self.raw).hexdigest(),str(self.file)))
    def test_all_chunks_including_non_keyword_and_unmodified_status(self):
        FakeExtractor.calls = []
        with patch("analyze_sec_corpus_document.EdgarMAExtractor", FakeExtractor):
            report = inspect_document(self.db,self.cik,self.accession,self.filename,
                                      chunk_chars=1200,overlap_chars=100)
        self.assertGreater(report["analysis"]["chunks_analyzed"], 1)
        self.assertEqual(len(FakeExtractor.calls),report["analysis"]["chunks_analyzed"])
        self.assertTrue(any("ACQUIRED" not in c for c in FakeExtractor.calls))
        self.assertGreaterEqual(report["analysis"]["completed_event_candidates"],1)
        self.assertTrue(all(not x["pivot_eligible"] for x in report["candidates"]))
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute("SELECT status FROM corpus_documents").fetchone()[0],
                             "DOWNLOADED")
    def test_corruption_blocks_analysis(self):
        self.file.write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError, "hash mismatch"):
            inspect_document(self.db,self.cik,self.accession,self.filename)
    def test_chunk_coverage_and_invalid_parameters(self):
        text = "a"*3500
        chunks = list(iter_chunks(text,chunk_chars=1200,overlap_chars=200))
        self.assertEqual(chunks[0][:2],(0,1200))
        self.assertEqual(chunks[-1][1],len(text))
        reconstructed = chunks[0][2]
        for start, end, body in chunks[1:]:
            overlap = len(reconstructed) - start
            reconstructed += body[overlap:]
        self.assertEqual(reconstructed, text)
        with self.assertRaises(ValueError):
            list(iter_chunks(text,chunk_chars=900))
    def test_rejects_unsupported_document_type_without_changing_status(self):
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE corpus_documents SET filename='raw.pdf'")
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            inspect_document(self.db,self.cik,self.accession,"raw.pdf")
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute("SELECT status FROM corpus_documents").fetchone()[0],
                             "DOWNLOADED")
if __name__ == "__main__":
    unittest.main()
