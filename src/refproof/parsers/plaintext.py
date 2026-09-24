"""Free-text reference lists: pasted from a PDF, a Word file or a web page."""
from __future__ import annotations

import re
from typing import List, Optional, Tuple

from ..model import Reference
from ..text import clean, split_person
from .common import arxiv_from, doi_from, kind_of_text, year_from

# "[12]", "12.", "12)", "(12)" at the start of a line.
_MARKER = re.compile(r"^\s*(?:\[(\d{1,4})\]|\((\d{1,4})\)|(\d{1,4})[.)])\s+")
_HEADING = re.compile(r"^\s*(references|bibliography|works cited|literature cited|literature|"
                      r"reference list|参考文献|參考文獻|参 考 文 献)\s*:?\s*$", re.I)


def split(text: str) -> List[Tuple[str, str, int]]:
    """Cut a reference list into (label, citation, first line number) triples."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    rows = [(i + 1, ln.rstrip()) for i, ln in enumerate(lines)]
    # Drop a leading "References" heading.
    for k, (_, ln) in enumerate(rows):
        if ln.strip():
            if _HEADING.match(ln):
                rows = rows[k + 1:]
            break
    nonempty = [(n, ln) for n, ln in rows if ln.strip()]
    if not nonempty:
        return []
    marked = [bool(_MARKER.match(ln)) for _, ln in nonempty]
    out: List[Tuple[str, str, int]] = []
    if sum(marked) >= max(2, 0.5 * len(nonempty)) or (len(nonempty) == 1 and marked[0]):
        cur: Optional[List] = None
        for (n, ln), is_new in zip(nonempty, marked):
            if is_new:
                if cur:
                    out.append(tuple(cur))
                m = _MARKER.match(ln)
                label = next(g for g in m.groups() if g)
                cur = [f"[{label}]", ln[m.end():].strip(), n]
            elif cur:
                cur[1] = _join(cur[1], ln.strip())
        if cur:
            out.append(tuple(cur))
        return out
    blank_separated = any(not ln.strip() for _, ln in rows[1:-1])
    # Without numbers or blank lines, a reference starts at a line that opens with an author
    # list - if enough lines do; otherwise every line is its own reference.
    by_author = not blank_separated and \
        sum(bool(_AUTHOR_START.match(ln.strip())) for _, ln in nonempty) >= 0.3 * len(nonempty)
    paragraphs: List[List] = []
    prev_blank = True
    for n, ln in rows:
        s = ln.strip()
        if not s:
            prev_blank = True
            continue
        if not paragraphs or (prev_blank if blank_separated else
                              _starts_new(paragraphs[-1][0], s, by_author)):
            paragraphs.append([s, n])
        else:
            paragraphs[-1][0] = _join(paragraphs[-1][0], s)
        prev_blank = False
    return [(f"#{i + 1}", p, n) for i, (p, n) in enumerate(paragraphs)]


_W = r"[A-ZÀ-Þ][\w'’\-À-ɏ]+"
_AUTHOR_START = re.compile(
    rf"^(?:{_W}(?:[\s\-]{_W})?,\s*(?:[A-Z]\.|{_W})"      # Kingma, D. P. / Smith, John
    rf"|{_W}\s[A-Z]{{1,3}}[,.]"                           # Bastankhah M,
    rf"|(?:[A-Z]\.\s?-?){{1,3}}\s?{_W}"                   # K. He,
    r"|[一-鿿]{2,4}\s*[,，、])")                   # 张三,


def _join(a: str, b: str) -> str:
    if a.endswith("-"):
        return a + b               # keep the hyphen: 'wind-' + 'turbine'
    return f"{a} {b}"


def _starts_new(prev: str, line: str, by_author: bool) -> bool:
    """Without blank lines, decide whether a line starts a new reference or continues one."""
    if prev.endswith(("-", ",", "&", " and")):
        return False
    if line[:1].islower() or re.match(r"^(\d|\(|doi|https?:|pp\.|vol\.|&|and\b)", line, re.I):
        return False
    return bool(_AUTHOR_START.match(line)) if by_author else True


def guess_title(raw: str) -> str:
    """Pull the title out of a formatted citation. Best effort; '' when unsure."""
    s = clean(raw)
    s = re.sub(r"https?://\S+|doi:\s*\S+|\b10\.\d{4,9}/\S+", "", s, flags=re.I).strip()
    # Quoted title (IEEE, MLA): “Title,” or "Title."
    m = re.search(r"[“\"]([^”\"]{12,}?)[,.]?[”\"]", s)
    if m:
        return m.group(1).strip(" ,.")
    # GB/T 7714: Authors. Title[J]. Journal, ...
    m = re.search(r"^(.*?)[.．]\s*(.+?)\s*\[(?:J|C|M|D|R|P|S|N|Z|A|G|EB/OL|DB/OL)(?:/OL)?\]", s)
    if m:
        return m.group(2).strip()
    # APA / Harvard: Authors (2019). Title. Journal ...  or  Authors (2019) Title, ...
    m = re.search(r"\(\s*(?:1[5-9]\d\d|20\d\d)[a-z]?(?:,[^)]*)?\)\s*[.,:]?\s*(.+?)(?:[.?!]\s|$)",
                  s)
    if m and len(m.group(1).split()) >= 3:
        return m.group(1).strip()
    # Vancouver: Bastankhah M, Porté-Agel F. Title. Journal Year;Vol:Pages.
    m = _VANCOUVER.match(s)
    if m and len(m.group(1).split()) >= 3:
        return m.group(1).strip()
    # Anything else: Authors. Title. Journal ...
    sentences = _sentences(s)
    if len(sentences) >= 2 and len(sentences[1].split()) >= 3:
        return sentences[1]
    return ""


_NAME = r"[^\s,.;()]+(?:[ \-][^\s,.;()]+){0,3} [A-Z]{1,3}"
_VANCOUVER = re.compile(rf"^{_NAME}(?:, {_NAME})*(?:,? et al)?\.\s+(.+?)[.?!](?:\s|$)")


def _sentences(s: str) -> List[str]:
    """Split at '. ' except after an initial ('J. Smith'), 'et al.' or an abbreviation."""
    out, start = [], 0
    for m in re.finditer(r"[.?!]\s+", s):
        before = s[start:m.start()].split()
        last = before[-1] if before else ""
        if re.fullmatch(r"[A-Z]|[A-Z]\.-?[A-Z]|al|et|eds?|vol|no|pp", last.rstrip("."), re.I) \
                and not re.fullmatch(r"[a-z]", last):
            continue
        out.append(s[start:m.start()].strip())
        start = m.end()
    out.append(s[start:].strip())
    return [x for x in out if x]


def first_author(raw: str) -> str:
    s = clean(raw).strip()
    m = re.match(r"^([^,.;(]+?)(?:,|\s+(?:[A-Z]\.?\s?){1,3}[,.]|\.|\s+et al|\s*\()", s)
    if not m:
        return ""
    name = m.group(1).strip()
    if len(name.split()) > 4 or not re.search(r"[A-Za-zÀ-ɏ一-鿿]", name):
        return ""
    if re.fullmatch(r"(?:[A-Z]\.\s?)+[A-Z][\w'\-]+", name):     # 'J. Ho' (IEEE)
        return name.split()[-1]
    return split_person(name)


def parse_one(raw: str, key: str = "", path: str = "", line: Optional[int] = None) -> Reference:
    raw = " ".join(raw.split())
    raw = _MARKER.sub("", raw, count=1) if _MARKER.match(raw) else raw
    fa = first_author(raw)
    body = re.sub(r"https?://\S+|\b10\.\d{4,9}/\S+", "", raw)
    return Reference(
        key=key, raw=raw, title=guess_title(raw), authors=[fa] if fa else [],
        year=(year_from(re.search(r"\((1[5-9]\d\d|20\d\d)[a-z]?\)", body).group(1))
              if re.search(r"\((1[5-9]\d\d|20\d\d)[a-z]?\)", body) else year_from(body)),
        doi=doi_from(raw), arxiv=arxiv_from(raw), kind=kind_of_text(raw), source=path, line=line,
        structured=False)


def parse(text: str, path: str = "") -> List[Reference]:
    return [parse_one(raw, key, path, line) for key, raw, line in split(text)]
