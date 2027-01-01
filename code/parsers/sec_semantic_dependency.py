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
# "purchased goods and services from certain investors" is procurement, not M&A.
_PROCUREMENT_OBJECTS = {"good", "goods", "service", "services", "supply", "supplies", "material",
                        "materials", "inventory", "license", "licenses", "subscription"}
_GEO_DESCRIPTOR = re.compile(r"^(?:[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})\s+based\s+")
_MONTH_RE = (r"(?:January|February|March|April|May|June|July|August|"
             r"September|October|November|December)")
# Full dates first; month-year ("In April 2021") is how US 10-K notes date
# acquisitions. The reported string keeps its own precision.
_DATE = re.compile(_MONTH_RE + r"\s+\d{1,2},?\s+\d{4}|" + _MONTH_RE + r",?\s+\d{4}\b")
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

_MONTHS = {"january","february","march","april","may","june","july","august",
           "september","october","november","december"}
# Option/right language describes a possible future purchase, not a
# completed transaction. Kept as evidence, tiered CONDITIONAL.
_CONDITIONAL = re.compile(r"\b(?:option to|right to|at its option|entitled to|has the right|call option|put option)\b",re.I)

# Financing/underwriting language uses "agree to purchase" for securities,
# not companies; a "target" ending in one of these words is not a company.
_FINANCING_CONTEXT = re.compile(r"underwrit|selling stockholder|major holder|pro rata|lender|"
                                r"credit agreement|public offering|notes due|indenture|unregistered sales|"
                                r"repurchase|tender offer for|related part", re.I)
_GENERIC_HEADS = {"share","shares","security","securities","loan","loans","underwriter","underwriters",
                  "stockholder","stockholders","holder","holders","acquisition","acquisitions","lender",
                  "lenders","note","notes","interest","interests","asset","assets","business","businesses",
                  "company","companies","entity","entities","party","parties","seller","sellers","buyer",
                  "director","directors","officer","officers","plan","plans","espp","rsu","rsus","form",
                  "table","fact","person","persons","series","refusal","sales","amount","amortization",
                  "investor","investors","affiliate","affiliates","trust","fund","funds"}

_OWN_SECURITIES = re.compile(r"\bshares of (?:our|its)\b|\b(?:our|its)\s+(?:[\w-]+\s+){0,5}"
                             r"(?:common|preferred|capital|convertible)\s+(?:stock|shares)\b", re.I)

def _generic_name(name):
    if "<" in (name or "") or ">" in (name or ""):
        return True   # markup fragment from an XML/HTML document, never a name
    if re.match(r"\s*[\d$%]", name or "") or "%" in (name or ""):
        return True   # "100%of", "$43.8 million": numbers glued to words
    words=re.findall(r"[A-Za-z]+",name or "")
    if not words or words[-1].lower() in _GENERIC_HEADS:
        return True
    # A one-word "name" that is an accounting line item ("Property").
    return len(words)==1 and words[0].lower().rstrip("s") in _ACCOUNTING_TERMS

def _signal_tier(verb, sentence, date, primary_target):
    """Reviewer ranking only; never drops a candidate (no silent omission).

    STRONG: past-tense predicate, explicit date and a proper-name target.
    CONDITIONAL: option/right language. WEAK: everything else (strategy
    prose, generic 'businesses that we acquire', etc.).
    """
    if _CONDITIONAL.search(sentence.text):
        return "CONDITIONAL"
    if primary_target and _generic_name(primary_target):
        return "WEAK"
    if _FINANCING_CONTEXT.search(sentence.text):
        return "WEAK"
    # Someone buying "shares of our ... stock" is a purchase of the issuer's
    # own securities (investors, insiders), never an acquisition target.
    after=sentence.doc.text[verb.idx:sentence.end_char]
    if _OWN_SECURITIES.search(after):
        return "WEAK"
    # "entered into a definitive agreement to acquire X", "agreed to acquire X":
    # an announced intent, not a completed transaction.
    if verb.tag_=="VB" and any(c.dep_=="aux" and c.lower_=="to" for c in verb.children):
        head=verb.head
        if head.lemma_.casefold() in _ANNOUNCE_HEADS or any(
                t.lemma_.casefold() in {"agreement","agree"} for t in sentence[max(sentence.start,verb.i-6):verb.i]):
            return "ANNOUNCED" if primary_target else "WEAK"
    # Capitalized predicate = table row label/heading ('Acquired'), not prose.
    if date and primary_target and verb.tag_ in {"VBD","VBN"} and not verb.text[:1].isupper():
        return "STRONG"
    return "WEAK"

