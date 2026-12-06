"""Felandel och spärr för maskinkontrollen.

Människans stickprov (``ontology_verification_samples``) visar hur ofta en
maskinkontrollerad observation visade sig vara fel. Felandelen räknas per
(``model``, ``verify_version``); når den taket vägrar körningen att sätta nya
``maskinkontrollerad`` för kombinationen.
"""
from __future__ import annotations

from typing import Any

from ontologi import status

_STATUS_CYPHER = """
UNWIND $ids AS id
MATCH (o:Observation {id: id})
RETURN o.id AS id, o.status AS status
"""

MAX_ERROR_RATE = 0.05
MIN_JUDGED = 20
_FEL = frozenset({status.RATTAD, status.AVVISAD})


def fetch_statuses(session: Any, ids: list[str]) -> dict[str, str]:
    """Grafens nuvarande status för observations-id:n (saknade id:n utelämnas)."""
    if not ids:
        return {}
    rader = session.run(_STATUS_CYPHER, ids=sorted(set(ids))).data()
    return {r["id"]: r["status"] for r in rader}


def error_rates(draws: list[dict], statuses: dict[str, str]) -> dict[tuple[str, int], dict]:
    """Per (modell, version): bedömda, fel och felandel bland dragna observationer.

    En observation räknas som bedömd när en människa fattat beslut
    (``MANSKLIGT_GRANSKADE``); ``rättad`` och ``avvisad`` är fel. En observation
    som dragits flera gånger räknas en gång per kombination.
    """
    sedda: set[tuple[str, str, int]] = set()
    rader: dict[tuple[str, int], dict] = {}
    for d in draws:
        nyckel = (d["model"], int(d["verify_version"]))
        oid = d["observation_id"]
        if (oid, *nyckel) in sedda:
            continue
        sedda.add((oid, *nyckel))
        s = statuses.get(oid)
        if s not in status.MANSKLIGT_GRANSKADE:
            continue
        r = rader.setdefault(nyckel, {"bedomda": 0, "fel": 0, "andel": 0.0})
        r["bedomda"] += 1
        r["fel"] += s in _FEL
    for r in rader.values():
        r["andel"] = r["fel"] / r["bedomda"]
    return rader


def blocked(rates: dict, *, max_error_rate: float = MAX_ERROR_RATE,
            min_judged: int = MIN_JUDGED) -> set[tuple[str, int]]:
    """Kombinationer som spärras: minst ``min_judged`` bedömda och andel ≥ taket."""
    return {k for k, r in rates.items()
            if r["bedomda"] >= min_judged and r["andel"] >= max_error_rate}
