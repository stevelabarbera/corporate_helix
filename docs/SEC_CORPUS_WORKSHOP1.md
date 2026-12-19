# SEC corpus manifest — Workshop 1

**Status:** Initial offline manifest/byte-preservation implementation committed
2026-12-10. Not yet run on the user's local SEC data; no live SEC fetch or
end-to-end M&A extraction is claimed.

**Decision:** [ADR_SEC_COMPLETE_CORPUS.md](ADR_SEC_COMPLETE_CORPUS.md).
This code is an additive foundation and does not alter the existing selective
M&A retriever or trust/ASM authorization policies.

## Design and honest coverage boundaries

- `code/sec_corpus_manifest.py` seeds every filing listed in the existing
  `sec_filing_refs` table for the requested CIK **without form/date filtering**.
  Its source coverage is only as complete as the original imported master.idx
  quarters/days. This is not yet a complete SEC historical corpus.
- A locally saved SEC accession `index.json` is ingested verbatim and *every*
  listed item gets a `PENDING` document record (including supporting/index
  files). There is no M&A filter. A changed listing is rejected pending
  independent reconciliation to preserve the original snapshot.
- Raw files provided locally are retained under a content SHA-256 filename,
  separately from metadata. A downloaded document becomes `DOWNLOADED`,
  **not** `ANALYZED`. Changed bytes are refused for the same manifest entry.
- `coverage` reports pending filings and document states; incomplete data
  cannot become a `complete` report. The status is relative to indexed filing
  coverage, not a claim about the whole SEC archive.
- No live HTTP fetching, automatic attachment scanning, parser invocation,
  schedule, or task retry implementation yet. This intentionally avoids adding
  a poorly tested SEC downloader or claiming document-analysis completeness.

## Offline tests

From repository root:

```bash
git pull --ff-only
python3 -m unittest discover -s tests -p 'test_sec_corpus_manifest.py' -v
```

## Constellation smoke — manifest from local SEC index

```bash
python3 code/sec_corpus_manifest.py \
  --db data/processed/sec_corpus.sqlite seed \
  --identity-db data/processed/sec_identity.sqlite --cik 0001113678

python3 code/sec_corpus_manifest.py \
  --db data/processed/sec_corpus.sqlite coverage --cik 0001113678
```

The 2023 F-7 accession `0001193125-23-205060` should appear in the
source-seeded filing inventory **only if your imported master.idx coverage
contains it**. This must be checked, not assumed.

For a previously downloaded, authentic SEC archive accession listing:

```bash
python3 code/sec_corpus_manifest.py \
  --db data/processed/sec_corpus.sqlite enumerate \
  --cik 0001113678 --accession 0001193125-23-205060 \
  --index-json /path/to/SEC/accession/index.json \
  --archive-dir data/raw/sec_corpus
```

An official accession listing URL takes this shape:

`https://www.sec.gov/Archives/edgar/data/1113678/000119312523205060/index.json`

`enumerate` is intentionally offline: acquire the source index using
SEC-compliant request headers and fair-access limits, then pass its downloaded
path. Do not substitute a handcrafted or unofficial index in a live run.

To preserve a downloaded original exhibit by hash:

```bash
python3 code/sec_corpus_manifest.py \
  --db data/processed/sec_corpus.sqlite archive \
  --cik 0001113678 --accession 0001193125-23-205060 \
  --name d484096dex21.htm --file /path/to/d484096dex21.htm \
  --archive-dir data/raw/sec_corpus

python3 code/sec_corpus_manifest.py \
  --db data/processed/sec_corpus.sqlite coverage --cik 0001113678
```

The exhibit URL is:

`https://www.sec.gov/Archives/edgar/data/1113678/000119312523205060/d484096dex21.htm`

Avoid committing raw EDGAR corpora or SQLite databases to Git.

## Next implementation increment

1. Validate the offline tests and actual Constellation source filing row.
2. Add a resumable, SEC-compliant archive fetcher for index.json and every
   document; persist request failures and retries. Keep source snapshots.
3. Add a separate parser-state table/queue and process **all supported
   text-bearing documents** without keyword/form prefilter.
4. Verify the F-7 Exhibit 2.1 acquisition details are extracted, not merely
   downloaded. Record every unsupported and failed artifact.
5. Broaden research candidate discovery and rerun the existing known-deal
   regression cohort.

