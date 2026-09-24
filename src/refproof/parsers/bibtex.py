"""BibTeX / BibLaTeX parser (no dependencies, keeps line numbers)."""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

from ..model import Reference
from ..text import clean, split_person
from .common import arxiv_from, doi_from, year_from

MONTHS = {m: m for m in ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct",
                         "nov", "dec")}

ARTICLE_TYPES = {"article", "inproceedings", "conference", "incollection", "inbook"}
KIND = {
    "article": "article", "inproceedings": "article", "conference": "article",
    "incollection": "chapter", "inbook": "chapter", "book": "book", "mvbook": "book",
    "phdthesis": "thesis", "mastersthesis": "thesis", "thesis": "thesis",
    "techreport": "report", "report": "report", "manual": "report", "standard": "report",
    "misc": "misc", "online": "web", "electronic": "web", "www": "web", "software": "software",
    "dataset": "dataset", "unpublished": "misc", "patent": "patent", "proceedings": "book",
}


class _Scanner:
    def __init__(self, text: str):
        self.s = text
        self.i = 0

    def ws(self) -> None:
        while self.i < len(self.s) and self.s[self.i].isspace():
            self.i += 1

    def braced(self, close: str) -> str:
        """Read a {...} or "..." value whose opening delimiter was just consumed."""
        depth, start = 0, self.i
        while self.i < len(self.s):
            c = self.s[self.i]
            if c == "\\":
                self.i += 2
                continue
            if c == "{":
                depth += 1
            elif c == "}":
                if depth == 0 and close == "}":
                    out = self.s[start:self.i]
                    self.i += 1
                    return out
                depth -= 1
            elif c == '"' and close == '"' and depth == 0:
                out = self.s[start:self.i]
                self.i += 1
                return out
            self.i += 1
        raise ValueError("unterminated value")

    def value(self, macros: Dict[str, str]) -> str:
        parts = []
        while True:
            self.ws()
            c = self.s[self.i:self.i + 1]
            if c == "{":
                self.i += 1
                parts.append(self.braced("}"))
            elif c == '"':
                self.i += 1
                parts.append(self.braced('"'))
            else:
                m = re.compile(r"[^\s,#}\)]+").match(self.s, self.i)
                if not m:
                    break
                word = m.group(0)
                self.i = m.end()
                parts.append(macros.get(word.lower(), word))
            self.ws()
            if self.s[self.i:self.i + 1] == "#":
                self.i += 1
                continue
            break
        return "".join(parts)


def _authors(field: str) -> List[str]:
    names = re.split(r"\s+and\s+", field.replace("\n", " "), flags=re.I)
    out = []
    for n in names:
        n = n.strip()
        if not n or n.lower() in ("others", "et al", "et al.", "and"):
            continue
        if n.startswith("{") and n.endswith("}"):   # corporate author: {IEA Wind}
            out.append(clean(n))
        else:
            out.append(split_person(n))
    return out


def _entry_to_ref(kind: str, key: str, f: Dict[str, str], line: int, path: str) -> Reference:
    title = clean(f.get("title", ""))
    authors = _authors(f.get("author", "") or f.get("editor", ""))
    year = year_from(f.get("year", "") or f.get("date", ""))
    doi = doi_from(f.get("doi", "")) or doi_from(f.get("url", ""))
    arxiv = ""
    if f.get("archiveprefix", "").lower() == "arxiv" or f.get("eprinttype", "").lower() == "arxiv":
        arxiv = arxiv_from("arXiv:" + f.get("eprint", ""))
    arxiv = arxiv or arxiv_from(" ".join(f.get(k, "") for k in (
        "journal", "journaltitle", "booktitle", "url", "note", "howpublished", "eprint")))
    venue = clean(f.get("journal") or f.get("journaltitle") or f.get("booktitle")
                  or f.get("publisher") or f.get("school") or f.get("institution") or "")
    raw_bits = [", ".join(authors[:3]) + (" et al." if len(authors) > 3 else "")]
    if year:
        raw_bits.append(f"({year})")
    raw = " ".join(b for b in raw_bits if b)
    raw = f"{raw}. {title}. {venue}".strip(" .") + "."
    return Reference(key=key, raw=raw, title=title, authors=authors, year=year, doi=doi,
                     arxiv=arxiv, venue=venue, kind=KIND.get(kind, "misc"), source=path,
                     line=line)


