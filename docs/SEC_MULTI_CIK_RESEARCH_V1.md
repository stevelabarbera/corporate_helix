# SEC multi-CIK research — first bounded implementation

**Purpose:** Research plausible SEC registration candidates independently *before*
making identity claims. This is a discovery-only fanout, not a trust-policy change.

## Contract

The existing `resolve_sec_identity` behavior and normal fact graph remain
unchanged. Opt in with `--max-sec-research-ciks N` (default **0**).

After normal expansion, the root's `sec_probe` yields the chosen CIK, ticker
candidate (even when ambiguity prevented selection), and the complete local
SEC-name candidate list. The new `sec_candidate_research` output:
- deduplicates candidate CIKs; retains per-CIK source labels and evidence URLs;
- reuses any primary root fetch without downloading it twice;
- independently calls SEC M&A retrieval on **every other candidate up to N**;
- collects isolated parser leads tagged to the *actual source CIK*;
- records `RESEARCH_ERROR`, `NO_QUALIFYING_MA_FILINGS`, and `DEFERRED_BUDGET`;
- **does not** add alternate-CIK parser facts to the trusted graph, merge CIKs,
  prove LEI/CIK identity, recurse into unverified entities or approve ASM scope.

No amount of positive evidence from one CIK suppresses research of the others.
The first batch is CIK/name candidates only; aliases, reverse GLEIF candidates,
all form families, and historical index date filtering are separate improvements.

## Smoke test: CVC (ambiguous) and Constellation (ADR)

```bash
git pull --ff-only
python3 -m unittest discover -s tests -p 'test_sec_candidate_research.py' -v

export SEC_USER_AGENT="CorporateHelix_Research YOUR_REAL_EMAIL"
python3 code/run_company_ma_expansion.py \
  --company "CVC Capital Partners" \
  --sec-index-db data/processed/sec_identity.sqlite \
  --max-sec-research-ciks 4 --json \
  > data/eval/sec_identity_ab/cvc_multicik_v1.json

python3 code/run_company_ma_expansion.py \
  --company "Constellation Software" \
  --sec-index-db data/processed/sec_identity.sqlite \
  --max-sec-research-ciks 4 --json \
  > data/eval/sec_identity_ab/constellation_multicik_v1.json
```

Then inspect the separate `sec_candidate_research.candidates` arrays.
For CVC, expect both historical SEC name CIK and current ticker candidate CIK
to be attempted independently (unless an SEC network/retrieval error is recorded).
A zero `filings_retrieved` here means *zero qualifying M&A retrieval results*,
NOT zero SEC filings. Constellation's ADR candidate alone does not discover
an otherwise unlisted issuer CIK unless another candidate source contributes it.

## Clean cohort evaluation

**Never reuse the existing December A/B output directory**: its earlier
per-company JSON is preserved and would be loaded rather than rerun.

```bash
python3 code/eval/run_ma_challenge16_sec_ab.py \
  --output-dir data/eval_study/ma_challenge16_sec_multicik_v1 \
  --max-sec-research-ciks 4 --limit 2
```

If it behaves as expected, omit `--limit 2` to continue all 16. The run
writes both arms and a new summary with candidate research metrics. The prior
fact-level comparator intentionally excludes the separate research leads.
Use the `sec_candidate_research` counts and original per-CIK evidence to
assess incremental *research coverage*, not just accepted graph facts.

**Implementation limitation:** The existing CIK resolver's *verified crosswalk*
fast-path returns early and doesn't enumerate any unrelated SEC-name candidates.
CIK fanout here covers only CIKs present in the saved root diagnostic, not all
conceivable CIKs on the internet. The primary path still uses the original
identity resolution/trust rules, so this change cannot directly enhance trusted
graph facts yet. Moving review-only SEC evidence into a later adjudication
process is a separate task.

## Candidate discovery v2 pilot (2026-12-06)

The selected SEC identity now retains its complete local SEC-name candidate inventory
in the root `sec_probe.identity_candidates`, even if a single CIK was selected.
This is research metadata, never verified identity or ASM scope.

Optional `--sec-research-alias "Alternate documented name"` can be repeated to
query existing registrant-name and SEC SQLite indexes with additional names.
These aliases only augment the independent research paths; they do not alter
the trusted identity decision. This does **not** magically discover unknown
CIKs absent from the available indexes. An alias match must be sourced.

Each candidate research path now includes `observed_form_counts` and
`filing_role_evidence` when `--sec-index-db` exists. Labels distinguish
ADR/ F-6 observations, Form D-only observations, issuer periodic-report
forms, and unknown. They are filing-role **evidence**, not legal-identity
proofs: SEC filing registrants and issuers can have different relationships,
and observed forms reflect only the indexed time coverage.

For a Constellation alternate-name pilot, use a name actually found in a
current official SEC source, for example:

```bash
python3 code/run_company_ma_expansion.py \
  --company "Constellation Software" \
  --sec-index-db data/processed/sec_identity.sqlite \
  --sec-research-alias "Constellation Software Inc" \
  --max-sec-research-ciks 4 --json \
  > data/eval/sec_identity_ab/constellation_multicik_v2.json
```

Keep v1 output files intact. Run both regression modules:

```bash
python3 -m unittest discover -s tests -p 'test_sec_identity_bridge.py' -v
python3 -m unittest discover -s tests -p 'test_sec_candidate_research.py' -v
```

**Outstanding:** Explicitly discover unindexed issuer CIKs through independently
sourced SEC registrant evidence and expand the candidate generator without
implicitly mapping ADR, offering, and operating issuer registrations together.
The existing SEC M&A form retrieval allowlist is unchanged.
