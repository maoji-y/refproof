"""Metadata lookups: Crossref, doi.org (any registration agency) and OpenAlex."""
from __future__ import annotations

from typing import List, Optional
from urllib.parse import quote, urlencode

from .model import Record
from .text import RETRACTED_PREFIX, clean, norm, split_person
from .transport import Transport

CROSSREF = "https://api.crossref.org/works"
OPENALEX = "https://api.openalex.org/works"
DATACITE = "https://api.datacite.org/dois"
CROSSREF_SELECT = ("DOI,title,subtitle,author,issued,published,created,container-title,type,"
                   "updated-by")
# Crossref record types that are never the work a reference means.
SKIP_TYPES = {"peer-review", "component", "grant", "journal-issue", "journal", "proceedings",
              "book-series", "report-series", "journal-volume", "book-set", "database"}
RETRACTING = ("retraction", "withdrawal", "removal", "partial retraction")


class Sources:
    def __init__(self, transport: Transport, mailto: str = "", openalex_key: str = ""):
        self.t = transport
        self.mailto = mailto
        self.openalex_key = openalex_key

    def _cr_params(self, **kw) -> str:
        if self.mailto:
            kw["mailto"] = self.mailto
        return urlencode(kw)

    # ---- by DOI ---------------------------------------------------------------------------

    async def crossref_doi(self, doi: str) -> Optional[Record]:
        """The Crossref record for a DOI, or None if Crossref does not know it."""
        url = f"{CROSSREF}/{quote(doi, safe='/')}"
        if self.mailto:
            url += "?" + self._cr_params()
        r = await self.t.get(url)
        if r.status == 200 and isinstance(r.data, dict) and r.data.get("message"):
            return from_crossref(r.data["message"])
        return None

    async def doi_org(self, doi: str) -> Optional[Record]:
        """Metadata from the DOI's own registration agency (DataCite, mEDRA, JaLC, ...)."""
        r = await self.t.get(f"https://doi.org/{quote(doi, safe='/')}",
                             {"Accept": "application/vnd.citationstyles.csl+json"})
        if r.status == 200 and isinstance(r.data, dict) and r.data.get("title"):
            return from_csl(r.data)
        return None

    async def doi_registered(self, doi: str) -> Optional[bool]:
        """Is the DOI registered at all? None if the handle server gives no clear answer."""
        r = await self.t.get(f"https://doi.org/api/handles/{quote(doi, safe='/')}")
        code = r.data.get("responseCode") if isinstance(r.data, dict) else None
        if code == 1:
            return True
        if code in (100, 200) or r.status == 404:
            return False
        return None

    # ---- search ---------------------------------------------------------------------------

    async def crossref_search(self, query: str, rows: int = 5,
                              types: Optional[List[str]] = None,
                              field: str = "bibliographic") -> List[Record]:
        """Crossref search. `field="title"` searches titles only, which finds some papers
        (e.g. ones with hundreds of authors) that a whole-citation search misses."""
        kw = {f"query.{field}": query[:600], "rows": rows, "select": CROSSREF_SELECT}
        if types:
            kw["filter"] = ",".join(f"type:{t}" for t in types)
        r = await self.t.get(f"{CROSSREF}?{self._cr_params(**kw)}")
        if r.status != 200 or not isinstance(r.data, dict):
            return []
        items = (r.data.get("message") or {}).get("items") or []
        return [from_crossref(m) for m in items if m.get("type") not in SKIP_TYPES]

    async def arxiv_search(self, title: str, rows: int = 5) -> List[Record]:
        """arXiv preprints with this exact title (DataCite registers every arXiv DOI)."""
        phrase = norm(title)
        if len(phrase.split()) < 2:
            return []
        kw = {"query": f'titles.title:"{phrase}"', "client-id": "arxiv.content",
              "sort": "relevance", "page[size]": rows,
              "fields[dois]": "titles,creators,publicationYear,doi,types"}
        r = await self.t.get(f"{DATACITE}?{urlencode(kw)}")
        if r.status != 200 or not isinstance(r.data, dict):
            return []
        return [from_datacite(x.get("attributes") or {}) for x in r.data.get("data") or []]

    async def openalex_search(self, query: str, rows: int = 5) -> List[Record]:
        kw = {"search": query[:400], "per_page": rows,
              "select": "id,doi,title,publication_year,authorships,primary_location,type,"
                        "is_retracted"}
        if self.openalex_key:
            kw["api_key"] = self.openalex_key
        elif self.mailto:
            kw["mailto"] = self.mailto
        r = await self.t.get(f"{OPENALEX}?{urlencode(kw)}")
        if r.status != 200 or not isinstance(r.data, dict):
            return []
        return [from_openalex(w) for w in r.data.get("results") or [] if w.get("title")]


