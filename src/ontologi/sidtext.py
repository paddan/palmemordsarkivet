"""Sidtext ur ``generated/text`` och citatmatchning mot den råa sidtexten."""

from __future__ import annotations

from pathlib import Path

from ontologi.config import ROOT
from ontologi.extraction import normalize_text

TEXT_DIR = ROOT / "generated" / "text"


def split_pages(text: str) -> list[str]:
    """Sidindelning som ingest: ``\\f``, utan ett tomt sista segment."""
    sidor = text.split("\f")
    if len(sidor) > 1 and not sidor[-1].strip():
        sidor.pop()
    return sidor


def page_text(stem: str, sida: int, text_dir: Path = TEXT_DIR) -> str | None:
    """Text för sida ``sida`` (1-baserad) eller ``None`` om den inte finns."""
    if not stem or "/" in stem or "\\" in stem or ".." in stem:
        return None
    path = text_dir / f"{stem}.txt"
    if sida < 1 or not path.is_file():
        return None
    sidor = split_pages(path.read_text(encoding="utf-8"))
    if sida > len(sidor):
        return None
    return sidor[sida - 1]


def find_citat(page: str, citat: str) -> tuple[int, int] | None:
    """Start och slut (index i den råa sidtexten) för ``citat``, eller ``None``.

    Matchningen följer ``normalize_text``: skiftlägesokänslig och
    blankstegsokänslig. Varje normaliserat tecken pekar tillbaka på sitt råindex.
    """
    sokt = normalize_text(citat)
    if not sokt:
        return None
    tecken: list[str] = []
    index: list[int] = []
    i = 0
    n = len(page)
    while i < n:
        c = page[i]
        if c.isspace():
            start = i
            while i < n and page[i].isspace():
                i += 1
            if tecken and i < n:
                tecken.append(" ")
                index.append(start)
            continue
        for lag in c.lower():
            tecken.append(lag)
            index.append(i)
        i += 1
    pos = "".join(tecken).find(sokt)
    if pos < 0:
        return None
    return index[pos], index[pos + len(sokt) - 1] + 1
