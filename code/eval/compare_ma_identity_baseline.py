#!/usr/bin/env python3
"""Freeze and compare Corporate Helix M&A expansion JSON, without re-running discovery.

Snapshots are deterministic for identical input/config/source bytes. A comparison
shows presence and evidence changes, NOT causal proof or a verified acquisition.
No changes to the discovery engine, SQLite, or source evaluation artifacts.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess


SCHEMA = "corporate-helix-ma-evaluation/v1"


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"), default=str)


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def file_hash(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while True:
            block = handle.read(1024 * 1024)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def fact_key(fact):
    if fact["fact_type"] == "CORPORATE_RELATIONSHIP":
        meta = fact.get("metadata") or {}
        child, parent = meta.get("child") or {}, meta.get("parent") or {}
        if child.get("lei") and parent.get("lei") and meta.get("relationship_type"):
            return ["RELATIONSHIP", str(child["lei"]).upper(), str(parent["lei"]).upper(),
                    str(meta["relationship_type"]).upper()]
    return ["FACT", str(fact.get("fact_type") or "").strip().upper(),
            str(fact.get("value") or "").strip().casefold(),
            str(fact.get("identifier") or "").strip().casefold()]


def evidence_refs(fact):
    """Preserve source-level evidence, including key-bearing metadata/probe data."""
    refs = []
    for ev in fact.get("evidence") or []:
        refs.append({"sha256": digest(ev), "source": ev.get("type") or ev.get("source")
                     or fact.get("source"), "evidence": ev})
    return sorted(refs, key=lambda r: (r["sha256"], canonical(r["evidence"])))


def summarize_fact(fact):
    return {
        "key": fact_key(fact), "value": fact.get("value"),
        "fact_type": fact.get("fact_type"), "identifier": fact.get("identifier"),
        "source": fact.get("source"), "status": fact.get("status"),
        "confidence": fact.get("confidence"),
        "pivot_eligible": bool(fact.get("pivot_eligible", False)),
        "evidence": evidence_refs(fact),
        "metadata": fact.get("metadata") or {},
    }


def read_expansion(path):
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if raw.get("schema") != "corporation-helix-iterative-expansion/v1":
        raise ValueError("Expected run_company_ma_expansion.py --json output (schema v1)")
    if not isinstance(raw.get("facts"), list):
        raise ValueError("Expansion JSON has no facts list")
    errors = [e for iteration in raw.get("iterations") or []
              for e in iteration.get("provider_errors") or []]
    errors += (raw.get("cross_source") or {}).get("errors") or []
    return raw, errors


def git_commit():
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], stderr=subprocess.DEVNULL,
            text=True, timeout=5
        ).strip()
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return None


def make_snapshot(input_path, *, label, config, sources=()):
    raw, errors = read_expansion(input_path)
    facts = {}
    for fact in raw["facts"]:
        item = summarize_fact(fact)
        key = canonical(item["key"])
        if key in facts:
            raise ValueError(f"Duplicate expansion fact key: {key}")
        facts[key] = item
    observed = sorted(facts.values(), key=lambda f: canonical(f["key"]))
    source_files = []
    for file in sorted(set(map(str, sources))):
        if not Path(file).is_file():
            raise FileNotFoundError(f"Input/source manifest file not found: {file}")
        source_files.append({"path": file, "sha256": file_hash(file)})
    # Store raw input checksum, not the potentially huge source JSON itself.
    # Normalized facts retain full evidence records.
    return {
        "schema": SCHEMA, "label": label,
        "run_config": config,
        "git_commit": git_commit(),
        "input_path": str(input_path),
        "input_sha256": file_hash(input_path),
        "source_files": source_files,
        "run_status": {
            "converged": raw.get("converged"),
            "stop_reason": raw.get("stop_reason"),
            "iterations_run": raw.get("iterations_run"),
            "provider_errors": errors,
            "complete_without_errors": bool(raw.get("converged")) and not errors,
        },
        "fact_count": len(observed), "facts": observed,
    }


def snapshot_map(snap):
    if snap.get("schema") != SCHEMA or not isinstance(snap.get("facts"), list):
        raise ValueError("Not a Corporate Helix evaluation snapshot")
    mapping = {}
    for f in snap["facts"]:
        key = canonical(f["key"])
        if key in mapping:
            raise ValueError(f"Duplicate key in snapshot: {key}")
        mapping[key] = f
    return mapping


def compare(baseline, enabled):
    left, right = snapshot_map(baseline), snapshot_map(enabled)
    if baseline.get("label") == enabled.get("label"):
        raise ValueError("Baseline and enabled snapshots must have different labels")
    keys = sorted(set(left) | set(right))
    rows = []
    for key in keys:
        before, after = left.get(key), right.get(key)
        if before and after:
            old_ev = {r["sha256"] for r in before["evidence"]}
            new_ev = {r["sha256"] for r in after["evidence"]}
            classification = ("BOTH_WITH_NEW_EVIDENCE" if new_ev - old_ev
                              else "BOTH")
        else:
            classification = "BASELINE_ONLY" if before else "ENABLED_ONLY"
        rows.append({
            "key": (after or before)["key"],
            "value": (after or before)["value"],
            "classification": classification,
            "baseline": before, "enabled": after,
            "new_evidence_count": len(
                {r["sha256"] for r in after["evidence"]}
                - {r["sha256"] for r in before["evidence"]}
            ) if before and after else 0,
        })
    counts = {v: sum(r["classification"] == v for r in rows)
              for v in ("BOTH", "BOTH_WITH_NEW_EVIDENCE", "BASELINE_ONLY", "ENABLED_ONLY")}
    unchanged_config = baseline.get("run_config") == enabled.get("run_config")
    source_checksums_match = baseline.get("source_files") == enabled.get("source_files")
    same_code = baseline.get("git_commit") == enabled.get("git_commit")
    status_ok = (baseline.get("run_status", {}).get("complete_without_errors") is True
                 and enabled.get("run_status", {}).get("complete_without_errors") is True)
    return {
        "schema": SCHEMA, "type": "comparison",
        "baseline_label": baseline["label"], "enabled_label": enabled["label"],
        "baseline_input_sha256": baseline.get("input_sha256"),
        "enabled_input_sha256": enabled.get("input_sha256"),
        "controls": {
            "same_config_manifest": unchanged_config,
            "same_code_commit": same_code,
            "same_declared_source_files": source_checksums_match,
            "both_runs_converged_without_provider_errors": status_ok,
        },
        "interpretation": (
            "ENABLED_ONLY means new relative to the frozen baseline, not proven "
            "caused by historical SEC data. Evidence differs when source records "
            "differ; no M&A event or identity has been independently verified."
        ),
        "counts": counts, "rows": rows,
    }


def save_new(path, payload):
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("x", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False))
        handle.write("\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="action", required=True)
    snap = sub.add_parser("snapshot", help="Freeze one real --json expansion output")
    snap.add_argument("--input", required=True)
    snap.add_argument("--output", required=True)
    snap.add_argument("--label", required=True)
    snap.add_argument("--config", required=True,
                      help="Same settings label for both runs; SEC index enablement is recorded separately")
    snap.add_argument("--source-file", action="append", default=[],
                      help="Hash a relevant local source dataset; may repeat")
    cmp = sub.add_parser("compare", help="Compare two previously frozen snapshots")
    cmp.add_argument("--baseline", required=True)
    cmp.add_argument("--enabled", required=True)
    cmp.add_argument("--output", required=True)
    args = ap.parse_args()
    if args.action == "snapshot":
        result = make_snapshot(args.input, label=args.label, config=args.config,
                               sources=args.source_file)
    else:
        baseline = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
        enabled = json.loads(Path(args.enabled).read_text(encoding="utf-8"))
        result = compare(baseline, enabled)
    save_new(args.output, result)
    print(json.dumps({
        "saved": args.output,
        "label": result.get("label", result.get("type")),
        "facts": result.get("fact_count"), "counts": result.get("counts"),
        "controls": result.get("controls")
    }, indent=2))


if __name__ == "__main__":
    main()
