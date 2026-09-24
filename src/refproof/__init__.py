"""refproof: catch fake, wrong and retracted references in a paper's bibliography."""
from __future__ import annotations

__version__ = "0.1.0"

from typing import List, Optional  # noqa: E402

from .model import Finding, Record, Reference, Status  # noqa: E402

__all__ = ["check_references", "Finding", "Record", "Reference", "Status", "__version__"]


def check_references(refs: List[Reference], mailto: str = "", openalex_key: str = "",
                     cache: bool = True) -> List[Finding]:
    """Check references synchronously from Python code (uses the standard-library client)."""
    import asyncio

    from .check import Checker, Options
    from .transport import UrllibTransport, default_cache_dir

    transport = UrllibTransport(mailto, default_cache_dir() if cache else None)
    checker = Checker(transport, Options(mailto=mailto, openalex_key=openalex_key))
    return asyncio.run(checker.check_all(refs))


def load_file(path: str, fmt: str = "auto") -> List[Reference]:
    """References in a file (.bib, .ris, .docx, .tex or a plain-text list)."""
    from pathlib import Path

    from .parsers import load

    p = Path(path)

    def read(rel: str) -> Optional[bytes]:
        q = Path(rel)
        return q.read_bytes() if q.exists() else None

    return load(str(p), p.read_bytes(), fmt, read).refs
