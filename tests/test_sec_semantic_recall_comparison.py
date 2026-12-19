"""Network-free tests for the read-only semantic recall comparison."""
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code" / "eval"))
from compare_sec_semantic_recall import evaluate, candidate_search_text


class SemanticComparisonTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "ledger.sqlite"
        with sqlite3.connect(self.db) as conn:
            conn.execute(
                "CREATE TABLE corpus_document_analysis ("
                "cik TEXT, accession TEXT, filename TEXT, analysis_key TEXT,"
                "disposition TEXT, analyzed_at TEXT)"
            )
            conn.execute(
                "INSERT INTO corpus_document_analysis VALUES (?,?,?,?,?,?)",
                ("0001113678", "test-acc", "test.htm",
                 "legacy", "ANALYZED_NO_MA", "2026-12-19")
            )

    def test_comparison_preserves_all_candidates_and_baseline(self):
        def fake_analyzer(db, cik, accession, filename):
            return {
                "source": {"filename": filename},
                "analysis": {"document_characters": 100},
                "candidates": [
                    {"primary_target": "Topicus B.V.", "target_candidates": ["Topicus B.V."],
                     "signal_tier": "STRONG"},
                    {"primary_target": "Another company", "target_candidates": [],
                     "signal_tier": "WEAK"},
                ],
            }
        result = evaluate(
            self.db, "0001113678",
            cases=[("Topicus", "test-acc", "test.htm", ("topicus",))],
            analyzer=fake_analyzer,
        )
        row = result["documents"][0]
        self.assertEqual(row["baseline_analysis"][0]["disposition"], "ANALYZED_NO_MA")
        self.assertEqual(row["semantic_candidate_count"], 2)
        self.assertEqual(row["review_match_count"], 1)
        self.assertEqual(len(row["all_candidates"]), 2)
        self.assertEqual(row["review_matches"][0]["matched_terms"], ["topicus"])
        self.assertFalse("verified" in json.dumps(row).lower())

    def test_missing_file_is_explicit_error_not_negative(self):
        def fake_analyzer(*args):
            raise ValueError("Document missing archived bytes")
        row = evaluate(self.db, "0001113678",
            cases=[("HTE", "test-acc", "exhibitc.txt", ("hte",))],
            analyzer=fake_analyzer)["documents"][0]
        self.assertEqual(row["status"], "ERROR")
        self.assertNotIn("semantic_candidate_count", row)

    def test_case_insensitive_participant_matching(self):
        self.assertIn("allscripts", candidate_search_text({
            "primary_target": None, "target_candidates": ["Allscripts Healthcare"],
        }))


if __name__ == "__main__":
    unittest.main()
