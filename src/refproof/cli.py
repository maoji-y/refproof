"""Command-line interface: `refproof paper.bib`."""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path
from typing import List, Optional

from . import __version__, report
from .check import Checker, Options
from .model import Finding, Reference
from .parsers import FORMATS, load
from .transport import UrllibTransport, default_cache_dir

EPILOG = """\
examples:
  refproof paper.bib                 check a BibTeX file
  refproof manuscript.docx           check a Word file (Zotero/Mendeley/EndNote or typed list)
  refproof main.tex                  check only the entries cited in main.tex
  pbpaste | refproof -               check a reference list pasted from a PDF

exit status: 0 when nothing reaches --fail-on, 1 when something does, 2 on usage errors.
"""


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="refproof", epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Catch fake, wrong and retracted references: every entry is looked up in "
                    "Crossref, doi.org and OpenAlex and compared with what you cited.")
    p.add_argument("files", nargs="+", help="input files, or - for standard input")
    p.add_argument("-f", "--format", choices=["text", "markdown", "json", "github"],
                   default="text", help="output format (default: text)")
    p.add_argument("-o", "--output", help="write the report to this file instead of stdout")
    p.add_argument("-a", "--all", action="store_true", help="also list verified references")
    p.add_argument("--input-format", choices=FORMATS, default="auto",
                   help="how to read the inputs (default: from the file name and contents)")
    p.add_argument("--fail-on", choices=["error", "warning", "never"], default="error",
                   help="exit with status 1 on problems of this level or worse (default: error)")
    p.add_argument("--mailto", default=os.environ.get("REFPROOF_MAILTO", ""),
                   help="your e-mail, sent to Crossref and OpenAlex for faster, polite access "
                        "(env: REFPROOF_MAILTO)")
    p.add_argument("--openalex-key", default=os.environ.get("OPENALEX_API_KEY", ""),
                   help="OpenAlex API key for large bibliographies (env: OPENALEX_API_KEY)")
    p.add_argument("--no-openalex", action="store_true",
                   help="search Crossref only (faster, but misses many CS conference papers)")
    p.add_argument("--no-cache", action="store_true", help="do not read or write the cache")
    p.add_argument("--no-color", action="store_true", help="plain output without colors")
    p.add_argument("-V", "--version", action="version", version=f"refproof {__version__}")
    return p


def _read_inputs(args) -> tuple:
    refs: List[Reference] = []
    headers, warnings = [], []
    for name in args.files:
        if name == "-":
            data, label = sys.stdin.buffer.read(), "stdin"
        else:
            path = Path(name)
            if not path.exists():
                raise SystemExit(f"refproof: {name}: no such file")
            data, label = path.read_bytes(), name.replace("\\", "/")

        def read(rel: str) -> Optional[bytes]:
            q = Path(rel)
            return q.read_bytes() if q.exists() else None

        try:
            loaded = load(label, data, args.input_format, read)
        except ValueError as e:
            raise SystemExit(f"refproof: {e}")
        refs += loaded.refs
        warnings += loaded.warnings
        headers.append(f"{label}: {len(loaded.refs)} {loaded.origin}")
    return refs, "; ".join(headers), warnings


class _Progress:
    def __init__(self, total: int, enabled: bool):
        self.total, self.done, self.enabled = total, 0, enabled

    def __call__(self, i: int, f: Finding) -> None:
        self.done += 1
        if self.enabled:
            sys.stderr.write(f"\r  checking {self.done}/{self.total} …")
            sys.stderr.flush()

    def clear(self) -> None:
        if self.enabled:
            sys.stderr.write("\r" + " " * 40 + "\r")
            sys.stderr.flush()


def main(argv: Optional[List[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    refs, header, warnings = _read_inputs(args)
    for w in warnings:
        print(f"refproof: warning: {w}", file=sys.stderr)

    transport = UrllibTransport(args.mailto, None if args.no_cache else default_cache_dir())
    checker = Checker(transport, Options(mailto=args.mailto, openalex_key=args.openalex_key,
                                         use_openalex=not args.no_openalex))
    progress = _Progress(len(refs), sys.stderr.isatty() and args.format != "github")
    findings = asyncio.run(checker.check_all(refs, progress))
    progress.clear()

    tty = args.output is None and sys.stdout.isatty()
    color = tty and not args.no_color and "NO_COLOR" not in os.environ
    if color and os.name == "nt":
        os.system("")  # turn on ANSI escape handling in the Windows console
    if args.format == "text":
        out = report.text(findings, header, color=color, show_all=args.all)
    elif args.format == "markdown":
        out = report.markdown(findings, header)
    elif args.format == "json":
        out = report.as_json(findings, header)
    else:
        out = report.github(findings) + report.text(findings, header, color=False,
                                                    show_all=args.all)
        summary = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary:
            with open(summary, "a", encoding="utf-8") as fh:
                fh.write(report.markdown(findings, header))
    if args.output:
        Path(args.output).write_text(out, encoding="utf-8")
    else:
        sys.stdout.write(out)

    worst = {"error": 2, "warning": 1}
    level = max((worst.get(f.level, 0) for f in findings), default=0)
    threshold = {"error": 2, "warning": 1, "never": 99}[args.fail_on]
    return 1 if level >= threshold else 0


def run() -> None:
    sys.exit(main())


if __name__ == "__main__":
    run()
