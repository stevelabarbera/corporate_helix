"""Offline quarterly backfill tests; no SEC network access required."""
from __future__ import annotations

from datetime import date
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from backfill_sec_identity_quarters import (
    backfill, parse_quarter, quarterly_master_url, quarters_between,
)

AGENT = "Corporate Helix Research contact@example.org"
HEADER = ("Description: Master Index of EDGAR Dissemination Feed\n"
          "CIK|Company Name|Form Type|Date Filed|File Name\n"
          "--------|------------|---------|----------|---------\n")


def index(year, quarter, *, cik=1234567, name="Company Alpha"):
    accession = f"{cik:010d}-{year % 100:02d}-{quarter:06d}"
    return (HEADER + f"{cik}|{name}|8-K|{year}-01-12|"
            f"edgar/data/{cik}/{accession}.txt\n").encode()


class QuarterlyBackfillTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = str(Path(temp.name) / "sec.sqlite")
        self.cache = str(Path(temp.name) / "quarters")

    def run_backfill(self, start=(2025, 3), end=(2025, 4), *, files, **kwargs):
        return backfill(
            self.db, self.cache, start, end, agent=AGENT,
            fetcher=lambda url, agent: files.get(url),
            pause_seconds=0, today=date(2026, 12, 2), **kwargs
        )

    def test_quarter_paths_and_year_rollover(self):
        self.assertEqual(parse_quarter("2025-Q4"), (2025, 4))
        self.assertEqual(list(quarters_between((2025, 4), (2026, 2))),
                         [(2025, 4), (2026, 1), (2026, 2)])
        self.assertEqual(
            quarterly_master_url(2025, 4),
            "https://www.sec.gov/Archives/edgar/full-index/2025/QTR4/master.idx"
        )

    def test_import_two_quarters_and_idempotent_replay(self):
        a = quarterly_master_url(2025, 3)
        b = quarterly_master_url(2025, 4)
        files = {a: index(2025, 3), b: index(2025, 4)}
        first = self.run_backfill(files=files)
        self.assertEqual(first["status"], "COMPLETE")
        self.assertEqual([r["new_filings"] for r in first["results"]], [1, 1])
        self.assertEqual([r["status"] for r in self.run_backfill(files=files)["results"]],
                         ["ALREADY_IMPORTED", "ALREADY_IMPORTED"])
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM sec_filing_refs").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM sec_import_runs").fetchone()[0], 2)

    def test_current_quarter_and_oversized_range_rejected(self):
        with self.assertRaisesRegex(ValueError, "completed quarters"):
            self.run_backfill((2026, 4), (2026, 4), files={})
        with self.assertRaisesRegex(ValueError, "exceeds"):
            self.run_backfill((2023, 1), (2025, 4), files={})
        self.assertFalse(Path(self.db).exists())

    def test_missing_quarter_is_explicit_and_replayable(self):
        a = quarterly_master_url(2025, 3)
        b = quarterly_master_url(2025, 4)
        result = self.run_backfill(files={a: index(2025, 3)})
        self.assertEqual(result["status"], "COMPLETE_WITH_GAPS")
        self.assertEqual(result["results"][1]["status"], "INDEX_NOT_PUBLISHED_RETRYABLE")
        replay = self.run_backfill(files={a: index(2025, 3), b: index(2025, 4)})
        self.assertEqual([r["status"] for r in replay["results"]],
                         ["ALREADY_IMPORTED", "IMPORTED"])

    def test_source_revisions_quarantined_without_mutation(self):
        url = quarterly_master_url(2025, 3)
        first = self.run_backfill((2025, 3), (2025, 3),
                                  files={url: index(2025, 3)})
        revised = self.run_backfill((2025, 3), (2025, 3),
                                    files={url: index(2025, 3, name="Revised Name")})
        self.assertEqual(first["status"], "COMPLETE")
        self.assertEqual(revised["status"], "REVIEW_REQUIRED")
        self.assertTrue(Path(revised["results"][0]["saved_path"]).is_file())
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM sec_import_runs").fetchone()[0], 1)
            self.assertEqual(db.execute(
                "SELECT most_recent_observed_name FROM sec_entities").fetchone()[0], "Company Alpha")

    def test_malformed_payload_rejected_before_db_creation(self):
        url = quarterly_master_url(2025, 3)
        with self.assertRaisesRegex(ValueError, "Invalid SEC quarterly index"):
            self.run_backfill((2025, 3), (2025, 3),
                              files={url: b"<html>Not a SEC index</html>"})
        self.assertFalse(Path(self.db).exists())

    def test_source_files_do_not_overwrite_distinct_quarters(self):
        a = quarterly_master_url(2025, 3)
        b = quarterly_master_url(2025, 4)
        self.run_backfill(files={a: index(2025, 3), b: index(2025, 4)})
        self.assertEqual(len(list(Path(self.cache).glob("master.*.idx"))), 2)


if __name__ == "__main__":
    unittest.main()