_ANNOUNCE_HEADS = {"agree","agreement","sign","enter","announce"}

_NAME_PUNCT = {"(", ")", "&", "-", ".", ",", "'s"}
_LEGAL_SUFFIX = re.compile(r"^(?:B\.?V\.?|N\.?V\.?|Inc\.?|LLC|Ltd\.?|Limited|GmbH|AG|S\.?A\.?|plc|Corp\.?|Corporation|Co\.?|L\.?P\.?|S\.?r\.?l\.?|AB|Oy|A/S|SAS|Pty)$", re.I)

# Capitalized line-item nouns in financial statements are not company names.
_ACCOUNTING_TERMS = {
    "property","equipment","plant","license","licence","software","asset","goodwill",
    "intangible","technology","inventory","land","building","facility","patent",
    "trademark","customer","relationship","right","lease","receivable","liability",
    "revenue","service","product","content","data","domain","ip","portfolio","contract",
    "account","statement","note","schedule","balance","fund","cash","security","loan","share",
}

def _namey(t, sentence):
    """Proper noun, or a capitalized mid-sentence noun the small model
    mis-tags (e.g. 'we acquired Accurics' -> NOUN). Months never count."""
    if t.lower_ in _MONTHS:
        return False
    if t.pos_=="PROPN":
        return True
    return (t.pos_=="NOUN" and t.text[:1].isupper() and t.i!=sentence.start
            and not t.is_stop and t.lemma_.lower() not in _ACCOUNTING_TERMS and t.lemma_.lower() not in _CORPORATE_INSTRUMENTS
            and t.lemma_.lower() not in _FINANCIAL_INSTRUMENTS)

def _name_run(token, sentence):
    """Parse-independent fallback: contiguous proper-name run from token.

    Small spaCy models often misparse descriptors such as
    'Netherlands based Total Specific Solutions (TSS) B.V.' (treating
    'based' as a verb), which detaches the real company name from the
    'shares of' chain. Starting at the of-object, read forward over
    proper nouns, parenthetical acronyms, legal suffixes and a single
    'based' descriptor. Stops at the first ordinary word, so appositives
    like ', a US-based vertical market software provider' are excluded.
    Returns exact source surface text or None.
    """
    if not _namey(token, sentence) and not _LEGAL_SUFFIX.match(token.text):
        return None
    doc=token.doc
    # The dependency head may be the *last* token of a compound name
    # (e.g. 'U.A.' in '... Holdings Cooperatief U.A.'); extend left over
    # the contiguous proper-noun prefix first.
    start=token.i
    while start-1 >= sentence.start:
        prev=doc[start-1]
        if _namey(prev, sentence):
            start-=1
        elif (prev.text=="," and _LEGAL_SUFFIX.match(doc[start].text)
              and start-2 >= sentence.start and _namey(doc[start-2], sentence)):
            start-=2   # "Bit Discovery, Inc.": suffix after a comma
        else:
            break
    if start==token.i and _LEGAL_SUFFIX.match(token.text):
        return None    # a bare legal suffix is never a name
    end=token.i+1
    i=token.i+1
    while i < sentence.end:
        t=doc[i]
        nxt=doc[i+1] if i+1 < sentence.end else None
        if t.lower_ in _MONTHS:
            break
        if _namey(t, sentence) or _LEGAL_SUFFIX.match(t.text):
            end=i+1
        elif t.lower_ in {"based","-based"} and nxt is not None and nxt.pos_=="PROPN":
            pass
        elif t.text in {"(",")","&","-","."}:
            pass
        elif t.text=="," and nxt is not None and _LEGAL_SUFFIX.match(nxt.text):
            pass
        else:
            break
        i+=1
    # Include a closing parenthesis that belongs to the run.
    span=doc[start:end]
    text=span.text
    if text.count("(") > text.count(")") and end < sentence.end and doc[end].text==")":
        text=doc[start:end+1].text
    text=text.strip(" \n\t,;") or None
    return (text,start) if text else None

_DATE_WINDOW=400

