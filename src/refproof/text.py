"""Text cleaning and fuzzy comparison of titles and citation strings."""
from __future__ import annotations

import difflib
import html
import re
import unicodedata
from typing import List, Optional, Sequence

# LaTeX accent commands -> Unicode combining marks.
_ACCENT_SYM = {'"': "\u0308", "'": "\u0301", "^": "\u0302", "`": "\u0300", "~": "\u0303",
               "=": "\u0304", ".": "\u0307"}
_ACCENT_LET = {"u": "\u0306", "v": "\u030c", "H": "\u030b", "c": "\u0327", "k": "\u0328",
               "r": "\u030a", "d": "\u0323"}
_LETTERS = {"ss": "ß", "o": "ø", "O": "Ø", "ae": "æ", "AE": "Æ", "oe": "œ", "OE": "Œ",
            "l": "ł", "L": "Ł", "aa": "å", "AA": "Å", "i": "ı", "j": "ȷ"}

_RE_ACC_SYM = re.compile(r"""\\(["'^`~=.])\s*(?:\{\s*(\\?[a-zA-Z])\s*\}|(\\?[a-zA-Z]))""")
_RE_ACC_LET = re.compile(r"\\([uvHckrd])(?:\s*\{\s*(\\?[a-zA-Z])\s*\}|\s+([a-zA-Z]))")
_RE_LETTER = re.compile(r"\\(ss|ae|AE|oe|OE|aa|AA|o|O|l|L|i|j)(?![a-zA-Z])")
_RE_ESCAPED = re.compile(r"\\([&%$#_{}])")
_RE_CMD = re.compile(r"\\[a-zA-Z]+\*?")
_RE_TAG = re.compile(r"</?[a-zA-Z][^>]*>")
_RE_WS = re.compile(r"\s+")

# Prefixes publishers put on the titles of retracted or withdrawn papers.
RETRACTED_PREFIX = re.compile(
    r"^\s*(retracted( article)?|withdrawn( article)?)\s*[:.\-–—]\s*", re.I)
RETRACTION_NOTICE = re.compile(
    r"^\s*(retraction|retraction note|retraction notice|notice of retraction|withdrawal)"
    r"(\s+(to|of|for))?\s*[:.\-–—“\"']", re.I)

CJK = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")


def _accent(mark: str, letter: str) -> str:
    letter = {"\\i": "i", "\\j": "j"}.get(letter, letter)
    return unicodedata.normalize("NFC", letter + mark)


def clean(s: Optional[str]) -> str:
    """Readable form: LaTeX and HTML markup removed, accents kept, whitespace collapsed."""
    if not s:
        return ""
    s = html.unescape(s)
    s = _RE_TAG.sub("", s)
    s = _RE_ACC_SYM.sub(lambda m: _accent(_ACCENT_SYM[m.group(1)], m.group(2) or m.group(3)), s)
    s = _RE_ACC_LET.sub(lambda m: _accent(_ACCENT_LET[m.group(1)], m.group(2) or m.group(3)), s)
    s = _RE_LETTER.sub(lambda m: _LETTERS[m.group(1)], s)
    s = _RE_ESCAPED.sub(r"\1", s)
    s = _RE_CMD.sub("", s)
    s = s.replace("{", "").replace("}", "").replace("$", "").replace("~", " ")
    s = s.replace("---", "—").replace("--", "–")
    return _RE_WS.sub(" ", s).strip()


def norm(s: Optional[str]) -> str:
    """Comparison form: lowercase ASCII-folded words separated by single spaces."""
    s = clean(s)
    s = s.replace("ß", "ss").replace("æ", "ae").replace("œ", "oe").replace("ø", "o")
    s = s.replace("ł", "l").replace("ı", "i")
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = s.replace("_", "").replace("^", "")
    s = re.sub(r"[^\w\s]", " ", s)
    return " ".join(s.split())


def strip_retracted(title: str) -> str:
    return RETRACTED_PREFIX.sub("", title or "")


def ratio(a: str, b: str) -> float:
    """Similarity of two normalized strings, 0..1."""
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    if sm.real_quick_ratio() < 0.5 or sm.quick_ratio() < 0.5:
        return sm.quick_ratio() * 0.5
    return sm.ratio()


def _variants(title: str) -> List[str]:
    """The title, and its main part when it has a subtitle long enough to be distinctive."""
    t = norm(title)
    out = [t] if t else []
    m = re.split(r"\s*[:?!]\s+|\s+[–—-]\s+", clean(title), maxsplit=1)
    if len(m) == 2:
        main = norm(m[0])
        if len(main) >= 25 and main != t:
            out.append(main)
    return out


