# SEC issuer-wide corpus expansion — 2026-12-17

## 2026-12-18 persistent SEC 504 without collection starvation

After the next bounded 2002 fetch, user reports 7 of 77 filing listings
enumerated, 61 file records total: **53 DOWNLOADED**, **7 NOT_FOUND**,
**1 FAILED**; no files currently PENDING. The sole FAILED file is
`0000895345-02-000590-index.html`, which returned HTTP **504 twice**
despite fetcher retries. Unlike 404, this remains retryable and is not
treated as missing forever. However automatically selecting the same
FAILED-only accession on every bounded run would prevent collection
from progressing through 70 other listing records.

The issuer-wide scheduler now **skips FAILED-only filings during normal
fetch progression**, while preserving original document error records
and showing them in `document_states`. An explicit
`--retry-failed` reruns those document requests (including transient
HTTP 504) whenever the user chooses to revisit them; this can be done
after a broader initial collection. The standalone single-accession
downloader retains automatic failed retries unless `--skip-failed`
is selected. **These changes and regression tests are committed but
still require user's local validation.**

```bash
git pull --ff-only
python3 -m unittest discover -s tests -p 'test_sec_corpus_fetch.py' -v
python3 -m unittest discover -s tests -p 'test_sec_corpus_issuer.py' -v
python3 code/sec_corpus_issuer.py --db data/processed/sec_corpus.sqlite \
  --cik 0001113678 --mode fetch \
  --max-accessions 2 --max-documents-per-accession 5
```

The next normal fetch should advance to previously unenumerated
accessions, while 504 remains in coverage gaps. To revisit failed
documents later: add `--retry-failed`; to also revisit HTTP 404
records, add `--retry-not-found`. Neither option changes source
inventories or acts as a discovery filter. No transaction analysis is
implied by successful downloading.

## 2026-12-18 progression and coverage reporting

The user confirmed that previously deferred documents in the 2001-11-02
and 2002-07-10 accessions were fetched successfully: two files plus one
file, respectively, with zero new errors and the known HTTP 404 header
pages preserved as `NOT_FOUND`. Their report showed **5 enumerated
filings, 48 document records, 40 downloaded** *before* that invocation;
afterward, **43 downloaded** (48 total listed, including unresolved gaps
and others not necessarily downloaded).

To avoid confusing pre-run counts with post-run counts, `fetch` and
`analyze` summaries now include `before` and `after` coverage
snapshots, each with listing states, document states and analysis states.
Top-level coverage fields are updated to post-run values;
`unfinished_accessions_after` reports the true post-run queue, while
`remaining_accessions_to_visit` retains its prior meaning (not
attempted in this invocation). No raw files or evidence are modified
by reporting. New regression tests are committed but local test
execution is pending.

## Verified baseline
Constellation issuer CIK `0001113678`: user recovered 77 submissions
filing rows (independent of incomplete master.idx) and finished document
fetch + processing for accession `0001193125-23-205060`:
23 inventoried/downloaded documents, 13 text-supported document analyses
(4 with candidate observations, 9 with none), 10 unsupported images,
0 remaining/failed. Review-only reconciliation grouped TSS and WideOrbit,
retained five observations and the Feb 22/23 2023 WideOrbit date conflict.

## 2026-12-17 live historical fetch finding and fix

First two oldest 2001 filings both returned `listing=FETCHED`, four
downloaded documents each, one deferred document each, and one
`HTTP 404` for each `<accession>-index-headers.html` virtual
SEC-generated header file. The run's 23-document inventory count is a
**pre-run snapshot**. No document bytes or listings were discarded.

A repeatability bug was found: keeping 404 files in perpetual `FAILED`
status would keep selecting the same accession and starve the rest of
the CIK. The downloader now preserves a `NOT_FOUND` document state
for HTTP 404 (source listing and errors intact), skips it on ordinary
resume, and lets the issuer scheduler advance once every file is
either downloaded or explicitly `NOT_FOUND`. This does **not** mean
the missing content was successfully archived or analyzed. Retry
explicitly with `--retry-not-found` in fetch mode when needed; other
errors remain retryable automatically. The first rerun will retry the
two legacy `FAILED` files once and then classify 404s.

