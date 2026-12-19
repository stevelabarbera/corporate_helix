"""Offline tests of frozen M&A output comparison; no network/SQLite writes."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code/eval"))
from compare_ma_identity_baseline import (
    compare, make_snapshot, save_new, fact_key,
)


def fact(name, source="EDGAR_MA", evidence=None, *, metadata=None):
    return {
        "fact_type": "LEGAL_ENTITY", "value": name, "identifier": None,
        "source": source, "status": "REVIEW", "confidence": "MEDIUM",
        "pivot_eligible": False, "evidence": evidence or [],
        "metadata": metadata or {},
    }


class FrozenBaselineTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)

    def write_run(self, name, facts, errors=None, converged=True):
        path = self.dir / name
        path.write_text(json.dumps({
            "schema": "corporation-helix-iterative-expansion/v1",
            "facts": facts, "converged": converged,
            "stop_reason": "NO_NEW_TRUSTED_PIVOTS",
            "iterations_run": 2,
            "iterations": [{"provider_errors": errors or []}],
            "cross_source": {"errors": []},
        }), encoding="utf-8")
        return path

    def test_deterministic_order_and_source_evidence(self):
        first = self.write_run("first.json", [
            fact("Zulu Ltd", evidence=[{"type": "EDGAR_MA_EVENT", "accession": "123"}]),
            fact("Alpha Ltd")
        ])
        snapshot = make_snapshot(first, label="baseline", config="cohort-1")
        again = make_snapshot(first, label="baseline", config="cohort-1")
        self.assertEqual(snapshot, again)
        self.assertEqual([f["value"] for f in snapshot["facts"]],
                         ["Alpha Ltd", "Zulu Ltd"])
        self.assertEqual(snapshot["facts"][1]["evidence"][0]["evidence"]["accession"], "123")
        self.assertTrue(snapshot["run_status"]["complete_without_errors"])

    def test_classifies_only_both_and_new_evidence(self):
        baseline_path = self.write_run("baseline.json", [
            fact("Already Known", evidence=[{"type": "EDGAR_MA_EVENT", "accession": "1"}]),
            fact("Baseline Only")
        ])
        enabled_path = self.write_run("enabled.json", [
            fact("Already Known", evidence=[
                {"type": "EDGAR_MA_EVENT", "accession": "1"},
                {"type": "GLEIF_L2", "source_file": "fixture"}]),
            fact("Net New")
        ])
        baseline = make_snapshot(baseline_path, label="baseline", config="same")
        enabled = make_snapshot(enabled_path, label="sec-enabled", config="same")
        out = compare(baseline, enabled)
        self.assertEqual(out["counts"], {
            "BOTH": 0, "BOTH_WITH_NEW_EVIDENCE": 1,
            "BASELINE_ONLY": 1, "ENABLED_ONLY": 1
        })
        self.assertTrue(out["controls"]["same_config_manifest"])
        self.assertIn("not proven", out["interpretation"])

    def test_relationship_key_uses_endpoint_identity(self):
        a = {"fact_type": "CORPORATE_RELATIONSHIP", "value": "Alias A",
             "metadata": {"child": {"lei": "CHILD"}, "parent": {"lei": "PARENT"},
                          "relationship_type": "IS_DIRECTLY_CONSOLIDATED_BY"}}
        b = {"fact_type": "CORPORATE_RELATIONSHIP", "value": "Alias B",
             "metadata": {"child": {"lei": "CHILD"}, "parent": {"lei": "PARENT"},
                          "relationship_type": "IS_DIRECTLY_CONSOLIDATED_BY"}}
        self.assertEqual(fact_key(a), fact_key(b))

    def test_reject_wrong_schema_and_duplicate_keys(self):
        bad = self.dir / "bad.json"
        bad.write_text(json.dumps({"facts": []}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "schema v1"):
            make_snapshot(bad, label="baseline", config="same")
        duplicate = self.write_run("dupe.json", [fact("Same Name"), fact("same name")])
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            make_snapshot(duplicate, label="baseline", config="same")

    def test_no_overwrite_and_provider_error_warning(self):
        path = self.write_run("failed.json", [fact("A")],
                              errors=[{"provider": "SEC", "error": "timeout"}])
        snapshot = make_snapshot(path, label="baseline", config="same")
        self.assertFalse(snapshot["run_status"]["complete_without_errors"])
        output = self.dir / "baseline.snapshot.json"
        save_new(output, snapshot)
        with self.assertRaises(FileExistsError):
            save_new(output, snapshot)

    def test_declared_source_hashes_detect_changes(self):
        src = self.dir / "index"
        src.write_text("original")
        path = self.write_run("run.json", [fact("A")])
        first = make_snapshot(path, label="baseline", config="same", sources=[src])
        src.write_text("changed")
        second = make_snapshot(path, label="enabled", config="same", sources=[src])
        comparison = compare(first, second)
        self.assertFalse(comparison["controls"]["same_declared_source_files"])


if __name__ == "__main__":
    unittest.main()
