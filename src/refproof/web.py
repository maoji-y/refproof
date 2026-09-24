"""Entry point for the browser app, which runs this package inside Pyodide.

The page writes the user's files into the in-browser file system under WORK, then calls
`run`. Progress goes back to the page through `emit(kind, json)`.
"""
from __future__ import annotations

import json
import posixpath
from typing import Any, Callable, Optional

from . import report
from .check import Checker, Options
from .parsers import load
from .transport import Response, Transport, TransportError

WORK = "/home/pyodide/work"


class BrowserTransport(Transport):
    """HTTP through the browser's fetch(); the browser sets its own User-Agent."""

    async def _fetch(self, url, headers):
        from pyodide.http import pyfetch  # only importable inside Pyodide

        try:
            r = await pyfetch(url, headers=headers)
        except Exception as e:  # network failure or a CORS refusal
            raise TransportError(str(e)) from e
        data: Any = None
        try:
            data = await r.json()
        except Exception:
            data = None
        return Response(r.status, data, {k.lower(): v for k, v in dict(r.headers).items()})


def _read(rel: str) -> Optional[bytes]:
    path = posixpath.join(WORK, rel)
    try:
        with open(path, "rb") as fh:
            return fh.read()
    except OSError:
        return None


async def run(names_json: str, options_json: str, emit: Callable[[str, str], None]) -> str:
    names = json.loads(names_json)
    opts = json.loads(options_json or "{}")
    refs, headers, warnings = [], [], []
    for name in names:
        data = _read(name)
        if data is None:
            continue
        try:
            loaded = load(name, data, "auto", _read)
        except ValueError as e:
            warnings.append(str(e))
            continue
        refs += loaded.refs
        warnings += loaded.warnings
        headers.append(f"{name}: {len(loaded.refs)} {loaded.origin}")
    header = "; ".join(headers) or "no input"
    emit("loaded", json.dumps({"header": header, "warnings": warnings,
                               "refs": [r.to_dict() for r in refs]}, ensure_ascii=False))
    checker = Checker(BrowserTransport(), Options(
        mailto=opts.get("mailto", ""), openalex_key=opts.get("openalex_key", "")))

    def on_result(i, f):
        emit("result", json.dumps({"index": i, "finding": f.to_dict()}, ensure_ascii=False))

    findings = await checker.check_all(refs, on_result)
    return json.dumps({"markdown": report.markdown(findings, header),
                       "json": report.as_json(findings, header)}, ensure_ascii=False)
