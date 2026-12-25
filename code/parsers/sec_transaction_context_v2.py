"""Experimental context enrichment with grammatical participant spans.

V2 adds a structured *review hypothesis* over V1 observations without
modifying their evidence, states, or production parser. Missing/ambiguous
parties stay null. Does not infer an acquiring parent from a subsidiary.
"""
from __future__ import annotations

from parsers.sec_transaction_context_v1 import context_observations

VERSION = "SEC_TRANSACTION_CONTEXT_V2"


def _phrase_for(token, sentence):
    """Best NP containing token, bounded by sentence; avoid document headings."""
    chunks = [
        n for n in token.doc.noun_chunks
        if n.start <= token.i < n.end and n.start >= sentence.start and n.end <= sentence.end
    ]
    if chunks:
        # Prefer noun phrase to full dependency subtree, which can include tables.
        return max(chunks, key=lambda n: n.end - n.start).text.strip(" \n\t,;")
    return token.text


def _verb_subject(verb, sentence):
    subjects = [t for t in verb.children if t.dep_ in {"nsubj", "nsubjpass"}]
    if len(subjects) != 1:
        return None
    return _phrase_for(subjects[0], sentence)


def _prep_objects(head, prep_name, sentence):
    matches = []
    for child in head.children:
        if child.dep_ == "prep" and child.lower_ == prep_name:
            matches.extend(
                _phrase_for(obj, sentence)
                for obj in child.children if obj.dep_ in {"pobj", "obj"}
            )
    return list(dict.fromkeys(matches))


def _business_asset_surfaces(sent, purchase):
    """Find purchased business noun phrases even when 'of' attaches elsewhere.

    Legal prose often says 'completed the purchase from SELLER of SELLER's
    DIVISION', where the final 'of' phrase is attached inside the 'from'
    subtree rather than directly to 'purchase'. Restrict candidates to
    concrete business asset noun chunks AFTER the purchase token, not the
    enclosing document or preceding financial tables.
    """
    surfaces = []
    for chunk in sent.noun_chunks:
        if chunk.start <= purchase.i:
            continue
        asset_heads = [
            t for t in chunk
            if t.lemma_.lower() in {"segment", "division", "business", "operations", "unit"}
            and t.pos_ in {"NOUN", "PROPN"}
        ]
        if not asset_heads:
            continue
        # Favor a grammatical noun phrase for the asset. Do not return
        # only the generic head noun 'segment' when the full NP exists.
        surface = chunk.text.strip().strip(",;.").strip()
        if surface and surface not in surfaces:
            surfaces.append(surface)
    return surfaces


def _purchase_noun_for_completion(sent):
    for verb in sent:
        if verb.lemma_.lower() not in {"complete", "consummate", "finalize"}:
            continue
        if any(c.dep_ == "neg" for c in verb.children):
            continue
        for obj in verb.children:
            if obj.lemma_.lower() == "purchase" and obj.dep_ in {"dobj", "obj", "attr", "oprd", "nsubjpass"}:
                return verb, obj
    return None, None


def enrich_context(text, *, candidates, nlp):
    doc = nlp(text)
    original = context_observations(text, candidates=candidates, nlp=nlp)
    enriched = []
    for row in original:
        details = dict(row["details"])
        if row["event_type"] == "COMPLETED_BUSINESS_PURCHASE_OBSERVATION":
            sent = next(
                (s for s in doc.sents if s.start_char <= row["end_char"] - 1 < s.end_char),
                None,
            )
            if sent is not None:
                verb, purchase = _purchase_noun_for_completion(sent)
                if verb is not None:
                    buyer = _verb_subject(verb, sent)
                    sellers = _prep_objects(purchase, "from", sent)
                    targets = _business_asset_surfaces(sent, purchase)
                    if not targets:
                        targets = _prep_objects(purchase, "of", sent)
                    # If spaCy parses 'from ... of ...' as a chain,
                    # search immediately adjacent 'from' object as well.
                    for child in purchase.children:
                        if child.dep_ == "prep" and child.lower_ == "from":
                            sellers.extend(
                                _phrase_for(c, sent)
                                for c in child.children if c.dep_ in {"pobj", "obj"}
                            )
                    details.update({
                        "buyer_surface": buyer,
                        "seller_surfaces": list(dict.fromkeys(sellers)),
                        "asset_candidate_surfaces": list(dict.fromkeys(targets)),
                        "roles_verified": False,
                    })
        else:
            # Existing V1 Topicus linkage is a contextual hypothesis.
            # V2 still does not promote implicit actor identity.
            details["roles_verified"] = False
        enriched.append({
            **row, "detector_version": VERSION, "details": details,
        })
    return enriched
