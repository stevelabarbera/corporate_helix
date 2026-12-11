# Semantic M&A Extraction V1 — isolated development pilot

**Branch:** `feat/semantic-ma-extraction-v1`, created from
`eval/ma-recall-four-baseline`. The production
`EdgarMAExtractor` and its trusted decision gates are unchanged.

## Frozen observable baseline (2026-12-10)

- Official SEC submissions importer: Constellation issuer CIK
  `0001113678`, **77** metadata filings; historical-continuation
  files **0** in this supplied source.
- SEC filing accession `0001193125-23-205060`, form F-7,
  filed `2023-08-07`; 23/23 accession documents downloaded, no
  reported download errors.
- Target exhibit `d484096dex21.htm` SHA-256
  `b7d6191a983817201630b834effdf01942dd856e8057d101e90210b8235bb880`.
  User verified hash on 498,564 original bytes, normalized length
  166,835 characters.
- Existing `VALIDATED_3_BACKEND` `en_core_web_sm` full-text
  pilot: **16 chunks**, **64 fused ORG observations** (NOT unique
  organizations), **zero raw event candidates**, zero completed events.
- Source-grounded positive references, NOT yet normalized events:
  * `On December 31, 2013, the Company acquired 100% of the shares
    of Netherlands based Total Specific Solutions (TSS) B.V.`
  * `On February 23, 2023, the Company purchased 100% of the shares
    of WideOrbit`
- Hard negatives: name `acQuire Technology Solutions` in subsidiary
  list; debt/debenture purchases; generic M&A strategy and risk;
  unresolved minority-interest deal by Minority Owners involving
  Constellation Software Netherlands Holdings Cooperatief U.A.

## Design

`code/parsers/sec_semantic_dependency.py` is an **experimental**
dependency parse that uses verbal predicates and grammatical roles
rather than trying to recognize entities with NER first. It captures
candidate actor/target spans, dates, percentages and literal evidence.
The first version still uses a finite predicate ontology and shallow
rules; no claim is made that it handles all legal constructions.
It may miss complex targets, produce incorrect syntactic arguments,
or misclassify asset purchases as acquisitions. No production
extractor changes.

`code/run_sec_semantic_pilot.py` reads the existing corpus manifest,
checks original SHA-256, normalizes the **whole** text, runs one spaCy
dependency parse and writes independent JSON output. It has no HTTP,
corpus write or graph identity update paths.

**Trust:** all candidates REVIEW, no current-ownership verification,
no identity assertion, no accepted graph pivots, no ASM scope approval.
Unknown actors remain unknown. Reported historical purchase dates
are never silently promoted to current relationships.

## Local tests and source pilot

```bash
git fetch origin
git switch feat/semantic-ma-extraction-v1
git pull --ff-only

python3 -m unittest discover -s tests -p 'test_sec_dated_share_purchase.py' -v
python3 -m unittest discover -s tests -p 'test_analyze_sec_corpus_document.py' -v
python3 -m unittest discover -s tests -p 'test_sec_semantic_dependency.py' -v

python3 code/run_sec_semantic_pilot.py \
  --db data/processed/sec_corpus.sqlite \
  --cik 0001113678 \
  --accession 0001193125-23-205060 \
  --filename d484096dex21.htm \
  --out data/eval/sec_corpus/constellation_f7_semantic_v1.json
```

**Status:** GitHub commit created, tests *not yet run on user's Mac*.
Positive acceptance tests intentionally fail if the new method does
not extract the actual target names. Do not lower these tests just to
achieve a green result; use failures as evidence of shortcomings and
iterate on dependency-role interpretation. The existing validated
parser baseline remains unchanged.

## Engineering gates before scale-up

1. Recover both TSS and WideOrbit as source-backed, REVIEW-only
   candidates, with correct date/roles and document offsets.
2. Correctly handle the minority-interest transaction as distinct
   from a 100% acquisition and reject negative purchase cases.
3. Measure candidate recall and unsupported-event rate using
   independently labeled cross-company frozen corpora (Disney,
   AIG/Validus, Tenable, others), without tuning to test cases.
4. Preserve source evidence, parser version and explicit failure
   categories; separately measure source coverage, candidate
   extraction, resolution and current ownership.
5. Implement cross-sentence references and broader legal transaction
   semantics only after baseline behavior and error analysis.

## Result update — 2026-12-11 (cloud session, not user Mac)

- Ran all outstanding Workshop 1–4 + semantic tests in a clean cloud environment
  (Python 3.13, spaCy `en_core_web_sm`): 33/34 passed; the single failure was the
  intended acceptance test (TSS target missed).
