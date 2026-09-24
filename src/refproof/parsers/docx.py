"""Word .docx files.

Structured data wins when present: citations inserted by Zotero or Mendeley (CSL-JSON in
field codes), EndNote (XML in field codes) or Word's own References tab (customXml).
Otherwise the typed reference list after a "References" heading is read as free text.
"""
from __future__ import annotations

import base64
import io
import json
import re
import xml.etree.ElementTree as ET
import zipfile
from typing import Dict, List, Optional, Tuple

from ..model import Reference
from ..text import clean, norm, split_person
from . import plaintext
from .common import arxiv_from, doi_from, year_from

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
B = "{http://schemas.openxmlformats.org/officeDocument/2006/bibliography}"

CSL_KIND = {"article-journal": "article", "article": "article", "paper-conference": "article",
            "article-magazine": "article", "article-newspaper": "article", "review": "article",
            "book": "book", "chapter": "chapter", "thesis": "thesis", "report": "report",
            "webpage": "web", "post-weblog": "web", "post": "web", "software": "software",
            "dataset": "dataset", "patent": "patent", "manuscript": "misc", "standard": "report"}
ENDNOTE_KIND = {"journal article": "article", "conference proceedings": "article",
                "conference paper": "article", "book": "book", "book section": "chapter",
                "thesis": "thesis", "report": "report", "web page": "web",
                "electronic article": "article", "generic": "misc"}
WORD_KIND = {"JournalArticle": "article", "ConferenceProceedings": "article", "Book": "book",
             "BookSection": "chapter", "Report": "report", "InternetSite": "web",
             "DocumentFromInternetSite": "web", "Patent": "patent", "ElectronicSource": "web"}

_REF_HEADING = re.compile(
    r"^\s*(?:[\dIVX]+\.?\s*)?(references|bibliography|works cited|literature cited|"
    r"reference list|references and notes|cited literature|参考文献|參考文獻|参 考 文 献)"
    r"\s*[:：]?\s*$", re.I)
_STOP = re.compile(r"^\s*(?:[\dA-Z]+\.?\s*)?(appendix|appendices|supplementary|"
                   r"acknowledg|author contributions|declaration|附录|致谢|作者简介)", re.I)


class DocxResult:
    def __init__(self, refs: List[Reference], origin: str):
        self.refs = refs
        self.origin = origin      # e.g. "Zotero citations", "reference list"


def parse(data: bytes, path: str = "") -> DocxResult:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise ValueError(f"{path or 'input'} is not a .docx file") from e
    names = set(z.namelist())
    if "word/document.xml" not in names:
        raise ValueError(f"{path or 'input'} is not a Word document")

    fields: List[Tuple[str, Optional[str]]] = []
    for part in ("word/document.xml", "word/footnotes.xml", "word/endnotes.xml"):
        if part in names:
            fields += _fields(ET.fromstring(z.read(part)))
    managed: List[Reference] = []
    origins = []
    for instr, blob in fields:
        got, origin = _from_field(instr, blob, path)
        if got:
            managed += got
            origins.append(origin)
    for name in sorted(n for n in names if re.match(r"customXml/item\d+\.xml$", n)):
        got = _word_sources(z.read(name), path)
        if got:
            managed += got
            origins.append("Word citations")
    if managed:
        refs = _dedupe(managed)
        origin = " + ".join(dict.fromkeys(origins))
        return DocxResult(refs, origin)

    styles = _heading_styles(z.read("word/styles.xml")) if "word/styles.xml" in names else set()
    text = _reference_section(ET.fromstring(z.read("word/document.xml")), styles)
    if text is None:
        return DocxResult([], "no reference list found")
    return DocxResult(plaintext.parse(text, path), "reference list")


