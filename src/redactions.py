"""Maskeringar — hitta dokument med svärtade (maskerade) partier.

OCR-pipelinen infogar ``[MASKAD]`` där redaktionsdetekteringen hittat svarta
maskeringsblock (se ocr_pages.py). Den här modulen aggregerar dessa markörer
ur ``pdf_pages`` i state.db så användaren kan se *vad som dolts* och var det är
som tätast. Ren logik utan Streamlit — sidan ``sidor/0_Sök.py`` ritar.
"""

from __future__ import annotations

import re
import sqlite3

import db as state_db

MASK_TOKEN = "[MASKAD]"
_MASK_RE = re.compile(re.escape(MASK_TOKEN))


def count_redactions(text: str | None) -> int:
    """Antal ``[MASKAD]``-markörer i en text."""
    if not text:
        return 0
    return len(_MASK_RE.findall(text))


def documents_by_redaction(conn: sqlite3.Connection) -> list[dict]:
    """Dokument med minst en maskering, mest maskerade först.

    Returnerar dictar med ``pdf_stem``, ``redactions`` (totalt antal) och
    ``pages_with_redactions``."""
    rows = state_db.list_pages_matching_text(conn, f"%{MASK_TOKEN}%")
    agg: dict[str, dict] = {}
    for row in rows:
        n = count_redactions(row["text"])
        if n == 0:
            continue
        entry = agg.setdefault(
            row["pdf_stem"],
            {"pdf_stem": row["pdf_stem"], "redactions": 0, "pages_with_redactions": 0},
        )
        entry["redactions"] += n
        entry["pages_with_redactions"] += 1
    return sorted(
        agg.values(),
        key=lambda d: (-d["redactions"], -d["pages_with_redactions"], d["pdf_stem"]),
    )
