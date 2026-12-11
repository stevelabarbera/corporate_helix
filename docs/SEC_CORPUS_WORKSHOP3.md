# SEC archive retrieval — Workshop 3 (Constellation pilot)

**State:** First, intentionally single-accession HTTP fetcher committed;
offline regression tests written, **not yet run on user's Mac**.
See [ADR_SEC_COMPLETE_CORPUS.md](ADR_SEC_COMPLETE_CORPUS.md).

## Real-data milestone

The user imported **77** actual SEC submissions records for Constellation issuer
CIK `0001113678` and confirmed that F-7 accession
`0001193125-23-205060` is present in `corpus_filings` with
`filing_date=2023-08-07`, `listing_status=PENDING`. Its
`d484096dex21.htm` exhibit has **not yet been retrieved/analyzed**.

## Code

- `code/sec_corpus_fetch.py`: fetches only a specifically named CIK and
  accession that already exist in the local corpus manifest. SEC-only URL
  construction; serial request pacing (default 0.5 s minimum interval),
  modest retries on selected transient HTTP/network errors, bounded response
  bytes (default 100 MB), per-file error logging, resumable document downloads,
  optional per-run `--max-documents` cap.
- Reuses `sec_corpus_manifest.enumerate_documents` and
  `sec_corpus_manifest.archive_document`, so every accession directory item
  is inventoried without form/M&A filters; raw bytes stored by content hash.
- An earlier `DOWNLOADED` record is reused if its archive path still exists;
  this pilot does not yet rehash cached files on each invocation.
- Known limitation: source listing may contain unavailable auxiliary files
  and non-downloadable directory entries. These are reported as failures rather
  than dropped. We will implement classified exceptions and explicit
  UNAVAILABLE/UNSUPPORTED dispositions after examining the real listing.
- The manifest currently rejects unusual item names; this is a known
  possible fidelity gap requiring follow-up, **not** evidence of empty filing.
- The fetcher is **not** a bulk backfill engine, historical refresh scheduler,
  parser or ownership verification step.

## First local regression defect and fix (2026-12-10)

User ran five network-free fetch tests. Four passed; one failed:
`test_full_manifest_and_restart_without_duplicate_download` expected two
document HTTP downloads but received three. The mocked SEC listing includes
`index.json`, which is itself the file already requested to enumerate the
accession. The downloader unnecessarily fetched it again and the fixture
inconsistently expected it to fail. Updated code to archive the **already
preserved listing bytes** as the `index.json` document entry, without a
duplicate HTTP request or consuming the new-document download budget.
Updated expected counts and added a zero-budget regression test. **Fix is
committed but awaits user's local rerun; no live SEC fetch verified.**

## Test before any network request

```bash
git pull --ff-only
python3 -m unittest discover -s tests -p 'test_sec_corpus_fetch.py' -v
python3 -m unittest discover -s tests -p 'test_sec_corpus_manifest.py' -v
python3 -m unittest discover -s tests -p 'test_sec_submissions_bootstrap.py' -v
```

## Single-F-7 pilot

```bash
# Reuse the same real SEC_USER_AGENT that worked for submissions bootstrap.
python3 code/sec_corpus_fetch.py \
  --db data/processed/sec_corpus.sqlite \
  --archive-dir data/raw/sec_corpus \
  --cik 0001113678 \
  --accession 0001193125-23-205060 \
  --max-documents 5

python3 code/sec_corpus_manifest.py \
  --db data/processed/sec_corpus.sqlite \
  coverage --cik 0001113678
```

This fetches the accession directory and **at most five new documents**
in lexical filename order, preserving the full directory inventory. It may
or may not fetch `d484096dex21.htm` within the cap; check the next SQL
query instead of assuming. On source HTTP restrictions, failures are logged;
there is no silent substitution or false completeness.

```bash
python3 - <<'PY'
import sqlite3
with sqlite3.connect("data/processed/sec_corpus.sqlite") as db:
    for row in db.execute(
        "SELECT filename,status,stored_path,error_reason "
        "FROM corpus_documents WHERE cik=? AND accession=? "
        "ORDER BY filename",
        ("0001113678", "0001193125-23-205060")
    ):
        print(row)
PY
```

After reviewing the fetched listing, run the same command *without*
`--max-documents` to retrieve every inventoried item for that
one accession; this remains distinct from running all 77 filings.

## Next

- Fix any genuine archive directory/filename edge cases with the real SEC
  listing preserved as an offline regression fixture.
- Verify original exhibit bytes by SHA and extract WideOrbit/Topicus evidence
  by running a parser against **full supported text**, with
  per-document analysis version and statuses.
- Add robust bulk fetch queue, state machine, explicit exception categories,
  incremental refresh and complete source reconciliation.
