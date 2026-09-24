"""Decide, for each reference, whether the cited work exists and matches the citation."""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

from .model import Finding, Record, Reference, Status
from .sources import Sources
from .text import (RETRACTION_NOTICE, clean, contained_similarity, family,
                   first_author_matches, has_cjk, norm, people, title_similarity)
from .transport import QuotaExceeded, Transport, TransportError

ACCEPT = 0.90          # title similarity that identifies a work on its own
ACCEPT_SUPPORTED = 0.80  # ... or this much, when first author and year also agree
SAME_WORK = 0.75       # a DOI's record is the cited work despite title differences
SAME_WORK_SUPPORTED = 0.55  # ... or this much, when first author and year also agree

NOT_INDEXED_KINDS = {"web", "software", "patent"}

# Venues whose papers have no Crossref DOI; without OpenAlex, "not found" proves little.
CROSSREF_BLIND_SPOT = re.compile(
    r"neurips|\bnips\b|neural information processing|\bicml\b|\bpmlr\b|machine learning research|"
    r"\biclr\b|learning representations|openreview|\bacl\b|\bemnlp\b|\bnaacl\b|"
    r"computational linguistics|\baistats\b|\buai\b|\bcolt\b|\bcorl\b|\bijcai\b|\baaai\b|"
    r"\bkdd\b|interspeech|\brss\b|robotics: science", re.I)


@dataclass
class Options:
    mailto: str = ""
    openalex_key: str = ""
    use_openalex: bool = True
    find_published: bool = True      # for preprints, look for the published version
    concurrency: int = 4


