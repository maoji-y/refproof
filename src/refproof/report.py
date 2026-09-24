"""Render findings as terminal text, Markdown, JSON or GitHub Actions annotations."""
from __future__ import annotations

import json
from collections import Counter
from typing import Dict, List

from . import __version__
from .model import ORDER, Finding, Status

ICON = {"error": "✖", "warning": "⚠", "ok": "✔", "info": "·"}
EMOJI = {"error": "❌", "warning": "⚠️", "ok": "✅", "info": "➖"}
COLOR = {"error": "\033[31m", "warning": "\033[33m", "ok": "\033[32m", "info": "\033[2m"}
BOLD, DIM, RESET = "\033[1m", "\033[2m", "\033[0m"


def counts(findings: List[Finding]) -> Dict[Status, int]:
    c = Counter(f.status for f in findings)
    return {s: c[s] for s in ORDER if c[s]}


def summary_line(findings: List[Finding]) -> str:
    parts = [f"{n} {s.label}" for s, n in counts(findings).items()]
    return f"{len(findings)} checked: " + " · ".join(parts) if findings else "nothing to check"


def _where(f: Finding) -> str:
    r = f.ref
    if r.source and r.line:
        return f"{r.source}:{r.line}"
    return r.source or ""


def _ordered(findings: List[Finding]) -> List[Finding]:
    rank = {s: i for i, s in enumerate(ORDER)}
    return sorted(findings, key=lambda f: rank[f.status])


def _short(s: str, n: int) -> str:
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def text(findings: List[Finding], header: str, color: bool = True, show_all: bool = False,
         width: int = 100) -> str:
    def c(level: str, s: str) -> str:
        return f"{COLOR[level]}{s}{RESET}" if color else s

    def b(s: str) -> str:
        return f"{BOLD}{s}{RESET}" if color else s

    def d(s: str) -> str:
        return f"{DIM}{s}{RESET}" if color else s

    out = [b(f"refproof {__version__}") + d(f" · {header}"), ""]
    shown = [f for f in _ordered(findings) if show_all or f.level in ("error", "warning")]
    for f in shown:
        if f.level in ("ok", "info") and not f.notes:
            out.append(f"  {c(f.level, ICON[f.level])} {f.ref.key:<24} "
                       f"{d(_short(f.ref.title or f.ref.raw, width - 30))}")
            continue
        tag = c(f.level, f"{ICON[f.level]} {f.status.label.upper():<13}")
        out.append(f"  {tag} {b(f.ref.key)}  {d(_where(f))}")
        out.append(f"    {_short(f.ref.raw, width - 4)}")
        for note in f.notes:
            out.append(f"    {c(f.level, '→')} {note}")
        out.append("")
    if not any(f.level in ("error", "warning") for f in findings) and findings:
        out.append(c("ok", "  ✔ Every reference was found and matches its record."))
        out.append("")
    line = summary_line(findings)
    out.append(("  " + b(line)) if findings else "  " + line)
    return "\n".join(out).rstrip() + "\n"


def markdown(findings: List[Finding], header: str) -> str:
    problems = [f for f in _ordered(findings) if f.level in ("error", "warning")]
    n_err = sum(f.level == "error" for f in findings)
    title = (f"### refproof: {n_err} error{'s' * (n_err != 1)}, "
             f"{len(problems) - n_err} warning{'s' * (len(problems) - n_err != 1)} "
             f"in {len(findings)} references")
    out = [title, "", f"_{header}_", ""]
    if problems:
        out += ["| Status | Reference | Details |", "|---|---|---|"]
        for f in problems:
            ref = f"`{f.ref.key}`" + (f" ({_where(f)})" if _where(f) else "")
            ref += "<br>" + _md(_short(f.ref.title or f.ref.raw, 140))
            notes = "<br>".join(_md(n) for n in f.notes)
            out.append(f"| {EMOJI[f.level]} {f.status.label} | {ref} | {notes} |")
        out.append("")
    else:
        out += ["✅ Every reference was found and matches its record.", ""]
    out.append(summary_line(findings))
    return "\n".join(out) + "\n"


def _md(s: str) -> str:
    return s.replace("|", "\\|").replace("\n", " ")


def as_json(findings: List[Finding], header: str) -> str:
    return json.dumps({
        "tool": "refproof", "version": __version__, "input": header,
        "summary": {s.value: n for s, n in counts(findings).items()},
        "findings": [f.to_dict() for f in findings],
    }, ensure_ascii=False, indent=2) + "\n"


def _gh_escape(s: str, prop: bool = False) -> str:
    s = s.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    if prop:
        s = s.replace(":", "%3A").replace(",", "%2C")
    return s


def github(findings: List[Finding]) -> str:
    """Workflow commands that turn problems into inline annotations on the pull request."""
    lines = []
    for f in _ordered(findings):
        if f.level not in ("error", "warning"):
            continue
        props = [f"title={_gh_escape('refproof · ' + f.status.label, True)}"]
        if f.ref.source:
            props.insert(0, f"file={_gh_escape(f.ref.source, True)}")
            if f.ref.line:
                props.insert(1, f"line={f.ref.line}")
        msg = f"{f.ref.key}: " + " ".join(f.notes)
        lines.append(f"::{f.level} {','.join(props)}::{_gh_escape(msg)}")
    return "\n".join(lines) + ("\n" if lines else "")
