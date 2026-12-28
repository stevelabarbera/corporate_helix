"""Experimental V3: reparse focused event clauses without losing full context.

V2's source-wide sentence can include accounting tables. That degrades
dependency-role parsing. V3 keeps the complete raw SEC source and the
original broader context, while separately reparsing the focused transaction
clause for reviewer-oriented participant/asset hypotheses. No filtering of
V2 observations, and no production trust promotion.
"""
from __future__ import annotations

from parsers.sec_transaction_context_v2 import (
    enrich_context, _purchase_noun_for_completion, _verb_subject,
    _prep_objects, _full_asset_phrase, _business_asset_surfaces,
)

VERSION = "SEC_TRANSACTION_CONTEXT_V3"


def enrich_focused_context(text, *, candidates, nlp):
    observations = enrich_context(text, candidates=candidates, nlp=nlp)
    original_doc = nlp(text)
    original_sents = list(original_doc.sents)
    results = []
    for original in observations:
        row = {**original, "detector_version": VERSION,
               "details": dict(original["details"])}
        details = row["details"]
        if row["event_type"] != "COMPLETED_BUSINESS_PURCHASE_OBSERVATION":
            results.append(row)
            continue

        # The original source is immutable. Preserve spaCy's entire source
        # sentence as context, even when a shorter display excerpt is used.
        parent_sent = next(
            (s for s in original_sents
             if s.start_char <= row["end_char"] - 1 < s.end_char),
            None,
        )
        if parent_sent is not None:
            details["source_context_evidence"] = parent_sent.text
            details["source_context_start_char"] = parent_sent.start_char
            details["source_context_end_char"] = parent_sent.end_char

        focus_text = row["evidence"]
        focus_doc = nlp(focus_text)
        parsed = None
        for sentence in focus_doc.sents:
            verb, purchase = _purchase_noun_for_completion(sentence)
            if verb is not None:
                parsed = sentence, verb, purchase
                break
        if parsed is None:
            details["focus_parse_status"] = "NO_PURCHASE_PREDICATE"
            results.append(row)
            continue

        sentence, verb, purchase = parsed
        details["focus_parse_status"] = "PARSED"
        details["buyer_surface"] = _verb_subject(verb, sentence)
        details["seller_surfaces"] = _prep_objects(purchase, "from", sentence)
        details["asset_candidate_surfaces"] = (
            _full_asset_phrase(sentence, purchase)
            or _business_asset_surfaces(sentence, purchase)
            or _prep_objects(purchase, "of", sentence)
        )
        details["source_focus_evidence"] = focus_text
        details["roles_verified"] = False
        # Original REVIEW and all trust flags remain unchanged.
        results.append(row)
    return results
