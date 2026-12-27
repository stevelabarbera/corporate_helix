"""Experimental source-grounded transaction-context observations.

Complements the existing dependency extractor; no production promotion.
Uses spaCy dependency/sentence analysis rather than regex transaction templates.
All results are REVIEW and remain in the research lane.
"""
VERSION = "SEC_TRANSACTION_CONTEXT_V1"
_COMPLETION = {"complete", "close", "consummate", "finalize"}
_EVENT_NOUNS = {"transaction", "deal", "acquisition", "purchase"}
_ASSET_NOUNS = {"business", "division", "segment", "operation", "unit"}


def _has_completed_purchase(sent):
    for verb in sent:
        if verb.lemma_.lower() not in _COMPLETION or verb.pos_ not in {"VERB", "AUX"}:
            continue
        for child in verb.children:
            if child.lemma_.lower() == "purchase" and child.dep_ in {"dobj", "obj", "attr", "oprd", "nsubjpass"}:
                return verb, child
    return None


def _business_segment_mention(sent):
    heads = [t for t in sent if t.lemma_.lower() in _ASSET_NOUNS and t.pos_ in {"NOUN", "PROPN"}]
    if not heads:
        return None
    head = next((t for t in heads if t.lemma_.lower() in {"segment", "division"}), heads[0])
    lo = max(sent.start, min(t.i for t in head.subtree))
    hi = min(sent.end, max(t.i for t in head.subtree) + 1)
    return sent.doc[lo:hi].text.strip() or head.text


def _source_event(event_type, evidence, start, end, **details):
    return {
        "detector_version": VERSION, "event_type": event_type,
        "evidence": evidence, "start_char": start, "end_char": end,
        "details": details, "review_status": "REVIEW",
        "identity_verified": False, "ownership_current_verified": False,
        "asm_scope_authorized": False, "pivot_eligible": False,
    }


def context_observations(text, *, candidates, nlp):
    """Find explicitly linked near-sentence closings and direct segment purchases.

    Candidate offsets must refer to the identical normalized text. The
    function preserves evidence; it does not assert fully resolved parties.
    """
    doc = nlp(text)
    sents = list(doc.sents)
    observations = []
    for ix, sent in enumerate(sents):
        completion = _has_completed_purchase(sent)
        if completion:
            verb, purchase = completion
            target = _business_segment_mention(sent)
            if target:
                # "did not complete the purchase" is evidence about a
                # transaction, but it must never be classified as closed.
                # Preserve the negative observation for broad research recall.
                negated = any(child.dep_ == "neg" for child in verb.children)
                observations.append(_source_event(
                    ("NEGATED_BUSINESS_PURCHASE_COMPLETION_OBSERVATION" if negated
                     else "COMPLETED_BUSINESS_PURCHASE_OBSERVATION"),
                    sent.text, sent.start_char, sent.end_char,
                    asset_surface=target, completion_predicate=verb.text,
                    purchase_noun=purchase.text, buyer=None, seller=None,
                    negated_completion=negated,
                    notes=("Completion explicitly negated in source; not a closed purchase."
                           if negated else
                           "Business-segment purchase candidate; resolve party roles independently."),
                ))
        if ix == 0:
            continue
        event_tokens = [t for t in sent if t.lemma_.lower() in _EVENT_NOUNS]
        completed_tokens = [t for t in sent if t.lemma_.lower() in _COMPLETION]
        if not event_tokens or not completed_tokens:
            continue
        if not any(t.lower_ in {"this", "the", "that"} for e in event_tokens for t in e.children):
            continue
        for prev in reversed(sents[max(0, ix - 2):ix]):
            matching = [
                c for c in candidates
                if prev.start_char <= c.get("start_char", -1) < prev.end_char
                and c.get("primary_target")
                and c.get("signal_tier") != "CONDITIONAL"
            ]
            if not matching:
                continue
            for c in matching:
                observations.append(_source_event(
                    "LINKED_TRANSACTION_COMPLETION_OBSERVATION",
                    prev.text + " " + sent.text,
                    prev.start_char, sent.end_char,
                    target_surface=c["primary_target"],
                    prior_candidate_start=c["start_char"],
                    completion_sentence=sent.text,
                    agreement_date=c.get("reported_date"),
                    closing_date=next((e.text for e in sent.ents if e.label_ == "DATE"), None),
                    notes="Close-reference hypothesis; date and participants require independent validation.",
                ))
            break
    return observations
