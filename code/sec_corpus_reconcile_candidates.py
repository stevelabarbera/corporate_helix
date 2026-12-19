#!/usr/bin/env python3
"""Review-only grouping of SEC corpus observations, preserving every source.

These are candidate CLUSTERS, not verified transactions or deduplicated facts.
Never promote identities, dates, ownership, or ASM scope from this module.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sqlite3

from sec_corpus_analyze_batch import analysis_key
from sec_corpus_manifest import normalize_cik, validate_accession

VERSION = "SEC_TRANSACTION_REVIEW_CLUSTER_V1"
_SUFFIX = re.compile(r"(?:\s+(?:incorporated|inc|llc|ltd|limited|corp|corporation))\.?$", re.I)
_DATE = re.compile(r"\b(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},?\s+\d{4}\b")
_STAKE = re.compile(r"\b(\d{1,3}(?:\.\d+)?%)\s+of\s+the\s+shares\b", re.I)
_PARTY = re.compile(r"\b(?:through\s+([A-Z][A-Za-z0-9&. -]{1,65}?))(?=\s+(?:also|issued|and|acquired|purchased|completed)|[,.;])")

def normalize_target(name):
    if not isinstance(name, str):
        return ""
    name = re.sub(r"\s+", " ", name.strip().replace("’", "'"))
    name = _SUFFIX.sub("", name).strip()
    return name.casefold()

def _observation(source, kind, observation, index):
    if kind == "DATED_SHARE_PURCHASE":
        name = observation.get("target_name_candidate") or ""
        date = observation.get("reported_date")
        stake = observation.get("stake")
        evidence = observation.get("evidence") or ""
        span = [observation.get("start_char"), observation.get("end_char")]
        verb = observation.get("verb")
    else:
        event = observation.get("event") or {}
        name = event.get("object") or ""
        evidence = event.get("evidence") or ""
        # Do not substitute filing date for the transaction date.
        match = _DATE.search(evidence)
        date = match.group() if match else None
        stake_match = _STAKE.search(evidence)
        stake = stake_match.group(1) if stake_match else None
        span = None  # Legacy chunk bounds are not precise evidence offsets.
        verb = event.get("event_type")
    if not normalize_target(name):
        return None
    return {
        "target_name_candidate": name, "normalized_target": normalize_target(name),
        "observation_kind": kind, "observation_ordinal": index,
        "reported_date": date, "stake": stake, "verb_or_type": verb,
        "evidence": evidence, "evidence_span": span,
        "source": source, "review_status": "REVIEW",
        "identity_verified": False, "ownership_current_verified": False,
        "pivot_eligible": False, "asm_scope_authorized": False,
    }

def build_clusters(reports):
    """Group only within one issuer/accession; no cross-filing identity assertions."""
    clusters = {}
    for report in reports:
        source = report["source"]
        for kind, key in (("DATED_SHARE_PURCHASE", "dated_share_purchase_observations"),
                          ("LEGACY_CANDIDATE", "candidates")):
            for index, item in enumerate(report.get(key, [])):
                observation = _observation(source, kind, item, index)
                if observation is None:
                    continue
                target = observation["normalized_target"]
                bucket = clusters.setdefault(target, {"normalized_target": target,
                    "observations": [], "review_status": "REVIEW",
                    "identity_verified": False, "ownership_current_verified": False,
                    "pivot_eligible": False, "asm_scope_authorized": False})
                bucket["observations"].append(observation)

    result = []
    for target, cluster in sorted(clusters.items()):
        observations = cluster["observations"]
        dates = sorted({o["reported_date"] for o in observations if o["reported_date"]})
        stakes = sorted({o["stake"] for o in observations if o["stake"]})
        names = sorted({o["target_name_candidate"] for o in observations})
        documents = sorted({o["source"]["filename"] for o in observations})
        cluster.update({
            "cluster_id": hashlib.sha256(target.encode()).hexdigest()[:20],
            "target_names_observed": names, "reported_dates": dates,
            "stakes_observed": stakes, "source_documents": documents,
            "observation_count": len(observations),
            "date_conflict": len(dates) > 1,
            "stake_conflict": len(stakes) > 1,
            "date_resolution": "UNRESOLVED" if len(dates) > 1 else "SINGLE_REPORTED_DATE" if dates else "UNKNOWN",
            "grouping_basis": "NORMALIZED_TARGET_WITHIN_ONE_ISSUER_ACCESSION",
            "grouping_confidence": "REVIEW_ONLY_POTENTIAL_DUPLICATES",
            "role_resolution": "UNRESOLVED",
        })
        result.append(cluster)
    return result

def reconcile(db_path, cik, accession, out_path, *, model="en_core_web_sm",
              allow_degraded=False, chunk_chars=11000, overlap_chars=350):
    cik, accession = normalize_cik(cik), validate_accession(accession)
    key = analysis_key(model, allow_degraded, chunk_chars, overlap_chars)
    with sqlite3.connect(db_path) as db:
        rows = db.execute(
            "SELECT a.filename,a.disposition,a.report_path,a.report_sha256,"
            "a.source_sha256,d.sha256 "
            "FROM corpus_document_analysis a JOIN corpus_documents d "
            "ON a.cik=d.cik AND a.accession=d.accession AND a.filename=d.filename "
            "WHERE a.cik=? AND a.accession=? AND a.analysis_key=? "
            "ORDER BY a.filename", (cik, accession, key)).fetchall()
    if not rows:
        raise ValueError("No recorded batch analysis for selected accession/settings")
    reports = []
    dispositions = {}
    for filename, disposition, path, digest, ledger_source_digest, current_source_digest in rows:
        dispositions[disposition] = dispositions.get(disposition, 0) + 1
        if disposition not in ("ANALYZED", "ANALYZED_NO_MA"):
            continue
        if ledger_source_digest != current_source_digest:
            raise ValueError(f"Source archive hash changed since analysis: {filename}")
        if not path or not digest:
            raise ValueError(f"Missing saved analysis report: {filename}")
        raw = Path(path).read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError(f"Analysis report hash mismatch: {filename}")
        report = json.loads(raw)
        src = report["source"]
        if (src.get("cik"), src.get("accession"), src.get("filename"), src.get("sha256")) != (
                cik, accession, filename, ledger_source_digest):
            raise ValueError(f"Source provenance mismatch: {filename}")
        reports.append(report)
    clusters = build_clusters(reports)
    output = {"schema": VERSION, "cik": cik, "accession": accession,
              "analysis_key": key, "documents_with_ledger_rows": len(rows),
              "documents_with_readable_reports": len(reports),
              "dispositions": dispositions, "clusters": clusters,
              "warning": "Candidate clusters only: duplicates, dates, party identities, and current ownership all require review."}
    destination = Path(out_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(output, indent=2, sort_keys=True), encoding="utf-8")
    return {"output": str(destination), "clusters": len(clusters),
            "observations": sum(c["observation_count"] for c in clusters),
            "date_conflicts": sum(c["date_conflict"] for c in clusters),
            "cluster_summaries": [{k: c[k] for k in
                ("target_names_observed", "reported_dates", "source_documents",
                 "observation_count", "date_conflict", "role_resolution")}
                for c in clusters]}

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", default="data/processed/sec_corpus.sqlite")
    p.add_argument("--cik", required=True)
    p.add_argument("--accession", required=True)
    p.add_argument("--out", default="data/eval/sec_corpus/reconciled_candidates.json")
    p.add_argument("--model", default="en_core_web_sm")
    p.add_argument("--allow-degraded-parser", action="store_true")
    p.add_argument("--chunk-chars", type=int, default=11000)
    p.add_argument("--overlap-chars", type=int, default=350)
    a = p.parse_args()
    print(json.dumps(reconcile(a.db, a.cik, a.accession, a.out,
        model=a.model, allow_degraded=a.allow_degraded_parser,
        chunk_chars=a.chunk_chars, overlap_chars=a.overlap_chars),
        indent=2, sort_keys=True))

if __name__ == "__main__":
    main()
