#!/usr/bin/env python3
"""Build the member manual, standalone member chapters and function PDFs.

Configuration lives in ``docs/anleitung/funktionen.json``. Every function is a
closed, standalone PDF under ``ausgaben/funktionen/``; the normal member manual
is ``ausgaben/mitglied.pdf`` (also kept as ``main.pdf`` for compatibility).
Chapters marked ``standalone: false`` belong to a function PDF and are not
emitted as individual PDFs.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLEITUNG = ROOT / "docs" / "anleitung"
CONFIG = ANLEITUNG / "funktionen.json"
BUILD = ANLEITUNG / ".build"
OUT = ANLEITUNG / "ausgaben"
OUT_CHAPTERS = OUT / "kapitel"
OUT_FUNCTIONS = OUT / "funktionen"


def load_config() -> tuple[list[dict], list[dict]]:
    spec = json.loads(CONFIG.read_text(encoding="utf-8"))
    chapters = spec.get("chapters")
    documents = spec.get("documents")
    if not isinstance(chapters, list) or not isinstance(documents, list):
        raise SystemExit("funktionen.json must contain chapters and documents.")
    by_key = {}
    for chapter in chapters:
        key = chapter.get("slug")
        if not key or key in by_key:
            raise SystemExit(f"Duplicate or missing chapter key: {key}")
        if not (ANLEITUNG / chapter.get("file", "")).is_file():
            raise SystemExit(f"Chapter file missing: {chapter.get('file')}")
        if type(chapter.get("number")) is not int:
            raise SystemExit(f"Invalid chapter number: {key}")
        by_key[key] = chapter
    covered = set()
    doc_keys = set()
    for document in documents:
        key = document.get("slug")
        if not key or key in doc_keys:
            raise SystemExit(f"Duplicate or missing document key: {key}")
        doc_keys.add(key)
        selected = document.get("chapters")
        if not document.get("title") or not document.get("output") or not isinstance(selected, list) or not selected:
            raise SystemExit(f"Invalid document definition: {key}")
        unknown = set(selected) - set(by_key)
        if unknown:
            raise SystemExit(f"Document {key} references unknown chapters: {sorted(unknown)}")
        covered.update(selected)
    missing = set(by_key) - covered
    if missing:
        raise SystemExit(f"Chapters not assigned to any document: {sorted(missing)}")
    return chapters, documents


def title_page(kicker: str, heading: str, lines: list[str], footer: str) -> str:
    line_tex = "\\\\\n      ".join(lines)
    return rf"""\begin{{titlepage}}
  \thispagestyle{{empty}}
  \centering
  \vspace*{{1.2cm}}
  \includegraphics[width=4.2cm]{{bilder/logo-iv-brohltal.png}}\\[0.9cm]
  {{\sffamily\bfseries\color{{primary}}\fontsize{{27}}{{33}}\selectfont Benutzeranleitung\par}}
  \vspace{{0.45cm}}
  {{\sffamily\color{{muted}}\large Imkerverein Brohltal\par}}
  \vspace{{1.2cm}}
  \begin{{tcolorbox}}[width=0.84\linewidth,colback=light,colframe=line,boxrule=0.7pt,arc=3pt]
    \centering
    {{\sffamily\bfseries\color{{primary}}\large {kicker}\par}}\medskip
    {{\sffamily\large {heading}\par}}\medskip
    \begin{{tabular}}{{c}}
      {line_tex}
    \end{{tabular}}
  \end{{tcolorbox}}
  \vfill
  {{\sffamily\small\color{{muted}} {footer}\par}}
  \vspace{{0.6cm}}
\end{{titlepage}}
"""


def wrapper(tex_title: str, body: str) -> str:
    return rf"""\documentclass[11pt,a4paper]{{scrartcl}}
