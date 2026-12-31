"""Precision review layer between semantic analysis and reconciliation.

Runs on the cached candidates (so a rule change never forces re-parsing the
corpus). Nothing is dropped: a candidate that fails a rule is re-tiered to
WEAK with a `tier_note` naming the rule, and stays in the report.

Rules (each learned from a benchmark miss, see tests/test_ma_candidate_filters.py):
  markup          escaped HTML (&lt;font ...&gt;) leaked into evidence/target -> cleaned
  defined_term    'Zale Corporation ("Zale")' -> 'Zale Corporation';
                  'Company Parent' resolved from 'R2Net Inc. ("Company Parent")'
  role_term       unresolved contract role ('Purchaser', 'Merger Sub') -> WEAK
  legal_boiler    'free and clear of any Liens', 'Securities Exchange Act' -> WEAK
  own_securities  'stockholders that acquired the Company's securities' -> WEAK
  period_date     'during the 13 weeks ended July 30, 2022, the Company acquired' -> WEAK
                  (a reporting-period end, not the deal date; other mentions carry the real date)
  period_header   'May 31, 2007 Fiscal 2005 Acquisitions', '(Continued) February 28, 2019 (Unaudited)':
                  a statement or table heading date -> the date is dropped, the mention kept (undated)
  procurement     'the Company purchased approximately $1,205,000 of property and services' -> WEAK
  period_word     target 'Fiscal' ('first quarter of Fiscal 2022') -> WEAK
  page_header     'Contents ORACLE CORPORATION' (a 'Table of Contents' running header) -> prefix removed
  geo_descriptor  'Columbia, Maryland-based Micros' -> target 'Micros'; a bare place ('India') -> WEAK
  real_estate     'purchased two parcels of land in Pleasanton' -> WEAK
  tender_subject  in a third-party tender offer (SC TO-T) or 14D-9, "the Company" is the *subject* company
                  (PeopleSoft), so its deals (J.D. Edwards) are the target's history -> WEAK, labelled
  quoted_speech   '"its time we bought SAP"' inside a quotation -> WEAK
  acquiree_financials  the document carries another company's statements ('PEOPLESOFT, INC. NOTES TO
                  CONSOLIDATED FINANCIAL STATEMENTS' in Oracle's 8-K/A): 'the Company' there is that company,
                  so its deals are inherited lineage, not the registrant's own -> WEAK, labelled
  third_party     'Anglo American plc ... agreed to acquire ... De Beers' -> WEAK
                  (a named outside company is the buyer, not the registrant/its group)
"""
from __future__ import annotations

import html
import re

from reconcile_sec_semantic_transactions import name_tokens, parse_date

# Filings that retell other companies' deals (tender-offer fights, proxies):
# here any named buyer that is not the registrant's group is third-party.
# Elsewhere only a buyer with a legal suffix is, since operating subsidiaries
# ('Topicus acquired ...') often appear by short name.
_NARRATIVE_FORMS = ("SC TO", "SC 14D", "DEFM14", "PREM14", "PREC14", "DEFC14", "DEF 14A", "DEFA14A", "425", "DFAN14A")

_TAG = re.compile(r"<[^>]{0,400}>|^[^<>]{0,400}?\">", re.S)
_DEFINED = re.compile(r"([A-Z][\w.&'’,\- ]{1,80}?)\s*,?\s*\((?:the\s+|each,?\s+a\s+)?[\"“”]\s*([^\"“”]{1,40}?)\s*[\"“”]\s*\)")
_TRAIL_DEFINED = re.compile(r"\s*\((?:the\s+)?[\"“”][^\"“”]{1,40}[\"“”]\)\s*$")
_ROLE_TERMS = {"company", "company parent", "parent", "purchaser", "purchaser parent", "buyer", "seller",
               "sellers", "merger sub", "merger subsidiary", "target", "acquiror", "acquirer", "holdco",
               "investor", "purchasers", "the company", "surviving corporation", "shareholder", "stockholder"}
