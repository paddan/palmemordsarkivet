"""Svenska översättningar av sidtexter, med textens fingeravtryck som nyckel."""

from __future__ import annotations

import sqlite3

from ._schema import now


def save_translation(conn: sqlite3.Connection, *, text_key: str, language: str, status: str,
                     text: str, reason: str | None, profile: str, model: str) -> None:
    """Spara eller ersätt en översättning (``status`` är ``ok`` eller ``rejected``)."""
    conn.execute(
        """INSERT INTO translations(text_key, language, status, text, reason, profile, model,
                                    created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(text_key) DO UPDATE SET
               language=excluded.language, status=excluded.status, text=excluded.text,
               reason=excluded.reason, profile=excluded.profile, model=excluded.model,
               created_at=excluded.created_at""",
        (text_key, language, status, text, reason, profile, model, now()),
    )
    conn.commit()


def get_translation(conn: sqlite3.Connection, text_key: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM translations WHERE text_key=?", (text_key,)).fetchone()
    return row


def translation_statuses(conn: sqlite3.Connection) -> dict[str, str]:
    """Fingeravtryck → status för alla sparade översättningar."""
    return {r["text_key"]: r["status"]
            for r in conn.execute("SELECT text_key, status FROM translations")}


def list_foreign_pages(conn: sqlite3.Connection, *, min_score: float) -> list[sqlite3.Row]:
    """Läsbara sidor på ett annat språk än svenska, utan påhittade slingor."""
    return list(conn.execute(
        """SELECT pdf_stem, page_num, json_extract(payload, '$.language') AS language
           FROM quality_pages
           WHERE COALESCE(image_page, 0) = 0 AND score >= ?
             AND json_extract(payload, '$.language') NOT IN ('sv')
             AND COALESCE(json_extract(payload, '$.loop_share'), 0) = 0
           ORDER BY pdf_stem, page_num""", (min_score,)))
