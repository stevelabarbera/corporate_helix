"""SEC_TRANSACTION_CONTEXT_V4: link an announced deal to its later closing.

Builds on the V1 idea (an agreement sentence followed within two sentences by
"The acquisition closed on ..."), with the fixes found when V1-V3 were run on
issuers outside the frozen Constellation pilot (2026-12-29):

* Expected closings are PENDING, never completions
  ('The acquisition is expected to close in the fourth quarter of fiscal 2027'
  was reported as a completion with closing date 'the fourth quarter ...').
* The closing date is the DATE nearest the completion verb and must parse to
  a real day or month; 'the second half of fiscal 2028' is not a date.
* A closing that precedes its agreement is flagged DATE_ORDER_CONFLICT and
  never used (Signet 8-Ks: the earlier sentence was itself the closing).
* Only ANNOUNCED candidates (agreements) are linked; a sentence that already
  reports a completed acquisition needs no closing link.
* 'the acquisition' only refers back when no other company is named in that
  noun phrase ('the acquisition of Foo closed' is about Foo, not the prior deal).
* One small window around each candidate is parsed, never the whole document
  several times (V3 parsed a 10-Q 3-4 times, ~20 s each).

V1-V3 are left unchanged so their recorded pilot results stay reproducible.
Everything here is REVIEW evidence; nothing authorizes identity or ASM scope.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reconcile_sec_semantic_transactions import name_tokens, parse_date  # noqa: E402

VERSION = "SEC_TRANSACTION_CONTEXT_V4"
_COMPLETION = {"complete", "close", "consummate", "finalize"}
_EVENT_NOUNS = {"transaction", "deal", "acquisition", "purchase", "merger"}
_FUTURE_HEADS = {"expect", "anticipate", "intend", "plan", "estimate", "believe", "target"}
_FUTURE_AUX = {"will", "would", "may", "might", "could", "should", "shall"}
_SUBJECT_TO = re.compile(r"\b(?:subject to|conditioned (?:up)?on|pending)\b", re.I)
WINDOW_BEFORE, WINDOW_AFTER = 300, 1500


def _modality(verb) -> str | None:
    """'will close', 'is expected to close', 'anticipate ... to close' -> future."""
    for t in [verb, *verb.ancestors][:4]:
        if t.lemma_.lower() in _FUTURE_HEADS and t is not verb:
            return f"{t.text} … {verb.text}"
        if any(c.dep_ in {"aux", "auxpass"} and c.lower_ in _FUTURE_AUX for c in t.children):
            return next(c.text for c in t.children if c.dep_ in {"aux", "auxpass"} and c.lower_ in _FUTURE_AUX) + f" {verb.text}"
    return None


def _refers_back(event_tok, target_tokens) -> bool:
    """Determiner this/that/the, and no different company named in the phrase."""
    if not any(c.lower_ in {"this", "that", "the", "such"} and c.dep_ == "det" for c in event_tok.children):
        return False
    phrase = event_tok.doc[event_tok.left_edge.i: event_tok.right_edge.i + 1].text
    named = name_tokens(re.sub(r"\b(?:the|this|that|such|acquisition|transaction|purchase|deal|merger)\b", " ", phrase, flags=re.I))
    return not named or bool(named & target_tokens)


def _nearest_date(sent, verb):
    dates = [e for e in sent.ents if e.label_ == "DATE"]
    if not dates:
        return None, None
    best = min(dates, key=lambda e: abs(e.start - verb.i))
    return best.text, parse_date(best.text)


def link_completions(text: str, candidates: list[dict], nlp) -> list[dict]:
    """Return one observation per ANNOUNCED candidate that a nearby sentence closes or defers."""
    out = []
    for c in candidates:
        if c.get("signal_tier") != "ANNOUNCED" or not c.get("primary_target"):
            continue
        s0, e0 = c.get("start_char"), c.get("end_char")
        if s0 is None or e0 is None or s0 >= len(text):
            continue
        w0 = max(0, s0 - WINDOW_BEFORE)
        doc = nlp(text[w0: min(len(text), e0 + WINDOW_AFTER)])
        sents = list(doc.sents)
        ix = next((i for i, s in enumerate(sents) if s.start_char + w0 <= s0 < s.end_char + w0
                   or s.start_char + w0 <= e0 - 1 < s.end_char + w0), None)
        if ix is None:
            continue
        tgt_toks = name_tokens(c["primary_target"])
        agree = parse_date(c.get("reported_date"))
        for sent in sents[ix + 1: ix + 3]:
            verbs = [t for t in sent if t.lemma_.lower() in _COMPLETION and t.pos_ in {"VERB", "AUX"}]
            hit = None
            for v in verbs:
                # Subject of the verb or of its governor ('The acquisition is expected to close').
                heads = [v, *list(v.ancestors)[:2]]
                subj = [t for h in heads for t in h.children
                        if t.dep_ in {"nsubj", "nsubjpass"} and t.lemma_.lower() in _EVENT_NOUNS]
                objs = [t for t in v.children if t.dep_ in {"dobj", "obj"} and t.lemma_.lower() in _EVENT_NOUNS]
                ev = (subj or objs or [None])[0]
                if ev is not None and _refers_back(ev, tgt_toks):
                    hit = v
                    break
            if hit is None:
                continue
            negated = any(ch.dep_ == "neg" for ch in hit.children)
            # 'subject to' defers a closing only when the closing verb is not
            # already past tense ('closed on November 29, 2021 ... subject to
            # customary working capital adjustments' is a completed closing).
            past = hit.tag_ in {"VBD", "VBN"} and not any(ch.lower_ in {"be", "is", "are", "been"} and ch.dep_ == "auxpass" for ch in hit.children)
            future = _modality(hit) or (not past and _SUBJECT_TO.search(sent.text) and "subject to conditions")
            date_text, date = _nearest_date(sent, hit)
            if negated:
                status = "NOT_COMPLETED"
            elif future:
                status = "PENDING"
            elif date is None:
                status = "COMPLETED_UNDATED"
            elif agree is not None and date.date < agree.date:
                status = "DATE_ORDER_CONFLICT"
            else:
                status = "COMPLETED"
            out.append({
                "detector_version": VERSION, "event_type": "LINKED_CLOSING_OBSERVATION", "status": status,
                "target_surface": c["primary_target"], "agreement_date": c.get("reported_date"),
                "closing_date": date_text if status == "COMPLETED" else None,
                "expected_timing": date_text if status == "PENDING" else None,
                "modality": future or None, "completion_predicate": hit.text,
                "agreement_evidence": c.get("evidence"), "closing_evidence": sent.text.strip(),
                "start_char": w0 + sent.start_char, "end_char": w0 + sent.end_char,
                "agreement_start_char": s0, "source": c.get("source"),
                "review_status": "REVIEW", "identity_verified": False, "asm_scope_authorized": False,
            })
            break
    return out


def as_completion_candidate(obs: dict) -> dict | None:
    """A COMPLETED link becomes a STRONG mention dated at the closing, so the
    reconciler moves the deal from ANNOUNCED to COMPLETED. Other statuses stay
    observations only."""
    if obs["status"] != "COMPLETED":
        return None
    return {
        "detector_version": VERSION, "event_type": "ACQUISITION_CANDIDATE", "predicate": obs["completion_predicate"],
        "actor_candidates": [], "target_candidates": [obs["target_surface"]], "primary_target": obs["target_surface"],
        "signal_tier": "STRONG", "reported_date": obs["closing_date"], "ownership_percentage": None,
        "start_char": obs["start_char"], "end_char": obs["end_char"],
        "evidence": f"{obs['agreement_evidence']} … {obs['closing_evidence']}"[:1200],
        "derived_from": "linked_closing", "agreement_date": obs["agreement_date"],
        "review_status": "REVIEW", "identity_verified": False, "ownership_current_verified": False,
        "pivot_eligible": False, "asm_scope_authorized": False, "source": obs["source"],
    }