def parse(text: str, path: str = "") -> List[Reference]:
    sc = _Scanner(text)
    macros: Dict[str, str] = dict(MONTHS)
    refs: List[Reference] = []
    entry_re = re.compile(r"@\s*([a-zA-Z]+)\s*([{(])")
    while True:
        m = entry_re.search(text, sc.i)
        if not m:
            break
        kind = m.group(1).lower()
        line = text.count("\n", 0, m.start()) + 1
        sc.i = m.end()
        close = "}" if m.group(2) == "{" else ")"
        if kind in ("comment", "preamble"):
            try:
                sc.braced(close)
            except ValueError:
                break
            continue
        try:
            if kind == "string":
                sc.ws()
                nm = re.compile(r"[^\s=]+").match(text, sc.i)
                sc.i = nm.end()
                sc.ws()
                sc.i += 1  # '='
                macros[nm.group(0).lower()] = sc.value(macros)
                sc.ws()
                sc.i += 1  # closing delimiter
                continue
            key_m = re.compile(r"\s*([^,\s]*)\s*,").match(text, sc.i)
            if not key_m:
                continue
            key = key_m.group(1)
            sc.i = key_m.end()
            fields = _fields(sc, macros, close)
        except (ValueError, AttributeError, IndexError):
            continue  # malformed entry: skip to the next '@'
        refs.append(_entry_to_ref(kind, key, fields, line, path))
    return refs


def _fields(sc: _Scanner, macros: Dict[str, str], close: str) -> Dict[str, str]:
    fields: Dict[str, str] = {}
    while True:
        sc.ws()
        c = sc.s[sc.i:sc.i + 1]
        if c == close:
            sc.i += 1
            return fields
        if c == ",":
            sc.i += 1
            continue
        if not c:
            raise ValueError("unterminated entry")
        nm = re.compile(r"([^\s=,}]+)\s*=").match(sc.s, sc.i)
        if not nm:
            raise ValueError("bad field")
        sc.i = nm.end()
        fields[nm.group(1).lower()] = sc.value(macros)


def cited_keys(tex: str) -> Tuple[List[str], List[str]]:
    """Citation keys used in a .tex source, and the .bib files it names."""
    tex = re.sub(r"(?<!\\)%.*", "", tex)
    keys: List[str] = []
    for m in re.finditer(r"\\[a-zA-Z]*cite[a-zA-Z]*\*?\s*(?:\[[^\]]*\]\s*){0,2}\{([^}]*)\}", tex):
        for k in m.group(1).split(","):
            k = k.strip()
            if k and k not in keys:
                keys.append(k)
    bibs: List[str] = []
    for m in re.finditer(r"\\(?:bibliography|addbibresource)\s*(?:\[[^\]]*\])?\{([^}]*)\}", tex):
        for b in m.group(1).split(","):
            b = b.strip()
            if b:
                bibs.append(b if b.endswith(".bib") else b + ".bib")
    return keys, bibs


def bibitems(tex: str) -> Optional[List[Tuple[str, str, int]]]:
    """Entries of a thebibliography environment: (key, text, line)."""
    m = re.search(r"\\begin\{thebibliography\}(.*?)\\end\{thebibliography\}", tex, re.S)
    if not m:
        return None
    body_start = m.start(1)
    out = []
    items = list(re.finditer(r"\\bibitem\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}", m.group(1)))
    for i, it in enumerate(items):
        end = items[i + 1].start() if i + 1 < len(items) else len(m.group(1))
        body = m.group(1)[it.end():end]
        body = re.sub(r"\\newblock", " ", body)
        line = tex.count("\n", 0, body_start + it.start()) + 1
        out.append((it.group(1).strip(), body.strip(), line))
    return out
