"""Portable SEC corpus replay integrity tests; require only stdlib."""
import hashlib
import sqlite3
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code" / "eval"))
from replay_portable_sec_corpus import replay


class PortableReplayTests(unittest.TestCase):
    def test_portable_archive_hash_audit_without_spacy(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source"
            (source / "data/raw/sec_corpus/0001113678/x/documents").mkdir(parents=True)
            raw = b"An archived public SEC document."
            sha = hashlib.sha256(raw).hexdigest()
            src = source / "data/raw/sec_corpus/0001113678/x/documents" / sha
            src.write_bytes(raw)
            dbpath = source / "sec_corpus_review.sqlite"
            with sqlite3.connect(dbpath) as db:
                db.execute(
                    "CREATE TABLE corpus_documents("
                    "cik TEXT, accession TEXT, filename TEXT, "
                    "stored_path TEXT, sha256 TEXT)"
                )
                db.execute(
                    "INSERT INTO corpus_documents VALUES(?,?,?,?,?)",
                    ("0001113678", "0001193125-23-205060", "exhibit.htm",
                     "data/raw/sec_corpus/0001113678/x/documents/" + sha, sha),
                )
            zip_path = root / "review.zip"
            with zipfile.ZipFile(zip_path, "w") as z:
                z.write(src, arcname=src.relative_to(source))
                z.write(dbpath, arcname="sec_corpus_review.sqlite")
            report = replay(zip_path, check_only=True)
            self.assertEqual(report["summary"]["verified"], 1)
            self.assertEqual(report["summary"]["hash_mismatch"], 0)
            self.assertFalse(report["runs"])

    def test_tampered_document_is_detected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            dbpath = root / "sec_corpus_review.sqlite"
            with sqlite3.connect(dbpath) as db:
                db.execute(
                    "CREATE TABLE corpus_documents("
                    "cik TEXT, accession TEXT, filename TEXT, "
                    "stored_path TEXT, sha256 TEXT)"
                )
                db.execute(
                    "INSERT INTO corpus_documents VALUES(?,?,?,?,?)",
                    ("0001113678", "x", "fake.txt",
                     "data/raw/broken.txt", hashlib.sha256(b"original").hexdigest()),
                )
            source = root / "data/raw/broken.txt"
            source.parent.mkdir(parents=True)
            source.write_bytes(b"tampered")
            zip_path = root / "review.zip"
            with zipfile.ZipFile(zip_path, "w") as z:
                z.write(source, arcname="data/raw/broken.txt")
                z.write(dbpath, arcname="sec_corpus_review.sqlite")
            report = replay(zip_path, check_only=True)
            self.assertEqual(report["summary"]["hash_mismatch"], 1)
            self.assertEqual(report["summary"]["verified"], 0)


if __name__ == "__main__":
    unittest.main()
