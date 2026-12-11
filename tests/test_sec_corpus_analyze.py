"""Offline, real-archive-like SEC screening regression tests."""
import hashlib
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from sec_corpus_analyze import analyze, VERSION
from sec_corpus_manifest import initialize


class CorpusAnalyzeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.dbpath = self.root / "test.sqlite"
        self.cik = "0001113678"
        self.acc = "0001193125-23-205060"
        with sqlite3.connect(self.dbpath) as db:
            initialize(db)
            db.execute(
                "INSERT INTO corpus_filings (cik,accession,form,filing_date,"
                "source_url,source_index_url) VALUES(?,?,?,?,?,?)",
                (self.cik, self.acc, "F-7", "2023-08-07", "test", "test")
            )

    def add_doc(self, name, content, digest_override=None, status="DOWNLOADED"):
        file = self.root / name.replace("/", "_")
        file.write_bytes(content)
        digest = digest_override or hashlib.sha256(content).hexdigest()
        with sqlite3.connect(self.dbpath) as db:
            db.execute(
                "INSERT INTO corpus_documents "
                "(cik,accession,filename,source_url,status,sha256,stored_path) "
                "VALUES(?,?,?,?,?,?,?)",
                (self.cik, self.acc, name, "https://example.invalid", status,
                 digest, str(file))
            )

    def test_html_exhibit_signals_have_provenance_and_are_idempotent(self):
        self.add_doc("d484096dex21.htm",
                     b"<html><script>acquired a phantom</script><body>"
                     b"WideOrbit acquisition and Topicus subsidiary."
                     b"</body></html>")
        for _ in range(2):
            result = analyze(self.dbpath, self.cik, self.acc)
            self.assertEqual(result["counts"]["ANALYZED"], 1)
        with sqlite3.connect(self.dbpath) as db:
            rows = db.execute(
                "SELECT term,context,char_start,source_sha256 FROM "
                "corpus_document_signals WHERE version=? ORDER BY signal_ordinal",
                (VERSION,)
            ).fetchall()
            self.assertEqual(len(rows), 2)
            self.assertFalse(any("phantom" in r[1] for r in rows))
            self.assertTrue(all(r[2] >= 0 and len(r[3]) == 64 for r in rows))
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM corpus_analysis_runs"
            ).fetchone()[0], 1)

    def test_no_signal_is_analyzed_not_missing(self):
        self.add_doc("filing.txt", b"Routine filing without transaction language.")
        self.assertEqual(analyze(self.dbpath, self.cik)["counts"]["ANALYZED_NO_MA"], 1)

    def test_binary_unsupported_and_corruption_failed(self):
        self.add_doc("figure.jpg", b"imagebytes")
        self.add_doc("bad.txt", b"tampered", digest_override="0" * 64)
        out = analyze(self.dbpath, self.cik)
        self.assertEqual(out["counts"]["UNSUPPORTED"], 1)
        self.assertEqual(out["counts"]["FAILED"], 1)
        with sqlite3.connect(self.dbpath) as db:
            reasons = db.execute(
                "SELECT filename,error_reason FROM corpus_documents"
            ).fetchall()
            self.assertTrue(any("checksum" in (reason or "") for _, reason in reasons))

    def test_pending_document_not_marked_complete(self):
        self.add_doc("pending.txt", b"Acquired a target", status="PENDING")
        out = analyze(self.dbpath, self.cik)
        self.assertEqual(out["counts"]["SKIPPED_NOT_DOWNLOADED"], 1)
        with sqlite3.connect(self.dbpath) as db:
            self.assertEqual(db.execute(
                "SELECT status FROM corpus_documents"
            ).fetchone()[0], "PENDING")


if __name__ == "__main__":
    unittest.main()