class Checker:
    def __init__(self, transport: Transport, opts: Optional[Options] = None):
        self.opts = opts or Options()
        self.src = Sources(transport, self.opts.mailto, self.opts.openalex_key)
        self.openalex_off_reason = "" if self.opts.use_openalex else "disabled"

    # ---- public ---------------------------------------------------------------------------

    async def check_all(self, refs: List[Reference],
                        on_result: Optional[Callable[[int, Finding], None]] = None
                        ) -> List[Finding]:
        sem = asyncio.Semaphore(self.opts.concurrency)

        async def one(i: int, ref: Reference) -> Finding:
            async with sem:
                try:
                    f = await self.check(ref)
                except (TransportError, QuotaExceeded) as e:
                    f = Finding(ref, Status.UNVERIFIED, notes=[f"Lookup failed: {e}"])
            if on_result:
                on_result(i, f)
            return f

        return list(await asyncio.gather(*(one(i, r) for i, r in enumerate(refs))))

    async def check(self, ref: Reference) -> Finding:
        doi = ref.doi or (f"10.48550/arXiv.{ref.arxiv}" if ref.arxiv else "")
        if not doi and not self._has_text(ref):
            return Finding(ref, Status.SKIPPED, notes=["No title or identifier to check."])
        if not doi and ref.kind in NOT_INDEXED_KINDS:
            return Finding(ref, Status.SKIPPED,
                           notes=[f"{ref.kind.capitalize()} entries without a DOI are not "
                                  "indexed by scholarly databases."])
        if doi:
            return await self._by_doi(ref, doi)
        found, sim, closest, pool = await self._search(ref)
        if found:
            return await self._finish(ref, found, sim, pool)
        return self._not_found(ref, closest)

    # ---- DOI path -------------------------------------------------------------------------

    async def _by_doi(self, ref: Reference, doi: str) -> Finding:
        rec = await self.src.crossref_doi(doi) or await self.src.doi_org(doi)
        if rec is None:
            registered = await self.src.doi_registered(doi)
            if registered:
                return Finding(ref, Status.UNVERIFIED, notes=[
                    f"DOI {doi} is registered, but its agency provides no metadata to compare."])
            f = Finding(ref, Status.BAD_DOI, notes=[f"DOI {doi} is not registered."])
            if registered is None:
                f.status = Status.UNVERIFIED
                f.notes = [f"DOI {doi} could not be resolved (the DOI server gave no answer)."]
            return await self._suggest(ref, f)
        if not self._has_text(ref):
            f = await self._finish(ref, rec, None, [])
            f.notes.append("The reference has no title, so only the DOI was checked.")
            return f
        sim = self._similarity(ref, rec)
        support = self._support(ref, rec)
        if sim >= SAME_WORK or (sim >= SAME_WORK_SUPPORTED and support):
            return await self._finish(ref, rec, sim, [])
        f = Finding(ref, Status.WRONG_DOI, record=rec, similarity=sim, notes=[
            f"DOI {doi} belongs to a different work: “{rec.title}”"
            f" ({_who(rec)}, {rec.year or 'n.d.'})."])
        return await self._suggest(ref, f)

    async def _suggest(self, ref: Reference, f: Finding) -> Finding:
        """After a DOI failed, look the reference up by its text and point to the real DOI."""
        if not self._has_text(ref):
            return f
        found, sim, _, _ = await self._search(ref)
        if found and found.doi and found.doi.lower() != (ref.doi or "").lower():
            f.record, f.similarity = found, sim
            f.notes.append(f"The cited title matches {found.link} ({found.venue or found.source}"
                           f", {found.year or 'n.d.'}).")
        elif not found:
            f.notes.append("No work with the cited title was found either.")
        return f

    # ---- search path ----------------------------------------------------------------------

    async def _search(self, ref: Reference
                      ) -> Tuple[Optional[Record], float, Optional[Tuple[Record, float]], list]:
        """Best acceptable match, its similarity, the closest miss, and all candidates seen."""
        pool: List[Record] = []
        closest: Optional[Tuple[Record, float]] = None
        closest_score = -1.0
        # A title match whose authors or year disagree: used only if nothing better turns up
        # in the remaining sources (famous titles get reused by other papers).
        fallback: Optional[Tuple[Record, float, float]] = None
        # Structured references know their title: search titles first. Free text only has a
        # guessed title, so the whole-citation search goes first.
        order = ("crossref-title", "crossref-citation") if ref.structured \
            else ("crossref-citation", "crossref-title")
        for backend in order + ("arxiv", "openalex"):
            if backend == "crossref-title":
                if not ref.title:
                    continue
                cands = await self.src.crossref_search(ref.title, field="title")
            elif backend == "crossref-citation":
                cands = await self.src.crossref_search(self._query(ref))
            elif backend == "arxiv":
                if not ref.title:
                    continue
                cands = await self.src.arxiv_search(ref.title)
            else:
                if self.openalex_off_reason:
                    continue
                try:
                    cands = await self.src.openalex_search(self._openalex_query(ref))
                except QuotaExceeded as e:
                    self.openalex_off_reason = str(e)
                    continue
            pool += cands
            strong: Optional[Tuple[Record, float, float]] = None
            for c in cands:
                if RETRACTION_NOTICE.match(c.title):
                    continue          # kept in the pool as evidence, never the cited work
                sim = self._similarity(ref, c)
                first = self._author(ref, c)
                overlap = self._overlap(ref, c)
                year_ok = bool(ref.year and c.year) and not _year_problem(ref.year, c)
                score = sim + 0.1 * (first is True) + 0.05 * overlap + 0.05 * year_ok
                if closest is None or score > closest_score:
                    closest, closest_score = (c, sim), score
                if sim >= ACCEPT_SUPPORTED and first is True and year_ok:
                    if strong is None or score > strong[2]:
                        strong = (c, sim, score)
                    continue
                # Short generic titles ("Deep learning") need the first author to agree.
                short = len(norm(c.title).split()) <= 3
                if sim >= ACCEPT and (first is not False or overlap) \
                        and (not short or first is True):
                    if fallback is None or score > fallback[2]:
                        fallback = (c, sim, score)
            if strong:
                return strong[0], strong[1], None, pool
        if fallback:
            return fallback[0], fallback[1], None, pool
        return None, 0.0, closest, pool

    def _query(self, ref: Reference) -> str:
        if ref.structured and ref.title:
            bits = [ref.title, ref.authors[0] if ref.authors else "", str(ref.year or ""),
                    ref.venue]
            return " ".join(b for b in bits if b)
        return re.sub(r"https?://\S+|\b10\.\d{4,9}/\S+", "", clean(ref.raw))

    @staticmethod
    def _openalex_query(ref: Reference) -> str:
        # OpenAlex search wants words, not a formatted citation: title (+ first author).
        t = ref.title or re.sub(r"https?://\S+|\b10\.\d{4,9}/\S+", "", clean(ref.raw))
        q = norm(t)
        if ref.authors and ref.title:
            q += " " + norm(ref.authors[0])
        return q

    # ---- verdicts -------------------------------------------------------------------------

    async def _finish(self, ref: Reference, rec: Record, sim: Optional[float],
                      pool: List[Record]) -> Finding:
        f = Finding(ref, Status.VERIFIED, record=rec, similarity=sim)
        if sim is not None and sim < ACCEPT:
            f.status = Status.MISMATCH
            f.notes.append(f"Title differs from the record: “{rec.title}”.")
        author_ok = self._author(ref, rec)
        if author_ok is False:
            f.status = Status.MISMATCH
            cited = ref.authors[0] if ref.authors else "?"
            f.notes.append(f"First author differs: cited as {cited}, record says "
                           f"{_who(rec).rstrip('.')}.")
        year_note = _year_problem(ref.year, rec)
        if year_note:
            f.status = Status.MISMATCH
            f.notes.append(year_note)
        notice = _notice_in(pool, rec)
        if rec.retraction in ("retraction", "withdrawal", "removal", "partial retraction") \
                or notice:
            f.status = Status.RETRACTED
            where = rec.notice_doi or (notice.doi if notice else "")
            what = rec.retraction or "retraction"
            f.notes.insert(0, f"This work has a {what} notice"
                              + (f": https://doi.org/{where}" if where else "") + ".")
        elif rec.retraction == "expression of concern":
            f.status = Status.CONCERN if f.status == Status.VERIFIED else f.status
            f.notes.insert(0, "The publisher issued an expression of concern"
                              + (f": https://doi.org/{rec.notice_doi}" if rec.notice_doi else "")
                              + ".")
        if self.opts.find_published and rec.is_preprint and f.status != Status.RETRACTED:
            pub = await self._published_version(rec)
            if pub:
                f.notes.append(f"Cited as a preprint; published version: {pub.venue or 'journal'}"
                               f" ({pub.year or 'n.d.'}) {pub.link}")
        return f

    async def _published_version(self, rec: Record) -> Optional[Record]:
        try:
            cands = await self.src.crossref_search(
                f"{rec.title} {rec.authors[0] if rec.authors else ''}", rows=3,
                types=["journal-article", "proceedings-article"])
        except (TransportError, QuotaExceeded):
            return None
        for c in cands:
            # A later paper with the same title (e.g. a review by the same team) is not the
            # published version, so the year must follow the preprint closely.
            in_window = rec.year and c.year and 0 <= c.year - rec.year <= 3
            if in_window and title_similarity(rec.title, c.title, c.subtitle) >= 0.95 and \
                    first_author_matches(rec.authors[0] if rec.authors else "", c.authors):
                return c
        return None

    def _not_found(self, ref: Reference, closest: Optional[Tuple[Record, float]]) -> Finding:
        searched = "Crossref or arXiv" if self.openalex_off_reason else \
            "Crossref, arXiv or OpenAlex"
        f = Finding(ref, Status.NOT_FOUND, notes=[f"No matching work in {searched}."])
        if has_cjk(ref.raw):
            f.status = Status.UNVERIFIED
            f.notes.append("Chinese, Japanese and Korean literature is only partly indexed.")
        elif ref.kind != "article":
            f.status = Status.UNVERIFIED
            f.notes.append("Books, theses, reports and web pages are often not indexed.")
        elif self.openalex_off_reason and CROSSREF_BLIND_SPOT.search(f"{ref.venue} {ref.raw}"):
            f.status = Status.UNVERIFIED
            f.notes.append(
                "Papers from this venue are not in Crossref, and OpenAlex was "
                + ("turned off." if self.openalex_off_reason == "disabled" else
                   f"unavailable: {self.openalex_off_reason}. An OpenAlex API key avoids this."))
        if closest and closest[1] >= ACCEPT:
            rec, sim = closest
            f.record, f.similarity = rec, sim
            if not rec.authors or not (ref.authors or not ref.structured):
                f.status = Status.UNVERIFIED
                f.notes = [f"The title is too generic to identify the work without authors; "
                           f"a candidate is {rec.link} ({rec.year or 'n.d.'})."]
            else:
                f.notes.append(f"A work with this title exists, but by other authors: "
                               f"{_who(rec)} ({rec.year or 'n.d.'}) {rec.link}")
        elif closest and closest[1] >= 0.45:
            rec, sim = closest
            f.notes.append(f"Closest: “{rec.title}” ({_who(rec)}, {rec.year or 'n.d.'}), "
                           f"title similarity {sim:.2f}.")
            f.record, f.similarity = rec, sim
        return f

    # ---- scoring --------------------------------------------------------------------------

    @staticmethod
    def _has_text(ref: Reference) -> bool:
        return bool(ref.title) or (not ref.structured and len(norm(ref.raw).split()) >= 4)

    @staticmethod
    def _similarity(ref: Reference, rec: Record) -> float:
        titles = [rec.title] + ([f"{rec.title} {rec.subtitle}"] if rec.subtitle else [])
        sims = []
        if ref.title:
            sims.append(title_similarity(ref.title, rec.title, rec.subtitle))
        if not ref.structured:
            sims += [contained_similarity(t, ref.raw) for t in titles]
        return max(sims, default=0.0)

    @staticmethod
    def _author(ref: Reference, rec: Record) -> Optional[bool]:
        if ref.structured:
            return first_author_matches(ref.authors[0] if ref.authors else "", rec.authors)
        return first_author_matches("", rec.authors, ref.raw)

    @staticmethod
    def _overlap(ref: Reference, rec: Record) -> bool:
        """Does any cited author appear among the record's authors?"""
        found = {family(a) for a in rec.authors[:30]} - {""}
        if ref.structured:
            return any(family(a) in found for a in ref.authors)
        words = set(norm(ref.raw).split())
        return bool(found & words)

    def _support(self, ref: Reference, rec: Record) -> bool:
        return self._author(ref, rec) is True and not _year_problem(ref.year, rec) \
            and bool(ref.year and rec.year)


def _who(rec: Record) -> str:
    names = people(rec.authors)
    if not names:
        return "no authors listed"
    return names[0] + (" et al." if len(names) > 2 else
                       f" & {names[1]}" if len(names) == 2 else "")


def _year_problem(year: Optional[int], rec: Record) -> str:
    if not year or not rec.year:
        return ""
    d = year - rec.year
    bad = (d < -1 or d > 3) if rec.is_preprint else abs(d) > 1
    return f"Year differs: cited {year}, record says {rec.year}." if bad else ""


def _notice_in(pool: List[Record], rec: Record) -> Optional[Record]:
    """A retraction notice among the search hits whose title names the matched work."""
    for c in pool:
        if c is rec or not RETRACTION_NOTICE.match(c.title):
            continue
        if contained_similarity(rec.title, c.title) >= 0.9:
            return c
    return None
