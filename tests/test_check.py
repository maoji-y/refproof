"""Checker verdicts against canned API responses (no network)."""
import asyncio
from urllib.parse import parse_qs, unquote, urlparse

import pytest

from refproof.check import Checker, Options
from refproof.model import Reference, Status
from refproof.transport import Response, Transport


def cr(doi, title, authors, year, **extra):
    m = {"DOI": doi, "title": [title], "author": [{"family": a} for a in authors],
         "issued": {"date-parts": [[year]]}, "type": "journal-article",
         "container-title": ["Journal"]}
    m.update(extra)
    return m


WORKS = {
    "10.1/good": cr("10.1/good", "A new analytical model for wind-turbine wakes",
                    ["Bastankhah", "Porté-Agel"], 2014),
    "10.1/wrong": cr("10.1/wrong", "Unexpected role for vitamin B2", ["Clarke"], 2015),
    "10.1/retracted": cr("10.1/retracted", "RETRACTED: Ileal-lymphoid-nodular hyperplasia",
                         ["Wakefield"], 1998,
                         **{"updated-by": [{"type": "retraction", "DOI": "10.1/notice"}]}),
}
SEARCH = {
    "deep learning": [cr("10.1/right", "Deep learning", ["LeCun", "Bengio"], 2015)],
    "experimental and theoretical study of wind turbine wakes in yawed conditions": [
        cr("10.1/yaw", "Experimental and theoretical study of wind turbine wakes in yawed "
                       "conditions", ["Bastankhah", "Porté-Agel"], 2016)],
    "attention is all you need": [
        cr("10.1/other", "Attention is all you need", ["Akpan"], 2024)],
}


class FakeTransport(Transport):
    def __init__(self, openalex_status=200):
        super().__init__()
        self.openalex_status = openalex_status
        self.calls = []

    async def _fetch(self, url, headers):
        self.calls.append(url)
        u = urlparse(url)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.netloc == "api.crossref.org" and u.path.startswith("/works/"):
            doi = unquote(u.path[len("/works/"):])
            return Response(200, {"message": WORKS[doi]}) if doi in WORKS else Response(404)
        if u.netloc == "api.crossref.org":
            text = (q.get("query.title") or q.get("query.bibliographic") or "").lower()
            items = next((v for k, v in SEARCH.items() if k in text), [])
            return Response(200, {"message": {"items": items}})
        if u.netloc == "doi.org" and u.path.startswith("/api/handles/"):
            return Response(404, {"responseCode": 100})
        if u.netloc == "api.datacite.org":
            if "attention is all you need" in q.get("query", ""):
                return Response(200, {"data": [{"attributes": {
                    "titles": [{"title": "Attention Is All You Need"}],
                    "creators": [{"familyName": "Vaswani"}], "publicationYear": 2017,
                    "doi": "10.48550/arxiv.1706.03762"}}]})
            return Response(200, {"data": []})
        if u.netloc == "api.openalex.org":
            if self.openalex_status != 200:
                return Response(self.openalex_status, {}, {"retry-after": "500"})
            return Response(200, {"results": []})
        return Response(404)


def run(ref, **kw):
    t = FakeTransport(**kw)
    return asyncio.run(Checker(t, Options(find_published=False)).check(ref)), t


def ref(**kw):
    base = dict(key="k", raw="", structured=True, kind="article")
    base.update(kw)
    return Reference(**base)


def test_verified_by_doi():
    f, _ = run(ref(title="A new analytical model for wind-turbine wakes",
                   authors=["Bastankhah"], year=2014, doi="10.1/good"))
    assert f.status == Status.VERIFIED


def test_wrong_doi_points_to_the_right_one():
    f, _ = run(ref(title="Deep learning", authors=["LeCun"], year=2015, doi="10.1/wrong"))
    assert f.status == Status.WRONG_DOI
    assert "vitamin B2" in f.notes[0]
    assert f.record.doi == "10.1/right"


def test_unregistered_doi():
    f, _ = run(ref(title="Some title about nothing in particular", authors=["X"], year=2020,
                   doi="10.1/bad"))
    assert f.status == Status.BAD_DOI


def test_retracted():
    f, _ = run(ref(title="Ileal-lymphoid-nodular hyperplasia", authors=["Wakefield"],
                   year=1998, doi="10.1/retracted"))
    assert f.status == Status.RETRACTED
    assert "10.1/notice" in f.notes[0]


def test_year_mismatch_found_by_title():
    f, _ = run(ref(title="Experimental and theoretical study of wind turbine wakes in yawed "
                         "conditions", authors=["Bastankhah"], year=2019))
    assert f.status == Status.MISMATCH
    assert any("2016" in n for n in f.notes)


def test_reused_title_prefers_the_right_authors():
    # Crossref only knows a different paper with the same famous title; arXiv has the real one.
    f, _ = run(ref(title="Attention is all you need", authors=["Vaswani"], year=2017,
                   venue="NeurIPS"))
    assert f.status == Status.VERIFIED
    assert f.record.authors == ["Vaswani"]


def test_wrong_first_author():
    f, _ = run(ref(title="Attention is all you need", authors=["Hinton", "Vaswani"], year=2017))
    assert f.status == Status.MISMATCH
    assert "Hinton" in f.notes[0]


def test_invented_article_is_not_found_but_book_is_only_unverified():
    title = "Graph transformer surrogates for yaw-steered floating wind farm wakes"
    f, _ = run(ref(title=title, authors=["Zhang"], year=2022))
    assert f.status == Status.NOT_FOUND
    f, _ = run(ref(title=title, authors=["Zhang"], year=2022, kind="book"))
    assert f.status == Status.UNVERIFIED


@pytest.mark.parametrize("venue,expected", [
    ("Advances in Neural Information Processing Systems", Status.UNVERIFIED),
    ("Journal of Fluid Mechanics", Status.NOT_FOUND),
])
def test_openalex_outage_only_softens_venues_crossref_cannot_see(venue, expected):
    f, t = run(ref(title="Contrastive diffusion priors for few-shot radiance fields",
                   authors=["Chen"], year=2021, venue=venue), openalex_status=429)
    assert f.status == expected
    assert any("openalex" in c for c in t.calls)


def test_skips_entries_without_anything_to_check():
    f, t = run(ref(title="", raw="", kind="misc"))
    assert f.status == Status.SKIPPED and not t.calls
    f, t = run(ref(title="Project homepage", kind="web"))
    assert f.status == Status.SKIPPED and not t.calls
