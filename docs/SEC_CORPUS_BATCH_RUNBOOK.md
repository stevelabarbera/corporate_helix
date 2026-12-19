# SEC corpus batch analysis — 2026-12-17

## Purpose

Run the existing validated research-only full-text pilot across all downloaded
documents in one accession, not just one hand-selected exhibit. Preserve a
versioned SQLite **analysis ledger**, immutable-by-default JSON reports, and
explicit dispositions for unsupported, failed, no-result and pending items.
Do not equate screening results to independently verified transactions or
current entity ownership. No form or keyword prefilter is used.

## Run

From the `corporate_helix` repository root:

```bash
git pull --ff-only
python3 -m unittest discover -s tests -p 'test_sec_corpus_analyze_batch.py' -v
python3 -m unittest discover -s tests -p 'test_analyze_sec_corpus_document.py' -v
python3 -m unittest discover -s tests -p 'test_sec_dated_share_purchase.py' -v

python3 code/sec_corpus_analyze_batch.py \
  --db data/processed/sec_corpus.sqlite \
  --cik 0001113678 \
  --accession 0001193125-23-205060 \
  --max-documents 5
```

The first command processes a maximum of five *new*, ready document records,
including unsupported file formats, so an interrupted run can resume. Repeat
the command to process the next five. When comfortable, omit
`--max-documents` to finish the accession. An already successfully
analyzed file with a matching source digest and intact report is cached.

Results are in `corpus_document_analysis` in the existing SQLite database
and JSON reports under `data/eval/sec_corpus/batch/`, keyed by selected CIK,
accession, version/settings and hashed filename. Raw document bytes and
`corpus_documents.status` remain unchanged.

```bash
python3 - <<'PY'
import sqlite3
with sqlite3.connect("data/processed/sec_corpus.sqlite") as db:
    for row in db.execute("""
        SELECT filename,disposition,observation_count,candidate_count,reason
        FROM corpus_document_analysis
        WHERE cik='0001113678' AND accession='0001193125-23-205060'
        ORDER BY filename
    """):
        print(row)
PY
```

## Semantics and limitations

- `ANALYZED`: supported document ran through both pilot extractors and
  generated at least one raw event candidate or dated-share-purchase
  observation; it is still **REVIEW-only**.
- `ANALYZED_NO_MA`: supported document ran but the existing extractors
  produced no candidates. **Not** a proof that no deal exists.
- `UNSUPPORTED`: downloaded format has no supported parser in this pilot
  (including image/PDF); raw bytes remain archived. These are not dropped.
- `FAILED`: extractor, model, report write, archive checksum, or read error
  is preserved with reason and is retryable. There is no silent degraded
  fallback unless `--allow-degraded-parser` was explicitly set.
- `PENDING`: not yet downloaded, or not yet attempted under the selected
  operational batch budget.
- `CACHED`: prior successful analysis (or unsupported disposition) for the
  same source digest and analysis key; files need not be reparsed.

The cache key captures pilot code version, detector version, model name,
degraded-parser policy and chunk settings. **When logic changes, bump the
appropriate version.** Reports are hash-checked on resume and never
silently overwritten when their content changes.

This layer intentionally **does not mark corpus downloads as globally
ANALYZED**. The ledger is separate because a regex-only dated-share-purchase
detector and legacy parser are not yet exhaustive; conflating them would
misrepresent completeness. It does not create verified identity/ownership
relationships or ASM scope authorizations.

## Acceptance sequence

1. Run new and existing offline tests locally; report failures verbatim.
2. Run `--max-documents 5`, review states and exceptions; resume until 23
   documents have ledger dispositions (assuming none remain un-downloaded).
3. Confirm EX-2.1 retains two historical dated share-purchase observations.
4. Generalize analysis to all filings for one CIK, then benchmark larger
   issuers using inventory, coverage, unique candidates, duplicate rate,
   source provenance, and **independently verified event recall**. No
   unmeasured discovery cap; batch limits are operational only.
