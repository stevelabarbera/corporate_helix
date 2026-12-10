# SEC full-document analysis — Workshop 4 pilot

**State:** Initial offline full-document analysis runner committed 2026-12-10.
This is a *research-only diagnostic*, not production completeness or
validated acquisition extraction. Tests and actual Constellation analysis
have **not yet run on the user's Mac**.

## Confirmed raw input

Constellation issuer CIK `0001113678`, F-7 accession
`0001193125-23-205060`, exhibit `d484096dex21.htm`:
- Locally archived with SHA-256
  `b7d6191a983817201630b834effdf01942dd856e8057d101e90210b8235bb880`;
  user confirmed SHA-256 matches the original raw bytes.
- 498,564 original bytes, 166,835 normalized text characters.
- User observed WideOrbit (7), Topicus (79), acquisition (54),
  acquired (13), subsidiaries (10) string matches.
- The source contains **both transaction narrative and a substantial
  historical/material subsidiary listing**. Mentions are NOT proof of a
  dated acquisition, verified current ownership or ASM scope.

## Implementation

`code/analyze_sec_corpus_document.py` reads one archived document by
SQLite manifest key, checks SHA-256, decodes HTML/TXT/XML, splits normalized
text into overlapping character chunks and feeds **every chunk** (not only
keyword-containing ones) to the existing production
`EdgarMAExtractor.parse_section`. Records chunk offsets, model/mode,
raw/completed candidate events and original SEC source identity. All
candidates are REVIEW-only; the corpus stays DOWNLOADED. No actual
production analysis state is written. Because chunk boundaries may bisect
sentences and overlap, duplicate or incorrect events remain possible.

Existing parser is heuristic and tuned to selected transaction sections:
a broad subsidiary table can pollute party attribution. This pass is a
baseline measurement, **not an evidence adjudicator**. We must compare
candidate event evidence against the source and add document-aware handling
before promoting any event to a trusted transaction.

## Run locally

```bash
git pull --ff-only
python3 -m unittest discover -s tests -p 'test_analyze_sec_corpus_document.py' -v

python3 code/analyze_sec_corpus_document.py \
  --db data/processed/sec_corpus.sqlite \
  --cik 0001113678 \
  --accession 0001193125-23-205060 \
  --filename d484096dex21.htm \
  --out data/eval/sec_corpus/constellation_f7_ex21_fulltext_pilot.json
```

Default mode requires the same validated spaCy model as the production
extractor (`en_core_web_sm`). If missing, this command intentionally
fails. To evaluate an explicitly marked, **non-comparable degraded**
parser mode, add `--allow-degraded-parser`; do not silently swap modes.

The runner prints analysis stats and a few review-only sample candidates,
and writes the complete report to the JSON output path. It makes no SEC
network requests and never updates document analysis status.

## Next acceptance gates

1. Validate offline tests and capture real output for this exact exhibit.
2. Check all proposed events against source excerpts with bounded offsets;
   record false party associations, temporal status and transaction
   direction. Retain legal entity subsidiary listings as **different
   evidence class** from M&A events.
3. Add explicit per-document parser-versioned analysis states and
   separate results table, preserving reanalysis after parser updates.
4. Extend automated processing to every supported item of the 23-document
   accession and then other filings, reporting failures/unsupported.
5. Run independently labeled known-transaction recall baselines; raw
   keyword mention counts do not measure recall.
