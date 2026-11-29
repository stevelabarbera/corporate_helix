# GLEIF relationship history — first correctness slice

2026-11-27, branch `eval/ma-recall-four-baseline`, PR #19.

## Existing work that this extends

- `code/root_entity_resolver.py:_relationship_applies_now` already checks current-snapshot `ACTIVE` and explicit relationship interval eligibility. That check **does not** prove current ownership, and cannot reconstruct historical status.
- `code/build_gleif_rr_index.py` already distinguished `RELATIONSHIP_PERIOD`, `ACCOUNTING_PERIOD`, and `DOCUMENT_FILING_PERIOD`. Its `relationship_periods` implementation previously used a dictionary indexed by type, silently flattening repeated types.
- Other GLEIF parsing in `code/providers/gleif.py` also uses a first-period projection; it has **not** been migrated in this slice. No alternative temporal truth source should be inferred from that projection.

## Changes

- The rebuild-only RR importer adds `relationship_periods` with ordered typed entries (`period_ordinal`), original raw JSON per period, plus raw JSON for the entire RR record on `relationships`. Existing flat start/end columns remain as **compatibility-only first-of-type projections**. Consumers needing complete periods must use the new table.
- `relationship_periods` is populated in the same DB transaction as the relationship row; supported entries retain duplicate period types and their input order.
- `relationships.first_seen_snapshot` and `last_seen_snapshot` are **the same source filename on a single fresh rebuild**. They do *not* establish real cross-snapshot observation history. The importer deletes/recreates its output DB; true multi-snapshot observation history requires a separate append-only audit table, not this field.
- `code/gleif_temporal.py` provides `CURRENT_SUPPORTED`, `CURRENT_UNRESOLVED`, `HISTORICAL_ONLY` as **support-level classifications**, not legal ownership verdicts. Relationship end is distinct from accounting end. `HISTORICAL_ONLY` needs inactive status and a bounded old relationship period; contradictory ACTIVE/ended periods remain unresolved. Missing, lapsed, stale and contradictory evidence must not become current supported.
- `CURRENT_SUPPORTED` currently uses a **conservative, provisional 730-day accounting recency heuristic** together with an active relationship, published registration, and an eligible explicit relationship period. The threshold is not an official GLEIF rule or ownership confirmation; it should be calibrated against historical snapshots.
- `code/providers/gleif_relationship_provider.py` reads the new period table when present, attaches all typed periods and the assessment to each review-only GLEIF edge. Legacy indexes remain readable with `period_provenance=LEGACY_FLATTENED_INDEX`. Their missing duplicate periods cannot be inferred.

**Non-negotiable trust boundary**: none of these classifications grants accepted fact status, recursive pivots, M&A event confirmation, or ASM scope authorization. `CURRENT_SUPPORTED` means *current-snapshot evidence is internally compatible and recent enough for investigation*, not ownership proven.

## Local validation

```bash
git pull --ff-only
python3 -m py_compile code/build_gleif_rr_index.py code/gleif_temporal.py code/providers/gleif_relationship_provider.py
python3 -m unittest discover -s tests -p 'test_gleif_temporal.py' -v
python3 -m unittest discover -s tests -p 'test_ma_cross_source_integration.py' -v
python3 -m unittest discover -s tests -p 'test_ma_bidirectional.py' -v
```

**Do not overwrite the existing RR index yet.** Rebuild into a *new* filename using your actual source zip, then compare row counts and targeted Bayer Animal Health / Monsanto examples before switching the default index. Existing indexes have already lost repeated period entries, so they cannot be repaired without the original source ZIP.

## Still open

1. Validate full Golden Copy import and period counts against the raw source, including duplicate relationship-record keys and repeated period classes. The existing composite unique index retains only one row per pair/type, which may still hide multiple source records for the same key; a versioned observation table is required for complete record-level losslessness.
2. Add immutable multi-snapshot first/last-seen observation history, rather than treating rebuild metadata as historical truth.
3. Migrate the alternative `code/providers/gleif.py` parser and the root resolver to shared period-aware assessment, after checking baseline root resolution regression risk.
4. Quantify conflicts, stale periods and missing fields across the full dataset; calibrate recency instead of relying on a provisional fixed heuristic.


## Source-to-index fidelity gate (read-only)

Run the independent auditor against the same ZIP used to build v2:

```bash
python3 -m unittest discover -s tests -p 'test_gleif_rr_import_integration.py' -v
python3 code/audit_gleif_rr_source_fidelity.py \\
  --zip "../Gleif_Golden_Copies/20260817-0800-gleif-goldencopy-rr-golden-copy.json.zip" \\
  --db "data/processed/gleif_rr_history_v2.sqlite"
```