_LEGAL_BOILER_HEADS = {"certificate", "certificates", "vie", "vies", "yen", "dollar", "dollars", "euro", "euros", "currency", "offer", "transaction", "transactions", "head", "merger", "lien", "liens", "act", "agreement", "agreements", "law", "laws", "regulation",
                       "regulations", "rule", "rules", "code", "commission", "court", "plaintiff", "plaintiffs",
                       "class", "complaint", "encumbrance", "encumbrances", "closing", "date", "section"}
_OWN_SEC = re.compile(r"\b(?:the\s+)?(?:Company|Registrant|Corporation|Issuer)[’']s\s+(?:[\w-]+\s+){0,3}"
                      r"(?:securities|shares|stock)\b|\bpurchase from the (?:Company|Issuer)\b|"
                      r"\b(?:Preference|Preferred|Ordinary) Shares\b.{0,80}\bpurchase price\b", re.I)
_LEGAL_SUFFIX = re.compile(r"\b(?:plc|Inc\.?|Corp\.?|Corporation|Ltd\.?|Limited|LLC|N\.V\.|S\.A\.|AG|SE|GmbH|"
                           r"B\.V\.|L\.P\.|Co\.)(?=[\s,(“\"]|$)")
_ORG_BEFORE = re.compile(r"((?:[A-Z][\w&'’.-]*\s+){0,5}?(?:plc|Inc\.?|Corp\.?|Corporation|Ltd\.?|Limited|LLC|"
                         r"N\.V\.|S\.A\.|AG|SE|GmbH|B\.V\.|L\.P\.))(?=[\s,(“\"])")
_PERIOD_BEFORE = re.compile(r"(?:(?:weeks|months|year|quarter|period)s?\s+ended|as of|through|ending)\s*,?\s*$", re.I)
_PERIOD_WORDS = {"fiscal", "quarter", "year", "period", "weeks", "months", "fy"}
_PAGE_HEADER = re.compile(r"^(?:\d+\s+)?(?:Table\s+of\s+)?Contents\s+", re.I)
_REAL_ESTATE = re.compile(r"\b(?:land|parcels?|buildings?|facilit\w+|headquarters|campus|office space|real estate|"
                          r"aircraft|propert(?:y|ies))\b", re.I)
_PLACES = {"india", "china", "japan", "germany", "france", "canada", "mexico", "brazil", "israel", "ireland",
           "netherlands", "australia", "singapore", "switzerland", "sweden", "spain", "italy", "korea", "taiwan",
           "europe", "asia", "america", "california", "texas", "maryland", "columbia", "virginia", "washington",
           "massachusetts", "delaware", "york", "london", "tokyo", "paris", "bermuda", "luxembourg", "botswana"}
_NAMED_BUYER_VERB = re.compile(r"((?:[A-Z][\w&.’'-]*\s+){0,3}[A-Z][\w&.’'-]*)\s+(?:announced|said|stated|disclosed|reported|"
                               r"agreed|confirmed)\b[^.;]{0,80}$")
_PRONOUN = {"it", "they", "its", "their", "which", "who"}


def clean_markup(text: str | None) -> str | None:
    if not text:
        return text
    for _ in range(3):
        new = html.unescape(text)
        if new == text:
            break
        text = new
    if "<" in text or '">' in text:
        text = _TAG.sub(" ", text)
    return " ".join(text.split())


def _own_keys(own_names) -> list[frozenset]:
    return [frozenset(t) for t in (name_tokens(n) for n in own_names if n) if t]


def _initials(name: str) -> str:
    return "".join(w[0] for w in re.findall(r"[A-Za-z][\w]*", name or "")).upper()


def _is_own(name: str, own, own_initials=()) -> bool:
    toks = name_tokens(name)
    if bool(toks) and any(toks <= o or o <= toks for o in own):
        return True
    bare = re.sub(r"[^A-Za-z]", "", name or "")
    return 2 <= len(bare) <= 5 and bare.isupper() and bare in own_initials


def _review(c: dict, rule: str, why: str):
    if c.get("signal_tier") in ("STRONG", "ANNOUNCED"):
        c.setdefault("original_signal_tier", c["signal_tier"])
        c["signal_tier"] = "WEAK"
        c["tier_note"] = f"{rule}: {why}"
        c.setdefault("review_filters", []).append(rule)


