"""Gemensamma läsverktyg för ontologin i Claude- och OpenAI-vägen."""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from typing import TYPE_CHECKING

from graph.viz import fetch_document_ego, normalize_uppslag_query, resolve_password
from web_log import get_logger

from .config import OntologiConfig, load_config
from .queries import fetch_observations, find_contradictions, timeline, with_effective_times
from .status import cypher
from .tool_text import (
    GRAF_INLEDNING,
    format_contradictions,
    format_document_context,
    format_timeline,
)

if TYPE_CHECKING:
    from neo4j import Driver, Session

_LOG = get_logger("ontologiverktyg")
_OFFLINE = "Kunskapsgrafen svarar inte — verktyget är otillgängligt. Använd search_archive."
_CLOCK = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
_STATUS_SLAG = ("tid", "plats", "signalement")
_DOCUMENT_RELATIONS = {"uppslag", "hanvisar_ut", "hanvisar_in", "forälder", "del"}


class GraphUnavailable(Exception):
    """Grafens läsverktyg kunde inte nå databasen."""


@lru_cache(maxsize=1)
def _driver() -> Driver:
    """Återanvänd anslutningspoolen inom processen."""
    from graph.driver_options import DRIVER_OPTIONS  # noqa: PLC0415
    from neo4j import GraphDatabase

    password = resolve_password()
    if not password:
        raise GraphUnavailable
    return GraphDatabase.driver(os.environ.get("NEO4J_URI", "bolt://localhost:7687"),
                                auth=(os.environ.get("NEO4J_USER", "neo4j"), password),
                                **DRIVER_OPTIONS)


@contextmanager
def open_session() -> Iterator[Session]:
    """Öppna en lässession och översätt anslutnings- och läsfel."""
    try:
        from neo4j.exceptions import DriverError, Neo4jError
    except ImportError as exc:
        raise GraphUnavailable from exc
    try:
        with _driver().session(default_access_mode="READ") as session:
            yield session
    except (DriverError, Neo4jError, OSError, ValueError) as exc:
        raise GraphUnavailable from exc


def _notice(text: str) -> str:
    return f"{GRAF_INLEDNING}\n\n{text}"


def _unavailable(tool: str, exc: GraphUnavailable) -> str:
    # Orsaksmeddelandet kan innehålla anslutningsdata.
    _LOG.warning("Ontologiverktyget %s är otillgängligt (%s)", tool,
                 type(exc.__cause__ or exc).__name__)
    return _notice(_OFFLINE)


def _config(tool: str) -> OntologiConfig | str:
    """Ontologins konfiguration, eller en notis när den inte kan läsas."""
    try:
        return load_config()
    except ValueError as exc:
        _LOG.warning("Ontologiverktyget %s: konfigurationen kan inte läsas (%s)", tool, exc)
        return _notice(f"Ontologins konfiguration kan inte läsas: {exc}")


def _event_error(handelse: str, cfg: OntologiConfig | None = None) -> str | None:
    if not handelse:
        return None
    ids = [item.id for item in (cfg or load_config()).handelser]
    if handelse in ids:
        return None
    return _notice(f"Okänd ankarhändelse. Giltiga id: {', '.join(ids)}.")


def _time_error(fran: str, till: str) -> str | None:
    if any(value and not _CLOCK.fullmatch(value) for value in (fran, till)):
        return _notice("Ange fran och till som klockslag i formatet HH:MM.")
    if fran and till and fran > till:
        return _notice("Sluttiden får inte ligga före starttiden.")
    return None


def _within_window(row: dict, fran: str, till: str) -> bool:
    """Överlappar radens effektiva tid (uttalad eller härledd) fönstret?"""
    start = row.get("tid_eff_fran")
    return bool(start and (not till or start <= till)
                and (not fran or (row.get("tid_eff_till") or start) >= fran))


def _matches_witness(row: dict, name: str) -> bool:
    witness = row.get("vittne") or {}
    return witness.get("typ") == "vittne" and name in (witness.get("namn") or "").casefold()


def tool_timeline(*, handelse: str = "", vittne: str = "", nyckelperson: str = "",
                  fran: str = "", till: str = "", bara_granskade: bool = False) -> str:
    """Returnera tidsatta observationer för händelse, vittne och tidsfönster.

    Relativa uppgifter får sin härledda tid ur aktuella händelsefönster och
    filtreras och sorteras på den.
    """
    cfg = _config("timeline")
    if isinstance(cfg, str):
        return cfg
    if error := _event_error(handelse, cfg) or _time_error(fran, till):
        return error
    try:
        with open_session() as session:
            rows = fetch_observations(session, handelse_id=handelse or None,
                                      nyckelperson_id=nyckelperson or None,
                                      bara_granskade=bara_granskade)
    except GraphUnavailable as exc:
        return _unavailable("timeline", exc)
    name = vittne.strip().casefold()
    if name:
        rows = [row for row in rows if _matches_witness(row, name)]
    rows = with_effective_times(rows, cfg)
    if fran or till:
        rows = [row for row in rows if _within_window(row, fran, till)]
    tidsatta = timeline(rows)
    _LOG.debug("timeline: %d tidsatta (%d härledda) av %d valda observationer "
               "(händelse=%s, fönster=%s–%s, granskade=%s)",
               len(tidsatta), sum(1 for r in tidsatta if r["tid_harledd"]), len(rows),
               handelse or "alla", fran or "-", till or "-", bara_granskade)
    return format_timeline(tidsatta, rubrik="Tidslinje för mordnatten")


