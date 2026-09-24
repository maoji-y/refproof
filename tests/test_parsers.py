import io
import json
import zipfile

from refproof.parsers import detect, load
from refproof.parsers.common import arxiv_from, doi_from
from refproof.parsers.plaintext import guess_title, split

BIB = r"""
@string{jfm = "Journal of Fluid Mechanics"}
% a comment line with an email: name@example.com
@article{bastankhah2014,
  author  = {Bastankhah, Majid and Port{\'e}-Agel, Fernando},
  title   = {A new {analytical} model for wind-turbine wakes},
  journal = {Renewable Energy}, year = 2014,
  doi     = {https://doi.org/10.1016/j.renene.2014.01.002}
}

@inproceedings{he2015,
  author = "He, Kaiming and others",
  title = "Deep Residual Learning",
  journal = jfm # " (not really)",
  booktitle = {arXiv preprint arXiv:1512.03385}, year = {2015}
}
@misc{web, title = {Some page}, howpublished = {\url{https://example.org}}}
"""


def test_bibtex_fields_and_lines():
    refs = load("x.bib", BIB.encode()).refs
    assert [r.key for r in refs] == ["bastankhah2014", "he2015", "web"]
    a, b, c = refs
    assert a.title == "A new analytical model for wind-turbine wakes"
    assert a.authors == ["Bastankhah", "Porté-Agel"]
    assert a.year == 2014 and a.doi == "10.1016/j.renene.2014.01.002"
    assert a.line == 4 and a.kind == "article"
    assert b.authors == ["He"] and b.arxiv == "1512.03385"
    assert b.venue == "Journal of Fluid Mechanics (not really)"
    assert c.kind == "misc"


def test_doi_and_arxiv_extraction():
    assert doi_from("https://doi.org/10.1016/S0140-6736(97)11096-0.") == \
        "10.1016/S0140-6736(97)11096-0"
    assert doi_from("doi:10.1038/nature14539, 2015") == "10.1038/nature14539"
    assert doi_from("see 10.1002/we.2851)") == "10.1002/we.2851"
    assert doi_from("https://doi.org/10.48550/arxiv.1706.03762") == "10.48550/arXiv.1706.03762"
    assert arxiv_from("arXiv preprint arXiv:1706.03762v5") == "1706.03762"
    assert arxiv_from("https://arxiv.org/abs/hep-th/9901001") == "hep-th/9901001"


def test_plaintext_numbered_multiline():
    text = """References
[1] Bastankhah M, Porté-Agel F. A new analytical model for wind-
turbine wakes. Renew Energy 2014;70:116–23.
[2] Vaswani A, et al. Attention is all you need. NeurIPS 2017.
"""
    parts = split(text)
    assert [p[0] for p in parts] == ["[1]", "[2]"]
    assert "wind-turbine wakes" in parts[0][1]
    assert parts[0][1].startswith("Bastankhah M") and parts[0][2] == 2


def test_plaintext_unnumbered_lines_are_joined():
    text = ("Ho, J., Jain, A., & Abbeel, P. (2020). Denoising diffusion probabilistic models.\n"
            "Advances in Neural Information Processing Systems, 33, 6840–6851.\n"
            "Kingma, D. P., & Ba, J. (2015). Adam: A method for stochastic optimization. ICLR.\n")
    parts = split(text)
    assert len(parts) == 2
    assert "6840" in parts[0][1]


def test_guess_title_styles():
    assert guess_title("Bastankhah M, Porté-Agel F. A new analytical model for wind-turbine "
                       "wakes. Renew Energy 2014;70:116–23.") == \
        "A new analytical model for wind-turbine wakes"
    assert guess_title("Ho, J., Jain, A., & Abbeel, P. (2020). Denoising diffusion "
                       "probabilistic models. NeurIPS, 33.") == \
        "Denoising diffusion probabilistic models"
    assert guess_title('K. He, X. Zhang, S. Ren, and J. Sun, "Deep residual learning for image '
                       'recognition," in Proc. CVPR, 2016, pp. 770–778.') == \
        "Deep residual learning for image recognition"
    assert guess_title("张三, 李四. 风电场尾流模型研究[J]. 太阳能学报, 2020, 41(3): 1-8.") == \
        "风电场尾流模型研究"


def _docx(document_xml: str, extra=None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", document_xml)
        for k, v in (extra or {}).items():
            z.writestr(k, v)
    return buf.getvalue()


W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def test_docx_zotero_field_codes():
    item = {"citationItems": [{"itemData": {
        "type": "article-journal", "title": "A new analytical model for wind-turbine wakes",
        "author": [{"family": "Bastankhah", "given": "Majid"}],
        "issued": {"date-parts": [[2014, 6]]}, "DOI": "10.1016/j.renene.2014.01.002",
        "container-title": "Renewable Energy"}}]}
    instr = "ADDIN ZOTERO_ITEM CSL_CITATION " + json.dumps(item)
    half = len(instr) // 2
    doc = (f'<w:document {W}><w:body><w:p>'
           '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
           f'<w:r><w:instrText>{instr[:half]}</w:instrText></w:r>'
           f'<w:r><w:instrText>{instr[half:]}</w:instrText></w:r>'
           '<w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>[1]</w:t></w:r>'
           '<w:r><w:fldChar w:fldCharType="end"/></w:r></w:p></w:body></w:document>')
    loaded = load("paper.docx", _docx(doc))
    assert loaded.origin == "Zotero citations"
    (r,) = loaded.refs
    assert r.doi == "10.1016/j.renene.2014.01.002" and r.year == 2014 and r.kind == "article"


def test_docx_plain_reference_list():
    paras = ["Introduction", "Some text [1].", "References",
             "[1] Bastankhah M, Porté-Agel F. A new analytical model for wind-turbine wakes. "
             "Renew Energy 2014;70:116–23.",
             "[2] Vaswani A, et al. Attention is all you need. NeurIPS 2017.",
             "Appendix A", "Not a reference."]
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paras)
    loaded = load("paper.docx", _docx(f"<w:document {W}><w:body>{body}</w:body></w:document>"))
    assert loaded.origin == "reference list"
    assert [r.key for r in loaded.refs] == ["[1]", "[2]"]
    assert loaded.refs[0].title == "A new analytical model for wind-turbine wakes"


def test_tex_uses_cited_entries_only():
    tex = r"""\documentclass{article}\begin{document}
    See \citep[p.~3]{he2015} and \cite{bastankhah2014}. % \cite{web}
    \bibliography{refs}\end{document}"""
    files = {"paper/refs.bib": BIB.encode()}
    loaded = load("paper/main.tex", tex.encode(), read_file=files.get)
    assert [r.key for r in loaded.refs] == ["he2015", "bastankhah2014"]


def test_detect_formats():
    assert detect("refs.txt", b"@article{x, title={y}}") == "bibtex"
    assert detect("refs", b"TY  - JOUR\nTI  - x\nER  -") == "ris"
    assert detect("refs.txt", b"[1] Smith J. Title. Journal 2020;1:1-2.") == "text"
