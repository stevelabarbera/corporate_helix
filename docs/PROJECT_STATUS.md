# Corporate Helix — Project status and session handoff

**Last reviewed:** 2026-12-29  
**Current phase:** Demo path — one command from company to evidence-backed M&A report (`code/helix_ma.py`, PR #22)  
**Next work item:** Gold lists for 3–5 demo companies (Helix M&A gold lists Sheet); per-company report pages; precision pass on large US filers  
**Status convention:** This is a planning/handoff snapshot, not a claim that unverified local work or branches are merged.

## Closing links (PR #21 context work, V4) — 2026-12-29 (cloud session)

PR #21's V1–V3 transaction-context layers were reviewed and run outside their six frozen Constellation cases. Cross-sentence closing links generalized (CrowdStrike Dreadnode, Adaptive Shield), but held-out runs showed: expected closings reported as completions (Fiddler Labs, Zscaler, XM Cyber: "closing date" = "the fourth quarter of fiscal 2027"), swapped agreement/closing dates on Signet 8-Ks, target names inherited from the older parser ("Inc."), and 3–4 full parses per document.

`code/parsers/sec_transaction_context_v4.py` (V1–V3 unchanged for reproducibility) links each ANNOUNCED candidate to a closing sentence within two sentences: expected/anticipated/will/subject-to wording → PENDING (a past-tense "closed ... subject to working capital adjustments" stays COMPLETED); closing date = DATE nearest the verb and must parse; closing before agreement → DATE_ORDER_CONFLICT; "the acquisition of <other company>" does not link; one small window parsed per candidate. `helix_ma.link_closings` turns COMPLETED links into dated STRONG mentions (`derived_from: linked_closing`) before the review filters; ANNOUNCED deals get `expected_closing`.

Result over 8 issuers (~12–50 s per issuer, no corpus re-parse): 12 completion links, all correct on review (Topicus 2021-01-05, Seraphic 2026-02-03, Dreadnode 2026-11-20, SecureCircle, Adaptive Shield, SGNL, Diamonds Direct); 3 deals move ANNOUNCED → COMPLETED with the real closing date; no deal added or lost; gold-list recall and dated-gold accuracy unchanged (those gold deals were already right). Still open: Preempt (dated only in inline-XBRL contexts, `crwd:PreemptSecurityIncMember 2020-09-30` — a structured source worth reading next); gold alias "Seraphic Algorithms Ltd." for "Seraphic Security".

## Four-company bench test (Oracle, Yum, Hilton, Signet) — 2026-12-26 (cloud session)

Gold lists supplied by the user (`data/eval_gold/bench_*.json`; Exhibit 21 copies plus deal/brand lists). Scores in `data/eval/bench/`.

**Subsidiaries (new `code/sec_exhibit21.py`, scored by `code/score_subsidiaries_against_gold.py`):** every list matched its source filing — Oracle FY2010 425/426 (the one miss is a paste artifact, "nGate" for "GoldenGate"), Yum 186/186, Hilton older 938/938 (from the Nov-2013 pre-IPO S-1/A) and newer 386/386, Signet 17/17 and 18/18.

**M&A recall:** Signet 4/4 (+ Ultra Stores, Rocksbox, Sasmat stake, Gaborone factory, Service Jewelry & Repair — real, not in gold); Yum 1/1 (Habit) + Little Sheep, QuikOrder, franchise buy-backs; Tenable 6/6 and CrowdStrike 10/11 unchanged; Oracle 32/139. Oracle split: 71 gold deals never appear in Oracle's SEC filings (small private buys — SEC-only ceiling), 36 appear but are missed (mostly named only in lists, exhibit/plan titles or press-release exhibits; see `data/eval/bench/oracle_miss_diagnosis.json`).

**New stages (all after the cached parser, so no corpus re-parse):**
- `code/ma_candidate_filters.py` — precision review layer; re-tiers to WEAK with a named rule, never drops: markup cleanup, defined terms/role placeholders, legal boilerplate, period-end dates, own securities, quoted speech, tender-offer subject company, acquiree financial statements (inherited lineage), third-party buyers (Exhibit 21 group, acronyms and previously acquired companies count as own).
- Reconcile: signing/closing fold (≤120 days, flagged conflict), same-day shared-word merge, clean display names, undated post-closing announcements attach.
- `code/sec_acquisition_lists.py` — deals named in lists ("our acquisitions of A, B and C"); confirms records or adds `LISTED` review records.
- `code/sec_divestiture_leads.py` (v0) — sales/spin-offs: Yum LJS/A&W 2011, China spin 2016, KFC Russia 2023, Pizza Hut 2026; Hilton Park/HGV 2017, Waldorf NY, Hilton Sydney.
- Report adds `exhibit21`, `inherited_lineage` (Oracle → PeopleSoft → J.D. Edwards, Annuncio, SkillsVillage), `divestiture_leads`, `complete_for_deal_forms`. S-1/F-1/Form 10 now high-yield fetch forms.

**Known gaps:** divestiture buyers rarely captured; pre-1997 Yum brands (PepsiCo era) not in Yum's filings; Signet pre-2008 (Signet Group plc) and 28 Oracle Systems filings not fetched; Oracle extras still include Siebel's own deals (UpShot, Eontec) and Sun's MySQL as COMPLETED rather than lineage.

## One-command M&A report, validated on three issuers — 2026-12-19 (cloud session)

`python3 code/helix_ma.py <name|ticker|CIK>` (PR #22) runs: SEC front door
(`sec_company_lookup.py`, PR #20, merged) → full submissions inventory →
prioritized, resumable fetch (reuses `sec_corpus_fetch`/`sec_corpus_issuer`;
opt-in `defer_non_text` records images/archives/index/XBRL-viewer files as
`DEFERRED_NON_TEXT` with reasons) → cached semantic analysis → per-transaction
reconcile → exploratory GLEIF LEI leads → `data/eval/helix_ma/<cik>/report.json`
plus report-page data. Score with `code/score_ma_against_gold.py`.

| Issuer | Filings | Gold recall | Notes |
| --- | --- | --- | --- |
| Tenable (TENB) | 906, all fetched in ~15 min | **6/6** (was 1/6) | + Eureka, Vulcan Cyber, Apex (real, newer than gold) |
| CrowdStrike (CRWD) | 1,364 in ~25 min | **11/11** by name (scorer shows naming variants) | + Payload Security, Pangea, XM Cyber; Zscaler announced (Form 425) |
| Constellation | 77 | — | 6 → 10 transactions (Maximus businesses, Topicus, Allscripts hospitals, Black Knight) |

Extractor changes driving this: proper-name direct objects ("we acquired
Alsid"), month-year dates, possessive targets, ANNOUNCED tier; precision
guards for procurement, issuer's own securities, financing/underwriting
language, ownership forms (3/4/5, 13D/G capped at WEAK), markup/generic
names, and issuer self-references. GLEIF Level 1/2 indexes rebuilt in the
cloud from the 2026-12-18 golden copy (3,532,720 entities, 0 skipped).

Known gaps: gold lists are thin/partly stale (Tenable Indegy date likely
wrong in gold); `test_helix_company_root_resolution` NTT expectation predates
the conservative identity policy (1 failing test).

## Persistent transient SEC error handled — 2026-12-18

Verified local user output: first seven Constellation SEC filing directories
enumerated, 61 document records, 53 `DOWNLOADED`,
7 `NOT_FOUND`, 1 `FAILED` (`0000895345-02-000590-index.html`,
repeated SEC HTTP 504). No pending document records. Normal
issuer-wide fetch now skips **failed-only** accessions so
the repeated transient failure does not block the other 70
un-enumerated filings. Explicit `--retry-failed` revisits
those errors. Failed documents are **retained as incomplete source
coverage**, not silently marked collected or suppressed. New fetch
and issuer offline regression tests committed, awaiting local run.
See [issuer runbook](SEC_ISSUER_WIDE_RUNBOOK.md).

## First historical SEC fetch and 404 gap handling — 2026-12-17

User's first issuer-wide live fetch processed the two oldest Constellation
2001 filing records: both SEC accession directory listings were fetched;
**8 documents archived** (4 each), **2** records deferred under
`--max-documents-per-accession 5`, and **2** SEC synthetic
`-index-headers.html` references returned HTTP 404. The issuer command's
summary of 23 inventoried documents was captured **before** that run.
New code now records persistent HTTP 404 gaps as `NOT_FOUND` rather
than endlessly retrying `FAILED` documents, keeps all manifest records
and error evidence, and permits explicit `--retry-not-found`.
Previously recorded FAILED rows get retried once during migration-by-rerun.
Tests added; local validation of fix and continued fetch still pending.
See [issuer runbook](SEC_ISSUER_WIDE_RUNBOOK.md).

## Issuer-wide expansion staged — 2026-12-17

Building on the verified 23-document Constellation F-7 pilot and
two review-only transaction groups, the next increment adds
`code/sec_corpus_issuer.py`: inventory all 77 known filings for a
CIK, then schedule bounded, resumable **fetch** and **analyze** modes
without form/date exclusion. Uses existing SEC-compliant paced
fetcher and per-document analysis ledger. `status` is available
for read-only coverage reporting before any further network work.
Tests in `tests/test_sec_corpus_issuer.py` and operating commands
in [SEC issuer-wide runbook](SEC_ISSUER_WIDE_RUNBOOK.md).
**Committed but local tests and real multi-accession operation are pending.**
Cross-accession transaction clustering is not implemented in this
increment; potential duplicate evidence must remain distinct across filings.

## Candidate reconciliation checkpoint — 2026-12-17

User reviewed all 23 Constellation F-7 document records: **4 ANALYZED**
with candidates/observations, **9 ANALYZED_NO_MA**, **10 UNSUPPORTED**,
**0 FAILED/PENDING**. Four dated-share-purchase observations amount to
TSS (one source) and WideOrbit (three sources). A fourth WideOrbit
document, EX-2.6, contributed a legacy `ACQUIRED` candidate with
**February 22, 2023**, while three other documents report
**February 23, 2023**. Both dates must be retained, not silently
selected. The EX-2.6 narrative mentions **Lumine** as a transaction
participant; that reference alone does not establish the legal acquirer
or the current owner.

Added `code/sec_corpus_reconcile_candidates.py` and
`tests/test_sec_corpus_reconcile_candidates.py` for **REVIEW-only,
within-accession potential duplicate clusters** with source-by-source
evidence, reported date conflict, source hashes and explicit unresolved
identity/roles. Original archive and analysis ledger remain read-only.
**New tests and real grouping command are committed but not yet
executed on the user's Mac.** This is deliberately not a verified
corporate transaction or entity-resolution layer.

## Latest verified milestone and current work — 2026-12-17

**Constellation real-source verified by the user:** 77 filing metadata records for
issuer CIK `0001113678`; filing `0001193125-23-205060` (F-7,
2023-08-07) is `ENUMERATED`, with 23/23 documents `DOWNLOADED`.
Exhibit `d484096dex21.htm` SHA-256
`b7d6191a983817201630b834effdf01942dd856e8057d101e90210b8235bb880`.
The validated three-backend full-text pilot analyzed 16 chunks and
166,835 characters, finding **0 legacy extractor events** but **2
review-only dated share purchase observations**: Total Specific Solutions
(100%, 2013-12-31) and WideOrbit (100%, 2023-02-23). These are
document-reported transactions, not verified present-day subsidiary
ownership or ASM authority. User's real-source output supports this
milestone; broader recall is not yet established.

**Current engineering delivery:** `code/sec_corpus_analyze_batch.py` and
`tests/test_sec_corpus_analyze_batch.py` implement an additive, per-document,
versioned SQLite analysis ledger and evidence report storage over all
downloaded documents of a selected accession, using the already validated
`inspect_document` pilot. Unsupported formats, failures, untouched
pending downloads, results without candidates, and successful review-only
observations are distinguishable. A `--max-documents` cap is strictly
an operational batch size, not a discovery exclusion. The original raw
archive and download manifest statuses remain unchanged. **Code committed;
new offline tests and real batch execution remain to be run locally.**

**Immediate next step:** user pulls the branch, runs
`test_sec_corpus_analyze_batch.py`, and executes a bounded batch on the
Constellation F-7 accession. Review counts and output before expanding
to full issuer corpus and larger-company benchmarks. See
[SEC corpus analysis batch runbook](SEC_CORPUS_BATCH_RUNBOOK.md).

## CURRENT DIRECTION — read first (2026-12-10)

**Canonical architecture decision:** [ADR_SEC_COMPLETE_CORPUS.md](ADR_SEC_COMPLETE_CORPUS.md).
This section supersedes earlier selective SEC ingestion/analysis recommendations
elsewhere in this file. Older sections below are retained as historical records,
not current development instructions.

**Principle:** Investigate broadly. Preserve every available filing and
attachment in a locally maintained SEC evidence corpus. Analyze every supported
document without filing-type or M&A-keyword pre-exclusion. Account explicitly
for failed, unsupported, and pending documents. Reconcile identities and
transactions *after* collecting evidence; never turn research hypotheses into
verified entity identity, current ownership, or ASM scope automatically.

**Freshness:** Complete historical backfill per investigated CIK, then monthly
incremental SEC refresh for MVP plus on-demand refresh. Optimize processing only
using measured coverage, recall, precision, storage, and throughput.

**Verified implementation:** PR #19 on `eval/ma-recall-four-baseline` at
`551716f` added opt-in independent multi-CIK SEC research, preserved
candidate provenance, alternate-name research, and observed filing-role
classification. User verified **22/22 focused tests passed** (2026-12-07).
CVC independently researched two ambiguous candidate CIKs; Constellation
still only exposed ADR-related CIK `0002074122`, not issuer-candidate
`0001113678`. This is *not* a full SEC corpus or full-document parser.

**Constellation end-to-end on live SEC data (2026-12-11, cloud session):**
All 77 issuer filings / 400 documents inventoried and every document given an
explicit disposition; new corpus-wide semantic runner
(`code/run_sec_semantic_corpus.py`) on branch `feat/semantic-ma-extraction-v1`
yields six distinct dated REVIEW-only transactions (QuadraMed 2013, TSS 2013,
TSS minority restructuring 2014, Adapt IT 2022, Sygnity 2022, WideOrbit 2023)
where the production extractor found 0 on the F-7 exhibit. Fixed a silent-drop
bug (month "May" treated as modal). Details and gaps:
[SEC_SEMANTIC_EXTRACTION_V1.md](SEC_SEMANTIC_EXTRACTION_V1.md).
**Next:** reconcile target-name variants into one transaction record, build a
small independent Constellation gold list, then a demo-ready report.

**Workshop 4 extraction pilot staged (2026-12-10):** User verified that
`d484096dex21.htm` is locally archived with matching SHA-256:
498,564 raw bytes and 166,835 normalized characters, with WideOrbit
and Topicus references, acquisition narrative and material subsidiary lists.
These matches are **not yet validated M&A events**. Added
`code/analyze_sec_corpus_document.py` to run the existing extractor
against **all overlapping text chunks** of one archived document, preserving
source offsets and returning REVIEW-only evidence in a separate JSON
artifact. Four offline regression tests and
[Workshop 4 runbook](SEC_CORPUS_WORKSHOP4.md) added. Local tests and
real parser output **not yet verified**; document analysis status remains
DOWNLOADED until versioned-state support is implemented.

**Workshop 3 in progress (2026-12-10):** User's real SEC submissions
bootstrap yielded **77 filings**, and querying the corpus confirmed the
previously missing `0001193125-23-205060` **F-7 on 2023-08-07** as PENDING.
Implemented a paced, explicitly scoped **one-accession** archive fetcher
(`code/sec_corpus_fetch.py`) with manifest enumeration, SHA-256 original
bytes, resumable downloads, bounded document budget, and persistent errors;
[offline tests](../tests/test_sec_corpus_fetch.py) authored but **not yet
executed locally**, and no live document fetch/analysis is claimed. Next:
test locally, then fetch the single Constellation filing/exhibits.

**Workshop 2 source-coverage gap confirmed (2026-12-10):** User measured
1,545,479 filing refs in `sec_identity.sqlite`, **zero from 2023** and
**zero for Constellation issuer CIK `0001113678`**. Local Workshop 1 corpus
seed consequently returned zero records (complete=false), not evidence
that the SEC has no filings. Added independent, offline SEC submissions
bootstrap `code/sec_submissions_bootstrap.py`, tests and
[SEC_SUBMISSIONS_WORKSHOP2.md](SEC_SUBMISSIONS_WORKSHOP2.md).
The importer preserves original submissions JSON, **requires all declared
older continuation pages**, checks disagreements, and adds missing filings
to the existing corpus without replacing master.idx provenance. **Not yet
validated on the user's Mac; live document downloader and parser remain
outstanding.**

**Workshop 1 incremental code committed (2026-12-10):** [SEC corpus runbook](SEC_CORPUS_WORKSHOP1.md),
`code/sec_corpus_manifest.py`, and `tests/test_sec_corpus_manifest.py`.
From already-imported SEC master.idx rows, seed all forms/dates for one CIK;
load a **locally saved** official accession `index.json`; record every
attachment; preserve individual raw document bytes by SHA-256; report
pending/downloading/analysis gaps. **No live archive downloader, automatic
analysis, or local test execution has been verified yet**. Existing M&A
retriever behavior is unchanged.

**Next work:** Inventory **all SEC forms and exhibits**, starting with
Constellation CIK `0001113678` and its 2023 F-7 EX-2.1. Persist raw
documents and a SQLite document manifest; add resumable downloads and
per-document analysis/disposition with parser-version tracking; then broaden
CIK discovery and rerun frozen regressions. The existing EDGAR retriever
still filters form families and source text; complete ingestion is
**NOT YET IMPLEMENTED**.

**Demo target:** A reproducible Constellation acquisition discovery path
(from name through historical SEC documents to sourced M&A identities), then
Western Union's M&A-to-ASM identity/domain handoff case. Avoid claiming
production readiness or complete M&A recall.

**Repository references:** [SEC multi-CIK runbook](SEC_MULTI_CIK_RESEARCH_V1.md),
[backlog](BACKLOG.md), [PR #19](https://github.com/stevelabarbera/corporate_helix/pull/19).

---

## Foundational decision — customer-owned evidence and trust policy (2026-11-23)

See [ADR_CUSTOMER_EVIDENCE_TRUST_POLICY.md](ADR_CUSTOMER_EVIDENCE_TRUST_POLICY.md). **Customer-provided records are first-class evidence**; each organization controls authorized acceptance/review/corroboration policy within hard tenant and security boundaries. Distinguish raw claims, source authority, confidence, verification status, tenant-specific disposition and downstream permissions. Retain append-only auditable decisions with policy versions; do not equate a customer-accepted identity with independently verified ownership or approved ASM scope.

**Local validation so far:** PR #15 passed 32/32 regression checks; on real Sempra/SentinelOne queries both roots were suppressed from endorsed outputs but exploratory candidates preserved. PR #16's locally executed *99-query deliberately stratified* before/after study showed 34→24 automatic approvals and 37→47 reviews, with all ten lost auto approvals among shortened names; seed sets and leading exploratory candidates unchanged. No independent accuracy labels, and these changes remain in unmerged stacked PRs.

**Next MVP step:** implement a small, versioned tenant-scoped customer assertion and review-decision contract with provenance, acceptance authority, auditability and ASM permission separation. Begin CLI/JSONL or SQLite; avoid constructing a large policy UI. The GLEIF exact-name rule remains conservative until additional evidence can be incorporated under explicit policy. Continue inspecting exact-name review cases and evaluating alias/LEI vintage discrepancies.

## Purpose

**Primary product definition (2026-11-15):** Given a company name, Corporate Helix aims to discover as comprehensively as practicable **all mergers, acquisitions, and related corporate transactions associated with that company**, including historical transactions and relevant acquired/merged legal entities. It resolves identities, corroborates transaction evidence, preserves event dates/status, and recursively investigates additional leads. The principal deliverable is an **evidence-backed M&A inventory** containing counterparties, canonical names and aliases, identifiers, relationship/event type, dates, confidence/review status, and provenance. “All” is a coverage objective, **not a guarantee of exhaustive discovery**.

**ASM boundary:** Helix is **not** responsible for discovering the target company's network footprint. Its M&A findings provide additional company identities and qualified domain/hostname *discovery leads* for a downstream Attack Surface Management (ASM) platform. The ASM platform or customer system performs infrastructure discovery and decides which discovered hostnames/assets are added to scope. A transaction, acquired-company name, or historical ownership edge is **not itself proof of present-day asset ownership** and must not be silently promoted to an approved ASM seed.

**Secondary capabilities:** Corporate ownership graphs, broad corporate-family mapping, infrastructure attribution, virtual analysts, dashboards, and non-security applications are optional capabilities that leverage the core M&A dataset. Entity resolution, relationship modeling, evidence adjudication, temporal semantics, and evaluation are necessary *supporting foundations*, not competing primary product goals. A discovered lead is **not** automatically a verified transaction.

## Product success criteria

1. **M&A discovery recall:** independently measure known relevant transactions discovered for the input company, including historical and private-company cases where sources permit.
2. **Evidence quality:** track verified findings, investigatory leads, incorrect counterparties, and false-positive rates separately; distinguish signing/announcement from closing and divestiture.
3. **Actionable handoff:** output deduplicated corporate identities, aliases, dates, relationship context, evidence, and review state suitable for downstream ASM enrichment—not fabricated hostnames.
4. **Coverage transparency:** report which sources, filing periods, transaction types, and jurisdictions were checked or missing; never claim complete coverage without support.
5. **Secondary features must not displace core M&A discovery** unless explicitly reprioritized.

## Current engineering strategy: SEC EDGAR + GLEIF reliability

**Primary near-term investment (updated 2026-12-10):** Build full SEC ingestion and per-document analysis with coverage reconciliation; preserve GLEIF reliability work and defer nonessential UI. See [current direction](#current-direction--read-first-2026-12-10).

- **SEC EDGAR — unstructured transaction evidence:** Relevant M&A facts appear in different filing families, exhibits, sections, tables, and legal prose. Treat **retrieval/coverage** (did we fetch the relevant document?) separately from **extraction** (did we correctly find and interpret the transaction?). Maintain a filing coverage manifest, independently verified transaction gold sets, parser-miss taxonomy, and frozen regression cohorts. Selectively expand form/exhibit retrieval based on measured incremental yield, not indiscriminate fetching.
- **GLEIF — structured identity and ownership evidence:** Level 1 legal-entity records and Level 2 relationship records provide structured anchors for entity resolution, parent/child traversal, and candidate discovery. Validate indexing, identifier linkage, endpoint completeness, relationship semantics and dates, CLI integration, and reproducible results. **GLEIF relationship edges are not automatically M&A events** and cannot independently establish a transaction closing or historical acquisition.
- **Shared evidence/discovery pipeline:** Resolve the requested company; gather EDGAR events and GLEIF relationships; normalize/deduplicate entities; cross-reference sources; preserve event-versus-ownership distinctions, provenance, dates, uncertainty, and source gaps; recursively pursue trusted or reviewable leads without promoting guesses into facts.
- **Priority rule:** Prefer tasks that demonstrably improve EDGAR/GLEIF coverage, extraction correctness, structured-relationship correctness, integration reliability, or independently measured M&A recall/precision. Treat broad graph presentation, additional provider families, dashboards, and infrastructure scanning as secondary unless needed to validate the core.
- **Measurement rule:** Record retrieval coverage, extraction recall on retrieved evidence, entity/relationship accuracy, and end-to-end transaction recall separately. Never use an unverified candidate count as a discovery-accuracy metric.

This strategy explains the historical sequence: SEC legal documents proved difficult because both the location and structure of disclosures varied, so engineering focus shifted toward GLEIF's structured records while retaining EDGAR as an essential complementary source.

## Start here: current position

- The 30-company identity benchmark executed **30/30** cases with **zero execution errors**.
- Resolver outcomes in that run: **5 AUTO_RESOLVED, 24 REVIEW_REQUIRED, 1 NO_MATCH**.
- **0 cases scored for correctness**: independent ground-truth labels remain pending. These counts measure workflow behavior, **not accuracy**.
- **Sempra Energy** was matched to **SEMPRA ENERGY TRADING LLC**, and ownership traversal proposed **NATWEST GROUP PLC** as a REVIEW_REQUIRED root. This is an unsupported/incorrect proposed root for the intended Sempra query, **not** an AUTO_RESOLVED error. It is the first named regression case.
- Other suspicious root proposals, including SentinelOne, need verification before labeling as confirmed failures.
- The configurable identity-resolution milestone is queued in [BACKLOG.md](BACKLOG.md). **Planning is complete; implementation of this milestone is not yet claimed complete.**

## Current objective and design principles

Build a reliable identity-resolution layer that can distinguish **(a) who the queried company is**, **(b) which legal entities are connected**, and **(c) whether those connections represent current ownership, historical ownership, or M&A events**.

1. **Configurable by default:** Evidence weights, penalties, decision thresholds, and operating profiles (conservative, balanced, exploratory) live in version-controlled configuration, not scattered hardcoded values.
2. **Minimal hard safeguards:** Ownership-path validity alone never proves that the path's seed entity is the requested company. Unresolved identity/root conflicts cannot be promoted to verified automatic resolutions.
3. **Preserve discovery:** Retain uncertain leads and their evidence for review; do not silently discard them or misrepresent them as verified.
4. **Explain every decision:** Report signal contributions, source provenance, penalties, safeguard outcomes, decision reason, and configuration version.
5. **Measure accuracy honestly:** Independently verified ground truth is required before reporting precision, recall, or accuracy. Track incorrect proposed roots separately from incorrect automatic resolutions.

## Next execution plan (in order)

### Immediate milestone — priorities 1–4

- [ ] **1. Sempra regression test.** Query `Sempra Energy` must not yield NatWest as a verified root merely because `SEMPRA ENERGY TRADING LLC` has an ownership path to it. Preserve the investigatory candidate and evidence. Assert both candidate ranking/proposed-root quality and final decision status.
- [ ] **2. Configurable scoring engine.** Add validated, versioned scoring configuration with conservative/balanced/exploratory profiles and explicit decision thresholds. Treat initial numeric weights as uncalibrated hypotheses.
- [ ] **3. Identity integrity safeguards.** Keep a small set of explicit, non-bypassable checks, including independent seed-identity support before automatic ownership-based resolution.
- [ ] **4. Explainable resolution.** Return an auditable score breakdown and clear reasons for AUTO_RESOLVED, REVIEW_REQUIRED, and NO_MATCH.

### Validation and MVP integration — priorities 5–10

- [ ] **5.** Independently label the existing 30 benchmark cases.
- [ ] **6.** Run the same benchmark across the three profiles and compare outcomes and verified quality.
- [ ] **7.** Investigate Sempra, SentinelOne, and other suspect matches; promote verified failures into regression tests.
- [ ] **8.** Distinguish current, former, acquired, and divested ownership with temporal evidence.
- [ ] **9.** Feed verified identity and qualified M&A relationships into downstream corporate/ASM discovery.
- [ ] **10.** Evaluate the end-to-end MVP from evidence retrieval through actionable output.

**First-batch done when:** Sempra cannot become a verified NatWest root; existing resolver tests pass; profile changes affect scoring/thresholds without bypassing safeguards; decisions are reproducible and explainable.

## Existing project work and supporting records

- **GLEIF identity:** Level 1 and Level 2 data and an identity/root resolver are under development; legacy database migration and lookup-key changes were part of the preceding work. Verify the active branch and local DB paths before changing code.
- **SEC EDGAR/M&A discovery:** Coverage-manifest work and a 12-company cohort study are documented in [BACKLOG.md](BACKLOG.md). The backlog also records filing/extraction gaps and frozen-baseline cautions.
- **Prior studies:** Sony corporate expansion, M&A saturation, and company-specific EDGAR investigations have informed the discovery approach. Treat older run outputs as historical snapshots, not current verified performance.
- **Architecture decisions:** Consult the repository's `DECISIONS_*.md` / ADR documents for formal decisions. This file summarizes the present direction rather than superseding them.

## Where information belongs

| File | Purpose |
| --- | --- |
| **`docs/PROJECT_STATUS.md` (this file)** | Single entry point: goals, present state, immediate plan, session handoff |
| **`docs/BACKLOG.md`** | Full prioritized/parked queue, triggers, detailed findings, acceptance criteria |
| **`DECISIONS_*.md` / ADRs** | Durable architectural decisions and rationale |
| **Tests and evaluation results** | Reproducible evidence of behavior; source of truth for pass/fail and metrics |

Avoid copying detailed implementation notes into multiple documents. Link to the canonical source and update the summary here.

## Session handoff checklist

At the **start** of a session:
1. Read this file, then the relevant section of `docs/BACKLOG.md`.
2. Check the active Git branch, recent commits, open PRs, and test status. Do not assume unmerged work is on `main`.
3. Identify the next unchecked item and confirm its acceptance criteria.

At the **end** of a session:
1. Record what actually changed (paths, branch, commit/PR, tests run, results).
2. Update the checklist and any newly discovered blockers here.
3. Add detailed work or parked ideas to `docs/BACKLOG.md`; formal architectural decisions go to ADRs.
4. Write a one-paragraph **next-session starting point** below.

## Latest handoff

**2026-11-15:** Created this consolidated project-status entry point. The immediate next task is to inspect the current identity resolver and benchmark fixtures, then implement a failing Sempra regression test **before** modifying scoring. The configurable scoring framework follows, with no premature claims of benchmark accuracy. No code implementation or new test execution is asserted by this documentation update.

## Documentation consolidation

A first-pass repository documentation audit is recorded in [DOCUMENTATION_AUDIT.md](DOCUMENTATION_AUDIT.md). It indexes historical context/roadmap snapshots, decision logs, trust-boundary pitfalls, conflicting source-of-truth labels, and the remaining verification work. **This file remains the current session entry point;** historical handoff documents are retained, not deleted. The audit is not yet exhaustive, and older milestone completion claims require code/test verification before being promoted into current status.