def tool_contradictions(*, handelse: str = "", slag: str = "", bara_granskade: bool = False) -> str:
    """Returnera motsägelsepar ur de valda observationerna.

    Tidsmotsägelser gäller bara uttalade klockslag; härledda tider visas märkta
    i paren men jämförs aldrig.
    """
    cfg = _config("find_contradictions")
    if isinstance(cfg, str):
        return cfg
    if error := _event_error(handelse, cfg):
        return error
    if slag and slag not in _STATUS_SLAG:
        return _notice(f"Okänt slag. Välj mellan {', '.join(_STATUS_SLAG)}.")
    try:
        with open_session() as session:
            rows = fetch_observations(session, handelse_id=handelse or None,
                                      bara_granskade=bara_granskade)
    except GraphUnavailable as exc:
        return _unavailable("find_contradictions", exc)
    pairs = find_contradictions(rows, cfg)
    if slag:
        pairs = [pair for pair in pairs if pair["slag"] == slag]
    _LOG.debug("find_contradictions: %d par från %d observationer (händelse=%s, slag=%s)",
               len(pairs), len(rows), handelse or "alla", slag or "alla")
    rows = with_effective_times(rows, cfg)
    return format_contradictions(pairs, {row["id"]: row for row in rows})


_DOC_UPPSLAG_COUNTS = """
MATCH (d:Dokument {stem: $stem})-[:INGÅR_I]->(u:Uppslag)
OPTIONAL MATCH (u)<-[:INGÅR_I]-(andra:Dokument) WHERE andra <> d
RETURN u.kod AS kod, count(DISTINCT andra) AS antal
"""
_DOC_STATUS_COUNTS = cypher("""
MATCH (:Dokument {stem: $stem})-[:HAR_SIDA]->(:Sida)<-[:KÄLLA]-(o:Observation)
RETURN coalesce(o.status, @OGRANSKAD) AS status, count(DISTINCT o) AS antal
""")


def _source_missing(source: str) -> str:
    display = " ".join(source.split())[:300]
    return _notice(f"Källan finns inte i grafen: {display}. "
                   "Använd exakt source-värdet från search_archive.")


def tool_document_context(*, source: str) -> str:
    """Hämta dokumentkontext för det exakta filnamnet i en sökträff."""
    if not source.endswith(".txt") or len(source) <= 4:
        return _source_missing(source)
    stem = source[:-4]
    try:
        with open_session() as session:
            doc, rows = fetch_document_ego(session, stem)
            if doc is None:
                return _source_missing(source)
            uppslag = {r["kod"]: r["antal"] for r in session.run(_DOC_UPPSLAG_COUNTS, stem=stem)}
            statuses = {r["status"]: r["antal"] for r in session.run(_DOC_STATUS_COUNTS, stem=stem)}
    except GraphUnavailable as exc:
        return _unavailable("document_context", exc)
    relations = []
    for row in rows:
        kind = row["kind"]
        if kind == "uppslag":
            relations.append({**row, "antal_andra": uppslag.get(row["kod"], 0)})
        elif kind in _DOCUMENT_RELATIONS:
            relations.append(row)
    _LOG.debug("document_context: %d relationer och %d observationer",
               len(relations), sum(statuses.values()))
    return format_document_context({"document": doc, "relations": relations, "status_counts": statuses})


_HANDELSE_STEMS = cypher("""
MATCH (:Händelse {id: $handelse})<-[:AVSER]-(o:Observation)-[:KÄLLA]->(:Sida)<-[:HAR_SIDA]-(d:Dokument)
WHERE coalesce(o.status, @OGRANSKAD) IN @AKTIVA
RETURN DISTINCT d.stem AS stem
""")
_UPPSLAG_STEMS = """
MATCH (d:Dokument)-[:INGÅR_I]->(u:Uppslag)
WHERE replace(replace(toUpper(u.kod), '-', ''), ' ', '') = $uppslag
RETURN DISTINCT d.stem AS stem
"""


def stems_for_filter(*, handelse: str = "", uppslag: str = "") -> set[str] | None:
    """Hämta dokumentstammar i snittet av valda filter, eller None utan filter."""
    uppslag = normalize_uppslag_query(uppslag)
    if not handelse and not uppslag:
        return None
    with open_session() as session:
        match: set[str] | None = None
        if handelse:
            match = {row["stem"] for row in session.run(_HANDELSE_STEMS, handelse=handelse)}
        if uppslag:
            stems = {row["stem"] for row in session.run(_UPPSLAG_STEMS, uppslag=uppslag)}
            match = stems if match is None else match & stems
        return match
