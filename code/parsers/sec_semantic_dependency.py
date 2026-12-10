#!/usr/bin/env python3
"""Dependency-driven, evidence-first acquisition candidate pilot.

Separate from the validated production ensemble. We do not require NER
to recognize a target before capturing a source-grounded participant.
Every candidate remains REVIEW; no current ownership or ASM authorization.

This v1 parses *all sentences* from a document, but only emits candidate
events around acquisition/purchase predicates with corporate-object clues.
The predicate vocabulary is NOT a complete semantic ontology. Negative
examples are first-class regression tests.
"""
from __future__ import annotations
import re

VERSION = "SEMANTIC_MA_DEPENDENCY_V1"
_ACTIONS = {"acquire": "ACQUIRE", "purchase": "PURCHASE", "buy": "PURCHASE"}
_CORPORATE_INSTRUMENTS = {"share", "stock", "equity", "interest", "stake", "business", "company"}
_FINANCIAL_INSTRUMENTS = {"debenture", "bond", "note", "warrant", "option", "dividend"}
_GEO_DESCRIPTOR = re.compile(r"^(?:[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})\s+based\s+")
_DATE = re.compile(r"(?:January|February|March|April|May|June|July|August|"
                   r"September|October|November|December)\s+\d{1,2},?\s+\d{4}",re.I)
_PERCENT = re.compile(r"\b\d{1,3}(?:\.\d+)?\s*%")

def _collect_nounish(span):
    """Keep exact surface text; never demand a recognized NER label."""
    text=span.text.strip(" \n\t,;")
    return text or None

def _arguments(predicate):
    """Dependency edges of an acquisition/purchase predicate.

    The syntactic subject may be implicit (registrant self-reference);
    passive voice often attaches buyer using an 'agent/by' edge.
    """
    subject=None; objects=[]; agents=[]; preps=[]
    for child in predicate.children:
        if child.dep_ in {"nsubj","csubj"}:
            subject=child
        elif child.dep_ in {"nsubjpass","csubjpass"}:
            objects.append(child)
        elif child.dep_ in {"dobj","obj","attr","oprd"}:
            objects.append(child)
        elif child.dep_ in {"agent","prep"}:
            preps.append(child)
            if child.lower_=="by":
                agents.extend(x for x in child.children if x.dep_ in {"pobj","obj"})
    return subject,objects,agents,preps

def _walk_of_chain(node):
    """Locate a counterparty after 'shares of ...' or 'interest in ...'."""
    found=[]
    for child in node.children:
        if child.dep_=="prep" and child.lower_ in {"of","in"}:
            for target in child.children:
                if target.dep_ in {"pobj","obj"}:
                    found.append(target)
        found.extend(_walk_of_chain(child))
    return found

def _participant_surface(token, sentence):
    """Extract the syntactic participant, not unrelated adjacent SEC tables."""
    lo=min(t.i for t in token.subtree)
    hi=max(t.i for t in token.subtree)+1
    # A portion of a sentence only. Never extend to another sentence.
    lo=max(lo,sentence.start)
    hi=min(hi,sentence.end)
    return token.doc[lo:hi].text.strip(" \n\t,;")

def _reported_date(sentence):
    m=_DATE.search(sentence.text)
    return m.group(0) if m else None

def extract_semantic_candidates(text, *, nlp):
    doc=nlp(text)
    if not doc.has_annotation("DEP"):
        raise ValueError("Model has no dependency parser")
    candidates=[]
    for sentence in doc.sents:
        sent_text=sentence.text
        for verb in sentence:
            if verb.lemma_.casefold() not in _ACTIONS or verb.pos_!="VERB":
                continue
            subject, objects, agents, preps=_arguments(verb)
            # Non-event modal and conditional mentions do not represent a
            # completed transaction. Keep uncertainty explicit otherwise.
            lower=sent_text.casefold()
            if any(t.lemma_.casefold() in {"will","may","might","could","would","should"} and t.i < verb.i for t in sentence):
                continue
            buyers=[]
            if agents:
                buyers=[_participant_surface(x,sentence) for x in agents]
            elif subject is not None and subject.dep_ not in {"nsubjpass","csubjpass"}:
                buyers=[_participant_surface(subject,sentence)]
            elif verb.dep_=="conj":
                # Cannot safely resolve an implicit buyer from unrelated text.
                buyers=[]
            targets=[]
            for obj in objects:
                targets.extend(_walk_of_chain(obj))
                if obj.lemma_.lower() not in _CORPORATE_INSTRUMENTS and obj.lemma_.lower() not in _FINANCIAL_INSTRUMENTS:
                    targets.append(obj)
            # Some parsers attach 'of WideOrbit' to the verb or a prep
            # rather than to 'shares'. Collect the of-chain from all
            # children, but never invent a target from an unlinked name.
            targets.extend(_walk_of_chain(verb))
            target_names=[]
            for candidate in targets:
                name=_participant_surface(candidate,sentence)
                name=_GEO_DESCRIPTOR.sub("",name).strip()
                if name and name not in target_names:
                    target_names.append(name)
            # 'acquired X' can have an entity as direct object, but a
            # generic "acquired intangibles" must not be converted to M&A.
            excluded=any(t.lemma_.lower() in _FINANCIAL_INSTRUMENTS for t in objects)
            corporate_clue=any(t.lemma_.lower() in _CORPORATE_INSTRUMENTS for t in sentence)
            if excluded or not corporate_clue or not target_names:
                continue
            date=_reported_date(sentence)
            percent=_PERCENT.search(sent_text)
            # Spacy sentence offsets are absolute to full original text.
            candidates.append({
                "detector_version":VERSION,
                "event_type":"ACQUISITION_CANDIDATE",
                "predicate":verb.text,
                "actor_candidates":buyers,
                "target_candidates":target_names,
                "reported_date":date,
                "ownership_percentage":percent.group(0) if percent else None,
                "start_char":sentence.start_char,
                "end_char":sentence.end_char,
                "evidence":sent_text,
                "unresolved_roles":([] if buyers else ["ACTOR"]) + ([] if target_names else ["TARGET"]),
                "review_status":"REVIEW",
                "identity_verified":False,
                "ownership_current_verified":False,
                "pivot_eligible":False,
                "asm_scope_authorized":False,
            })
    return candidates