- Root cause: `en_core_web_sm` parses `Netherlands based Total Specific Solutions (TSS) B.V.`
  with `based` as a verb whose object is the company name, detaching it from the
  `shares of` chain. Fix: `_name_run()`, a parse-independent fallback that reads
  the contiguous proper-name run (incl. parenthetical acronym, legal suffix and one
  `X based` descriptor) from the of-object, then strips the geo descriptor.
- Added `primary_target` (longest clean name run) as a reviewer-display field — NOT
  a resolved identity; all trust flags unchanged (REVIEW, no ASM scope).
- Semantic tests now 5/5 (2 new: TSS → `Total Specific Solutions (TSS) B.V.`,
  WideOrbit → `WideOrbit` without appositive). Negative controls still emit nothing.
- Full suite: 597 passed, 2 pre-existing unrelated failures
  (`test_ma_s2_comparison` needs non-shallow git history;
  `test_helix_company_root_resolution` expects NTT to resolve, which the newer
  conservative identity policy now routes to REVIEW_REQUIRED).
- **Still not run:** full-document semantic pilot on the archived EX-2.1 (lives on
  user Mac; SEC hosts not reachable from cloud session).

## Constellation full-corpus result — 2026-12-11 (cloud session, live SEC)

Fetched **all 77** Constellation Software (CIK `0001113678`) SEC filings via
submissions bootstrap + `sec_corpus_fetch.py` (UA = `$SEC_USER_AGENT`).
400 documents inventoried: 337 downloaded, 63 FAILED (EDGAR lists
`*-index-headers.html` / legacy `0001.txt` for older filings but serves 404 —
recorded, not silent). Note: EX-2.1 downloaded here as 498,563 bytes vs.
498,564 on user Mac (1-byte difference, SHA differs; each run verifies its own
stored hash — investigate before comparing archives byte-for-byte).

New `code/run_sec_semantic_corpus.py` analyzes **every** archived document
for a CIK with an explicit disposition per document:
ANALYZED 214, CONTAINER_DUPLICATE 77 (full-submission `.txt`, its parts are
analyzed individually), UNSUPPORTED_TYPE 46 (images/pdf), NOT_ARCHIVED 63.
Long documents are processed in paragraph-bounded 100k-char chunks with
absolute offsets preserved (prevents OOM on 4 MB submissions).

```bash
PYTHONPATH=code python3 code/run_sec_semantic_corpus.py \
  --db data/processed/sec_corpus.sqlite --cik 0001113678 \
  --out data/eval/sec_corpus/constellation_corpus_semantic_v1.json
```

Candidates: 268 total — **36 STRONG**, 24 CONDITIONAL (call/put options,
rights), 208 WEAK (strategy prose, table labels). Nothing dropped.
STRONG collapses to **six distinct dated transactions** (all REVIEW-only):

| Date | Target (primary_target) | Stake | Forms |
| --- | --- | --- | --- |
| 2013-05-31 | QuadraMed Corporation | 100% | F-7 |
| 2013-12-31 | Total Specific Solutions (TSS) B.V. | 100% | F-7, F-7 POS |
| 2014-12-23 | Constellation Software Netherlands Holdings Coöperatief U.A. (TSS minority owners' 33.29%) | 33.29% | F-7, F-7 POS |
| 2022-01-03 | Adapt IT Holdings Limited | 63.51% | F-7, F-7 POS |
| 2022-05-16 | Sygnity S.A. | 72.68% | F-7, F-7 POS |
| 2023-02-22/23 | WideOrbit | 100% | F-7 |

Baseline production extractor on the EX-2.1 alone: **0 events**.

Fixes made to reach this (each with a regression test, 25 semantic tests):
- proper-name-run fallback (descriptor misparse; compound heads like `U.A.`)
- `primary_target` must follow the predicate (blocks headings)
- **bug:** modal filter matched lemma `may`, so the month *May* silently
  dropped every May-dated transaction (QuadraMed, Sygnity); now requires tag `MD`
- governing date = nearest date within 400 chars of the predicate (tables merged
  into one spaCy "sentence" picked up page-header dates)
- capitalized predicate (`Acquired` table row label) cannot be STRONG
- `signal_tier` STRONG / CONDITIONAL / WEAK ranking

Known gaps (next): name variants not yet reconciled (TSS / Total Specific
Solutions B.V. / stray `B.V.`; WideOrbit Feb 22 vs 23 across documents);
no independent gold list yet for Constellation recall; only issuer CIK —
Constellation's large acquisition volume mostly happens via subsidiaries
(Topicus, Lumine, etc.) and is disclosed in Canadian (SEDAR+) filings, so
SEC alone will understate it.
