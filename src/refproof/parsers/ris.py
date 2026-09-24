"""RIS export files (EndNote, Zotero, Mendeley, most publisher sites)."""
from __future__ import annotations

import re
from typing import Dict, List

from ..model import Reference
from ..text import clean, split_person
from .common import arxiv_from, doi_from, year_from

KIND = {"JOUR": "article", "JFULL": "article", "EJOUR": "article", "CONF": "article",
        "CPAPER": "article", "ABST": "article", "INPR": "article", "BOOK": "book",
        "EBOOK": "book", "EDBOOK": "book", "CHAP": "chapter", "ECHAP": "chapter",
        "THES": "thesis", "RPRT": "report", "STAND": "report", "GOVDOC": "report",
        "ELEC": "web", "WEB": "web", "BLOG": "web", "COMP": "software", "DATA": "dataset",
        "PAT": "patent", "UNPB": "misc", "GEN": "misc"}

_LINE = re.compile(r"^([A-Z][A-Z0-9])  -\s?(.*)$")


def parse(text: str, path: str = "") -> List[Reference]:
    refs: List[Reference] = []
    cur: Dict[str, List[str]] = {}
    start = 0
    for n, ln in enumerate(text.splitlines(), 1):
        m = _LINE.match(ln.lstrip("﻿"))
        if not m:
            continue
        tag, val = m.group(1), m.group(2).strip()
        if tag == "TY":
            cur, start = {"TY": [val]}, n
        elif tag == "ER":
            if cur:
                refs.append(_to_ref(cur, start, path, len(refs) + 1))
            cur = {}
        elif cur:
            cur.setdefault(tag, []).append(val)
    return refs


def _to_ref(f: Dict[str, List[str]], line: int, path: str, idx: int) -> Reference:
    def first(*tags: str) -> str:
        for t in tags:
            if f.get(t):
                return f[t][0]
        return ""

    authors = [split_person(a) for a in f.get("AU", []) + f.get("A1", [])]
    title = clean(first("TI", "T1", "CT", "BT"))
    year = year_from(first("PY", "Y1", "DA"))
    venue = clean(first("T2", "JO", "JF", "JA", "J2", "PB"))
    doi = doi_from(first("DO", "M3")) or doi_from(" ".join(f.get("UR", [])))
    arxiv = arxiv_from(" ".join(f.get("UR", []) + f.get("N1", []) + f.get("JO", [])))
    kind = KIND.get(first("TY").upper(), "misc")
    raw = ", ".join(authors[:3]) + (" et al." if len(authors) > 3 else "")
    raw = f"{raw} ({year}). {title}. {venue}.".strip()
    key = first("ID") or f"#{idx}"
    return Reference(key=key, raw=raw, title=title, authors=authors, year=year, doi=doi,
                     arxiv=arxiv, venue=venue, kind=kind, source=path, line=line)
