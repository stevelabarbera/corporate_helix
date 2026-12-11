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

## Actual full-text result + focused grammar audit (2026-12-10)

User's real exhibit run with the **validated** `en_core_web_sm` ensemble
successfully analyzed all 166,835 characters in 16 chunks, but returned
**0 raw and 0 completed events**. Chunk-level fused ORG counts were:
`12,15,5,3,1,0,12,0,0,0,2,0,4,6,4,0` (sum **64
organization observations**, not 64 unique companies). Eight chunks
contained zero fused ORGs. Neither discovery nor parsing transport failed;
this is a demonstrated **extractor recall miss**, not evidence that no
acquisitions occurred.

The current `REGISTRANT_ACQUISITION_NARRATIVE` rule does contain a
trigger for `the Company acquired 100% of the shares of`, but its
`_target_after` function requires a fused ORG starting at the very next
character. The actual sample continues `Netherlands based Total Specific
Solutions (TSS) B.V.`; a geographic descriptor + parenthetical abbreviation
+ Dutch legal suffix may evade recognition/handoff even when the verb trigger
matched. This is a hypothesis to validate on the actual archived bytes;
don't modify the production extractor before examining the evidence.

A new **read-only, no-model/no-network** diagnostic,
`code/diagnose_sec_acquisition_clauses.py`, enumerates all acquired/acquire/
acquisition/purchased/merged terms, shows local excerpts, checks the
existing trigger and suffix-entity start conditions, and preserves the
report as JSON. It does not create an M&A event or change corpus state.
Its 3 tests are authored but not locally executed yet.

```bash
git pull --ff-only
python3 -m unittest discover -s tests -p 'test_diagnose_sec_acquisition_clauses.py' -v
python3 code/diagnose_sec_acquisition_clauses.py \
  --db data/processed/sec_corpus.sqlite \
  --cik 0001113678 \
  --accession 0001193125-23-205060 \
  --filename d484096dex21.htm \
  --out data/eval/sec_corpus/constellation_f7_ex21_grammar_audit.json
```

Inspect real source hits before implementing any new M&A grammar. Separate
dated completed acquisitions from previous dispositions, future proposals,
subsidiary-table mentions and parent/subsidiary reorganization descriptions.

## Real acquisition-clause audit and diagnostic offset correction

User ran all 3 initial diagnostic tests: **PASS**. Real source:
72 acquisition-related verb occurrences, 70 displayed contexts.
Two highly relevant explicit source narratives:
- TSS: `On December 31, 2013, the Company acquired 100% of the
  shares of Netherlands based Total Specific Solutions (TSS) B.V.`
- WideOrbit: `On February 23, 2023, the Company purchased 100% of the
  shares of WideOrbit, a US-based vertical market software provider.`

The diagnostic printed `existing_trigger=True` for TSS but incorrectly
showed `Target starts: AL INFORMATION FORM TABLE OF CONTENTS...`.
That is a **diagnostic coordinate bug**: matching in a truncated context
returns *relative* offsets, but slicing the full document failed to
add the context start. Fixed to use absolute document offsets and require
the trigger span to actually contain the inspected verb, rather than
an unrelated nearby match (`25b3b09`). Added two regression tests
for 33k-character prefix/absolute offsets and verb association
(`581888f`). Rerun tests and source diagnostic after pull.

These passages are document-reported historical transaction evidence,
but the production parser still found **zero** events in full-text
analysis. They do not establish *current* ownership.

## First review-only narrative recovery (source-grounded)

User reran corrected diagnostic. 72 verb occurrences, first 70 shown;
at char ~33087 `existing_trigger=True` and target start correctly
`Netherlands based Total Specific Solutions (TSS) B.V.` with all legacy
start-of-target entity patterns false. At char ~43576 WideOrbit has
`existing_trigger=False` because the legacy acquisition rule does not
include `the Company purchased 100% of the shares of WideOrbit`.
This confirms **two distinct grammar/target handoff failures**.

Added `code/parsers/sec_dated_share_purchase.py` with an intentionally
narrow, document-wide, dated share-purchase detector; integrated its
**separate** observations into `analyze_sec_corpus_document.py` output.
Observations contain exact document offsets, source text, original target
text, candidate target name, date, stake and explicit REVIEW-only trust
flags. No production `EdgarMAExtractor` changes, no graphs, no current
ownership or ASM scope inference, and no document-state mutation.

Regressions in `tests/test_sec_dated_share_purchase.py` use the two
actual observed SEC sentence structures and negatives for generic
strategy, subsidiary lists, financial debentures, stock purchases,
minority-interest narration, future and undated transactions. **Tests
not yet run on user's Mac**. This is a precision-first pilot; it will
not identify the full universe of SEC acquisition grammars.

```bash
git pull --ff-only
python3 -m unittest discover -s tests -p 'test_sec_dated_share_purchase.py' -v
python3 -m unittest discover -s tests -p 'test_analyze_sec_corpus_document.py' -v

python3 code/analyze_sec_corpus_document.py \
  --db data/processed/sec_corpus.sqlite \
  --cik 0001113678 \
  --accession 0001193125-23-205060 \
  --filename d484096dex21.htm \
  --out data/eval/sec_corpus/constellation_f7_ex21_fulltext_pilot.json
```

Expect a new field `dated_share_purchase_observations` in the
analysis statistics and the detailed output, **but verify actual
observations before claiming successful recovery**. Production parser
raw/completed event counts may remain zero; these are intentionally
separate counters.
