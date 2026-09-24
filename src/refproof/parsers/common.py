"""Identifier and field extraction shared by all input formats."""
from __future__ import annotations

import re
from typing import Optional

from ..text import clean

_DOI = re.compile(r"10\.\d{4,9}/[^\s\"<>{}]+", re.I)
_ARXIV_NEW = re.compile(r"(?:arxiv[:\s./]*(?:abs/|pdf/)?\s*|arxiv\.org/(?:abs|pdf)/)"
                        r"(\d{4}\.\d{4,5})(v\d+)?", re.I)
_ARXIV_OLD = re.compile(r"(?:arxiv[:\s./]*(?:abs/|pdf/)?\s*|arxiv\.org/(?:abs|pdf)/)"
                        r"([a-z\-]+(?:\.[A-Z]{2})?/\d{7})(v\d+)?", re.I)
_ARXIV_DOI = re.compile(r"^10\.48550/arxiv\.(.+)$", re.I)


def doi_from(s: Optional[str]) -> str:
    """First DOI in a string, trailing punctuation removed, lowercase-insensitive form kept."""
    if not s:
        return ""
    s = s.replace("\\_", "_")
    m = _DOI.search(s)
    if not m:
        return ""
    doi = m.group(0)
    # Trailing punctuation belongs to the sentence, not the DOI - unless it closes a bracket
    # that the DOI itself opened, as in 10.1016/S0140-6736(97)11096-0.
    while doi and doi[-1] in ".,;:)]}'’”":
        if doi[-1] == ")" and doi.count("(") >= doi.count(")"):
            break
        if doi[-1] == "]" and doi.count("[") >= doi.count("]"):
            break
        doi = doi[:-1]
    doi = re.sub(r"(\.pdf|\.full|/full|/abstract|/epdf|/pdf)$", "", doi, flags=re.I)
    m = _ARXIV_DOI.match(doi)
    return f"10.48550/arXiv.{m.group(1)}" if m else doi


def arxiv_from(s: Optional[str]) -> str:
    if not s:
        return ""
    m = _ARXIV_NEW.search(s) or _ARXIV_OLD.search(s)
    return m.group(1) if m else ""


def year_from(s: Optional[str]) -> Optional[int]:
    if not s:
        return None
    m = re.search(r"(?<!\d)(1[5-9]\d\d|20\d\d)(?!\d)", str(s))
    return int(m.group(1)) if m else None


# Markers of something other than a journal or conference paper. "Strong" ones win over
# article-like punctuation; "weak" ones only count when nothing looks like a journal.
_STRONG_OTHER = re.compile(
    r"\b(ph\.?\s?d\.? thesis|thesis|dissertation|technical report|tech\. rep|report no|"
    r"white paper|standard|handbook|manual|user guide|patent|lecture notes)\b|"
    r"\b(ISO|IEC|DNV|ASTM|API)\s?-?\d|\[(M|D|R|S|P|N|Z|EB/OL|DB/OL|CP/DK|G|A)(/OL)?\]", re.I)
_WEAK_OTHER = re.compile(
    r"\b(press|publishers?|edition|eds?\.|accessed|retrieved|available (at|from)|website|"
    r"web page|github|software|dataset)\b|https?://(?!doi\.org|dx\.doi\.org|arxiv\.org)", re.I)
_ARTICLE = re.compile(
    r"\[(J|C)(/OL)?\]|\bproc(eedings|\.)|\bconference\b|\bjournal\b|\btrans(actions|\.)|"
    r"\bvol\.|\bpp\.|\d+\s*\(\d+\)|;\s*\d+|:\s*\d+\s*[-–]\s*\d+", re.I)


def kind_of_text(raw: str) -> str:
    """Best guess of the publication type from a free-text citation: 'article', 'misc' or ''."""
    raw = clean(raw)
    if _STRONG_OTHER.search(raw):
        return "misc"
    if _ARTICLE.search(raw):
        return "article"
    if _WEAK_OTHER.search(raw):
        return "misc"
    return ""
