#!/usr/bin/env python3
"""Read-only, source-driven verification of the GLEIF RR SQLite import.

This auditor deliberately does NOT import build_gleif_rr_index or use its
record iterator/period projection. Source JSON is the authority.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
import re
from pathlib import Path
import sqlite3
import sys
import zipfile


SUPPORTED = {"IS_DIRECTLY_CONSOLIDATED_BY", "IS_ULTIMATELY_CONSOLIDATED_BY"}


def scalar(value):
    return value.get("$") if isinstance(value, dict) and "$" in value else value


def source_records(path):
    """Read each RelationshipRecord object independently of surrounding JSON.

    Golden Copy can put the final record's closing brace and top-level
    closing delimiters on the same line. Stop at the matching object brace,
    not when the line's net brace count reaches zero. JSON string braces
    are ignored.
    """
    opener = re.compile(r'^\s*"RelationshipRecord"\s*:\s*\{')
    with zipfile.ZipFile(path) as archive:
        files = [n for n in archive.namelist() if not n.endswith("/")]
        if len(files) != 1:
            raise ValueError(f"Expected one data file in ZIP, found {len(files)}")
        with archive.open(files[0]) as stream:
            depth = 0
            quoted = False
            escaped = False
            buffer = []
            active = False
            start_line = None
            line_number = 0
            for line_number, binary in enumerate(stream, 1):
                line = binary.decode("utf-8")
                if not active:
                    match = opener.match(line)
                    if not match:
                        continue
                    active = True
                    start_line = line_number
                    depth = 0
                    quoted = escaped = False
                    buffer = []
                    segment = line[match.end() - 1:]
                else:
                    segment = line

                # Each record value starts at an opening '{'. Capture its
                # exact JSON bytes; ignore wrapper delimiters after '}'.
                for index, char in enumerate(segment):
                    if escaped:
                        escaped = False
                    elif quoted and char == "\\":
                        escaped = True
                    elif char == '"':
                        quoted = not quoted
                    elif not quoted:
                        if char == "{":
                            depth += 1
                        elif char == "}":
                            depth -= 1
                    if depth == 0:
                        buffer.append(segment[:index + 1])
                        result = json.loads("".join(buffer))
                        if not isinstance(result, dict):
                            raise ValueError("RelationshipRecord value is not an object")
                        yield result
                        active = False
                        buffer = []
                        break
                else:
                    buffer.append(segment)
            if active:
                raise ValueError(
                    "Truncated GLEIF relationship source record "
                    f"(start_line={start_line}, eof_line={line_number}, "
                    f"depth={depth}, quoted={quoted}, "
                    f"tail={''.join(buffer[-3:])[-300:]!r})"
                )


def expected_periods(rel):
    container = rel.get("RelationshipPeriods") or {}
    value = container.get("RelationshipPeriod") if isinstance(container, dict) else None
    if not value:
        return []
    if isinstance(value, dict):
        value = [value]
    if not isinstance(value, list):
        raise ValueError("Unexpected RelationshipPeriod representation")
    return [(i, scalar(p.get("PeriodType")) or "UNKNOWN",
             scalar(p.get("StartDate")), scalar(p.get("EndDate")), p)
            for i, p in enumerate(value) if isinstance(p, dict)]


def audit(source, database, max_examples=10):
    conn = sqlite3.connect(f"{Path(database).resolve().as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    counts = Counter()
    problems = []
    source_keys = set()
    visited_keys = set()

    def issue(kind, key=None):
        counts["issue_" + kind] += 1
        if len(problems) < max_examples:
            problems.append({"kind": kind, "key": key})

    try:
        for record in source_records(source):
            counts["source_scanned"] += 1
            rel = record.get("Relationship") or {}
            relation = scalar(rel.get("RelationshipType"))
            if relation not in SUPPORTED:
                counts["source_unsupported"] += 1
                continue
            a = rel.get("StartNode") or {}
            b = rel.get("EndNode") or {}
            child = scalar(a.get("NodeID")) if isinstance(a, dict) else None
            parent = scalar(b.get("NodeID")) if isinstance(b, dict) else None
            if not child or not parent:
                counts["source_incomplete"] += 1
                continue
            key = (child, parent, relation)
            counts["source_supported"] += 1
            if key in source_keys:
                issue("DUPLICATE_SOURCE_KEY", key)
                # The schema has one row per key; cannot claim one-to-one fidelity.
            source_keys.add(key)

            db_row = conn.execute(
                """SELECT raw_record_json FROM relationships
                   WHERE child_lei=? AND parent_lei=? AND relationship_type=?""", key
            ).fetchone()
            if db_row is None:
                issue("MISSING_RELATIONSHIP", key)
                continue
            visited_keys.add(key)
            try:
                restored = json.loads(db_row["raw_record_json"])
                if restored != record:
                    issue("RAW_RECORD_MISMATCH", key)
            except (ValueError, TypeError):
                issue("INVALID_RAW_RECORD_JSON", key)

            expected = expected_periods(rel)
            counts["source_periods"] += len(expected)
            if not expected:
                counts["source_without_periods"] += 1
            observed = conn.execute(
                """SELECT period_ordinal,period_type,start_date,end_date,raw_period_json
                   FROM relationship_periods
                   WHERE child_lei=? AND parent_lei=? AND relationship_type=?
                   ORDER BY period_ordinal""", key
            ).fetchall()
            if len(expected) != len(observed):
                issue("PERIOD_COUNT_MISMATCH", key)
                continue
            for exp, dbp in zip(expected, observed):
                try:
                    actual = (dbp["period_ordinal"], dbp["period_type"],
                              dbp["start_date"], dbp["end_date"],
                              json.loads(dbp["raw_period_json"]))
                except (TypeError, ValueError):
                    issue("INVALID_PERIOD_JSON", key)
                    continue
                if actual != exp:
                    issue("PERIOD_VALUE_MISMATCH", key)
                else:
                    counts["matched_periods"] += 1

        counts["database_relationships"] = conn.execute(
            "SELECT COUNT(*) FROM relationships"
        ).fetchone()[0]
        counts["database_periods"] = conn.execute(
            "SELECT COUNT(*) FROM relationship_periods"
        ).fetchone()[0]
        counts["source_unique_keys"] = len(source_keys)
        counts["matched_relationship_keys"] = len(visited_keys)
        if counts["database_relationships"] != len(source_keys):
            issue("EXTRA_OR_MISSING_DB_RELATIONSHIPS")
        if counts["database_periods"] != counts["source_periods"]:
            issue("TOTAL_PERIOD_COUNT_MISMATCH")
        if counts["source_supported"] != len(source_keys):
            # Explicitly fail rather than claiming source-record fidelity.
            issue("NON_UNIQUE_SOURCE_MAPPING")
        summary = {"counts": dict(sorted(counts.items())),
                   "examples": problems,
                   "passed": not any(k.startswith("issue_") for k in counts)}
        return summary
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zip", required=True)
    parser.add_argument("--db", required=True)
    parser.add_argument("--json", action="store_true")
    options = parser.parse_args()
    result = audit(options.zip, options.db)
    if options.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print("GLEIF RR source-to-index audit:", "PASS" if result["passed"] else "FAIL")
        for key, value in result["counts"].items():
            print(f"  {key}: {value:,}")
        for item in result["examples"]:
            print("  ISSUE:", item)
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
