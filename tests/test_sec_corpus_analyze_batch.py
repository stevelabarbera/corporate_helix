"""Regression tests for resumable research-only SEC corpus analysis."""
import hashlib
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from sec_corpus_manifest import initialize
from sec_corpus_analyze_batch import run_batch, analysis_key

CIK = "0001113678"
ACC = "0001193125-23-205060"

class BatchTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.db = self.root / "corpus.sqlite"
        self.out = self.root / "out"
        with sqlite3.connect(self.db) as db:
            initialize(db)
            db.execute(
                "INSERT INTO corpus_filings "
                "(cik,accession,form,filing_date,source_url,source_index_url)"
                " VALUES(?,?,?,?,?,?)",
                (CIK, ACC, "F-7", "2023-08-07", "source", "index")
            )

    def add(self, name, raw=b"evidence", state="DOWNLOADED"):
        path = self.root / hashlib.sha256(name.encode()).hexdigest()
        path.write_bytes(raw)
        with sqlite3.connect(self.db) as db:
            db.execute(
                "INSERT INTO corpus_documents "
                "(cik,accession,filename,source_url,status,sha256,stored_path)"
                " VALUES(?,?,?,?,?,?,?)",
                (CIK, ACC, name, "https://www.sec.gov/example", state,
                 hashlib.sha256(raw).hexdigest(), str(path))
            )

    @staticmethod
    def fake(db, cik, accession, filename, **kwargs):
        return {
            "source": {"filename": filename},
            "analysis": {"raw_event_candidates": 0,
                         "dated_share_purchase_observations":
                         2 if filename.startswith("ex") else 0},
            "dated_share_purchase_observations": [
                {"target_name_candidate": "WideOrbit", "review_status": "REVIEW",
                 "pivot_eligible": False, "asm_scope_authorized": False}
            ] if filename.startswith("ex") else []
        }

    def test_all_types_explicit_states_and_no_manifest_mutation(self):
        self.add("ex21.htm")
        self.add("unremarkable.txt")
        self.add("photo.jpg")
        self.add("pending.htm", state="PENDING")
        with patch("sec_corpus_analyze_batch.inspect_document", side_effect=self.fake) as fn:
            summary = run_batch(self.db, CIK, ACC, self.out)
            self.assertEqual(fn.call_count, 2)
        self.assertEqual(summary["run_counts"],
                         {"ANALYZED": 1, "ANALYZED_NO_MA": 1,
                          "UNSUPPORTED": 1, "FAILED": 0, "PENDING": 1, "CACHED": 0})
        with sqlite3.connect(self.db) as db:
            rows = db.execute("SELECT filename,status FROM corpus_documents").fetchall()
            self.assertIn(("ex21.htm", "DOWNLOADED"), rows)
            self.assertIn(("photo.jpg", "DOWNLOADED"), rows)
            row = db.execute(
                "SELECT report_path,report_sha256 FROM corpus_document_analysis "
                "WHERE filename='ex21.htm'").fetchone()
            self.assertTrue(Path(row[0]).is_file())
            self.assertEqual(hashlib.sha256(Path(row[0]).read_bytes()).hexdigest(), row[1])
            report = json.loads(Path(row[0]).read_text())
            self.assertEqual(report["dated_share_purchase_observations"][0]["target_name_candidate"],
                             "WideOrbit")
        with patch("sec_corpus_analyze_batch.inspect_document") as fn:
            second = run_batch(self.db, CIK, ACC, self.out)
            fn.assert_not_called()
        self.assertEqual(second["run_counts"]["CACHED"], 3)

    def test_bounded_resume(self):
        self.add("a.htm")
        self.add("b.htm")
        with patch("sec_corpus_analyze_batch.inspect_document", side_effect=self.fake):
            first = run_batch(self.db, CIK, ACC, self.out, max_documents=1)
            second = run_batch(self.db, CIK, ACC, self.out, max_documents=1)
        self.assertEqual(first["run_counts"]["PENDING"], 1)
        self.assertEqual(second["run_counts"]["CACHED"], 1)
        self.assertEqual(second["run_counts"]["ANALYZED_NO_MA"], 1)

    def test_failure_retained_and_retryable(self):
        self.add("ex21.htm")
        with patch("sec_corpus_analyze_batch.inspect_document", side_effect=RuntimeError("model missing")):
            first = run_batch(self.db, CIK, ACC, self.out)
        self.assertEqual(first["run_counts"]["FAILED"], 1)
        with sqlite3.connect(self.db) as db:
            reason = db.execute("SELECT reason FROM corpus_document_analysis").fetchone()[0]
            self.assertIn("model missing", reason)
        with patch("sec_corpus_analyze_batch.inspect_document", side_effect=self.fake):
            second = run_batch(self.db, CIK, ACC, self.out)
        self.assertEqual(second["run_counts"]["ANALYZED"], 1)

    def test_settings_affect_cache_key(self):
        self.assertNotEqual(analysis_key("model1", False, 11000, 350),
                            analysis_key("model2", False, 11000, 350))
        self.assertNotEqual(analysis_key("model1", False, 11000, 350),
                            analysis_key("model1", True, 11000, 350))

if __name__ == "__main__":
    unittest.main()
