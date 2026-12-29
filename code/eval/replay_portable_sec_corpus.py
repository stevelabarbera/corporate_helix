#!/usr/bin/env python3
"""Reproduce semantic/context experiments directly from a portable SEC corpus ZIP.

This tool never changes its input archive or the source SEC corpus. It
extracts files to a temporary working directory, validates the archived
document hashes, and runs the existing experiment implementations.

Usage:
 python3 code/eval/replay_portable_sec_corpus.py --archive /path/to/review.zip --check-only
 python3 code/eval/replay_portable_sec_corpus.py --archive /path/to/review.zip --out results.json

For full runs: requires spaCy and en_core_web_sm installed.
"""
from __future__ import annotations
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import zipfile

CODE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_DIR))
sys.path.insert(0, str(CODE_DIR / "eval"))

CASES = (
    ("Topicus agreement + closing", "0001193125-23-205060", "d484096dex22.htm"),
    ("Allscripts business segment", "0001193125-23-205060", "d484096dex27.htm"),
    ("TSS positive control", "0001193125-23-205060", "d484096dex21.htm"),
    ("WideOrbit positive control", "0001193125-23-205060", "d484096dex26.htm"),
    ("Topicus additional exhibit", "0001193125-23-205060", "d484096dex23.htm"),
    ("HTE historical share purchase", "0000895345-01-500612", "exhibitc.txt"),
)


@contextmanager
def _working_directory(path):
    old = os.getcwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(old)


def _extract_safe(zip_path, root):
    """Extract only regular relative members, rejecting traversal and links."""
    with zipfile.ZipFile(zip_path) as archive:
        for entry in archive.infolist():
            name = entry.filename
            pure = Path(name)
            if pure.is_absolute() or ".." in pure.parts:
                raise ValueError(f"Unsafe archive member: {name}")
            if (entry.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError(f"Symlink archive member: {name}")
        archive.extractall(root)


def _archive_db(root):
    candidates = list(root.glob("*.sqlite"))
    if len(candidates) != 1:
        raise ValueError(f"Expected exactly one root SQLite corpus index; found {len(candidates)}")
    return candidates[0]


def _check_corpus(root, db_path, cik):
    """Audit every archived downloaded document, not just positive examples."""
    checked = []
    with sqlite3.connect(db_path) as db:
        rows = db.execute(
            "SELECT accession, filename, stored_path, sha256 "
            "FROM corpus_documents WHERE cik=? AND sha256 IS NOT NULL",
            (cik,),
        ).fetchall()
    for accession, filename, raw_path, expected_sha in rows:
        if not raw_path or Path(raw_path).is_absolute() or ".." in Path(raw_path).parts:
            checked.append({"accession": accession, "filename": filename,
                            "status": "INVALID_ARCHIVE_PATH"})
            continue
        path = root / raw_path
        if not path.is_file():
            checked.append({"accession": accession, "filename": filename,
                            "status": "NOT_IN_ARCHIVE"})
            continue
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        checked.append({"accession": accession, "filename": filename,
                        "status": "VERIFIED" if actual == expected_sha else "HASH_MISMATCH"})
    return checked


def replay(archive, *, cik="0001113678", check_only=False, context_version="v3"):
    archive = Path(archive).resolve()
    if not archive.is_file():
        raise FileNotFoundError(archive)
    with tempfile.TemporaryDirectory(prefix="helix-sec-eval-") as temporary:
        root = Path(temporary)
        _extract_safe(archive, root)
        db_path = _archive_db(root)
        checks = _check_corpus(root, db_path, cik)
        summary = {
            "archive_file": archive.name,
            "cik": cik,
            "documents_indexed_with_hash": len(checks),
            "verified": sum(c["status"] == "VERIFIED" for c in checks),
            "not_in_archive": sum(c["status"] == "NOT_IN_ARCHIVE" for c in checks),
            "hash_mismatch": sum(c["status"] == "HASH_MISMATCH" for c in checks),
            "invalid_paths": sum(c["status"] == "INVALID_ARCHIVE_PATH" for c in checks),
        }
        report = {
            "experiment": "HELIX_PORTABLE_SEC_CORPUS_REPLAY_V1",
            "summary": summary,
            "source_audit": checks,
            "runs": [],
            "limitations": [
                "Curated documents are not an unbiased recall benchmark.",
                "Context observations are research candidates, not trusted M&A events.",
                "Underlying SEC bytes and ledger are not modified.",
            ],
        }
        if check_only:
            return report
        if summary["hash_mismatch"] or summary["invalid_paths"]:
            raise ValueError("Archive integrity audit failed; refusing parser replay")
        try:
            import spacy
            nlp = spacy.load("en_core_web_sm")
        except (ImportError, OSError) as exc:
            raise RuntimeError(
                "Full replay needs spaCy en_core_web_sm. "
                "Run --check-only first; install model to enable extraction."
            ) from exc
        from run_sec_transaction_context import run
        with _working_directory(root):
            for label, accession, filename in CASES:
                try:
                    result = run(str(db_path), cik, accession, filename,
                                 context_version=context_version)
                    report["runs"].append({
                        "case": label, "accession": accession, "filename": filename,
                        "status": "ANALYZED", "result": result,
                    })
                except (OSError, ValueError) as exc:
                    report["runs"].append({
                        "case": label, "accession": accession, "filename": filename,
                        "status": "ERROR", "error": f"{type(exc).__name__}: {exc}",
                    })
        report["environment"] = {
            "context_version": context_version,
            "spacy_version": spacy.__version__,
            "model": "en_core_web_sm",
            "model_version": nlp.meta.get("version"),
        }
        return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--archive", required=True, help="Portable archive with root SQLite and raw SEC files")
    p.add_argument("--cik", default="0001113678")
    p.add_argument("--check-only", action="store_true", help="Validate archive; no spaCy required")
    p.add_argument("--context-version", choices=("v1", "v2", "v3"), default="v3")
    p.add_argument("--out", default="data/eval/sec_corpus/portable_sec_corpus_replay.json")
    args = p.parse_args()
    report = replay(args.archive, cik=args.cik, check_only=args.check_only,
                    context_version=args.context_version)
    dst = Path(args.out)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "output": str(dst), "summary": report["summary"],
        "runs": [
            {"case": r["case"], "status": r["status"],
             "context_candidates": r.get("result", {}).get("analysis", {}).get("context_observation_count"),
             "error": r.get("error")}
            for r in report["runs"]
        ],
    }, indent=2))


if __name__ == "__main__":
    main()
