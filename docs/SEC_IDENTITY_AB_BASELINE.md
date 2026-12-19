# SEC Historical Identity — Minimal Reproducible A/B Baseline

This is a **small evaluation helper**, not a new M&A inference engine. It consumes
the existing `run_company_ma_expansion.py --json` output and never promotes name
matches to verified legal identity, M&A event, or ASM scope.

## What is frozen

`code/eval/compare_ma_identity_baseline.py snapshot` stores:
- SHA-256 of the raw expansion JSON and optional input source files
- current Git commit, shared configuration label, run/convergence/errors
- each fact's stable key, source, confidence/status, full evidence, and metadata
- immutable-on-write snapshot JSON (refuses to overwrite existing files)

`compare` reports `BASELINE_ONLY`, `BOTH`, `BOTH_WITH_NEW_EVIDENCE`,
`ENABLED_ONLY`, with exact evidence records and control warnings.

**Important:** `ENABLED_ONLY` means *new relative to these saved results*,
**not proven caused by SEC history**. A new SEC name candidate is **not proof
of acquisition or LEI↔CIK equivalence**. To claim cause, hold code, SEC retrieval
environment, GLEIF snapshot, configuration and observation time steady and
confirm the discovery path in the recorded diagnostics. Do not score M&A recall
without independently labeled ground truth.

## First real cohort: Target + Tenable

From the repo root, install/pull updates and execute the offline gate:

```bash
git pull --ff-only
python3 -m unittest discover -s tests -p 'test_ma_identity_baseline.py' -v
```

Run Target's existing pipeline **without** the historical SEC SQLite option.
The paired run should use identical flags, adding only `--sec-index-db`:

```bash
mkdir -p data/eval/sec_identity_ab
export SEC_USER_AGENT="CorporateHelix_Research YOUR_REAL_EMAIL"

python3 code/run_company_ma_expansion.py \
  --company "Target Corporation" --as-of 2026-12-01 \
  --max-iterations 3 --max-sec-candidates 30 \
  --json > data/eval/sec_identity_ab/target_baseline.json

python3 code/run_company_ma_expansion.py \
  --company "Target Corporation" --as-of 2026-12-01 \
  --max-iterations 3 --max-sec-candidates 30 \
  --sec-index-db data/processed/sec_identity.sqlite \
  --json > data/eval/sec_identity_ab/target_enabled.json
```

If either command fails, stop and inspect that failure; **do not snapshot
an empty or partial non-JSON output**. Copy the same pair for Tenable
(`--company "Tenable Holdings, Inc."`, output prefixes `tenable_...`)
without an explicit `--cik` so the SEC name lookup is exercised. If
the name's ticker lookup already uniquely resolves the CIK, no net-new
identity is expected; that is a valid result. A CIK-explicit test can be
used later to assess M&A extraction independently of identity lookup.

Snapshot and compare the Target pair:

```bash
python3 code/eval/compare_ma_identity_baseline.py snapshot \
  --input data/eval/sec_identity_ab/target_baseline.json \
  --output data/eval/sec_identity_ab/target_baseline.snapshot.json \
  --label baseline --config "target|2026-12-01|iterations=3|sec=30|gleif=defaults"

python3 code/eval/compare_ma_identity_baseline.py snapshot \
  --input data/eval/sec_identity_ab/target_enabled.json \
  --output data/eval/sec_identity_ab/target_enabled.snapshot.json \
  --label historical-sec-enabled \
  --config "target|2026-12-01|iterations=3|sec=30|gleif=defaults" \
  --source-file data/processed/sec_identity.sqlite

python3 code/eval/compare_ma_identity_baseline.py compare \
  --baseline data/eval/sec_identity_ab/target_baseline.snapshot.json \
  --enabled data/eval/sec_identity_ab/target_enabled.snapshot.json \
  --output data/eval/sec_identity_ab/target_comparison.json
```

The `same_declared_source_files` control is expected to be **false** in this
design because the historical SEC SQLite input is enabled **only** on the B run.
Keep all other sources fixed. Retain raw JSON and snapshots, not just the
comparison, for future audit. Do not commit full local SQLite or live run
artifacts to Git.

## Interpretation safeguards

- The SEC index only supplies **candidate CIK identities**; it does not
  automatically cause the engine to read all historical filings.
- If both runs yield exactly the same facts, inspect each root fact's
  `metadata.sec_probe` and the per-pivot SEC identity diagnostics; identity
  candidates might have changed without creating new M&A facts.
- `BOTH_WITH_NEW_EVIDENCE` detects additional evidence blobs on facts found
  in both runs; it is not a claim that the new evidence independently verifies
  identity or M&A.
- Current tool compares facts, not a comprehensive diff of all
  `cross_source`/reverse research summary fields. The original raw run JSON
  must remain available for detailed diagnostics.
- Future historical backfills expand catalog coverage but are **not**
  retroactively part of frozen SEC inputs; use new snapshot filenames.