Run tests before resuming:
```bash
git pull --ff-only
python3 -m unittest discover -s tests -p 'test_sec_corpus_fetch.py' -v
python3 -m unittest discover -s tests -p 'test_sec_corpus_issuer.py' -v
python3 code/sec_corpus_issuer.py --db data/processed/sec_corpus.sqlite \
  --cik 0001113678 --mode fetch --max-accessions 2 \
  --max-documents-per-accession 5
```
Expect the remaining deferred documents to be attempted, the 404
files to be retained as unavailable, and subsequent runs to progress.
No live rerun of this fix has yet been verified.

## Next implementation
`code/sec_corpus_issuer.py` reuses existing fetch, analysis and manifest code
to schedule work over **all known filing records for one CIK** regardless of
filing form or date. Inventory is deliberately separate from execution.

The tool defaults to `--mode status`, which is read-only with respect to
source and analysis data (it may create the analysis ledger schema if absent).
The other two explicit modes, `fetch` and `analyze`, operate on up to
`--max-accessions` filing records and up to
`--max-documents-per-accession` document attempts per filing per invocation.
These budgets are *operational only*: remaining filing records are not
deleted, excluded, or declared fully investigated. Each mode can be rerun
to resume. A single `SecFetcher` instance paces HTTP requests across
accessions in one invocation.

**These are newly committed files, not yet validated on the user's Mac.
Run tests before network work.**

From repo root:

```bash
git pull --ff-only
python3 -m unittest discover -s tests -p 'test_sec_corpus_issuer.py' -v
python3 -m unittest discover -s tests -p 'test_sec_corpus_fetch.py' -v
python3 -m unittest discover -s tests -p 'test_sec_corpus_analyze_batch.py' -v
```

Inspect all 77 filing records without fetching anything:

```bash
python3 code/sec_corpus_issuer.py \
  --db data/processed/sec_corpus.sqlite \
  --cik 0001113678 \
  --mode status > data/eval/sec_corpus/constellation_issuer_status.json
```

Create `data/eval/sec_corpus` first if it does not exist.

First conservative fetch expansion (requires genuine SEC User-Agent contact):

```bash
export SEC_USER_AGENT="CorporateHelix Research your-real-contact@example.org"
python3 code/sec_corpus_issuer.py \
  --db data/processed/sec_corpus.sqlite \
  --cik 0001113678 --mode fetch \
  --max-accessions 2 --max-documents-per-accession 5
```

Replace the illustrative contact with **your actual valid identity/contact**.
Use the same environment variable configuration as your earlier SEC pilot;
do not commit it. This downloads listings and up to five new attachment
requests per accession. An existing accession with all document records in
downloaded state is skipped.

When documents have been downloaded, analyze them offline:

```bash
time python3 code/sec_corpus_issuer.py \
  --db data/processed/sec_corpus.sqlite \
  --cik 0001113678 --mode analyze \
  --max-accessions 2 --max-documents-per-accession 5
```

**Known limitations:** There is no cross-accession transaction identity
reconciliation yet; the prior clustering pilot intentionally groups only
within one accession. Some filings are nearly all small ownership forms;
others have huge texts/attachments. The existing analyzer supports
HTML/TXT/XML only and tracks unsupported formats instead of silently
discarding them. This process is not a claim of complete SEC history:
a single SEC CIK is one source candidate and may not cover issuer's entire
foreign/jurisdictional disclosure universe. Issuer-level processing
status is relative to the 77 seeded SEC submissions filings; source
coverage must be reconciled against other indexes in later increments.

The status report measures database rows and disposition counts; this
first version does not recheck every archived file's bytes during status
reporting. Full SHA-256 checks occur when the NLP extractor actually
reads raw bytes.

Next: inspect real large-company/issuer workloads, add company-wide
cross-filing evidence reconciliation (do not collapse multiple separate
deals for the same target), and track independent deal recall.
