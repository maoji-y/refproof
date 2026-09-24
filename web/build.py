"""Assemble the files the web app loads next to index.html.

    python web/build.py

Writes web/refproof.zip (the Python package, unpacked by Pyodide) and web/demo.bib.
Both are generated and ignored by git; the Pages workflow runs this before deploying.
"""
import shutil
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
PKG = ROOT / "src" / "refproof"


def main() -> None:
    out = WEB / "refproof.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(PKG.rglob("*.py")):
            z.write(f, f.relative_to(PKG.parent).as_posix())
    shutil.copyfile(ROOT / "examples" / "demo.bib", WEB / "demo.bib")
    print(f"wrote {out.relative_to(ROOT)} ({out.stat().st_size // 1024} KB) and web/demo.bib")


if __name__ == "__main__":
    main()
