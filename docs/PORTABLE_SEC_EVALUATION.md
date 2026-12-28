# Portable SEC evaluation workspace

This is a **read-only, offline replay** of the independently retained SEC corpus.
Do not upload proprietary ASM inventory, credentials, or confidential company
materials into a public repository. The SEC documents in this pilot are public,
but the ZIP remains an explicit review artifact, not a GitHub commit.

## Workflow

1. Produce or reuse a ZIP containing one root `*.sqlite` corpus index and
   its `data/raw/sec_corpus/...` files. The database `stored_path` values
   should be relative, as in the Constellation review ZIP.
2. Confirm hashes and coverage, **without needing spaCy**:

   ```bash
   python3 code/eval/replay_portable_sec_corpus.py \
     --archive /path/to/constellation_sec_review.zip \
     --check-only \
     --out data/eval/sec_corpus/portable_integrity.json
   ```

   Compare `verified`, `not_in_archive`, and `hash_mismatch`.
   No missing documents are silently counted as negative acquisitions.
3. Install the exact compatible spaCy parser model `en_core_web_sm` and run:

   ```bash
   python3 code/eval/replay_portable_sec_corpus.py \
     --archive /path/to/constellation_sec_review.zip \
     --out data/eval/sec_corpus/portable_context_v2.json
   ```

   Runs the six selected Constellation cases through the existing, SHA-checked
   semantic parser and the **experimental** V3 focused-context layer. Every case,
   including a failure, receives a disposition in the JSON output.

4. Run the offline integrity unit tests:

   ```bash
   python3 -m unittest discover -s tests -p 'test_portable_sec_corpus_replay.py' -v
   ```

## Critical limitations

- A curated six-case pilot cannot establish unbiased, general M&A recall.
  Add a separate independently selected holdout and human-reviewed event labels.
- The runner audits **all** hashed corpus rows, not just its six example cases.
  Other rows may be missing from a deliberately partial ZIP and appear as
  `NOT_IN_ARCHIVE`, never as false negatives.
- Only semantic/context results are recomputed in this runner. Historical baseline
  dispositions remain in the SQLite ledger and are not regenerated here.
- This tool neither updates the SEC corpus database nor authorizes entity,
  ownership, graph, or ASM trust decisions.
- No original source document bytes are discarded. Preserve raw full context;
  shortened evidence excerpts are for reviewer presentation only.
- The runtime's exact spaCy and model versions are included in full-run output.
- All parser tests and real-document comparisons still need to pass in the
  actual execution environment; local smoke tests alone are not sufficient.

## Model portability

The standard spaCy package does not bundle its English dependency model.
A portable evaluation environment needs a separately installed compatible
`en_core_web_sm` model (for example, a wheel obtained from the spaCy
release matching the installed spaCy version). Model assets are not committed
to this repository.

Do not substitute `spacy.blank('en')`: it lacks the trained dependency parser
and cannot validate these experiments.


## First independent portable environment verification (2026-12-26)

- The user supplied a ZIP export of the existing `en_core_web_sm` model.
- In the assistant's Python 3.13 / spaCy 3.8.11 environment, the exported
  **3.8.0** trained model loaded successfully, with dependency parser and NER.
- Independently extracted the previously supplied SEC corpus ZIP and
  verified SHA-256 for **96/96** hashed archived documents.
- Reproduced the original real Allscripts SEC V2 parse failure: the broad
  source sentence includes a preceding accounting table and yields
  `buyer_surface = null`, despite a correct seller and target span.
- Independently exercised a focused-clause reparse on the original SHA-verified
  `d484096dex27.htm` document. Extracted grammatical buyer surface
  `N. Harris Computer Corporation`, seller
  `Allscripts Healthcare Solutions`, and the complete asset phrase
  `Allscripts’ Hospitals and Large Physician Practices business segment`.
  Confirmed display excerpt excludes unrelated revenue table, while the
  retained original context still contains it.
- Archived Topicus `d484096dex22.htm` contains the earlier agreement
  and the later January 5, 2021 closing statement; these were previously
  linked by Mac V1 run.
- This was an **independent local equivalence replay** using the archived
  text plus the same grammatical role and focus-reparse operations, not
  yet a full invocation of the committed GitHub portable runner.
  The V3 GitHub acceptance suite remains unverified in the user's environment.
  Do not overstate precision/recall or promote research observations.

The portable runner now defaults to `--context-version v3`; specify
`--context-version v2` to reproduce the previous baseline.