_STATEMENTS_OF = re.compile(r"([A-Z][A-Z0-9&.,'’\- ]{2,70}?)\s*(?:\(\w+\)\s*)?NOTES\s+TO\s+(?:THE\s+)?(?:CONDENSED\s+)?"
                            r"(?:CONSOLIDATED\s+)?FINANCIAL\s+STATEMENTS")


def statement_issuers(text: str) -> list[str]:
    """Company names heading 'NOTES TO CONSOLIDATED FINANCIAL STATEMENTS' in a document."""
    out = []
    for m in _STATEMENTS_OF.finditer(text or ""):
        name = re.sub(r"^.*?\b(?:CONTENTS|CONTINUED\)?)\s+", "", m.group(1)).strip(" ,.-")
        if name_tokens(name) and name not in out:
            out.append(name)
    return out


def apply_filters(candidates: list[dict], own_names: list[str], doc_text=None, issuer_names=None) -> dict:
    """own_names: registrant + its group (Exhibit 21). issuer_names: the registrant
    alone (default: own_names); statements of any other company, even a group
    member, mean the deals in that document are that company's history.
    doc_text(candidate) -> full document text or None (enables acquiree_financials)."""
    own = _own_keys(own_names)
    issuer_own = _own_keys(issuer_names or own_names)
    issuer_initials = {_initials(n) for n in (issuer_names or own_names) if n}
    own_initials = {_initials(n) for n in own_names if n} | {_initials(re.sub(_LEGAL_SUFFIX, "", n)) for n in own_names if n}
    # Companies the registrant itself acquired join its group from that date
    # ('Topicus acquired Sygnity' after Constellation acquired Topicus in 2020).
    acquired = []
    for c in candidates:
        if c.get("signal_tier") in ("STRONG", "ANNOUNCED") and name_tokens(c.get("primary_target")):
            d = parse_date(c.get("reported_date"))
            if d is not None:
                acquired.append((frozenset(name_tokens(c["primary_target"])), d.date))
    # 'acquired 82.5 million shares of Hilton common stock' / "25.0% of HLT Parent's outstanding common stock"
    heads = sorted({w for n in (issuer_names or own_names) for w in re.findall(r"[A-Za-z]{3,}", n)[:1]}, key=len, reverse=True)
    own_stock_re = (re.compile(r"\b(?:shares|%|percent)\s+of\s+(?:the\s+)?(?:" + "|".join(map(re.escape, heads)) +
                               r")\b[\w ’'.]{0,25}?\s(?:common|ordinary|outstanding|preferred)\b", re.I) if heads else None)
    counts: dict[str, int] = {}
    _doc_heads: dict = {}
    _dk = lambda c: ((c.get("source") or {}).get("accession"), (c.get("source") or {}).get("filename"))

    def hit(rule):
        counts[rule] = counts.get(rule, 0) + 1

    for c in candidates:
        if c.get("signal_tier") not in ("STRONG", "ANNOUNCED"):
            continue
        ev, tgt = c.get("evidence") or "", c.get("primary_target") or ""
        new_ev, new_tgt = clean_markup(ev), clean_markup(tgt)
        if new_ev != ev or new_tgt != tgt:
            c["evidence"], c["primary_target"] = new_ev, new_tgt
            hit("markup")
            if not c.get("reported_date") and c.get("predicate") and c["predicate"] in new_ev:
                # The parser read the escaped text ('February&amp;#xA0;19, 2014'); re-read the date.
                from parsers.sec_semantic_dependency import _DATE
                at = new_ev.find(c["predicate"])
                near = sorted(_DATE.finditer(new_ev), key=lambda m: abs(m.start() - at))
                if near and abs(near[0].start() - at) <= 400:
                    c["reported_date"] = near[0].group(0)
                    c["date_note"] = "re-read after markup cleanup"
        ev, tgt = c["evidence"], c["primary_target"] or ""
        if _PAGE_HEADER.match(tgt):
            c["primary_target"] = tgt = _PAGE_HEADER.sub("", tgt).strip(); hit("page_header")
        geo = re.search(re.escape(tgt) + r",\s+[A-Z][a-z]+(?:\s[A-Z][a-z]+)?-based\s+((?:[A-Z][\w&.’'-]*\s?){1,5})", ev) if tgt else None
        if geo:
            c["primary_target"] = tgt = geo.group(1).strip(); hit("geo_descriptor")
        tidy = re.sub(r"\s*\([^()]*$", "", tgt).strip()             # 'Siebel Systems, Inc (Nasdaq'
        rep = re.match(r"^(.*?)\s*\(([^()]{1,30})\)$", tidy)
        if rep and name_tokens(rep.group(2)) and name_tokens(rep.group(2)) <= name_tokens(rep.group(1)):
            tidy = rep.group(1).strip()                                # 'PeopleSoft, Inc. (PeopleSoft)'
        if tidy and tidy != tgt:
            c["primary_target"] = tgt = tidy; hit("name_tidy")
        stripped = _TRAIL_DEFINED.sub("", tgt).strip()
        if stripped and stripped != tgt:
            c["primary_target"] = tgt = stripped
            hit("defined_term")
        aliases = {m.group(2).strip().casefold(): m.group(1).strip(" ,") for m in _DEFINED.finditer(ev)}
        if tgt.casefold() in aliases and aliases[tgt.casefold()].casefold() != tgt.casefold():
            c["target_defined_term"] = tgt
            c["primary_target"] = tgt = re.sub(r",\s*an?\s+[A-Z][\w ]+$", "", aliases[tgt.casefold()]).strip()
            hit("defined_term")
        if tgt.casefold() in _ROLE_TERMS:
            _review(c, "role_term", f"'{tgt}' is a contract role, not a company"); hit("role_term"); continue
        words = re.findall(r"[A-Za-z]+", tgt)
        if words and words[-1].lower() in _LEGAL_BOILER_HEADS:
            _review(c, "legal_boiler", f"'{tgt}' is legal/contract vocabulary"); hit("legal_boiler"); continue
        if words and words[-1].lower() in _PERIOD_WORDS:
            _review(c, "period_word", f"'{tgt}' is a period word, not a company"); hit("period_word"); continue
        rd = c.get("reported_date")
        if rd and rd in ev and _PERIOD_BEFORE.search(ev[:ev.find(rd)][-40:]):
            _review(c, "period_date", f"'{rd}' is a reporting-period end"); hit("period_date"); continue
        if tgt.casefold().strip(" .,") in _PLACES:
            _review(c, "geo_descriptor", f"'{tgt}' is a place, not a company"); hit("geo_descriptor"); continue
        vat = ev.find(c.get("predicate") or "\0")
        if vat >= 0 and _REAL_ESTATE.search(ev[vat:vat + 120]) and re.search(r"\bin\s+" + re.escape(tgt), ev[vat:vat + 200]):
            _review(c, "real_estate", "purchase of land/facilities, not a company"); hit("real_estate"); continue
        if own_stock_re and own_stock_re.search(ev):
            _review(c, "own_securities", "a holder buying the registrant's own shares"); hit("own_securities"); continue
        if rd and rd in ev:
            at = ev.find(rd)
            after, before = ev[at + len(rd): at + len(rd) + 25], ev[max(0, at - 15): at]
            if re.match(r"\s*(?:\(Unaudited\)|Fiscal\s+(?:19|20)\d\d\b)", after) or re.search(r"\(Continued\)\s*$", before):
                # The deal is real ('as if we had acquired Aconex'); only the date is not its date.
                c["date_note"] = f"'{rd}' heads a statement or table; not used as the deal date"
                c["reported_date"] = rd = None
                c.setdefault("review_filters", []).append("period_header"); hit("period_header")
        vat2 = ev.find(c.get("predicate") or "\0")
        if vat2 >= 0 and re.match(r"\s+(?:approximately\s+|about\s+)?\$\s?[\d,.]+\s*(?:million|billion|thousand)?\s+(?:of|in|worth of)\s",
                                  ev[vat2 + len(c.get("predicate") or ""): vat2 + 80]):
            _review(c, "procurement", "a purchase of goods or services by amount, not of a company"); hit("procurement"); continue
        if _OWN_SEC.search(ev):
            _review(c, "own_securities", "describes the registrant's own securities"); hit("own_securities"); continue
        if doc_text is not None:
            heads = _doc_heads.get(_dk(c))
            if heads is None:
                heads = _doc_heads[_dk(c)] = statement_issuers(doc_text(c) or "")
            foreign = [h for h in heads if not _is_own(h, issuer_own, issuer_initials)]
            if foreign and not any(_is_own(h, issuer_own, issuer_initials) for h in heads):
                c["inherited_via"] = foreign[0]
                _review(c, "acquiree_financials", f"document holds {foreign[0]}'s financial statements; "
                        "this is that company's deal (inherited lineage)"); hit("acquiree_financials"); continue
        form = (c.get("source") or {}).get("form", "").upper()
        actor0 = (c.get("actor_candidates") or [""])[0] or ""
        if form.startswith(("SC TO-T", "SC 14D9", "SC 14D-9")) and re.match(r"(?:the\s+)?Company$", actor0.strip(), re.I):
            _review(c, "tender_subject", "in a tender-offer filing 'the Company' is the subject company; "
                    "this is the target's own deal history (possible inherited lineage)"); hit("tender_subject"); continue
        pv = c.get("predicate") or "\0"
        if any(pv in q and tgt in q for q in re.findall(r"[“\"]([^”\"]{3,300})[”\"]", ev)):
            _review(c, "quoted_speech", "inside a quotation, not a reported transaction"); hit("quoted_speech"); continue
        # third-party buyer
        actor = clean_markup((c.get("actor_candidates") or [None])[0] or "") or ""
        verb_at = ev.find(c.get("predicate") or "\0")
        buyer = None
        bare = re.sub(r"^(?:the|our|its)\s+", "", actor, flags=re.I)
        first = bare.split()[0].casefold() if bare.split() else ""
        narrative = (c.get("source") or {}).get("form", "").upper().startswith(_NARRATIVE_FORMS)
        named = (bare[:1].isupper() and first not in _PRONOUN and bare.casefold() not in _ROLE_TERMS
                 and first not in {"we", "company", "registrant", "corporation", "i"} and name_tokens(bare))
        registrant_voice = re.search(r"\b(?:we|our|us|the Company|the Corporation|the Registrant)\b", ev, re.I)
        if named and (narrative or _LEGAL_SUFFIX.search(bare) or not registrant_voice):
            buyer = bare   # own-group check below
        elif (not actor or first in _PRONOUN) and verb_at > 0:
            sellers = {m.group(1).strip(" ,").casefold() for m in _DEFINED.finditer(ev)
                       if m.group(2).strip().casefold() in {"seller", "sellers", "vendor", "vendors"}}
            orgs = [m.group(1).strip() for m in _ORG_BEFORE.finditer(ev[:verb_at])
                    if not re.search(r"\bwith\s*$", ev[:m.start(1)])]
            orgs = [o for o in orgs if o.casefold() not in sellers]
            said = _NAMED_BUYER_VERB.search(ev[:verb_at])
            # Outside narrative forms only the explicit 'X announced that it had ... acquired' shape counts.
            if said and not narrative and not re.search(r"\bannounced\s+that\s+it\b", ev[said.start(): verb_at]):
                said = None
            if said:
                orgs.append(re.sub(r"^(?:On|In|At|By|During|Under|As|Then)\s+", "", said.group(1)))
            orgs = [o for o in orgs if name_tokens(o) and not (name_tokens(o) <= name_tokens(tgt))]
            if orgs:
                buyer = orgs[0]
        when = parse_date(c.get("reported_date"))
        bt = frozenset(name_tokens(buyer or ""))
        joined = bool(bt) and any((bt <= a or a <= bt) and (when is None or d < when.date) for a, d in acquired)
        if buyer and not joined and not _is_own(buyer, own, own_initials) and not _is_own(tgt, [bt]):
            _review(c, "third_party", f"buyer appears to be {buyer!r}, not the registrant or its group")
            hit("third_party")
    return counts
