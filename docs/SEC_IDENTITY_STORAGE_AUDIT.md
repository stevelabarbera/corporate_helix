# SEC Identity Storage Audit — 2026-11-29

## Scope

Reviewed the current `eval/ma-recall-four-baseline` code paths: `code/providers/edgar_resolver.py`, `code/providers/edgar_ma_provider.py`, `code/run_company_ma_expansion.py`, `code/sec_identity_bridge.py`, and `code/providers/edgar_coverage.py`. GitHub code search for `sqlite3.connect` and `CREATE TABLE` found GLEIF and other usage, not a dedicated SEC identity index. This is a code-path audit, **not** a complete inventory of all previous branches or machine-local artifacts.

## Findings

1. **SEC discovery is principally live.** `resolve_cik_by_name` downloads `company_tickers.json` when no ticker mapping is injected. `_load_submissions` downloads `submissions/CIK*.json` and selectively paginated older submission pages. Filing content fetchers retrieve documents from the SEC archive and parse them in memory.
2. **Records already carry useful SEC metadata.** Returned filing sections include CIK at the provider level, accession, form, filing date, primary document and archive URL. `edgar_coverage.py` constructs a per-company filing coverage manifest from submissions metadata. No persistent, reusable SEC-wide catalog or filing-content cache was identified in these active paths.
3. **The identity bridge is a CSV reader, not a database.** It checks audited LEI↔CIK mappings and, after the 2026-11-29 change, optionally searches a curated `cik,name,source_url` registrant CSV. A name match remains a research candidate; LEI↔CIK verification is separate.
4. **GLEIF SQLite is not the appropriate SEC authority store.** Preserve source-specific keys, evidence and update cadence. Integrate through the existing identity bridge rather than merging source schemas or copying GLEIF entity rows.
5. **No need to duplicate every filing or document in the identity index.** Preserve a compact accession-level filing reference catalog and aliases with provenance; leave SEC filing section retrieval to the existing provider, with optional caching as a separate optimization.

## Recommended implementation

Introduce **one lightweight SEC SQLite index** (e.g. `data/processed/sec_identity.sqlite`) that is consumed by the existing `sec_identity_bridge.py` and maintained by a single incremental SEC ingestion command.

Minimal normalized storage:

- `sec_entities(cik PRIMARY KEY, most_recent_observed_name, name_observed_at, ...)`: this is a **SEC registrant record**, not a legal-entity-wide identity guarantee.
- `sec_names(cik, observed_name, normalized_name, source_reference, first_seen, last_seen, ...)`: preserve each historical observation. Observation dates are not legal effective-name dates.
- `sec_filing_refs(accession PRIMARY KEY, cik, form, filed_at, archive_path, source_reference, ...)`: lightweight references, not duplicate filing text.
- `sec_import_runs(source_file, checksum, imported_at, coverage_window, status, ...)`: resumable/idempotent ingestion, provenance, missed-day repair.

Use unique constraints/transactions for idempotence and indexed normalized-name lookup. Preserve zero-to-many **candidate** results; ambiguous name↔CIK matches cannot auto-resolve. Only an independently verified crosswalk can establish LEI↔CIK equivalence.

### Integration order

1. Implement SQLite DDL plus a **pure local importer** consuming downloaded SEC company-index text with offline fixtures. Validate header handling, accession/path extraction, duplicate rows, renamed CIKs, conflicts and reruns.
2. Add an index-backed candidate reader to `sec_identity_bridge.py`, leaving the CSV option supported for backward compatibility. Do not network-access for identity resolution when a sufficiently fresh local index can answer.
3. Add a bounded, SEC-compliant daily download/refresh command with gap repair and provenance. Keep user-visible status/coverage and fallback for a missing or stale catalog.
4. Test against known historical and foreign SEC registrants; **do not assume Bayer AG is a filer**.
5. Only later consider file-content caching; avoid mixing index metadata with raw EDGAR parsing.

## Limits and policy

This proposal does **not** claim that the current code persists no SEC data anywhere in the repo or local workspace: only the live active routes were audited. SEC name records are registrant observations, not proof of CIK↔LEI ownership. M&A transaction inference remains independent of SEC identity availability; no automatic ASM-scope promotion.

Large M&A cohort/saturation evaluation stays deferred until the end-to-end SEC index path is functioning.