\input{{preamble}}
\input{{makros}}
\hypersetup{{pdftitle={{{tex_title}}}, pdfsubject={{Benutzeranleitung – Imkerverein Brohltal}}}}
\begin{{document}}
{body}
\end{{document}}
"""


def run_latexmk(wrapper_path: Path, output_pdf: Path) -> None:
    command = [
        "latexmk", "-lualatex", "-interaction=nonstopmode", "-halt-on-error",
        "-file-line-error", f"-outdir={wrapper_path.parent.relative_to(ANLEITUNG)}",
        str(wrapper_path.relative_to(ANLEITUNG)),
    ]
    result = subprocess.run(command, cwd=ANLEITUNG, capture_output=True, text=True)
    if result.returncode != 0:
        tail = "\n".join((result.stdout + "\n" + result.stderr).splitlines()[-80:])
        raise SystemExit(f"LaTeX build failed for {wrapper_path}:\n{tail}")
    source_pdf = wrapper_path.with_suffix(".pdf")
    if not source_pdf.is_file():
        raise SystemExit(f"Expected PDF missing: {source_pdf}")
    output_pdf.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source_pdf, output_pdf)


def main() -> int:
    chapters, documents = load_config()
    by_key = {chapter["slug"]: chapter for chapter in chapters}
    if BUILD.exists():
        shutil.rmtree(BUILD)
    BUILD.mkdir(parents=True)
    for folder in (OUT_CHAPTERS, OUT_FUNCTIONS):
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.glob("*.pdf"):
            old.unlink()
    legacy_roles = OUT / "rollen"
    if legacy_roles.exists():
        shutil.rmtree(legacy_roles)

    try:
        # Complete member manual (main.tex) and its ausgaben/mitglied.pdf alias.
        main_result = subprocess.run(
            ["latexmk", "-lualatex", "-interaction=nonstopmode", "-halt-on-error",
             "-file-line-error", "main.tex"],
            cwd=ANLEITUNG, capture_output=True, text=True,
        )
        if main_result.returncode != 0:
            tail = "\n".join((main_result.stdout + "\n" + main_result.stderr).splitlines()[-80:])
            raise SystemExit(f"LaTeX build failed for main.tex:\n{tail}")
        member_doc = next((doc for doc in documents if doc.get("main")), None)
        if member_doc is None:
            raise SystemExit("funktionen.json needs a main member document.")
        shutil.copyfile(ANLEITUNG / "main.pdf", OUT / f"{member_doc['output']}.pdf")

        # Standalone member chapters (function chapters stay inside their function PDF).
        standalone = [chapter for chapter in chapters if chapter.get("standalone", True)]
        for chapter in standalone:
            body = title_page(
                f"Kapitel {chapter['number']}",
                chapter["title"],
                ["Einzelnes Kapitel aus der Mitgliederanleitung"],
                "Stand: Dezember 2026 · Einzelkapitel der Mitgliederanleitung",
            ) + rf"""
\setcounter{{section}}{{{chapter['number'] - 1}}}
\input{{{chapter['file']}}}
"""
            path = BUILD / f"kapitel-{chapter['slug']}.tex"
            path.write_text(wrapper(
                f"Benutzeranleitung – Kapitel {chapter['number']}: {chapter['title']}",
                body,
            ), encoding="utf-8")
            run_latexmk(path, OUT_CHAPTERS / f"{chapter['slug']}.pdf")

        # Closed function PDFs and the decision paper.
        for document in documents:
            if document.get("main"):
                continue
            lines = [document.get("subtitle", f"Funktion: {document['title']}")]
            body = title_page(
                document.get("kicker", "Funktionsanleitung"),
                document["title"],
                lines,
                document.get(
                    "footer",
                    "Stand: Dezember 2026 · In sich geschlossene Funktionsanleitung",
                ),
            )
            if not document.get("numbering", False):
                body += "\\setcounter{secnumdepth}{0}\n"
            body += "\\setcounter{section}{0}\n"
            for key in document["chapters"]:
                body += f"\\input{{{by_key[key]['file']}}}\n"
            path = BUILD / f"funktion-{document['slug']}.tex"
            label = "Entscheidungsvorlage" if document["slug"] == "vorstandsentscheidungen" else "Funktion"
            path.write_text(wrapper(
                f"Benutzeranleitung – {label}: {document['title']}",
                body,
            ), encoding="utf-8")
            run_latexmk(path, OUT / f"{document['output']}.pdf")
    finally:
        if BUILD.exists():
            shutil.rmtree(BUILD)

    additional = [doc for doc in documents if not doc.get("main")]
    print(
        f"Built main.pdf, ausgaben/mitglied.pdf, {len(standalone)} chapter PDFs "
        f"and {len(additional)} additional PDFs."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
