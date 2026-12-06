"""Skriver ``ankarhandelser.json`` och kontrollerar händelsernas belägg mot sidtexten."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
import unicodedata
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Literal

import web_log
from ontologi.config import (
    HANDELSER_FIL,
    ROOT,
    Ankarhandelse,
    Belagg,
    _handelser,
)
from ontologi.sidtext import TEXT_DIR, find_citat, page_text

log = web_log.get_logger("mordnatten")

BelaggStatus = Literal["ok", "saknas_pa_sidan", "sidan_saknas"]


class HandelserKonflikt(Exception):
    """Händelsefilen har ändrats av någon annan sedan den lästes."""

    def __init__(self) -> None:
        super().__init__("Händelsefilen har ändrats sedan den lästes — ladda om sidan.")


def _path(root: Path) -> Path:
    path: Path = root / "data" / "ontologi" / HANDELSER_FIL
    return path


def file_hash(root: Path = ROOT) -> str:
    """sha256 (hex) av händelsefilens bytes."""
    return hashlib.sha256(_path(root).read_bytes()).hexdigest()


def _serialisera(handelser: Sequence[Ankarhandelse]) -> str:
    rader = [
        {
            "id": h.id,
            "namn": h.namn,
            "ordning": h.ordning,
            "tid_fran": h.tid_fran,
            "tid_till": h.tid_till,
            "beskrivning": h.beskrivning,
            "belagg": [
                {"stem": b.stem, "sida": b.sida, "citat": b.citat, "anteckning": b.anteckning}
                for b in h.belagg
            ],
        }
        for h in handelser
    ]
    return json.dumps({"handelser": rader}, ensure_ascii=False, indent=2) + "\n"


def save_handelser(
    handelser: Sequence[Ankarhandelse], *, expected_hash: str, root: Path = ROOT
) -> str:
    """Validerar och skriver händelsefilen atomärt; returnerar den nya hashen.

    Höjer ``HandelserKonflikt`` om filen ändrats sedan ``expected_hash`` togs och
    ``ValueError`` om innehållet är ogiltigt (filen är då orörd).
    """
    path = _path(root)
    nu = file_hash(root)
    if nu != expected_hash:
        log.debug("Händelsefilen sparas inte: hash %s != förväntad %s", nu[:12], expected_hash[:12])
        raise HandelserKonflikt()
    text = _serialisera(handelser)
    _handelser(HANDELSER_FIL, json.loads(text))  # ValueError vid ogiltigt innehåll
    tmp_namn = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=path.parent, delete=False, suffix=".tmp"
        ) as tmp:
            tmp_namn = tmp.name
            tmp.write(text)
            tmp.flush()
            os.fsync(tmp.fileno())
        if path.exists():
            # NamedTemporaryFile skapas med 0o600; behåll den befintliga filens läge.
            os.chmod(tmp_namn, stat.S_IMODE(path.stat().st_mode))
        os.replace(tmp_namn, path)
        tmp_namn = None
    finally:
        if tmp_namn is not None:
            Path(tmp_namn).unlink(missing_ok=True)
    ny = file_hash(root)
    log.debug("Händelsefilen sparad: %d händelser, ny hash %s", len(handelser), ny[:12])
    return ny


def new_event_id(namn: str, befintliga: Iterable[str]) -> str:
    """Slug av ``namn`` som inte krockar med ``befintliga`` (suffix ``-2``, ``-3`` …)."""
    # NFKD delar å/ä/ö/é i bokstav + kombinerande tecken; de senare tas bort.
    slug = "".join(c for c in unicodedata.normalize("NFKD", namn.lower())
                   if not unicodedata.combining(c))
    slug = re.sub(r"[^a-z0-9]+", "-", slug).strip("-")
    if not slug:
        raise ValueError("Händelsen behöver ett namn med minst en bokstav eller siffra.")
    tagna = set(befintliga)
    kandidat, n = slug, 2
    while kandidat in tagna:
        kandidat = f"{slug}-{n}"
        n += 1
    return kandidat


def remove_event(
    handelser: Sequence[Ankarhandelse], handelse_id: str
) -> tuple[Ankarhandelse, ...]:
    """Tar bort en händelse; vägrar om den har belägg."""
    for h in handelser:
        if h.id == handelse_id and h.belagg:
            raise ValueError("Händelsen har belägg — ta bort dem först.")
    return tuple(h for h in handelser if h.id != handelse_id)


def check_belagg(b: Belagg, text_dir: Path = TEXT_DIR) -> BelaggStatus:
    """Kontrollerar att sidan finns och att citatet står på den; höjer aldrig."""
    sida = page_text(b.stem, b.sida, text_dir)
    if sida is None:
        log.debug("Belägg %s s. %d: sidan saknas i %s", b.stem, b.sida, text_dir)
        return "sidan_saknas"
    if find_citat(sida, b.citat) is None:
        log.debug("Belägg %s s. %d: citatet står inte på sidan", b.stem, b.sida)
        return "saknas_pa_sidan"
    return "ok"


def make_belagg(
    stem: str, sida: int, citat: str, anteckning: str | None, text_dir: Path = TEXT_DIR
) -> Belagg:
    """Bygger ett belägg efter att ha kontrollerat det mot sidtexten."""
    text = page_text(stem, sida, text_dir)
    if text is None:
        raise ValueError(f"Sidan {sida} i {stem} saknas.")
    if find_citat(text, citat) is None:
        raise ValueError(f"Citatet står inte på sidan {sida} i {stem}.")
    return Belagg(stem, sida, citat.strip(), anteckning)