def _fields(root: ET.Element) -> List[Tuple[str, Optional[str]]]:
    """(instruction text, base64 field data) for every field, in document order."""
    out: List[Tuple[str, Optional[str]]] = []
    stack: List[list] = []
    for el in root.iter():
        if el.tag == W + "fldChar":
            kind = el.get(W + "fldCharType")
            if kind == "begin":
                data = el.find(W + "fldData")
                stack.append([[], data.text if data is not None else None, False])
            elif kind == "separate" and stack:
                stack[-1][2] = True
            elif kind == "end" and stack:
                parts, data, _ = stack.pop()
                out.append(("".join(parts), data))
        elif el.tag == W + "instrText" and stack and not stack[-1][2]:
            stack[-1][0].append(el.text or "")
        elif el.tag == W + "fldSimple":
            out.append((el.get(W + "instr") or "", None))
    return out


def _from_field(instr: str, blob: Optional[str], path: str) -> Tuple[List[Reference], str]:
    s = instr.strip()
    if re.match(r"ADDIN\s+(ZOTERO_ITEM\s+)?CSL_CITATION", s):
        origin = "Zotero citations" if "ZOTERO" in s else "Mendeley citations"
        try:
            obj = json.loads(s[s.index("{"): s.rindex("}") + 1])
        except (ValueError, json.JSONDecodeError):
            return [], origin
        items = [ci.get("itemData") or {} for ci in obj.get("citationItems", [])]
        return [_csl(it, path) for it in items if it.get("title")], origin
    if s.startswith("ADDIN EN.CITE.DATA") and blob:
        xml = _decode(blob)
        return (_endnote(xml, path) if xml else []), "EndNote citations"
    if s.startswith("ADDIN EN.CITE") and "<EndNote" in s:
        return _endnote(s[s.index("<EndNote"):], path), "EndNote citations"
    return [], ""


def _decode(blob: str) -> str:
    try:
        raw = base64.b64decode(re.sub(r"\s+", "", blob))
    except ValueError:
        return ""
    for enc in ("utf-8", "utf-16-le"):
        try:
            txt = raw.decode(enc)
        except UnicodeDecodeError:
            continue
        if "<EndNote" in txt:
            return txt[txt.index("<EndNote"):]
    return ""


def _csl(it: dict, path: str) -> Reference:
    authors = [a.get("family") or a.get("literal") or "" for a in it.get("author") or []]
    issued = it.get("issued") or {}
    parts = issued.get("date-parts") or [[None]]
    year = parts[0][0] if parts and parts[0] and parts[0][0] else None
    try:
        year = int(year) if year else year_from(issued.get("raw") or issued.get("literal"))
    except (TypeError, ValueError):
        year = None
    title = clean(it.get("title", ""))
    venue = clean(it.get("container-title") or it.get("publisher") or "")
    ids = " ".join(str(it.get(k, "")) for k in
                   ("URL", "number", "note", "container-title", "archive_location"))
    return Reference(
        key=_label(authors, year), raw=_raw(authors, year, title, venue), title=title,
        authors=authors, year=year, doi=doi_from(it.get("DOI", "")) or doi_from(it.get("URL", "")),
        arxiv=arxiv_from(ids), venue=venue, kind=CSL_KIND.get(it.get("type", ""), "misc"),
        source=path)


def _endnote(xml: str, path: str) -> List[Reference]:
    xml = xml[: xml.rindex("</EndNote>") + len("</EndNote>")] if "</EndNote>" in xml else xml
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return []

    def txt(el: Optional[ET.Element]) -> str:
        return clean("".join(el.itertext())) if el is not None else ""

    out = []
    for rec in root.iter("record"):
        authors = [split_person(txt(a)) for a in rec.findall("contributors/authors/author")]
        title = txt(rec.find("titles/title"))
        venue = txt(rec.find("titles/secondary-title")) or txt(rec.find("periodical/full-title"))
        year = year_from(txt(rec.find("dates/year")))
        ref_type = rec.find("ref-type")
        kind = ENDNOTE_KIND.get((ref_type.get("name") or "").lower(), "misc") \
            if ref_type is not None else ""
        ids = txt(rec.find("electronic-resource-num")) + " " + txt(rec.find("urls"))
        if title:
            out.append(Reference(key=_label(authors, year),
                                 raw=_raw(authors, year, title, venue), title=title,
                                 authors=authors, year=year, doi=doi_from(ids),
                                 arxiv=arxiv_from(ids), venue=venue, kind=kind, source=path))
    return out


