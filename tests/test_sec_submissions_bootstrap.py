"""Offline tests for independent SEC submissions-history ingestion."""
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from sec_submissions_bootstrap import import_submissions
from sec_corpus_manifest import coverage, seed_filings


class SubmissionBootstrapTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cik = "0001113678"
        self.db = self.root / "corpus.sqlite"
        self.raw = self.root / "raw"
        self.main = self.root / f"CIK{self.cik}.json"
        self.shard_name = f"CIK{self.cik}-submissions-001.json"
        self.older = self.root / self.shard_name
        self.acc = "0001193125-23-205060"
        self.write_sources()

    def write_sources(self):
        self.main.write_text(json.dumps({
            "cik": "1113678",
            "filings": {
                "recent": {
                    "accessionNumber": [self.acc],
                    "form": ["F-7"], "filingDate": ["2023-08-07"],
                    "primaryDocument": ["d484096df7.htm"]
                },
                "files": [{"name": self.shard_name, "filingFrom": "2010-01-01", "filingTo": "2020-01-01"}],
            },
        }), encoding="utf-8")
        self.older.write_text(json.dumps({
            "accessionNumber": ["0001113678-12-000001"],
            "form": ["40-F"], "filingDate": ["2012-01-01"],
            "primaryDocument": ["report.htm"]
        }), encoding="utf-8")

    def invoke(self):
        return import_submissions(self.db, self.cik, self.main, self.root, self.raw)

    def test_all_forms_and_continuation_without_master_idx(self):
        output = self.invoke()
        self.assertEqual(output["source_files"], 2)
        self.assertEqual(output["distinct_filing_records"], 2)
        self.assertEqual(coverage(self.db, self.cik)["filings"], 2)
        self.assertFalse(coverage(self.db, self.cik)["complete"])
        with sqlite3.connect(self.db) as conn:
            self.assertEqual(conn.execute(
                "SELECT form FROM corpus_filings WHERE accession=?", (self.acc,)
            ).fetchone()[0], "F-7")
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM corpus_submission_sources"
            ).fetchone()[0], 2)
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM corpus_filing_sources"
            ).fetchone()[0], 2)
        self.assertEqual(self.invoke()["distinct_filing_records"], 2)

    def test_primary_document_metadata_preserved_without_path_interpretation(self):
        # SEC submission entries are metadata, not filenames to open.
        # Historical records may contain nested paths or other unusual names.
        original = json.loads(self.main.read_text())
        for value in ("folder/report.htm", "legacy%20report.htm",
                      "../odd-sec-literal", "https://example.invalid/doc.htm", ""):
            original["filings"]["recent"]["primaryDocument"] = [value]
            self.main.write_text(json.dumps(original), encoding="utf-8")
            report = self.invoke()
            self.assertEqual(report["distinct_filing_records"], 2)
            with sqlite3.connect(self.db) as conn:
                value_saved = conn.execute(
                    "SELECT primary_document FROM corpus_filing_sources "
                    "WHERE accession=? ORDER BY rowid DESC LIMIT 1",
                    (self.acc,)
                ).fetchone()[0]
            self.assertEqual(value_saved, value)

    def test_nonstring_primary_document_rejected(self):
        data = json.loads(self.main.read_text())
        data["filings"]["recent"]["primaryDocument"] = [None]
        self.main.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "Invalid primaryDocument type"):
            self.invoke()

    def test_rejects_missing_continuation_without_partial_ingest(self):
        self.older.unlink()
        with self.assertRaisesRegex(ValueError, "Missing SEC continuation"):
            self.invoke()
        self.assertFalse(self.db.exists())

    def test_rejects_misaligned_fields(self):
        payload = json.loads(self.main.read_text())
        payload["filings"]["recent"]["form"] = []
        self.main.write_text(json.dumps(payload))
        with self.assertRaisesRegex(ValueError, "Unequal"):
            self.invoke()

    def test_rejects_conflicting_master_idx_metadata(self):
        identity = self.root / "identity.sqlite"
        with sqlite3.connect(identity) as conn:
            conn.execute("CREATE TABLE sec_filing_refs "
                         "(cik TEXT,accession TEXT,form TEXT,filing_date TEXT,"
                         "source_url TEXT,source_index_url TEXT)")
            conn.execute("INSERT INTO sec_filing_refs VALUES(?,?,?,?,?,?)",
                         (self.cik, self.acc, "8-K", "2023-08-07",
                          "https://www.sec.gov/Archives/test",
                          "https://www.sec.gov/Archives/index"))
        seed_filings(self.db, identity, self.cik)
        with self.assertRaisesRegex(ValueError, "Source disagreement"):
            self.invoke()
        self.assertEqual(coverage(self.db, self.cik)["filings"], 1)

    def test_preserves_distinct_cik_registrations(self):
        self.invoke()
        with sqlite3.connect(self.db) as conn:
            rows = conn.execute("SELECT cik,accession FROM corpus_filings").fetchall()
        self.assertEqual(rows[0][0], self.cik)


if __name__ == "__main__":
    unittest.main()