The auditor uses its own ZIP iterator and source-period extraction, compares semantic raw JSON, checks each period's source ordinal/type/start/end and raw JSON, and reports duplicate source composite keys, database row counts, source/support/period counts, and the number of supported records without periods. A source key collision makes the audit fail closed because the current unique index cannot represent multiple independent source observations under one key.

This is an I/O-intensive read-only scan of the full source ZIP; it does not modify either the original or v2 database. Do not switch consumers to the v2 index until the report has been reviewed.


## SEC–GLEIF integration: temporal propagation (2026-11-29)

The source-to-index audit completed **PASS** for all 258,887 supported RR relationships and 591,239 typed period entries (three ZIP reader integration tests passed locally). The independent ZIP reader sees 484,559 total records versus 484,558 from the importer, a one-record *unsupported* final-wrapper discrepancy, which should be separately corrected before generalizing the scanner.

The integration workstream is resumed; broad cohort and saturation benchmarks remain deferred. This slice:

- `ma_bidirectional.py`: group direct/ultimate edge assessments per counterparty; expose classifications, reason codes and as-of dates; rank current-supported evidence before unresolved/legacy/historical evidence **within the same seed/relationship direction**. Do not suppress historical leads: SEC research may find past acquisitions and divestitures.
- `ma_cross_source.py`: carry temporal classification and reasons into each SEC↔GLEIF evidence association and its summary link. Explicit `asm_scope_authorized=False`; a matching SEC parser candidate cannot upgrade GLEIF current-ownership certainty.
- All cross-source associations and reverse SEC probe results remain REVIEW-only and non-pivot.

Focused checks (not the deferred large-scale benchmarks):

```bash
git pull --ff-only
python3 -m unittest discover -s tests -p 'test_ma_bidirectional.py' -v
python3 -m unittest discover -s tests -p 'test_ma_cross_source_integration.py' -v
python3 -m unittest discover -s tests -p 'test_gleif_temporal.py' -v
```

Next: verify the full real-data CLI with `--rr-index data/processed/gleif_rr_history_v2.sqlite` explicitly and bounded `--gleif-sec-probes`, inspect weak/missing SEC CIK coverage; audit other graph consumers for alternate eligibility logic before changing default indices or expanding evaluation.


## SEC registrant discovery beyond tickers — initial integration slice (2026-11-29)

The SEC's `company_tickers.json` lookup is useful but not exhaustive for historical/foreign/unlisted registrants. We introduced **optional, explicitly sourced** CSV candidate discovery without changing the verified LEI↔CIK authority boundary.

- `code/sec_identity_bridge.py:discover_registrant_candidates` matches normalized **whole** registrant names to `cik,name,source_url` CSV rows. The `source_url` must point to a `https://www.sec.gov/` page; the provided URL is provenance only, **not independent validation of row contents**. Source rows must be curated from SEC records before use.
- A single match becomes `REGISTRANT_NAME_CANDIDATE` for bounded SEC investigation; `identity_verified_lei_cik=False`. Conflicting CIKs, including conflicts against SEC ticker lookup, become `AMBIGUOUS_SEC_REGISTRANT`, no selected CIK.
- Independently audited `VERIFIED_CROSSWALK` remains highest authority. **A name match is never a verified LEI→CIK mapping**, and a non-filing entity should not be assigned a CIK by inference.
- `code/run_company_ma_expansion.py` accepts `--sec-registrant-index path/to/registrants.csv`, and records method, source, ambiguity/coverage diagnostics on each SEC probe. Omitted flag preserves prior ticker/crosswalk behavior.
- This is *not yet automated comprehensive SEC registrant enumeration*. A curated SEC-derived CSV is required for cases outside `company_tickers.json`; do not claim this resolves Bayer until the source identifies an actual eligible SEC filer.

Test:

```bash
git pull --ff-only
python3 -m unittest discover -s tests -p 'test_sec_identity_bridge.py' -v
python3 -m unittest discover -s tests -p 'test_ma_bidirectional.py' -v
python3 -m unittest discover -s tests -p 'test_ma_cross_source_integration.py' -v
```

Follow-up: build an official SEC registrant index ingestion job with verifiable source metadata, and verify whether Bayer AG has a direct eligible SEC filing CIK; otherwise pivot to buyer/counterparty-side SEC research. Keep M&A saturation benchmarks deferred until integration complete.
