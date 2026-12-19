#!/usr/bin/env python3
"""Precision-first source-span detector for explicit dated corporate share purchases.

Only REVIEW observations. No identity linking, no ownership assertions, no
generalization from subsidiary inventories or security purchases.
"""
from __future__ import annotations
import re

VERSION = "SEC_DATED_CORPORATE_SHARES_V1"
_MONTH = (r"(?:January|February|March|April|May|June|July|August|"
          r"September|October|November|December)")
_CLAUSE = re.compile(
    rf"\b(?:On\s+)?(?P<date>{_MONTH}\s+\d{{1,2}},?\s+\d{{4}})"
    rf"\s*,\s*the\s+Company\s+(?P<verb>acquired|purchased)"
    rf"\s+(?P<stake>\d{{1,3}}(?:\.\d+)?%)\s+of\s+the\s+shares\s+of\s+"
    rf"(?P<target>[^,;\n]{{3,180}}?)"
    rf"(?=,\s+(?:an?\s|the\s)|\.\s+(?:[“\"(]|[A-Z])|\.$)",
    re.I
)
_GEO = re.compile(r"^(?:[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})\s+based\s+", re.I)
_VALID_TARGET = re.compile(r"^[A-Z][A-Za-z0-9&.'’()\s-]{1,150}$")
_EXCLUSIONS = re.compile(
    r"\b(?:debentures?|notes?|bonds?|options?|warrants?|common shares?|"
    r"ordinary shares?|preferred shares?|market|treasury|our company|the company)\b", re.I
)
def detect_dated_corporate_share_purchases(text):
    observations=[]
    for match in _CLAUSE.finditer(text):
        raw = match.group("target").strip().rstrip(".").strip()
        target = _GEO.sub("", raw).strip()
        if not _VALID_TARGET.fullmatch(target) or _EXCLUSIONS.search(target):
            continue
        if not re.search(r"[A-Za-z]{2,}", target):
            continue
        span_start, span_end = match.span()
        observations.append({
            "observation_type": "REPORTED_DATED_SHARE_PURCHASE",
            "detector_version": VERSION,
            "reported_date": match.group("date"),
            "verb": match.group("verb").lower(),
            "stake": match.group("stake"),
            "raw_target_text": raw,
            "target_name_candidate": target,
            "start_char": span_start,
            "end_char": span_end,
            "evidence": text[span_start:span_end],
            "review_status": "REVIEW",
            "identity_verified": False,
            "ownership_current_verified": False,
            "pivot_eligible": False,
            "asm_scope_authorized": False,
        })
    return observations
