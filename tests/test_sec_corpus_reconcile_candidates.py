"""WideOrbit real-evidence shape: repeated observation plus conflicting dates."""
import hashlib
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from sec_corpus_analyze_batch import SCHEMA, analysis_key
from sec_corpus_manifest import initialize
from sec_corpus_reconcile_candidates import build_clusters, reconcile

CIK = "0001113678"
ACC = "0001193125-23-205060"
DIGEST = "a" * 64

def make_report(filename, observations=None, candidates=None):
    return {
        "source": {"cik": CIK, "accession": ACC, "filename": filename,
                   "sha256": DIGEST, "document_url": "https://www.sec.gov/Archives/test"},
        "dated_share_purchase_observations": observations or [],
        "candidates": candidates or []
    }

def dated(target, date):
    return {
        "target_name_candidate": target, "reported_date": date,
        "stake": "100%", "verb": "purchased",
        "evidence": f"On {date}, the Company purchased 100% of the shares of {target}",
        "start_char": 120, "end_char": 200,
    }

def legacy():
    return {
        "event": {
            "event_type": "ACQUIRED", "object": "WideOrbit Inc.",
            "status": "COMPLETED",
            "evidence": ("On February 22, 2023, the Company completed the acquisition "
                         "of 100% of the shares of WideOrbit Inc. "
                         "The Company (through Lumine) also issued shares.")
        },
        "chunk": 3, "start_char": 21300, "end_char": 32300
    }

class ReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = self.root / "corpus.sqlite"
        self.output = self.root / "clusters.json"
        self.reports = [
            make_report("d484096dex21.htm", [
                dated("Total Specific Solutions (TSS) B.V", "December 31, 2013"),
                dated("WideOrbit", "February 23, 2023")
            ]),
            make_report("d484096dex24.htm", [dated("WideOrbit", "February 23, 2023")]),
            make_report("d484096dex25.htm", [dated("WideOrbit", "February 23, 2023")]),
            make_report("d484096dex26.htm", candidates=[legacy()]),
        ]

    def test_wideorbit_conflicting_date_and_independent_tss(self):
        clusters = build_clusters(self.reports)
        self.assertEqual(len(clusters), 2)
        wideorbit = next(c for c in clusters if c["normalized_target"] == "wideorbit")
        self.assertEqual(wideorbit["observation_count"], 4)
        self.assertEqual(wideorbit["reported_dates"], ["February 22, 2023", "February 23, 2023"])
        self.assertTrue(wideorbit["date_conflict"])
        self.assertEqual(wideorbit["date_resolution"], "UNRESOLVED")
        self.assertEqual(len(wideorbit["source_documents"]), 4)
        self.assertEqual(wideorbit["target_names_observed"], ["WideOrbit", "WideOrbit Inc."])
        self.assertFalse(wideorbit["identity_verified"])
        self.assertFalse(wideorbit["ownership_current_verified"])
        self.assertFalse(wideorbit["asm_scope_authorized"])
        self.assertEqual(wideorbit["role_resolution"], "UNRESOLVED")
        self.assertIn("through Lumine", wideorbit["observations"][-1]["evidence"])
        tss = next(c for c in clusters if c["normalized_target"].startswith("total specific"))
        self.assertFalse(tss["date_conflict"])
        self.assertEqual(tss["observation_count"], 1)

    def test_does_not_merge_distinct_targets_or_fabricate_dates(self):
        reports = [make_report("a.htm", [dated("WideOrbit", "February 23, 2023")],
                               [{"event":{"event_type":"ACQUIRED","object":"Other Company Inc.",
                                          "evidence":"The company acquired Other Company Inc."}}])]
        clusters = build_clusters(reports)
        self.assertEqual(len(clusters), 2)
        other = next(c for c in clusters if c["normalized_target"] == "other company")
        self.assertEqual(other["reported_dates"], [])
        self.assertEqual(other["date_resolution"], "UNKNOWN")

    def test_persisted_reports_integrity_and_original_ledger_unchanged(self):
        with sqlite3.connect(self.db) as db:
            initialize(db)
            db.executescript(SCHEMA)
            db.execute("INSERT INTO corpus_filings(cik,accession,form,filing_date,"
                       "source_url,source_index_url) VALUES(?,?,?,?,?,?)",
                       (CIK, ACC, "F-7", "2023-08-07", "source", "index"))
            for report in self.reports:
                name = report["source"]["filename"]
                path = self.root / (name + ".json")
                raw = json.dumps(report).encode()
                path.write_bytes(raw)
                db.execute("INSERT INTO corpus_documents"
                           "(cik,accession,filename,source_url,status,sha256,stored_path) "
                           "VALUES(?,?,?,?,?,?,?)",
                           (CIK, ACC, name, "source", "DOWNLOADED", DIGEST, "archive"))
                db.execute("INSERT INTO corpus_document_analysis "
                           "(cik,accession,filename,analysis_key,source_sha256,"
                           "disposition,report_path,report_sha256,analyzed_at) "
                           "VALUES(?,?,?,?,?,?,?,?,?)",
                           (CIK, ACC, name, analysis_key("en_core_web_sm",False,11000,350),
                            DIGEST, "ANALYZED", str(path),
                            hashlib.sha256(raw).hexdigest(), "2026-12-17"))
        summary = reconcile(self.db, CIK, ACC, self.output)
        self.assertEqual(summary["clusters"], 2)
        self.assertEqual(summary["observations"], 5)
        self.assertEqual(summary["date_conflicts"], 1)
        self.assertEqual(len(json.loads(self.output.read_text())["clusters"]), 2)
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM corpus_document_analysis").fetchone()[0], 4)
            self.assertEqual(set(r[0] for r in db.execute("SELECT status FROM corpus_documents")), {"DOWNLOADED"})

    def test_tampered_report_rejected(self):
        self.test_persisted_reports_integrity_and_original_ledger_unchanged()
        first = self.root / "d484096dex21.htm.json"
        first.write_text("tampered")
        with self.assertRaisesRegex(ValueError, "hash mismatch"):
            reconcile(self.db, CIK, ACC, self.output)

if __name__ == "__main__":
    unittest.main()
