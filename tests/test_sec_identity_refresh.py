"""Offline refresh tests: missing-day retry, revision review, and HTTP safety."""
from __future__ import annotations

from datetime import date
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from refresh_sec_identity_index import refresh, daily_master_url, days_between

HEADER = ("Daily EDGAR filing index\n"
          "CIK|Company Name|Form Type|Date Filed|Filename\n"
          "-----------------------------------------------\n")
AGENT = "Corporate Helix Research contact@example.org"
MON = date(2026, 11, 23)
TUE = date(2026, 11, 24)


def index(day: date, *, name="Sample Registrant", cik=1234567, accession=None):
    # Different simulated days must represent distinct filings by default.
    # A deliberately repeated accession can be supplied to test deduplication.
    acc = accession or f"{cik:010d}-{day.year % 100:02d}-{day.timetuple().tm_yday:06d}"
    return (HEADER + f"{cik}|{name}|8-K|{day:%Y-%m-%d}|"
            f"edgar/data/{cik}/{acc}.txt\n").encode()


class RefreshTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = str(Path(self.tmp.name) / "sec.sqlite")
        self.cache = str(Path(self.tmp.name) / "cache")

    def run_refresh(self, start=MON, end=TUE, *, files, **kwargs):
        return refresh(self.db, self.cache, start, end, agent=AGENT,
                       fetcher=lambda u, a: files.get(u), pause_seconds=0, **kwargs)

    def test_url_and_business_days(self):
        self.assertEqual(daily_master_url(MON),
                         "https://www.sec.gov/Archives/edgar/daily-index/2026/QTR4/master.20261123.idx")
        self.assertEqual(list(days_between(date(2026, 11, 21), MON)), [MON])

    def test_missing_day_retryable_and_later_backfilled(self):
        a, b = daily_master_url(MON), daily_master_url(TUE)
        first = self.run_refresh(files={a: index(MON)})
        self.assertEqual(first["status"], "COMPLETE_WITH_GAPS")
        self.assertEqual([r["status"] for r in first["results"]],
                         ["IMPORTED", "INDEX_NOT_PUBLISHED_RETRYABLE"])
        second = self.run_refresh(files={a: index(MON), b: index(TUE)})
        self.assertEqual(second["status"], "COMPLETE")
        self.assertEqual([r["status"] for r in second["results"]],
                         ["ALREADY_IMPORTED", "IMPORTED"])
        with sqlite3.connect(self.db) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sec_filing_refs").fetchone()[0], 2)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sec_import_runs").fetchone()[0], 2)

    def test_repeat_accession_in_later_index_is_not_a_new_filing(self):
        a, b = daily_master_url(MON), daily_master_url(TUE)
        filing_id = "0001234567-26-000123"
        # Identical filing records can occur in separate published source
        # files; preserving both source imports must not duplicate a filing.
        repeated = index(MON, accession=filing_id)
        second = (HEADER + f"1234567|Sample Registrant|8-K|{MON:%Y-%m-%d}|"
                  f"edgar/data/1234567/{filing_id}.txt\n").encode()
        result = self.run_refresh(files={a: repeated, b: second})
        self.assertEqual(result["status"], "COMPLETE")
        self.assertEqual([r["new_filings"] for r in result["results"]], [1, 0])
        with sqlite3.connect(self.db) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sec_filing_refs").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sec_import_runs").fetchone()[0], 2)

    def test_changed_source_quarantined_without_silent_mutation(self):
        url = daily_master_url(MON)
        self.run_refresh(MON, MON, files={url: index(MON, name="First Name")})
        revised = self.run_refresh(MON, MON, files={url: index(MON, name="Revised Name")})
        self.assertEqual(revised["status"], "REVIEW_REQUIRED")
        self.assertEqual(revised["results"][0]["status"], "SOURCE_REVISED_REVIEW_REQUIRED")
        self.assertTrue(Path(revised["results"][0]["saved_path"]).is_file())
        with sqlite3.connect(self.db) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sec_import_runs").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT most_recent_observed_name FROM sec_entities").fetchone()[0],
                             "First Name")

    def test_malformed_response_does_not_create_db(self):
        url = daily_master_url(MON)
        with self.assertRaises(ValueError):
            self.run_refresh(MON, MON, files={url: b"<html>ACCESS DENIED</html>"})
        self.assertFalse(Path(self.db).exists())

    def test_invalid_sec_payload_exposes_safe_diagnostics(self):
        url = daily_master_url(MON)
        with self.assertRaisesRegex(ValueError, "preview=.*SEC access denied"):
            self.run_refresh(MON, MON, files={url: b"SEC access denied: invalid request"})
        self.assertFalse(Path(self.db).exists())

    def test_placeholder_contact_email_rejected_before_fetch(self):
        calls = []
        with self.assertRaisesRegex(ValueError, "real contact email"):
            refresh(self.db, self.cache, MON, MON,
                    agent="CorporateHelix Research your-email@example.com",
                    fetcher=lambda u, a: calls.append(u))
        self.assertEqual(calls, [])
        self.assertFalse(Path(self.db).exists())

    def test_bounds_and_missing_identity(self):
        with self.assertRaisesRegex(ValueError, "exceeds"):
            self.run_refresh(files={}, max_days=1)
        with self.assertRaises(ValueError):
            refresh(self.db, self.cache, MON, MON, agent="Agent",
                    fetcher=lambda u,a: index(MON))
        self.assertFalse(Path(self.db).exists())


if __name__ == "__main__":
    unittest.main()