def _word_sources(xml: bytes, path: str) -> List[Reference]:
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return []
    if root.tag != B + "Sources":
        return []

    def g(src: ET.Element, name: str) -> str:
        el = src.find(B + name)
        return clean(el.text) if el is not None and el.text else ""

    out = []
    for src in root.findall(B + "Source"):
        authors = [clean(p.findtext(B + "Last") or "") for p in
                   src.iter(B + "Person")] or [g(src, "Corporate")]
        authors = [a for a in authors if a]
        title = g(src, "Title")
        year = year_from(g(src, "Year"))
        venue = g(src, "JournalName") or g(src, "ConferenceName") or g(src, "BookTitle") \
            or g(src, "Publisher")
        ids = g(src, "DOI") + " " + g(src, "URL")
        if title:
            out.append(Reference(key=g(src, "Tag") or _label(authors, year),
                                 raw=_raw(authors, year, title, venue), title=title,
                                 authors=authors, year=year, doi=doi_from(ids),
                                 arxiv=arxiv_from(ids), venue=venue,
                                 kind=WORD_KIND.get(g(src, "SourceType"), "misc"),
                                 source=path))
    return out


def _label(authors: List[str], year: Optional[int]) -> str:
    who = authors[0] if authors else "Anon."
    if len(authors) > 2:
        who += " et al."
    elif len(authors) == 2:
        who += f" & {authors[1]}"
    return f"{who} {year or 'n.d.'}"


def _raw(authors: List[str], year: Optional[int], title: str, venue: str) -> str:
    a = ", ".join(authors[:3]) + (" et al." if len(authors) > 3 else "")
    return f"{a} ({year or 'n.d.'}). {title}. {venue}".strip(" .") + "."


def _dedupe(refs: List[Reference]) -> List[Reference]:
    seen: Dict[str, Reference] = {}
    for r in refs:
        k = r.doi.lower() or norm(r.title)[:120]
        if k and k not in seen:
            seen[k] = r
    return list(seen.values())


def _heading_styles(xml: bytes) -> set:
    root = ET.fromstring(xml)
    out = set()
    for st in root.findall(W + "style"):
        name = (st.find(W + "name").get(W + "val") if st.find(W + "name") is not None else "")
        if re.match(r"(heading|title|标题|berschrift|titre)", name or "", re.I):
            out.add(st.get(W + "styleId"))
    return out


def _paragraph_text(p: ET.Element) -> str:
    bits = []
    for el in p.iter():
        if el.tag == W + "t":
            bits.append(el.text or "")
        elif el.tag in (W + "tab",):
            bits.append(" ")
        elif el.tag in (W + "br", W + "cr"):
            bits.append("\n")
        elif el.tag == W + "noBreakHyphen":
            bits.append("-")
    return "".join(bits)


def _reference_section(root: ET.Element, heading_styles: set) -> Optional[str]:
    body = root.find(W + "body")
    if body is None:
        return None
    paras = []
    for p in body.iter(W + "p"):
        ps = p.find(f"{W}pPr/{W}pStyle")
        style = ps.get(W + "val") if ps is not None else ""
        is_heading = style in heading_styles or bool(re.match(r"(heading|title)", style or "",
                                                              re.I))
        paras.append((_paragraph_text(p), is_heading))
    start = None
    for i, (t, _) in enumerate(paras):
        if _REF_HEADING.match(t):
            start = i + 1          # the last such heading wins (skips tables of contents)
    if start is None:
        return None
    lines = []
    for t, is_heading in paras[start:]:
        if is_heading and t.strip() or _STOP.match(t):
            break
        if t.strip():
            lines.append(t.strip())
    return "\n\n".join(lines) if lines else None
