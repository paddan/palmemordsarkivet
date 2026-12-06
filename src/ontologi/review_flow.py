"""Rent flöde för Mordnattens guidade granskning: statusrad, nästa steg, nästa post."""

from dataclasses import dataclass
from typing import Literal

from ontologi.status import MASKINKONTROLLERAD, OGRANSKAD


@dataclass(frozen=True)
class Summary:
    ogranskade: int
    okontrollerade: int
    maskinkontrollerade: int
    i_ko: int
    ej_stickprovade: int
    sparrade: list[tuple[str, int]]


def summarize(
    rows: list[dict], verifications: dict[str, dict], queue: list[dict],
    draws: list[dict], blocked: set, verify_version: int | None = None,
) -> Summary:
    """Räkna statusradens tal. `blocked` är spärrade (modell, verify_version)-par.

    Med `verify_version` räknas en observation som kontrollerad bara om dess rad gäller
    den versionen; en äldre versions rad får inte dölja arbete.
    """
    def kontrollerad(oid: str) -> bool:
        v = verifications.get(oid)
        if v is None:
            return False
        return verify_version is None or v.get("verify_version") == verify_version

    ogranskade = [r["id"] for r in rows if r["status"] == OGRANSKAD]
    maskin = [r["id"] for r in rows if r["status"] == MASKINKONTROLLERAD]
    drawn = {d["observation_id"] for d in draws}
    return Summary(
        ogranskade=len(ogranskade),
        okontrollerade=sum(1 for oid in ogranskade if not kontrollerad(oid)),
        maskinkontrollerade=len(maskin),
        i_ko=len(queue),
        ej_stickprovade=sum(1 for oid in maskin if oid not in drawn),
        sparrade=sorted(blocked),
    )


def next_step(s: Summary) -> Literal["förbered", "granska", "kvalitet", "klart"]:
    """Föreslå nästa steg: förbered, granska, kvalitet, annars klart."""
    if s.okontrollerade > 0:
        return "förbered"
    if s.i_ko > 0:
        return "granska"
    if s.ej_stickprovade > 0:
        return "kvalitet"
    return "klart"


def next_entry(queue: list[dict], current_id: str | None, skipped: set[str]) -> str | None:
    """Nästa icke överhoppade post efter `current_id`; None när kön är slut."""
    ids: list[str] = [e["observation_id"] for e in queue]
    start = ids.index(current_id) + 1 if current_id in ids else 0
    for oid in ids[start:]:
        if oid not in skipped:
            return oid
    return None