def title_similarity(cited: str, found: str, found_subtitle: str = "") -> float:
    """Best similarity between a cited title and a record's title (with or without subtitle)."""
    found = strip_retracted(found)
    fv = _variants(found)
    if found_subtitle:
        fv.append(norm(f"{found} {found_subtitle}"))
    cv = _variants(cited)
    return max((ratio(c, f) for c in cv for f in fv), default=0.0)


def contained_similarity(title: str, text: str) -> float:
    """How well `title` appears somewhere inside the citation string `text`, 0..1.

    Aligns the title's words to the best-matching window of the text's words
    (approximate substring matching), then scores that window character by character.
    """
    tw = norm(strip_retracted(title)).split()
    xw = norm(text).split()
    if not tw or not xw:
        return 0.0
    n, m = len(tw), len(xw)
    # Sellers' algorithm: free start anywhere in the text, track the window start.
    prev = [0] * (m + 1)
    start_prev = list(range(m + 1))
    for i in range(1, n + 1):
        cur = [i] + [0] * m
        start_cur = [0] * (m + 1)
        for j in range(1, m + 1):
            sub = prev[j - 1] + (tw[i - 1] != xw[j - 1])
            dele = prev[j] + 1
            ins = cur[j - 1] + 1
            best = min(sub, dele, ins)
            cur[j] = best
            if best == sub:
                start_cur[j] = start_prev[j - 1]
            elif best == dele:
                start_cur[j] = start_prev[j]
            else:
                start_cur[j] = start_cur[j - 1]
        prev, start_prev = cur, start_cur
    end = min(range(1, m + 1), key=lambda j: prev[j])
    start = start_prev[end]
    if prev[end] >= n:
        return 0.0
    t = " ".join(tw)
    best = 0.0
    for s in (start - 1, start, start + 1):
        for e in (end - 1, end, end + 1):
            if 0 <= s < e <= m:
                best = max(best, ratio(t, " ".join(xw[s:e])))
    return best


def family(name: str) -> str:
    """Comparable family name: last word of the normalized family name."""
    words = norm(name).split()
    return words[-1] if words else ""


def split_person(name: str) -> str:
    """Family name from 'Family, Given', 'Given Family' or a single token."""
    name = clean(name).strip()
    if not name:
        return ""
    if "," in name:
        return name.split(",", 1)[0].strip()
    parts = name.split()
    if len(parts) == 1:
        return parts[0]
    # 'Bastankhah M' / 'Porté-Agel F' (Vancouver): trailing initials
    if re.fullmatch(r"(?:[A-Z]\.?\s?){1,3}", " ".join(parts[1:])) and not re.fullmatch(
            r"[A-Z]\.?", parts[0]):
        return parts[0]
    return parts[-1]


def has_cjk(s: str) -> bool:
    return bool(CJK.search(s or ""))


_ORG = re.compile(
    r"\b(laborator(y|ies)|universit(y|ies|ät|at)|institut(e|o|ion)?|consortium|cohort|"
    r"group|agency|cent(er|re)|inc|ltd|corporation|company|commission|organi[sz]ation|"
    r"association|council|committee|society|team|collaboration|network|project|department|"
    r"ministry|office|foundation|programme|program)\b", re.I)


def is_org(name: str) -> bool:
    """A corporate author such as 'National Renewable Energy Laboratory (NREL)'."""
    return bool(_ORG.search(name or "")) or len((name or "").split()) >= 5 or "(" in (name or "")


def people(names: Sequence[str]) -> List[str]:
    """Personal authors only; corporate authors are dropped unless nobody else is listed."""
    persons = [n for n in names if n and not is_org(n)]
    return persons or [n for n in names if n]


def first_author_matches(cited_first: str, found: Sequence[str], raw: str = "") -> Optional[bool]:
    """Does the cited first author agree with the record? None when it cannot be judged."""
    found = people(found)
    found_fam = [family(a) for a in found if family(a)]
    if not found_fam:
        return None
    if cited_first:
        if has_cjk(cited_first) != has_cjk(found[0]):
            return None
        mine = family(cited_first)
        if not mine:
            return None
        if mine in found_fam[:2]:
            return True
        # Compound or transliterated names: 'Porte Agel' vs 'Agel', 'van der Hoek' vs 'Hoek'
        mine_words = set(norm(cited_first).split())
        return any(set(norm(f).split()) & mine_words for f in found[:2]) or False
    if raw:
        if has_cjk(raw) and not has_cjk(found[0]):
            return None
        words = set(norm(raw).split())
        return found_fam[0] in words or any(w in words for w in norm(found[0]).split()
                                            if len(w) > 2)
    return None
