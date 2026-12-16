"""Build docs/paper.pdf from docs/paper.md (Phase 11): pandoc -> Typst -> PDF (typst Python package; no LaTeX needed).

Figures: docs/figures/*.svg from scripts/figures.py, inserted where the markdown has a line `<!-- figure: NAME | caption -->`.
uv run python scripts/build_paper.py
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import typst

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
BUILD = DOCS / "build"

PREAMBLE = r"""
#set page(paper: "us-letter", margin: (x: 0.9in, y: 0.85in), numbering: "1")
#set text(font: ("New Computer Modern", "Libertinus Serif", "Times New Roman"), size: 10pt)
#set par(justify: true, leading: 0.55em)
#set heading(numbering: none)
#show heading.where(level: 1): it => block(below: 0.8em, text(size: 15pt, weight: "bold", it.body))
#show heading.where(level: 2): it => block(above: 1.2em, below: 0.6em, text(size: 11.5pt, weight: "bold", it.body))
#show heading.where(level: 3): it => block(above: 1em, below: 0.5em, text(size: 10pt, weight: "bold", it.body))
#show raw: set text(size: 8.5pt)
#show table: set text(size: 8.5pt)
#show link: set text(fill: rgb("#2f5d8a"))
"""

FIG = re.compile(r"^<!-- figure: (\S+) \| (.+?) -->$", re.M)


def main() -> None:
    BUILD.mkdir(parents=True, exist_ok=True)
    md = (DOCS / "paper.md").read_text()
    figs = {}

    def mark(m: re.Match) -> str:
        key = f"FIGUREMARK{len(figs)}"
        figs[key] = (m.group(1), m.group(2))
        return key

    md = FIG.sub(mark, md)
    body = subprocess.run(["pandoc", "-f", "gfm", "-t", "typst"], input=md, capture_output=True, text=True,
                          check=True).stdout
    for key, (name, cap) in figs.items():
        path = DOCS / "figures" / name
        cap_t = subprocess.run(["pandoc", "-f", "gfm", "-t", "typst"], input=cap, capture_output=True, text=True,
                               check=True).stdout.strip()
        fig = (f'#figure(image("../figures/{name}", width: 95%), caption: [{cap_t}])' if path.exists()
               else f"[Figure {name} not built]")
        body = body.replace(key, fig)
    (BUILD / "paper.typ").write_text(PREAMBLE + body)
    typst.compile(str(BUILD / "paper.typ"), output=str(DOCS / "paper.pdf"), root=str(DOCS))
    print("wrote", (DOCS / "paper.pdf").relative_to(ROOT))


if __name__ == "__main__":
    main()
