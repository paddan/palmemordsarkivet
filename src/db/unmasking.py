"""SQL för LLM-härledd omaskning: mål, körningar, resultat, förslag och belägg.

Hypoteslagret är helt skilt från källtexter, index, graf och MCP-svar. Alla
frågor mot ``unmask_*``-tabellerna bor här.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping, Sequence
from typing import Any

from ._schema import now

_REVIEW_STATUSES = {"pending", "accepted", "rejected"}
_TARGET_STATUS_FILTERS = _REVIEW_STATUSES | {"no_suggestion"}


def _int_value(value: object) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        return int(value)
    raise TypeError("väntade ett heltal")


def _lastrowid(cursor: sqlite3.Cursor) -> int:
    if cursor.lastrowid is None:
        raise RuntimeError("SQLite returnerade inget rad-id")
    return int(cursor.lastrowid)


def sync_unmask_targets(
    conn: sqlite3.Connection, targets: Sequence[Mapping[str, object]]
) -> dict[str, int]:
    """Synka aktuella mål mot databasen och markera bortfallna som inaktiva.

    Returnerar ``{"upserted": antal skickade, "deactivated": antal som blev
    inaktiva}``. Mål identifieras av (stam, sida, index, sidhash), så ett mål
    vars sidtext ändrats blir ett nytt mål och det gamla inaktiveras.
    """
    rows = list(targets)
    stamp = now()
    with conn:
        previously_active = {
            row["id"]
            for row in conn.execute("SELECT id FROM unmask_targets WHERE active = 1")
        }
        keep_ids: set[int] = set()
        for target in rows:
            pdf_stem = str(target["pdf_stem"])
            page_num = _int_value(target["page_num"])
            mask_index = _int_value(target["mask_index"])
            page_hash = str(target["page_hash"])
            conn.execute(
                """
                INSERT INTO unmask_targets(
                    pdf_stem, page_num, mask_index, page_hash,
                    context_before, context_after, active, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)
                ON CONFLICT(pdf_stem, page_num, mask_index, page_hash) DO UPDATE SET
                    context_before = excluded.context_before,
                    context_after = excluded.context_after,
                    active = 1,
                    updated_at = excluded.updated_at
                """,
                (
                    pdf_stem,
                    page_num,
                    mask_index,
                    page_hash,
                    str(target.get("context_before") or ""),
                    str(target.get("context_after") or ""),
                    stamp,
                    stamp,
                ),
            )
            found = conn.execute(
                """
                SELECT id FROM unmask_targets
                WHERE pdf_stem = ? AND page_num = ? AND mask_index = ? AND page_hash = ?
                """,
                (pdf_stem, page_num, mask_index, page_hash),
            ).fetchone()
            if found is not None:
                keep_ids.add(int(found["id"]))

        deactivated = 0
        for target_id in sorted(previously_active - keep_ids):
            cursor = conn.execute(
                "UPDATE unmask_targets SET active = 0, updated_at = ? WHERE id = ?",
                (stamp, target_id),
            )
            deactivated += cursor.rowcount
    return {"upserted": len(rows), "deactivated": deactivated}


def list_unmask_targets(
    conn: sqlite3.Connection, *, active_only: bool = True, pdf_stem: str = ""
) -> list[dict[str, Any]]:
    """Lista mål i stabil ordning, med valfritt filter på dokument."""
    sql = "SELECT * FROM unmask_targets WHERE 1 = 1"
    params: list[object] = []
    if active_only:
        sql += " AND active = 1"
    if pdf_stem:
        sql += " AND pdf_stem = ?"
        params.append(pdf_stem)
    sql += " ORDER BY pdf_stem, page_num, mask_index, id"
    return [dict(row) for row in conn.execute(sql, params)]


def create_unmask_run(
    conn: sqlite3.Connection,
    *,
    profile: str,
    model: str,
    prompt_version: int,
    params: Mapping[str, object],
    selected_targets: int,
) -> int:
    """Skapa en körningsrad med status ``running`` och returnera id."""
    cursor = conn.execute(
        """
        INSERT INTO unmask_runs(
            profile, model, prompt_version, params_json, status,
            started_at, selected_targets
        )
        VALUES (?, ?, ?, ?, 'running', ?, ?)
        """,
        (
            profile,
            model,
            int(prompt_version),
            json.dumps(dict(params), ensure_ascii=False, sort_keys=True),
            now(),
            int(selected_targets),
        ),
    )
    conn.commit()
    return _lastrowid(cursor)


def finish_unmask_run(
    conn: sqlite3.Connection,
    run_id: int,
    *,
    status: str,
    processed_targets: int,
    suggestions: int,
    errors: int,
    cost_usd: float | None,
    web_searches: int,
    note: str = "",
) -> None:
    """Avsluta en körning med sammanfattning och tidsstämpel."""
    conn.execute(
        """
        UPDATE unmask_runs
        SET status = ?, finished_at = ?, processed_targets = ?, suggestions = ?,
            errors = ?, cost_usd = ?, web_searches = ?, note = ?
        WHERE id = ?
        """,
        (
            status,
            now(),
            int(processed_targets),
            int(suggestions),
            int(errors),
            cost_usd,
            int(web_searches),
            note,
            run_id,
        ),
    )
    conn.commit()


def record_unmask_result(
    conn: sqlite3.Connection,
    *,
    run_id: int,
    target_id: int,
    fingerprint: str,
    status: str,
    reason: str = "",
    web_searches: int = 0,
    cost_usd: float | None = None,
) -> int:
    """Spara ett måls resultat (``forslag``/``inga_forslag``/``fel``)."""
    cursor = conn.execute(
        """
        INSERT INTO unmask_results(
            run_id, target_id, fingerprint, status, reason,
            web_searches, cost_usd, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            run_id,
            target_id,
            fingerprint,
            status,
            reason,
            int(web_searches),
            cost_usd,
            now(),
        ),
    )
    conn.commit()
    return _lastrowid(cursor)


