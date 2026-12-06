"""Härledda klockslag för relativa tidsuppgifter ("strax efter att filmen slutat").

Tiden räknas ur ankarhändelsens fönster och marginalerna i
``tidsmarginaler.json`` varje gång den läses; den sparas aldrig. Ändrar ägaren
en händelses tider följer därför alla härledda tider med.
"""

from __future__ import annotations

from dataclasses import dataclass

from ontologi.config import OntologiConfig

RIKTNINGAR = ("före", "efter", "under")
NARHETER = ("strax", "en stund", "obestämd")

_DYGN_SLUT = 23 * 60 + 59


@dataclass(frozen=True)
class HarleddTid:
    fran: str
    till: str
    riktning: str
    narhet: str
    ankare_id: str
    ankare_namn: str
    ankare_fran: str
    ankare_till: str


def _minuter(tid: str) -> int:
    h, m = tid.split(":")
    return int(h) * 60 + int(m)


def _klocka(minuter: int) -> str:
    minuter = max(0, min(_DYGN_SLUT, minuter))
    return f"{minuter // 60:02d}:{minuter % 60:02d}"


def harled(
    riktning: str | None,
    narhet: str | None,
    ankare_id: str | None,
    cfg: OntologiConfig,
) -> HarleddTid | None:
    """Härleder ett tidsfönster ur riktning, närhet och ankarhändelse.

    ``None`` när något saknas, värdet är okänt eller ankaret inte finns.
    """
    if riktning not in RIKTNINGAR or narhet not in NARHETER or not ankare_id:
        return None
    marginal = cfg.tidsmarginaler.get(narhet)
    ankare = next((h for h in cfg.handelser if h.id == ankare_id), None)
    if marginal is None or ankare is None:
        return None
    lo, hi = marginal
    start, slut = _minuter(ankare.tid_fran), _minuter(ankare.tid_till)
    if riktning == "efter":
        fran, till = slut + lo, slut + hi
    elif riktning == "före":
        fran, till = start - hi, start - lo
    else:
        fran, till = start, slut
    return HarleddTid(
        _klocka(fran),
        _klocka(till),
        riktning,
        narhet,
        ankare.id,
        ankare.namn,
        ankare.tid_fran,
        ankare.tid_till,
    )


def effektiv_tid_harledning(
    row: dict, cfg: OntologiConfig
) -> tuple[str | None, str | None, HarleddTid | None]:
    """(från, till, härledning) för en observationsrad; uttalat klockslag går först.

    En ``relation`` som inte är ett objekt behandlas som saknad.
    """
    # En rad från schema v1 saknar tid_typ; ett klockslag där är uttalat (v1 hade
    # bara klockslag), annars föll godkända v1-observationer tyst ur tidslinjen.
    if row.get("tid_typ") == "klockslag" or (row.get("tid_typ") is None
                                             and row.get("tid_fran")):
        return row.get("tid_fran"), row.get("tid_till"), None
    relation = row.get("relation")
    if not isinstance(relation, dict):
        return None, None, None
    h = harled(relation.get("riktning"), relation.get("narhet"), relation.get("ankare"), cfg)
    if h is None:
        return None, None, None
    return h.fran, h.till, h


def effektiv_tid(row: dict, cfg: OntologiConfig) -> tuple[str | None, str | None, bool]:
    """(från, till, härledd) för en observationsrad; uttalat klockslag går först."""
    fran, till, h = effektiv_tid_harledning(row, cfg)
    return fran, till, h is not None
