# SEC semantic recall comparison — Constellation frozen pilot

**Status:** Experimental evaluation harness staged; user local spaCy tests and full runs **not yet verified**.

## Motivation

The archived Constellation SEC evidence contains source-grounded transactions that
the versioned production `EdgarMAExtractor` / dated-share detector failed to
emit, even when the document was classified `ANALYZED_NO_MA`.
Replacing one regex with another is not a credible general solution.

The project already includes a **dependency-driven semantic candidate extractor**,
`code/parsers/sec_semantic_dependency.py`, and an independent archived-document
runner, `code/run_sec_semantic_pilot.py`. This experiment measures its behavior
rather than claiming we implemented a new formal context-free grammar.

## Frozen evidence cases

All examples are from the user's SHA-verified Constellation corpus, issuer
CIK `0001113678`:

| Case | Accession | File | Expected review question |
| --- | --- | --- | --- |
| TSS existing positive control | 0001193125-23-205060 | d484096dex21.htm | Does semantic parser recover dated TSS share acquisition? |
| WideOrbit existing positive control | same | d484096dex26.htm | Does it recover completed WideOrbit purchase? |
| Topicus | same | d484096dex22.htm | Does it connect a purchase agreement to later completion? |
| Topicus | same | d484096dex23.htm | Does it avoid confusing B.V. acquisition with Inc. spin-out? |
| Topicus and Allscripts segment | same | d484096dex27.htm | Can it distinguish full-share acquisition from a business-segment acquisition? |
| HTE minority purchase | 0000895345-01-500612 | exhibitc.txt | Can it record historical shares purchased without asserting control? |

**Source-backed expectation is not a claim that the semantic pilot already
passes these cases.** The only previously saved semantic result covered Exhibit
2.1, returned 16 candidates including TSS and WideOrbit in that source,
and had not established transaction-level precision.

## Run on the user's Mac

Start on the existing base branch or current working branch; avoid discarding
any local corpus files:

```bash
git fetch origin
git switch eval/sec-semantic-recall-pilot
git pull --ff-only

python3 -m unittest discover -s tests \
  -p 'test_sec_semantic_recall_comparison.py' -v

time python3 code/eval/compare_sec_semantic_recall.py \
  --db data/processed/sec_corpus.sqlite \
  --cik 0001113678 \
  --out data/eval/sec_corpus/constellation_semantic_recall_comparison.json
```

Requires local `spacy` and `en_core_web_sm`, just like the existing
validated parser. Uses **only** archived SHA-checked SEC document bytes;
no SEC network access or modified data tables.

The CLI prints an operational summary; the JSON contains **all** semantic
candidates plus source, analysis stats and existing baseline dispositions.
`review_matches` is only a case-insensitive text lookup for navigation.
It is not a verified recall pass or an entity resolution claim.

Review manually for: buyer/target/seller roles; passive/active transaction
direction; status (agreement, proposed, completed); transaction dates
versus disclosure dates; company versus business segment; minority shares
versus acquisition of control; cross-sentence references; duplicate evidence.

## Acceptance gates

1. All six case documents read from archived bytes without network access.
2. TSS and WideOrbit controls remain discoverable.
3. Independently adjudicate candidate spans for Topicus, Allscripts and HTE.
4. Record false positives and incorrect parties alongside recovered events.
5. Only then decide whether to integrate semantic candidates into the
   production **REVIEW-only** candidate lane; never mark them accepted
   ownership or automatic ASM scope.
6. If the pilot still misses multi-sentence completions, add an explicit
   sentence/paragraph reference-linking layer with frozen fixtures instead
   of another transaction-specific regular expression.

We are evaluating real dependency parsing, **not** claiming general CFG
coverage or a measured corpus-wide discovery-recall percentage.