def save_unmask_suggestions(
    conn: sqlite3.Connection,
    *,
    run_id: int,
    target_id: int,
    suggestions: Sequence[Mapping[str, object]],
) -> list[int]:
    """Spara validerade förslag och belägg; gamla pending blir ``superseded``.

    Ett tomt anrop ändrar ingenting (då ska äldre pending ligga kvar tills en
    ny körning faktiskt lämnat förslag).
    """
    rows = list(suggestions)
    if not rows:
        return []
    stamp = now()
    ids: list[int] = []
    with conn:
        conn.execute(
            """
            UPDATE unmask_suggestions
            SET status = 'superseded'
            WHERE target_id = ? AND status = 'pending'
            """,
            (target_id,),
        )
        for suggestion in rows:
            cursor = conn.execute(
                """
                INSERT INTO unmask_suggestions(
                    target_id, run_id, varde, kategori, sakerhet, motivering,
                    status, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)
                """,
                (
                    target_id,
                    run_id,
                    str(suggestion["varde"]),
                    str(suggestion["kategori"]),
                    str(suggestion["sakerhet"]),
                    str(suggestion["motivering"]),
                    stamp,
                ),
            )
            suggestion_id = _lastrowid(cursor)
            ids.append(suggestion_id)
            evidence_raw = suggestion.get("evidence")
            evidence_list = evidence_raw if isinstance(evidence_raw, list) else []
            for evidence in evidence_list:
                if not isinstance(evidence, Mapping):
                    continue
                conn.execute(
                    """
                    INSERT INTO unmask_evidence(
                        suggestion_id, typ, source, page, citat, url, titel, utdrag
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        suggestion_id,
                        str(evidence.get("typ")),
                        evidence.get("source"),
                        evidence.get("page"),
                        evidence.get("citat"),
                        evidence.get("url"),
                        evidence.get("titel"),
                        evidence.get("utdrag"),
                    ),
                )
    return ids


def set_unmask_suggestion_status(
    conn: sqlite3.Connection, suggestion_id: int, status: str
) -> bool:
    """Godkänn, avvisa eller återställ ett förslag. Returnerar om raden fanns."""
    if status not in _REVIEW_STATUSES:
        raise ValueError(f"Ogiltig granskningsstatus: {status!r}")
    reviewed_at = now() if status in {"accepted", "rejected"} else None
    cursor = conn.execute(
        "UPDATE unmask_suggestions SET status = ?, reviewed_at = ? WHERE id = ?",
        (status, reviewed_at, suggestion_id),
    )
    conn.commit()
    return cursor.rowcount == 1


def get_unmask_target_result(
    conn: sqlite3.Connection, target_id: int, fingerprint: str
) -> dict[str, Any] | None:
    """Senaste resultatet för ett mål, oavsett fingeravtryck.

    ``fingerprint`` finns i gränssnittet för urvalslogiken; senaste raden
    returneras så att anroparen själv kan jämföra fingeravtrycket.
    """
    del fingerprint
    row = conn.execute(
        "SELECT * FROM unmask_results WHERE target_id = ? ORDER BY id DESC LIMIT 1",
        (target_id,),
    ).fetchone()
    return None if row is None else dict(row)


def count_unmask_target_errors(
    conn: sqlite3.Connection, target_id: int, fingerprint: str
) -> int:
    """Antal sparade fel för ett mål med ett visst fingeravtryck."""
    row = conn.execute(
        """
        SELECT COUNT(*) AS n FROM unmask_results
        WHERE target_id = ? AND fingerprint = ? AND status = 'fel'
        """,
        (target_id, fingerprint),
    ).fetchone()
    return int(row["n"] if row is not None else 0)


def _evidence_for(conn: sqlite3.Connection, suggestion_id: int) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in conn.execute(
        "SELECT * FROM unmask_evidence WHERE suggestion_id = ? ORDER BY id",
        (suggestion_id,),
    ):
        item: dict[str, Any] = {"typ": row["typ"]}
        for key in ("source", "page", "citat", "url", "titel", "utdrag"):
            if row[key] is not None:
                item[key] = row[key]
        out.append(item)
    return out


def _suggestions_for(
    conn: sqlite3.Connection, target_id: int
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in conn.execute(
        "SELECT * FROM unmask_suggestions WHERE target_id = ? ORDER BY id",
        (target_id,),
    ):
        item = dict(row)
        item["evidence"] = _evidence_for(conn, int(row["id"]))
        out.append(item)
    return out


def _latest_result_for(conn: sqlite3.Connection, target_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM unmask_results WHERE target_id = ? ORDER BY id DESC LIMIT 1",
        (target_id,),
    ).fetchone()
    return None if row is None else dict(row)


def _review_where(
    conn: sqlite3.Connection,
    *,
    status: str,
    pdf_stem: str,
    query: str,
    include_stale: bool,
) -> tuple[str, list[object]]:
    """WHERE-villkor (mot ``unmask_targets t``) för granskningsvyns filter."""
    if status and status not in _TARGET_STATUS_FILTERS:
        raise ValueError(f"Okänt statusfilter: {status!r}")
    where = ["1 = 1"]
    params: list[object] = []
    if not include_stale:
        where.append("t.active = 1")
    if pdf_stem:
        where.append("t.pdf_stem = ?")
        params.append(pdf_stem)
    if status in _REVIEW_STATUSES:
        where.append("t.id IN (SELECT target_id FROM unmask_suggestions WHERE status = ?)")
        params.append(status)
    elif status == "no_suggestion":
        where.append(
            "t.id NOT IN (SELECT target_id FROM unmask_suggestions"
            " WHERE status IN ('pending', 'accepted', 'rejected'))"
        )
    needle = query.strip().casefold()
    if needle:
        # SQLites LIKE/lower() kan bara ASCII; å, ä och ö kräver Pythons casefold.
        conn.create_function(
            "unmask_match", 1, lambda text: needle in str(text or "").casefold(),
            deterministic=True,
        )
        where.append(
            "(unmask_match(t.pdf_stem) OR unmask_match(t.context_before)"
            " OR unmask_match(t.context_after) OR t.id IN ("
            "SELECT target_id FROM unmask_suggestions"
            " WHERE unmask_match(varde) OR unmask_match(motivering)))"
        )
    return " AND ".join(where), params


def count_unmask_review_items(
    conn: sqlite3.Connection,
    *,
    status: str = "",
    pdf_stem: str = "",
    query: str = "",
    include_stale: bool = False,
) -> int:
    """Antal mål som ``list_unmask_review_items`` skulle ge utan sidindelning."""
    where, params = _review_where(
        conn, status=status, pdf_stem=pdf_stem, query=query, include_stale=include_stale
    )
    row = conn.execute(f"SELECT COUNT(*) AS n FROM unmask_targets t WHERE {where}", params)
    return int(row.fetchone()["n"])


def list_unmask_review_items(
    conn: sqlite3.Connection,
    *,
    status: str = "",
    pdf_stem: str = "",
    query: str = "",
    include_stale: bool = False,
    limit: int | None = None,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """Mål med senaste resultat och alla förslag/belägg för granskningsvyn.

    Arkivet har över 170 000 mål, så vyn måste ange ``limit``.
    """
    where, params = _review_where(
        conn, status=status, pdf_stem=pdf_stem, query=query, include_stale=include_stale
    )
    rows = conn.execute(
        f"""
        SELECT t.* FROM unmask_targets t WHERE {where}
        ORDER BY t.pdf_stem, t.page_num, t.mask_index, t.id
        LIMIT ? OFFSET ?
        """,
        [*params, -1 if limit is None else int(limit), int(offset)],
    ).fetchall()
    items: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        item["active"] = bool(row["active"])
        item["last_result"] = _latest_result_for(conn, int(row["id"]))
        item["suggestions"] = _suggestions_for(conn, int(row["id"]))
        items.append(item)
    return items


def list_unmask_target_stems(conn: sqlite3.Connection) -> list[str]:
    """Dokument som har minst ett aktivt mål, i bokstavsordning."""
    return [
        str(row["pdf_stem"])
        for row in conn.execute(
            "SELECT DISTINCT pdf_stem FROM unmask_targets WHERE active = 1 ORDER BY pdf_stem"
        )
    ]


def unmask_counts(conn: sqlite3.Connection) -> dict[str, int]:
    """Räknare för granskningsvyn över aktiva mål."""
    counts = {"targets": count_unmask_review_items(conn)}
    for status in ("pending", "accepted", "rejected", "no_suggestion"):
        counts[status] = count_unmask_review_items(conn, status=status)
    return counts


def list_accepted_unmask_suggestions(
    conn: sqlite3.Connection, pdf_stem: str, page_num: int
) -> list[dict[str, Any]]:
    """Godkända hypoteser för en sida (till läsvyns separata ruta)."""
    out: list[dict[str, Any]] = []
    rows = conn.execute(
        """
        SELECT s.*, t.mask_index, t.context_before, t.context_after
        FROM unmask_suggestions s
        JOIN unmask_targets t ON t.id = s.target_id
        WHERE t.active = 1 AND t.pdf_stem = ? AND t.page_num = ?
          AND s.status = 'accepted'
        ORDER BY t.mask_index, s.id
        """,
        (pdf_stem, int(page_num)),
    )
    for row in rows:
        item = dict(row)
        item["evidence"] = _evidence_for(conn, int(row["id"]))
        out.append(item)
    return out


def list_unmask_runs(conn: sqlite3.Connection, limit: int = 20) -> list[dict[str, Any]]:
    """Senaste körningarna, nyaste först."""
    return [
        dict(row)
        for row in conn.execute(
            "SELECT * FROM unmask_runs ORDER BY id DESC LIMIT ?", (int(limit),)
        )
    ]
