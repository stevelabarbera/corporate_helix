# ADR — Comprehensive SEC evidence ingestion and analysis

**Decision date:** 2026-12-10  
**Status:** ACCEPTED ARCHITECTURE; IMPLEMENTATION PENDING  
**Project:** Corporate Helix

## Decision

Discovery completeness takes priority over speculative performance optimization.
Investigate broadly, preserve all available evidence, reconcile identity and
transaction history afterward, and apply trust and ASM authorization gates only
when reaching conclusions or taking actions.

For every research-candidate SEC CIK, aim to inventory **all available filing
records** regardless of SEC form, enumerate **all associated documents and
exhibits**, and preserve the raw source in a persistent local evidence corpus.
Analyze **every supported text-bearing document**, with no pre-parser M&A
keyword or filing-form exclusion. Unsupported formats, missing documents,
fetch failures, and deferred processing must be visible—not silently omitted.

"Every" means every retrievable document within a declared source snapshot,
CIK inventory, and source-availability boundary, not a promise that all filings
in SEC history are publicly obtainable or machine-readable.

## Source and storage architecture

- Reuse the existing `sec_identity.sqlite` filing/name index rather than
  rebuilding it. Supplement it with SEC bulk submissions/index metadata and
  archive manifests; distinguish metadata coverage from body retrieval.
- Preserve original downloads, content hash, source URL, filing CIK, accession,
  form, filing and observation timestamps, attachment filename/type, and parent
  filing. Store files on disk/object storage and metadata/state in SQLite.
- Incremental, resumable, idempotent ingestion with checksum checks and a
  documented SEC-compliant request limiter. Do not treat a filtered set of
  qualifying M&A filings as the total filing universe.
- Default to a **monthly (~30 day) refresh cadence** for the MVP, with on-demand
  research refresh. Source disclosure lag and historical ownership freshness
  are separate from local update freshness.

## Analysis and evidence requirements

- Every inventoried document must have an explicit terminal or pending state:
  ANALYZED, FAILED, UNSUPPORTED, or PENDING, plus reason/source and timestamps.
- Track parser/extractor version and rerun analysis locally after improvements.
  A zero-result parse is ANALYZED_NO_MA, not a missing document.
- Preserve all candidates, aliases and historical relationships and their
  independent evidence; do not merge CIKs because names appear equivalent.
- Distinguish transaction announcement, agreement, completion, divestiture,
  ownership, and later contradictory evidence.
- A discovered candidate never by itself authorizes a verified corporate
  ownership claim or downstream ASM scan scope.

## Coverage gates

Report all source filing records, filing manifests inventoried, attachments
enumerated, document downloads, documents analyzed, failed, unsupported,
pending, plus source date ranges and distinct candidate CIKs.
`inventoried = analyzed + failed + unsupported + pending` applies to a
single reconciled snapshot with mutually exclusive document dispositions.
No successful-complete claim if unresolved documents are present.

## Staged implementation (not yet complete)

1. Constellation Software: CIK `0001113678`, including the F-7 filing
   accession `0001193125-23-205060` and `d484096dex21.htm` EX-2.1.
   It was missed because candidate discovery selected the distinct ADR-related
   CIK `0002074122` and the M&A retriever restricted form/attachment scope.
2. Construct local full-filing + attachment manifest, raw archive, resumable
   downloader, and explicit disposition reporting.
3. Drive the existing extractor against full supported document text and
   preserve per-document provenance, errors, and parser version.
4. Broaden evidence-backed issuer/ADR/form-D CIK research without weakening
   identity verification.
5. Validate with CVC, Constellation, a frozen 16-company cohort, and a known
   acquisition event benchmark; measure recall and precision separately.

## Current implementation baseline

PR #19 branch `eval/ma-recall-four-baseline` commit `551716f`
implements **opt-in, bounded research-only multiple-CIK investigation** and
preserves candidate/form evidence. User locally ran 16 identity-bridge tests
and 6 candidate-research tests successfully (22/22) on 2026-12-07.
This is **not** the comprehensive local corpus importer or full-document
processing pipeline. PR #19 remains open/unmerged as of 2026-12-10.

## Supersedes earlier retrieval guidance

Older `PROJECT_STATUS.md` and `BACKLOG.md` passages advocating selective
form retrieval and measured-yield cutoffs are superseded **for evidence
ingestion and document analysis**. Prioritization may affect scheduling but
cannot silently exclude documents from the inventory or falsely report
complete coverage. Performance tuning follows measured coverage, recall,
precision, costs, and throughput.

## Product boundary and demo

Corporate Helix primarily outputs M&A transactions and evidence-backed entity
identities for downstream ASM. The Western Union company-to-domain effort is a
related evaluation/handoff use case, not proof that historical subsidiaries'
hostnames are currently Western Union-owned or authorized for scanning.
Merck (U.S. vs. German names) remains a future benchmark.
