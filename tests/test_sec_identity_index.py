"""Offline SEC master.idx importer tests; never require network access."""
from __future__ import annotations
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from build_sec_identity_index import import_index, parse_master_idx

URL = "https://www.sec.gov/Archives/edgar/full-index/2026/QTR4/master.idx"
HEADER = ("Description: Master Index of EDGAR Dissemination Feed\n"
          "Last Data Received: November 29, 2026\n"
          "CIK|Company Name|Form Type|Date Filed|Filename\n"
          "----------------------------------------------------\n")


def row(cik, name, form, day, acc):
    return f"{cik}|{name}|{form}|{day}|edgar/data/{int(cik)}/{acc}.txt\n"


class SecIndexTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "sec.sqlite"
        self.index = Path(self.tmp.name) / "master.idx"

    def write(self, contents):
        self.index.write_text(HEADER + contents, encoding="utf-8")

    def test_first_import_and_repeat_are_idempotent(self):
        self.write(row(1234567, "Historical Foreign AG", "20-F", "2025-03-01",
                       "0001234567-25-000001"))
        first = import_index(str(self.path), str(self.index), URL)
        second = import_index(str(self.path), str(self.index), URL)
        self.assertEqual((first["new_filings"], second["new_filings"]), (1, 0))
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM sec_filing_refs").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM sec_import_runs").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT most_recent_observed_name FROM sec_entities").fetchone()[0],
                             "Historical Foreign AG")

    def test_historical_names_are_preserved_when_newer_filing_arrives(self):
        self.write(row(1234567, "Old Registrant Ltd", "20-F", "2018-03-01",
                       "0001234567-18-000001"))
        import_index(str(self.path), str(self.index), URL)
        self.write(row(1234567, "Renamed Registrant Ltd", "20-F", "2025-03-01",
                       "0001234567-25-000002"))
        import_index(str(self.path), str(self.index), URL)
        with sqlite3.connect(self.path) as db:
            names = db.execute("SELECT observed_name FROM sec_names ORDER BY observed_name").fetchall()
            self.assertEqual(names, [("Old Registrant Ltd",), ("Renamed Registrant Ltd",)])
            latest = db.execute("SELECT most_recent_observed_name FROM sec_entities").fetchone()[0]
            self.assertEqual(latest, "Renamed Registrant Ltd")
            refs = db.execute("SELECT accession,source_url FROM sec_filing_refs ORDER BY accession").fetchall()
            self.assertEqual(len(refs), 2)
            self.assertTrue(all(x[1].startswith("https://www.sec.gov/Archives/edgar/data/") for x in refs))

    def test_same_name_different_cik_is_not_merged(self):
        self.write(row(1234567, "Shared Name Inc", "8-K", "2026-02-01",
                       "0001234567-26-000001")
                   +row(2345678, "Shared Name Inc", "8-K", "2026-02-02",
                        "0002345678-26-000001"))
        import_index(str(self.path), str(self.index), URL)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM sec_entities").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM sec_names WHERE normalized_name='shared name'").fetchone()[0], 2)

    def test_bad_record_rolls_back(self):
        self.write(row(1234567, "Valid Registrant", "8-K", "2026-02-01",
                       "0001234567-26-000001")+
                   row(2345678, "Wrong Filing Path", "8-K", "2026-02-01",
                       "0001234567-26-000002"))
        with self.assertRaises(ValueError):
            import_index(str(self.path), str(self.index), URL)
        self.assertFalse(self.path.exists())

    def test_missing_header_fails_closed(self):
        with self.assertRaises(ValueError):
            list(parse_master_idx("not an EDGAR index\n"))
    def test_invalid_source_rejected(self):
        self.write(row(1234567, "Valid Registrant", "8-K", "2026-02-01",
                       "0001234567-26-000001"))
        with self.assertRaises(ValueError):
            import_index(str(self.path), str(self.index), "https://example.org/master.idx")


if __name__ == "__main__":
    unittest.main()
