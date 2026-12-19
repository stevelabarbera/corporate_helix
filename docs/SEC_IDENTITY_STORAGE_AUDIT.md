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


## Implemented initial slice — 2026-11-29

The first **offline** importer is committed:

- `code/build_sec_identity_index.py`: consumes official SEC `master.idx` **pipe-delimited** filing-index text, not fixed-width `company.idx`. Same filing-index purpose, more robust parsing for long names. Creates `sec_entities`, `sec_names`, `sec_filing_refs`, `sec_import_runs`. Atomic import with explicit provenance URLs and source SHA-256; repeat imports are idempotent.
- `code/sec_identity_bridge.py`: optional read-only SEC SQLite candidate lookup, preserving unique-vs-ambiguous CIK reporting and **never** treating a name as a verified LEI↔CIK mapping. Existing curated CSV and crosswalk still work.
- `code/run_company_ma_expansion.py`: `--sec-index-db` chooses the local SEC SQLite candidate store.
- `tests/test_sec_identity_index.py`: offline index ingestion/name-history/dedup/invalid-source/ambiguity and identity bridge regressions.

Sample commands after downloading an SEC `master.idx` using an appropriately identified SEC-compliant HTTP client:

```bash
python3 code/build_sec_identity_index.py \
  --index /path/to/official/master.idx \
  --source-url https://www.sec.gov/Archives/edgar/full-index/2026/QTR4/master.idx \
  --db data/processed/sec_identity.sqlite

python3 -m unittest discover -s tests -p 'test_sec_identity_index.py' -v
python3 -m unittest discover -s tests -p 'test_sec_identity_bridge.py' -v
python3 -m unittest discover -s tests -p 'test_ma_bidirectional.py' -v
python3 -m unittest discover -s tests -p 'test_ma_cross_source_integration.py' -v
```

The example URL must match the actual downloaded official source; the tool does not independently verify the content against SEC, so import provenance is a declared URL + source hash rather than cryptographic SEC attestation. Historical aliases are **observations in SEC filings**, not established legal effective dates. Index rows may include natural persons and non-corporate filers: company-type classification is a later task.

**Outstanding:** automated, SEC-compliant downloader, daily refresh state/repair, quarterly reconciliation, better provenance for corrections of existing accession records, and avoid per-query ticker JSON fetch where a sufficiently fresh local index is available. The broad M&A benchmarks remain deferred.


## Daily SEC refresh coordinator — implemented code, pending local test gate

`code/refresh_sec_identity_index.py` retrieves the SEC's daily **master** index for a bounded date range, reuses `build_sec_identity_index.import_index`, and emits JSON results. It requires a descriptive, identifiable `--user-agent` containing a contact email; supports only completed dates; skips weekends; limits runs to 31 weekdays by default; paces downloads. HTTP 404 is a **retryable absence**, not success. HTTP 403/429 and network errors stop the run.

Example manual nightly catch-up (dates here are illustrative; use the most recent completed workdays):

```bash
python3 code/refresh_sec_identity_index.py \
  --start 2026-11-23 --end 2026-11-27 \
  --user-agent "Corporate Helix research team contact@example.org" \
  --db data/processed/sec_identity.sqlite \
  --cache-dir data/raw/sec_daily_index
```

Use **your real contact email** in the user agent; the above is a placeholder. Exit code 2 means gaps or revisions requiring review, and the JSON indicates which dates. Re-run a past date window to recover missed days, including dates previously unavailable because of publication delay; holidays may legitimately remain 404. A source URL whose downloaded content SHA-256 differs from a previously imported SHA is cached and marked `SOURCE_REVISED_REVIEW_REQUIRED` without altering the existing SQLite snapshot. That is *detection and quarantine*, **not yet automatic source-revision reconciliation**.

```bash
python3 -m unittest discover -s tests -p 'test_sec_identity_refresh.py' -v
python3 -m unittest discover -s tests -p 'test_sec_identity_index.py' -v
python3 -m unittest discover -s tests -p 'test_sec_identity_bridge.py' -v
python3 -m unittest discover -s tests -p 'test_ma_bidirectional.py' -v
python3 -m unittest discover -s tests -p 'test_ma_cross_source_integration.py' -v
```

A system cron/launchd job and an automated cursor/holiday-aware lookback policy **are not yet configured**. For now, a caller specifies the desired date window; the importer is idempotent when it sees a previously processed index. Do not claim unattended scheduled operation yet. A historical backfill should import quarterly/full `master.idx` snapshots first, then use daily files for incremental refresh. Only discover relevant SEC CIK candidates; never auto-promote an LEI↔CIK association from a name match.


### Import-run identity correction (2026-11-30)

The source content checksum **alone is not a unique SEC index ingestion identity**: distinct daily source URLs may have identical bytes (for example repeated/empty-change filing sets). Original `sec_import_runs(source_sha256 PRIMARY KEY)` incorrectly marked the second URL as already imported and omitted its provenance. The unique key is now `(source_index_url, source_sha256)`, while the filing accession remains the deduplication key for `sec_filing_refs`. The importer automatically and transactionally migrates the legacy `sec_import_runs` table on the next invocation without dropping recorded history. A focused offline test recreates the old schema, migrates it, and verifies two distinct URLs sharing the same hash remain independently recorded. Also verified by the existing repeated-accession refresh test after local rerun (pending).

Run both importer and refresh suites after pulling. Do not delete or recreate local `sec_identity.sqlite` to implement this fix; migration is in place.


### First live-fetch diagnostic (2026-11-30)

