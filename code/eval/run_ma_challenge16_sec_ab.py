#!/usr/bin/env python3
"""Paired SEC-index A/B for the frozen MA_CHALLENGE16_V1 queries.

Does not modify the discovery engine or previous result files. Each company's
two runs use the same code/config and are saved independently. This is a
candidate-discovery comparison, not independently scored M&A recall.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "code/eval"))
from compare_ma_identity_baseline import compare, make_snapshot, save_new


def hash_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def root_sec_probe(raw):
    for fact in raw.get("facts", []):
        if fact.get("source") == "SEED":
            return (fact.get("metadata") or {}).get("sec_probe") or {}
    return {}


def stats(raw):
    return {
        "facts": len(raw.get("facts", [])),
        "sec_probe": root_sec_probe(raw),
        "edgar_candidates_seen": (raw.get("cross_source") or {}).get("edgar_candidates_seen"),
        "relationship_facts": (raw.get("cross_source") or {}).get("relationship_facts"),
        "sec_candidate_research": {
            "investigated_additional": (raw.get("sec_candidate_research") or {}).get("investigated_additional", 0),
            "deferred": (raw.get("sec_candidate_research") or {}).get("deferred", 0),
            "research_paths": [
                {"cik": c.get("cik"), "status": c.get("research_status"),
                 "filings": c.get("filings_retrieved"),
                 "sections": c.get("sections_retrieved"),
                 "ma_leads": len(c.get("ma_leads") or [])}
                for c in (raw.get("sec_candidate_research") or {}).get("candidates", [])
            ],
        },
    }


def run_expansion(company, *, mode, args, path):
    cmd = [
        sys.executable, str(ROOT / "code/run_company_ma_expansion.py"),
        "--company", company,
        "--as-of", args.as_of,
        "--max-iterations", str(args.max_iterations),
        "--max-sec-candidates", str(args.max_sec_candidates),
        "--max-gleif-edges", str(args.max_gleif_edges),
        "--gleif-sec-probes", str(args.gleif_sec_probes),
        "--max-sec-research-ciks", str(args.max_sec_research_ciks),
        "--lei-index", str(args.lei_index),
        "--rr-index", str(args.rr_index),
        "--json",
    ]
    if mode == "enabled":
        cmd += ["--sec-index-db", str(args.sec_index_db)]
    env = dict(os.environ)
    env["SEC_USER_AGENT"] = args.sec_user_agent
    result = subprocess.run(cmd, capture_output=True, text=True,
                            cwd=ROOT, env=env, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"{company} {mode}: exit={result.returncode}; "
                           f"stderr={result.stderr[-1600:]}")
    try:
        raw = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"{company} {mode}: invalid JSON; "
                           f"stderr={result.stderr[-1200:]}") from exc
    if raw.get("schema") != "corporation-helix-iterative-expansion/v1":
        raise RuntimeError(f"{company} {mode}: unexpected output schema")
    # A study run with captured provider errors is still useful diagnostic
    # evidence; never mislabel it as a clean successful baseline.
    save_new(path, raw)
    return raw


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--study", type=Path,
                    default=ROOT / "data/eval_study/ma_challenge16_v1.json")
    ap.add_argument("--output-dir", type=Path,
                    default=ROOT / "data/eval_study/ma_challenge16_sec_ab_202612")
    ap.add_argument("--sec-index-db", type=Path,
                    default=ROOT / "data/processed/sec_identity.sqlite")
    ap.add_argument("--lei-index", type=Path,
                    default=ROOT / "data/processed/gleif_lei.sqlite")
    ap.add_argument("--rr-index", type=Path,
                    default=ROOT / "data/processed/gleif_rr.sqlite")
    ap.add_argument("--as-of", default="2026-12-01")
    ap.add_argument("--max-iterations", type=int, default=3)
    ap.add_argument("--max-sec-candidates", type=int, default=30)
    ap.add_argument("--max-gleif-edges", type=int, default=150)
    ap.add_argument("--gleif-sec-probes", type=int, default=0)
    ap.add_argument("--max-sec-research-ciks", type=int, default=0,
                    help="Additional SEC CIK research paths per query (0 disables)")
    ap.add_argument("--limit", type=int, default=0,
                    help="Pilot first N cohort entries; 0 runs the whole cohort")
    ap.add_argument("--sec-user-agent", default=os.environ.get("SEC_USER_AGENT"))
    args = ap.parse_args()

    if not args.sec_user_agent or "@" not in args.sec_user_agent:
        ap.error("Set SEC_USER_AGENT to a real SEC research contact before running")
    for name, path in (("SEC index", args.sec_index_db),
                       ("GLEIF L1", args.lei_index), ("GLEIF L2", args.rr_index)):
        if not path.is_file():
            ap.error(f"{name} file missing: {path}")
    study = load_json(args.study)
    if study.get("study_id") != "MA_CHALLENGE16_V1":
        ap.error("Expected frozen MA_CHALLENGE16_V1 study definition")
    companies = study["companies"]
    if len(companies) != 16:
        ap.error(f"Expected 16 companies, got {len(companies)}")
    if args.max_sec_research_ciks < 0:
        ap.error("--max-sec-research-ciks must be >= 0")
    if args.limit < 0:
        ap.error("--limit must be >= 0")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = args.output_dir / "manifest.json"
    settings = {
        "study_id": study["study_id"], "study_sha256": hash_file(args.study),
        "as_of": args.as_of, "max_iterations": args.max_iterations,
        "max_sec_candidates": args.max_sec_candidates,
        "max_gleif_edges": args.max_gleif_edges,
        "gleif_sec_probes": args.gleif_sec_probes,
        "max_sec_research_ciks": args.max_sec_research_ciks,
        "sec_index_db": str(args.sec_index_db),
        "lei_index": str(args.lei_index), "rr_index": str(args.rr_index),
    }
    git_sha = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    settings["git_commit"] = git_sha
    # Hash metadata on the index is expensive to recompute every company.
    # Capture index file size/mtime here; the exact SEC source hashes reside
    # separately in sec_import_runs. Do not present it as byte-for-byte frozen.
    settings["sec_index_bytes"] = args.sec_index_db.stat().st_size
    settings["sec_index_mtime_ns"] = args.sec_index_db.stat().st_mtime_ns
    if manifest_path.exists():
        if load_json(manifest_path) != settings:
            ap.error("Existing cohort manifest differs: choose a NEW --output-dir")
    else:
        save_new(manifest_path, settings)

    selected = companies[:args.limit] if args.limit else companies
    for i, spec in enumerate(selected, 1):
        ident, company = spec["id"], spec["query"]
        paths = {mode: args.output_dir / f"{ident}_{mode}.json"
                 for mode in ("baseline", "enabled")}
        print(f"[{i}/{len(selected)}] {company}", flush=True)
        raw = {}
        for mode in ("baseline", "enabled"):
            path = paths[mode]
            if path.exists():
                raw[mode] = load_json(path)
                print(f"  {mode}: using preserved {path.name}", flush=True)
            else:
                print(f"  {mode}: running", flush=True)
                raw[mode] = run_expansion(company, mode=mode, args=args, path=path)
            probe = root_sec_probe(raw[mode])
            print(f"    facts={len(raw[mode].get('facts', []))} "
                  f"SEC={probe.get('status')} CIK={probe.get('cik')} "
                  f"filings={probe.get('filings_retrieved')} "
                  f"sections={probe.get('sections_retrieved')}", flush=True)
        config = (f"{ident}|as_of={args.as_of}|iterations={args.max_iterations}|"
                  f"candidates={args.max_sec_candidates}|edges={args.max_gleif_edges}|"
                  f"reverse={args.gleif_sec_probes}|research={args.max_sec_research_ciks}")
        snapshot_paths = {}
        for mode in ("baseline", "enabled"):
            path = args.output_dir / f"{ident}_{mode}.snapshot.json"
            snapshot_paths[mode] = path
            if not path.exists():
                save_new(path, make_snapshot(paths[mode], label=mode, config=config))
        comp_path = args.output_dir / f"{ident}_comparison.json"
        if not comp_path.exists():
            left = load_json(snapshot_paths["baseline"])
            right = load_json(snapshot_paths["enabled"])
            save_new(comp_path, compare(left, right))
        counts = load_json(comp_path)["counts"]
        print(f"    delta: {counts}", flush=True)
    summary = []
    for spec in companies:
        paths = {m: args.output_dir / f"{spec['id']}_{m}.json"
                 for m in ("baseline", "enabled")}
        comp = args.output_dir / f"{spec['id']}_comparison.json"
        if not all(p.exists() for p in paths.values()) or not comp.exists():
            continue
        summary.append({
            "id": spec["id"], "query_as_supplied": spec["query"],
            "baseline": stats(load_json(paths["baseline"])),
            "enabled": stats(load_json(paths["enabled"])),
            "comparison_counts": load_json(comp)["counts"],
        })
    summary_path = args.output_dir / "summary.json"
    # Summary is derived and may be extended during a resumed cohort. Preserve
    # immutable per-company evidence and atomically replace only this aggregate.
    tmp = summary_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({
        "schema": "corporate-helix-ma-challenge16-sec-ab/v1",
        "comparison_is_not_m_and_a_recall": True,
        "study_id": study["study_id"], "companies_complete": len(summary),
        "companies_total": 16, "rows": summary,
    }, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(summary_path)
    print(f"Completed {len(summary)}/16 pairs. Summary: {summary_path}")


if __name__ == "__main__":
    main()