# ---- record conversion ------------------------------------------------------------------

def _year(d: Optional[dict]) -> Optional[int]:
    try:
        y = (d or {}).get("date-parts", [[None]])[0][0]
        return int(y) if y else None
    except (IndexError, TypeError, ValueError):
        return None


def from_crossref(m: dict) -> Record:
    title = clean(" ".join(m.get("title") or []))
    rec = Record(
        source="Crossref",
        title=title,
        subtitle=clean(" ".join(m.get("subtitle") or [])),
        authors=[a.get("family") or a.get("name") or "" for a in m.get("author") or []],
        year=_year(m.get("issued")) or _year(m.get("published")) or _year(m.get("created")),
        doi=m.get("DOI", ""),
        venue=clean((m.get("container-title") or [""])[0]),
        type=m.get("type", ""),
    )
    worst = None
    for u in m.get("updated-by") or []:
        kind = (u.get("type") or "").lower().replace("_", " ")
        if kind in RETRACTING:
            worst = (kind, u.get("DOI", ""))
            break
        if kind == "expression of concern" and worst is None:
            worst = (kind, u.get("DOI", ""))
    if worst:
        rec.retraction, rec.notice_doi = worst
    elif RETRACTED_PREFIX.match(title):
        rec.retraction = "retraction"
    return rec


def from_csl(m: dict) -> Record:
    title = m.get("title")
    title = clean(title[0] if isinstance(title, list) and title else title or "")
    venue = m.get("container-title") or m.get("publisher") or ""
    venue = clean(venue[0] if isinstance(venue, list) and venue else venue)
    return Record(
        source="doi.org",
        title=title,
        authors=[a.get("family") or a.get("literal") or "" for a in m.get("author") or []],
        year=_year(m.get("issued")) or _year(m.get("published")),
        doi=m.get("DOI", ""),
        venue=venue,
        type=m.get("type", ""),
        retraction="retraction" if RETRACTED_PREFIX.match(title) else "",
    )


def from_datacite(a: dict) -> Record:
    titles = a.get("titles") or [{}]
    return Record(
        source="arXiv",
        title=clean(titles[0].get("title") or ""),
        authors=[c.get("familyName") or split_person(c.get("name") or "")
                 for c in a.get("creators") or []],
        year=a.get("publicationYear"),
        doi=a.get("doi") or "",
        venue="arXiv",
        type="preprint",
    )


def from_openalex(w: dict) -> Record:
    loc = w.get("primary_location") or {}
    src = loc.get("source") or {}
    doi = (w.get("doi") or "").replace("https://doi.org/", "")
    return Record(
        source="OpenAlex",
        title=clean(w.get("title") or ""),
        authors=[split_person((a.get("author") or {}).get("display_name") or "")
                 for a in w.get("authorships") or []],
        year=w.get("publication_year"),
        doi=doi,
        venue=clean(src.get("display_name") or ""),
        type=w.get("type") or "",
        retraction="retraction" if w.get("is_retracted") else "",
        url=w.get("id") or "",
    )