The first attempted live import of the official 2026-11-24 daily master index failed **before SQLite mutation** with `Missing master.idx pipe-delimited header`. The user's command still carried the documentation placeholder `your-email@example.com` in `--user-agent`. The SEC official directory lists `master.20261124.idx`, but the bytes delivered to that client have not yet been inspected, so access rejection is **suspected, not proven**. The SEC documents that automated clients should identify their company and contact in User-Agent headers.

The downloader now rejects that placeholder early, detects HTTP-200 HTML response bodies, and on invalid index content reports source URL, byte length, SHA-256, and a short sanitized preview. Nothing is cached or imported when parsing fails. The validation helper also protects injected/test fetchers. Do not include passwords, API keys, or private contents in the User-Agent. Re-run with a genuine contact email and check the diagnostic preview if SEC still returns unexpected bytes.


### Live SEC master-index ruler handling (2026-11-30)

The November 24 live response reached the row parser: the header was recognized but parsing stopped on **line 8** with an invalid filing date. This is consistent with a pipe-separated dash ruler immediately after the header, which the prior parser did not skip (it only skipped lines containing dashes and no pipe marks). The parser now skips blank/ruler-only lines including pipe-column rulers, while still failing on malformed non-ruler records, including impossible calendar dates. Offline regression covers both behaviors. If the source still fails, the error now includes a bounded preview of the affected row to confirm the actual problem. No production data was imported from the failed live response.


### Live SEC daily filing date normalization (2026-12-01)

A real SEC `2026-11-24` index filing row showed the fourth field as **`20261124`** (compact `YYYYMMDD`), rather than the previously assumed `YYYY-MM-DD`. The first observed row was `1000249|FIRST EAGLE VARIABLE FUNDS|497|20261124|edgar/data/1000249/0000930413-26-003527.txt`. Importer now accepts both date spellings, validates real calendar dates, and stores only ISO `YYYY-MM-DD` in entity/name/filing tables, preserving lexical date comparisons. The accession prefix differs from the archive-directory CIK (legitimate filer-agent case) and was already supported.

Regression tests were added for the exact observed daily row, date normalization, impossible dates and malformed compact dates. Pull and run the SEC index and refresh suites before retrying the live source. The previously failed response was **not** imported.


### Repeated accession across CIKs — live SEC index fix (2026-12-01)

The 2026-11-24 live import passed date/header validation, then encountered `Conflicting SEC filing accession: 0001628280-26-075804`. The earlier `sec_filing_refs(accession PRIMARY KEY)` incorrectly assumed one accession appears under at most one registrant CIK. SEC index associations can refer to the same submission under different CIK archive directories; **the key for indexed filing attribution is `(cik, accession)`**. A new migration preserves legacy rows while replacing the primary key, and the importer uses `WHERE cik=? AND accession=?` for deduplication. Identical observations remain idempotent, while a single CIK/accession pointing to a different archive path remains a conflict. This is not a filing-date regression.

The migration executes automatically on the next import; do not delete or rebuild the index. Offline regression tests cover two CIK rows sharing an accession, migration from the old accession-only schema, and identical-row deduplication. The previous live attempt exited before committing the failed index (the importer processes in one transaction).


## Historical quarterly backfill (2026-12-02)

The SEC provides completed historical quarterly `master.idx` files under `https://www.sec.gov/Archives/edgar/full-index/YYYY/QTRn/master.idx`. The current quarter's `full-index` is **mutable**, so `code/backfill_sec_identity_quarters.py` deliberately restricts input to completed quarters. EDGAR historical index availability dates to 1994/1995; early-era source formats still require real-source validation before a complete historical run.

The backfill downloads **index metadata only**, never the underlying filing documents, and calls the same strict `parse_master_idx` and transactional `import_index` as daily refresh. It saves each validated source under `data/raw/sec_quarterly_index/master.YYYY.QTRn.<sha-prefix>.idx`, records source URL plus complete SHA-256 in `sec_import_runs`, and resumes idempotently on reruns. Changed same-URL content is cached for review and never automatically replaces previously imported evidence. HTTP 404 is reported as a gap; other HTTP errors stop the run. Default maximum is four completed quarters per invocation; 1-second pause between requests. This is deliberately **not** an unsupervised decades-long scheduler.

First controlled pilot, after running offline tests:

```bash
git pull --ff-only
python3 -m unittest discover -s tests -p 'test_sec_identity_quarterly_backfill.py' -v
python3 -m unittest discover -s tests -p 'test_sec_identity_index.py' -v
python3 code/backfill_sec_identity_quarters.py \
  --start 2026-Q3 --end 2026-Q3 \
  --user-agent "CorporateHelix_Research REAL_EMAIL" \
  --db data/processed/sec_identity.sqlite \
  --cache-dir data/raw/sec_quarterly_index
```

Replace `REAL_EMAIL` with a genuine contact address; do not commit it into source code. The verified SEC directory lists 2026 Q3 `master.idx` (~26 MB), a *completed* quarter. Compare output `records` with `new_filings`; their difference can include repeated CIK/accession rows or previously indexed daily filings, and is **not automatically an ingestion error**. After the pilot: `PRAGMA integrity_check`, inspect `sec_entities`, `sec_names`, `sec_filing_refs`, `sec_import_runs`, then expand a bounded historical window and measure new name/CIK candidates and M&A recall. A file-availability gap is not the same as an absence of filings. Never promote a SEC name match to a proven LEI↔CIK crosswalk or ASM ownership claim.

**Status:** quarterly coordinator and seven offline tests committed; live quarterly import and local tests pending user execution. The November 24 daily import previously reported success (6,471 records, 6,385 new filing associations).
