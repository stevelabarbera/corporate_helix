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
   semantic parser and the **experimental** V2 context layer. Every case,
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
