"""Turn an input file into a list of References, whatever its format."""
from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass
from typing import Callable, List, Optional

from ..model import Reference
from ..text import clean
from . import bibtex, docx, plaintext, ris

FORMATS = ("auto", "bibtex", "ris", "docx", "tex", "text")


@dataclass
class Loaded:
    refs: List[Reference]
    fmt: str
    origin: str          # human-readable: where the references came from
    warnings: List[str]


def decode(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    for enc in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def detect(name: str, data: bytes) -> str:
    ext = name.lower().rsplit(".", 1)[-1] if "." in name else ""
    by_ext = {"bib": "bibtex", "bibtex": "bibtex", "ris": "ris", "docx": "docx", "tex": "tex",
              "ltx": "tex", "txt": "text", "md": "text"}
    if ext in by_ext and ext not in ("txt", "md"):
        return by_ext[ext]
    if data[:2] == b"PK":
        return "docx"
    head = decode(data[:20000]).lstrip("\ufeff \r\n\t")
    if re.search(r"^\s*@\s*(article|inproceedings|incollection|book|misc|phdthesis|techreport|"
                 r"online|conference|string|comment|preamble)\s*[{(]", head, re.I | re.M):
        return "bibtex"
    if re.match(r"TY  - ", head):
        return "ris"
    if re.search(r"\\(begin\{document\}|bibliography\{|addbibresource\{|begin\{thebibliography\})",
                 head):
        return "tex"
    return "text"


def load(name: str, data: bytes, fmt: str = "auto",
         read_file: Optional[Callable[[str], Optional[bytes]]] = None) -> Loaded:
    """Parse `data` (the bytes of file `name`).

    `read_file(path)` is used by .tex inputs to fetch the .bib files they name,
    with paths relative to the .tex file; it returns None for a missing file.
    """
    if fmt == "auto":
        fmt = detect(name, data)
    if fmt == "bibtex":
        refs = bibtex.parse(decode(data), name)
        return Loaded(refs, fmt, "BibTeX entries", [])
    if fmt == "ris":
        return Loaded(ris.parse(decode(data), name), fmt, "RIS records", [])
    if fmt == "docx":
        res = docx.parse(data, name)
        warn = [] if res.refs else [
            f"{name}: no citation manager data and no 'References' heading found"]
        return Loaded(res.refs, fmt, res.origin, warn)
    if fmt == "tex":
        return _tex(name, decode(data), read_file)
    return Loaded(plaintext.parse(decode(data), name), "text", "reference list", [])


def _tex(name: str, tex: str, read_file) -> Loaded:
    items = bibtex.bibitems(tex)
    if items:
        refs = [plaintext.parse_one(clean(body), key, name, line) for key, body, line in items]
        return Loaded(refs, "tex", "thebibliography", [])
    keys, bibs = bibtex.cited_keys(tex)
    if not bibs:
        return Loaded([], "tex", "no bibliography", [
            f"{name}: no \\bibliography{{...}}, \\addbibresource{{...}} or thebibliography"])
    base = posixpath.dirname(name.replace("\\", "/"))
    pool: List[Reference] = []
    warnings = []
    for b in bibs:
        rel = posixpath.join(base, b) if base else b
        data = read_file(rel) if read_file else None
        if data is None:
            warnings.append(f"{name}: cannot read {rel}")
            continue
        pool += bibtex.parse(decode(data), rel)
    if "*" in keys or not keys:
        return Loaded(pool, "tex", f"all entries of {', '.join(bibs)}", warnings)
    by_key = {r.key: r for r in pool}
    refs = [by_key[k] for k in keys if k in by_key]
    return Loaded(refs, "tex", f"entries cited in {posixpath.basename(name)}", warnings)
