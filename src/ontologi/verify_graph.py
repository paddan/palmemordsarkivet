"""Skriver maskinkontrollens status till grafen och återkallar den.

Maskinen får bara flytta en observation mellan ``ogranskad`` och
``maskinkontrollerad``. Noden låses på samma sätt som i ``review.py`` och
statusvillkoret ligger i samma Cypher-sats som skrivningen, så ett samtidigt
mänskligt beslut aldrig skrivs över.
"""
from __future__ import annotations

from typing import Any

from ontologi import status
from web_log import get_logger

_LOG = get_logger("ontologi.verify_graph")

_LAS = """
    UNWIND $las_ids AS id
    MATCH (o:Observation {id: id})
    SET o.__granskningslas = true REMOVE o.__granskningslas
"""

_PROJICERA = status.cypher("""
    UNWIND $rader AS r
    MATCH (o:Observation {id: r.id})
    WHERE o.status = @OGRANSKAD
    SET o.status = @MASKINKONTROLLERAD, o.maskinkontrollerad_at = r.vid
    RETURN count(DISTINCT o) AS n
""")

_ATERKALLA = status.cypher("""
    UNWIND $ids AS id
    MATCH (o:Observation {id: id})
    WHERE o.status = @MASKINKONTROLLERAD
    SET o.status = @OGRANSKAD
    REMOVE o.maskinkontrollerad_at
    RETURN count(DISTINCT o) AS n
""")


def _kor(session: Any, las_ids: list[str], fraga: str, **params: Any) -> int:
    def fn(tx) -> int:
        tx.run(_LAS, las_ids=las_ids).consume()
        rad = tx.run(fraga, **params).single()
        return int(rad["n"]) if rad else 0

    return int(session.execute_write(fn))


def project(session: Any, rows: list[dict]) -> int:
    """Sätt ``maskinkontrollerad`` på ogranskade observationer; returnerar antal ändrade."""
    unika: dict[str, dict] = {}
    for r in rows:
        if r.get("outcome") == status.MASKINKONTROLLERAD and not r.get("revoked_at"):
            unika.setdefault(r["observation_id"],
                             {"id": r["observation_id"], "vid": r.get("verified_at")})
    gallande = list(unika.values())
    if not gallande:
        return 0
    n = _kor(session, [r["id"] for r in gallande], _PROJICERA, rader=gallande)
    _LOG.debug("projicerade %d av %d maskinkontrollerade observationer "
               "(resten har redan en annan status eller saknas i grafen)",
               n, len(gallande))
    return n


def revert(session: Any, observation_ids: list[str]) -> int:
    """Återställ ``maskinkontrollerad`` till ``ogranskad``; returnerar antal ändrade."""
    ids = list(dict.fromkeys(observation_ids))
    if not ids:
        return 0
    n = _kor(session, ids, _ATERKALLA, ids=ids)
    _LOG.debug("återkallade %d av %d observationer", n, len(ids))
    return n
