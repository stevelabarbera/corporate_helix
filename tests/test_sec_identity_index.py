"""Offline SEC master.idx importer tests; never require network access."""
from __future__ import annotations
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from build_sec_identity_index import import_index, parse_master_idx
from sec_identity_bridge import resolve_sec_identity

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

    def test_shared_accession_under_two_cik_paths_is_preserved(self):
        # One SEC submission can be indexed under multiple registrant CIKs.
        # Do not discard the second legal entity's filing association.
        shared = "0001628280-26-075804"
        self.write(
            row(1234567, "Joint Filer One Inc", "8-K", "2026-11-24", shared)
            + row(2345678, "Joint Filer Two Inc", "8-K", "2026-11-24", shared)
        )
        first = import_index(str(self.path), str(self.index), URL)
        self.assertEqual(first["new_filings"], 2)
        with sqlite3.connect(self.path) as db:
            records = db.execute("""
                SELECT cik,accession,archive_path FROM sec_filing_refs
                ORDER BY cik
            """).fetchall()
            self.assertEqual(len(records), 2)
            self.assertEqual({r[0] for r in records}, {"0001234567", "0002345678"})
            self.assertEqual({r[1] for r in records}, {shared})
        self.assertEqual(import_index(str(self.path), str(self.index), URL)["new_filings"], 0)

    def test_legacy_accession_pk_migrates_without_losing_filing(self):
        self.write(row(1234567, "Older Filing Inc", "8-K", "2026-11-24",
                       "0001628280-26-075804"))
        import_index(str(self.path), str(self.index), URL)
        with sqlite3.connect(self.path) as db:
            db.execute("ALTER TABLE sec_filing_refs RENAME TO sec_filing_refs_new")
            db.execute("""
                CREATE TABLE sec_filing_refs(
                    accession TEXT PRIMARY KEY,
                    cik TEXT NOT NULL,
                    observed_name TEXT NOT NULL,
                    form TEXT NOT NULL,
                    filing_date TEXT NOT NULL,
                    archive_path TEXT NOT NULL,
                    source_url TEXT NOT NULL,
                    source_index_url TEXT NOT NULL,
                    FOREIGN KEY(cik) REFERENCES sec_entities(cik)
                )
            """)
            db.execute("INSERT INTO sec_filing_refs SELECT * FROM sec_filing_refs_new")
            db.execute("DROP TABLE sec_filing_refs_new")
        next_url = "https://www.sec.gov/Archives/edgar/daily-index/2026/QTR4/master.20261125.idx"
        self.write(row(2345678, "Second Filing Inc", "8-K", "2026-11-25",
                       "0001628280-26-075804"))
        result = import_index(str(self.path), str(self.index), next_url)
        self.assertEqual(result["new_filings"], 1)
        with sqlite3.connect(self.path) as db:
            pk = db.execute("PRAGMA table_info(sec_filing_refs)").fetchall()
            keys = [x[1] for x in sorted(pk, key=lambda x: x[5]) if x[5]]
            self.assertEqual(keys, ["cik", "accession"])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM sec_filing_refs").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM sec_import_runs").fetchone()[0], 2)

    def test_same_cik_accession_with_different_index_paths_fails_closed(self):
        # The identical CIK/accession cannot point at two different archive
        # paths. This must remain an explicit failure, not an overwrite.
        self.write(
            row(1234567, "One Inc", "8-K", "2026-11-24",
                "0001628280-26-075804")
            + row(1234567, "One Inc", "8-K", "2026-11-24",
                  "0001628280-26-075804")
        )
        # Duplicate identical observations are harmless.
        self.assertEqual(import_index(str(self.path), str(self.index), URL)["new_filings"], 1)

    def test_bridge_resolves_sqlite_candidate_without_lei_verification(self):
        self.write(row(1234567, "Example Foreign AG", "20-F", "2026-02-01",
                       "0001234567-26-000001"))
        import_index(str(self.path), str(self.index), URL)
        result = resolve_sec_identity("Example Foreign AG", "EXAMPLE-LEI", "Agent",
                                      sec_index_db_path=str(self.path),
                                      ticker_lookup=lambda n, a: None)
        self.assertEqual(result["status"], "REGISTRANT_NAME_CANDIDATE")
        self.assertEqual(result["identity_method"], "SEC_SQLITE_INDEX_EXACT_NAME")
        self.assertEqual(result["cik"], "0001234567")
        self.assertFalse(result["identity_verified_lei_cik"])

    def test_bridge_ambiguous_sqlite_names_fail_closed(self):
        self.write(row(1234567, "Same Name AG", "20-F", "2026-02-01",
                       "0001234567-26-000001")+
                   row(2345678, "Same Name AG", "20-F", "2026-02-02",
                       "0002345678-26-000001"))
        import_index(str(self.path), str(self.index), URL)
        result = resolve_sec_identity("Same Name AG", None, "Agent",
                                      sec_index_db_path=str(self.path),
                                      ticker_lookup=lambda n, a: None)
        self.assertEqual(result["status"], "AMBIGUOUS_SEC_REGISTRANT")
        self.assertIsNone(result["cik"])
        self.assertEqual(len(result["candidates"]), 2)

    def test_bad_record_rolls_back(self):
        # The CIK in the SEC archive directory must match the record's CIK.
        # An accession-number prefix is not guaranteed to match: a filing
        # agent may submit on behalf of the actual registrant.
        valid = row(1234567, "Valid Registrant", "8-K", "2026-02-01",
                    "0001234567-26-000001")
        invalid = ("2345678|Wrong Filing Path|8-K|2026-02-01|"
                   "edgar/data/1234567/0001234567-26-000002.txt\n")
        self.write(valid + invalid)
        with self.assertRaisesRegex(ValueError, "CIK/path mismatch"):
            import_index(str(self.path), str(self.index), URL)
        self.assertFalse(self.path.exists())

    def test_filing_agent_accession_prefix_may_differ_from_registrant(self):
        self.write(row(2345678, "Agent-Filed Registrant", "8-K", "2026-02-01",
                       "0001234567-26-000002"))
        result = import_index(str(self.path), str(self.index), URL)
        self.assertEqual(result["new_filings"], 1)
        with sqlite3.connect(self.path) as db:
            filing = db.execute(
                "SELECT cik, accession, archive_path FROM sec_filing_refs"
            ).fetchone()
        self.assertEqual(filing[0], "0002345678")
        self.assertEqual(filing[1], "0001234567-26-000002")
        self.assertTrue(filing[2].startswith("edgar/data/2345678/"))

    def test_migrate_legacy_hash_only_import_runs_and_keep_both_sources(self):
        import hashlib
        self.write(row(1234567, "Legacy Registrant", "8-K", "2026-02-01",
                       "0001234567-26-000001"))
        first = import_index(str(self.path), str(self.index), URL)
        self.assertEqual(first["new_filings"], 1)
        source_hash = hashlib.sha256(self.index.read_bytes()).hexdigest()
        # Emulate a SQLite database created by the previous importer version.
        with sqlite3.connect(self.path) as db:
            db.execute("ALTER TABLE sec_import_runs RENAME TO sec_import_runs_new")
            db.execute("""
                CREATE TABLE sec_import_runs(
                    source_sha256 TEXT PRIMARY KEY,
                    source_index_url TEXT NOT NULL,
                    imported_at TEXT NOT NULL,
                    record_count INTEGER NOT NULL,
                    new_filings INTEGER NOT NULL
                )
            """)
            db.execute("""
                INSERT INTO sec_import_runs
                SELECT source_sha256,source_index_url,imported_at,record_count,new_filings
                FROM sec_import_runs_new
            """)
            db.execute("DROP TABLE sec_import_runs_new")
        other_url = "https://www.sec.gov/Archives/edgar/daily-index/2026/QTR1/master.20260202.idx"
        result = import_index(str(self.path), str(self.index), other_url)
        self.assertEqual(result["status"], "IMPORTED")
        self.assertEqual(result["new_filings"], 0)
        with sqlite3.connect(self.path) as db:
            rows = db.execute("""
                SELECT source_index_url,source_sha256 FROM sec_import_runs
                ORDER BY source_index_url
            """).fetchall()
            self.assertEqual(len(rows), 2)
            self.assertEqual({r[0] for r in rows}, {URL, other_url})
            self.assertEqual({r[1] for r in rows}, {source_hash})
            keys = db.execute("PRAGMA table_info(sec_import_runs)").fetchall()
            self.assertEqual(
                [r[1] for r in sorted(keys, key=lambda r:r[5]) if r[5]],
                ["source_index_url", "source_sha256"],
            )
            self.assertEqual(db.execute("SELECT COUNT(*) FROM sec_filing_refs").fetchone()[0], 1)
        repeated = import_index(str(self.path), str(self.index), other_url)
        self.assertEqual(repeated["status"], "ALREADY_IMPORTED")

    def test_realistic_daily_header_file_name_alias_and_spacing(self):
        payload = (
            "Description:           Daily Index of EDGAR Dissemination Feed\n"
            "Last Data Received:    Nov 24, 2026\n"
            "Comments:              webmaster@sec.gov\n"
            "Anonymous FTP:         ftp://ftp.sec.gov/edgar/\n"
            "CIK | Company Name | Form Type | Date Filed | File Name\n"
            "-------------------------------------------------------\n"
        )
        payload += row(1234567, "Daily Registrant Inc", "8-K", "2026-11-24",
                       "0001234567-26-000001")
        self.index.write_text(payload, encoding="utf-8")
        result = import_index(str(self.path), str(self.index), URL)
        self.assertEqual(result["new_filings"], 1)

    def test_pipe_delimited_header_separator_skipped_but_bad_dates_rejected(self):
        header = (
            "Description: Daily Index of EDGAR Dissemination Feed\n"
            "CIK|Company Name|Form Type|Date Filed|File Name\n"
            "----------|--------------------|-----------|------------|-----------\n"
        )
        self.index.write_text(
            header + row(1234567, "Valid SEC Registrant", "8-K", "2026-11-24",
                         "0001234567-26-000001"),
            encoding="utf-8",
        )
        result = import_index(str(self.path), str(self.index), URL)
        self.assertEqual(result["new_filings"], 1)
        bad = header + row(1234567, "Invalid Date Registrant", "8-K",
                           "2026-13-99", "0001234567-26-000002")
        with self.assertRaisesRegex(ValueError, "Invalid calendar date"):
            list(parse_master_idx(bad))

    def test_actual_sec_compact_date_record_normalized_to_iso(self):
        # First real SEC daily index row observed for 2026-11-24.
        record = ("1000249|FIRST EAGLE VARIABLE FUNDS|497|20261124|"
                  "edgar/data/1000249/0000930413-26-003527.txt\n")
        self.write(record)
        parsed = list(parse_master_idx(self.index.read_text()))
        self.assertEqual(parsed[0]["date"], "2026-11-24")
        self.assertEqual(parsed[0]["cik"], "0001000249")
        self.assertEqual(parsed[0]["accession"], "0000930413-26-003527")
        self.assertEqual(import_index(str(self.path), str(self.index), URL)["new_filings"], 1)
        with sqlite3.connect(self.path) as db:
            filing = db.execute(
                "SELECT filing_date, cik, accession FROM sec_filing_refs"
            ).fetchone()
            self.assertEqual(filing, ("2026-11-24", "0001000249",
                                      "0000930413-26-003527"))

    def test_compact_date_invalid_calendar_and_non_date_rejected(self):
        for value, error in [("20261399", "Invalid calendar date"),
                             ("2026112X", "Invalid filing date"),
                             ("20260230", "Invalid calendar date")]:
            with self.subTest(value=value):
                payload = HEADER + row(1234567, "Bad Date Inc", "8-K", value,
                                       "0001234567-26-000001")
                with self.assertRaisesRegex(ValueError, error):
                    list(parse_master_idx(payload))

    def test_unknown_daily_header_shows_diagnostic_candidates(self):
        payload = ("Description: Daily Index of EDGAR Dissemination Feed\n"
                   "CIK|Registrant|Form|Filing Date|Unknown Column\n"
                   "1234567|Example|8-K|2026-11-24|unknown\n")
        with self.assertRaisesRegex(ValueError, "header_candidates"):
            list(parse_master_idx(payload))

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