def _reported_date(sentence, verb=None):
    """Date governing the predicate: nearest explicit date within
    _DATE_WINDOW chars (prefer preceding). Table blocks merged into one
    'sentence' otherwise pick up unrelated page-header dates."""
    matches=list(_DATE.finditer(sentence.text))
    if not matches:
        return None
    if verb is None:
        return matches[0].group(0)
    pos=verb.idx-sentence.start_char
    before=[m for m in matches if m.end()<=pos and pos-m.end()<=_DATE_WINDOW]
    if before:
        return before[-1].group(0)
    after=[m for m in matches if m.start()>=pos and m.start()-pos<=_DATE_WINDOW]
    return after[0].group(0) if after else None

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
            # tag_ MD = modal auxiliary. Lemma alone is wrong: the month
            # 'May' (PROPN) lemmatizes to 'may' and silently dropped every
            # May-dated transaction (e.g. QuadraMed, May 31, 2013).
            if any(t.tag_=="MD" and t.lemma_.casefold() in {"will","may","might","could","would","should"} and t.i < verb.i for t in sentence):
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
                # "100% of Bit Discovery's equity": the possessor of the
                # instrument is the target.
                for t in list(_walk_of_chain(obj))+[obj]:
                    targets.extend(c for c in t.children if c.dep_=="poss" and c.pos_=="PROPN")
                if obj.lemma_.lower() not in _CORPORATE_INSTRUMENTS and obj.lemma_.lower() not in _FINANCIAL_INSTRUMENTS:
                    targets.append(obj)
            # Some parsers attach 'of WideOrbit' to the verb or a prep
            # rather than to 'shares'. Collect the of-chain from all
            # children, but never invent a target from an unlinked name.
            targets.extend(_walk_of_chain(verb))
            target_names=[]
            run_names=[]
            for candidate in targets:
                # Prefer the clean proper-name run (fallback for parser
                # misattachment); keep the dependency surface as well.
                found=_name_run(candidate,sentence)
                if found:
                    run,run_start=found
                    run=_GEO_DESCRIPTOR.sub("",run).strip()
                    if run and run not in target_names:
                        target_names.append(run)
                    # Primary target must follow the predicate; text before
                    # it is usually a heading or the buyer, not the target.
                    if run and run_start > verb.i and run not in [r for _, r in run_names]:
                        run_names.append((run_start, run))
                name=_participant_surface(candidate,sentence)
                name=_GEO_DESCRIPTOR.sub("",name).strip()
                if name and name not in target_names:
                    target_names.append(name)
            # 'acquired X' can have an entity as direct object, but a
            # generic "acquired intangibles" must not be converted to M&A.
            excluded=any(t.lemma_.lower() in _FINANCIAL_INSTRUMENTS or t.lower_ in _PROCUREMENT_OBJECTS
                         or t.lemma_.lower() in _PROCUREMENT_OBJECTS for t in objects)
            corporate_clue=any(t.lemma_.lower() in _CORPORATE_INSTRUMENTS for t in sentence)
            # "we acquired Alsid": a proper-name direct object is itself a
            # company clue. Common-noun objects ("acquired intangible assets",
            # "acquired licenses") still need an explicit corporate word.
            if not corporate_clue:
                corporate_clue=any((_namey(o,sentence) or _LEGAL_SUFFIX.match(o.text))
                                   and o.lemma_.lower() not in _FINANCIAL_INSTRUMENTS
                                   and _name_run(o,sentence) for o in objects)
            if excluded or not corporate_clue or not target_names:
                continue
            date=_reported_date(sentence,verb)
            percent=_PERCENT.search(sent_text)
            # Spacy sentence offsets are absolute to full original text.
            # Nearest name after the predicate ("acquire Zscaler, the pioneer
            # of Zero Trust SASE" -> Zscaler); longest breaks ties.
            named=[x for x in run_names if not _generic_name(x[1])]
            primary=(min(named,key=lambda x:(x[0],-len(x[1])))[1] if named else None)
            candidates.append({
                "detector_version":VERSION,
                "event_type":"ACQUISITION_CANDIDATE",
                "predicate":verb.text,
                "actor_candidates":buyers,
                "target_candidates":target_names,
                # Longest clean proper-name run; a display convenience for
                # reviewers, NOT a resolved identity.
                "primary_target":primary,
                "signal_tier":_signal_tier(verb,sentence,date,primary),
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
