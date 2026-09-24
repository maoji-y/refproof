"""Data types shared by the parsers, the metadata sources and the checker."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional


class Status(str, Enum):
    VERIFIED = "verified"
    MISMATCH = "mismatch"        # the work exists, but title/author/year differ from the citation
    RETRACTED = "retracted"
    CONCERN = "concern"          # the publisher issued an expression of concern
    WRONG_DOI = "wrong_doi"      # the DOI is registered, but to a different work
    BAD_DOI = "bad_doi"          # the DOI is not registered at all
    NOT_FOUND = "not_found"      # no matching work in any source: possibly fabricated
    UNVERIFIED = "unverified"    # could not be checked (not indexed, no metadata, lookup failed)
    SKIPPED = "skipped"          # nothing to check

    @property
    def level(self) -> str:
        """'error', 'warning', 'ok' or 'info'."""
        return _LEVEL[self]

    @property
    def label(self) -> str:
        return _LABEL[self]


_LEVEL = {
    Status.VERIFIED: "ok",
    Status.MISMATCH: "warning",
    Status.RETRACTED: "error",
    Status.CONCERN: "warning",
    Status.WRONG_DOI: "error",
    Status.BAD_DOI: "error",
    Status.NOT_FOUND: "error",
    Status.UNVERIFIED: "warning",
    Status.SKIPPED: "info",
}

_LABEL = {
    Status.VERIFIED: "Verified",
    Status.MISMATCH: "Mismatch",
    Status.RETRACTED: "Retracted",
    Status.CONCERN: "Concern",
    Status.WRONG_DOI: "Wrong DOI",
    Status.BAD_DOI: "DOI not found",
    Status.NOT_FOUND: "Not found",
    Status.UNVERIFIED: "Unverified",
    Status.SKIPPED: "Skipped",
}

# Display order, most severe first.
ORDER = [Status.RETRACTED, Status.NOT_FOUND, Status.WRONG_DOI, Status.BAD_DOI,
         Status.CONCERN, Status.MISMATCH, Status.UNVERIFIED, Status.VERIFIED, Status.SKIPPED]


@dataclass
class Reference:
    """One entry of the bibliography being checked, as the author wrote it."""

    key: str                         # BibTeX key, or "[12]" for a numbered list
    raw: str                         # the citation as text; used when fields are missing
    title: str = ""
    authors: List[str] = field(default_factory=list)   # family names, in order
    year: Optional[int] = None
    doi: str = ""
    arxiv: str = ""
    venue: str = ""
    kind: str = ""                   # "article", "book", "thesis", "web", ... or "" if unknown
    source: str = ""                 # file the reference came from
    line: Optional[int] = None       # 1-based line in that file, when known
    structured: bool = True          # False when fields were guessed from free text

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in
                ("key", "raw", "title", "authors", "year", "doi", "arxiv", "venue", "kind",
                 "source", "line", "structured")}


@dataclass
class Record:
    """A work as described by a metadata source (Crossref, doi.org, OpenAlex)."""

    source: str
    title: str
    authors: List[str] = field(default_factory=list)   # family names, in order
    year: Optional[int] = None
    doi: str = ""
    venue: str = ""
    type: str = ""
    subtitle: str = ""
    retraction: str = ""             # "retraction", "withdrawal", "expression of concern", ...
    notice_doi: str = ""             # DOI of the retraction notice, when known
    url: str = ""

    @property
    def link(self) -> str:
        return f"https://doi.org/{self.doi}" if self.doi else self.url

    @property
    def is_preprint(self) -> bool:
        return self.type in ("posted-content", "preprint") or self.doi.lower().startswith(
            ("10.48550/", "10.2139/ssrn", "10.1101/", "10.31219/", "10.20944/", "10.21203/"))

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in
                ("source", "title", "subtitle", "authors", "year", "doi", "venue", "type",
                 "retraction", "notice_doi")} | {"link": self.link}


@dataclass
class Finding:
    """The verdict on one reference."""

    ref: Reference
    status: Status
    record: Optional[Record] = None          # the work the reference was matched to
    notes: List[str] = field(default_factory=list)
    similarity: Optional[float] = None       # title similarity to the matched record

    @property
    def level(self) -> str:
        return self.status.level

    def to_dict(self) -> dict:
        return {
            "status": self.status.value,
            "level": self.level,
            "label": self.status.label,
            "notes": self.notes,
            "similarity": None if self.similarity is None else round(self.similarity, 3),
            "reference": self.ref.to_dict(),
            "match": self.record.to_dict() if self.record else None,
        }
