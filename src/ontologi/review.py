"""Atomiska granskningsbeslut för observationer, signalement och identitetsförslag.

``original_sparat=True`` betyder att första originalet har sparats. Ett saknat
``original_*``-fält med denna markör betyder uttryckligen null; Neo4j kan inte
lagra null som egenskap. Markören måste därför följa med säkerhetskopian.
Länkgranskning ändrar endast kanten, aldrig observationens granskningsstatus.
"""
from __future__ import annotations

import math
import re
from datetime import UTC, datetime
from typing import Literal

from ontologi.config import NUMERISKA, SIGNALEMENT_TYPER
from ontologi.load_graph import slug
from ontologi.tider import NARHETER, RIKTNINGAR
from web_log import get_logger

GRANSKNINGSSTATUS = ("godkänd", "avvisad", "rättad")
_TID = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
TIDSTYPER = ("klockslag", "relativ", "saknas")
_TID_FALT = ("tid_typ", "tid_fran", "tid_till",
             "relation_riktning", "relation_narhet", "relation_ankare")
_LOG = get_logger("mordnatten")


def _nu() -> str:
    return datetime.now(UTC).isoformat()


def _status(status: str) -> None:
    if status not in ("godkänd", "avvisad"):
        raise ValueError("Status måste vara godkänd eller avvisad")


def _observation(tx, oid: str, *, tillat_inaktuell: bool = False) -> dict:
    # SET/REMOVE tar nodens exklusiva skrivlås till transaktionens slut, innan
    # original och status läses. Ingen tillfällig egenskap lämnas i grafen.
    tx.run("""
        MATCH (o:Observation {id:$id})
        SET o.__granskningslas = true REMOVE o.__granskningslas
    """, id=oid).consume()
    rows: list[dict] = tx.run("""
        MATCH (o:Observation {id:$id})
        OPTIONAL MATCH (o)-[:AVSER]->(h:Händelse)
        OPTIONAL MATCH (o)-[:PLATS]->(k:Kartplats)
        RETURN properties(o) AS o, h.id AS handelse_id, k.id AS kartplats_id
    """, id=oid).data()
    if not rows:
        _LOG.debug("Observation %s saknas; granskningen avbryts", oid)
        raise ValueError(f"Observationen saknas: {oid}")
    if rows[0]["o"].get("status") == "inaktuell" and not tillat_inaktuell:
        _LOG.debug("Observation %s är inaktuell; granskningen avbryts", oid)
        raise ValueError(f"Observationen är inaktuell: {oid}")
    return rows[0]


def _original(tx, oid: str, row: dict) -> None:
    if not row["o"].get("original_sparat"):
        values = {f"original_{key}": row["o"].get(key) for key in _TID_FALT}
        values.update({f"original_{key}": row[key] for key in ("handelse_id", "kartplats_id")})
        values["original_sparat"] = True
        tx.run("MATCH (o:Observation {id:$id}) SET o += $values", id=oid, values=values).consume()
        _LOG.debug("Observation %s: första originalet sparas med explicit null-markör", oid)


def _reviewed(tx, oid: str, status: str) -> None:
    tx.run("MATCH (o:Observation {id:$id}) SET o.status=$status, o.granskad_at=$at",
           id=oid, status=status, at=_nu()).consume()


def set_status(session, observation_id: str, status: str, *, tillat_inaktuell: bool = False) -> None:
    """Godkänn eller avvisa; en inaktuell uppgift får bara uttryckligen avvisas."""
    _status(status)

    def skriv(tx):
        row = _observation(tx, observation_id,
                           tillat_inaktuell=tillat_inaktuell and status == "avvisad")
        _reviewed(tx, observation_id, status)
        _LOG.debug("Observation %s: status %s -> %s", observation_id,
                   row["o"].get("status"), status)

    session.execute_write(skriv)


def _tid(tid: str | None) -> None:
    if tid is not None and (not isinstance(tid, str) or not _TID.fullmatch(tid)):
        raise ValueError("Tid måste anges som HH:MM eller null")


def _finns(tx, label: str, id: str) -> None:
    # label kommer bara från modulens fasta anrop, aldrig från användarindata.
    rows = tx.run(f"MATCH (n:{label} {{id:$id}}) RETURN n.id AS id", id=id).data()
    if not rows:
        raise ValueError(f"{label} saknas: {id}")


def _koppla(tx, oid: str, kind: str, label: str, id: str | None) -> None:
    # Relationstyp och etikett är fasta interna konstanter; alla värden är parametrar.
    tx.run(f"MATCH (:Observation {{id:$oid}})-[r:{kind}]->() DELETE r", oid=oid).consume()
    if id is not None:
        tx.run(f"MATCH (o:Observation {{id:$oid}}), (n:{label} {{id:$id}}) "
               f"MERGE (o)-[:{kind}]->(n)", oid=oid, id=id).consume()


def _relation(relation: dict | None) -> tuple[str, str, str | None]:
    """Validera en relativ tidsuppgift; ankaret får saknas men inte vara tomt."""
    if not isinstance(relation, dict):
        raise ValueError("En relativ tid kräver riktning och närhet")
    riktning, narhet, ankare = (relation.get(k) for k in ("riktning", "narhet", "ankare"))
    if riktning not in RIKTNINGAR:
        raise ValueError(f"Riktning måste vara en av {', '.join(RIKTNINGAR)}")
    if narhet not in NARHETER:
        raise ValueError(f"Närhet måste vara en av {', '.join(NARHETER)}")
    if ankare is not None and (not isinstance(ankare, str) or not ankare):
        raise ValueError("Ankaret måste vara ett händelse-id eller null")
    return str(riktning), str(narhet), ankare


def correct_observation(session, observation_id: str, *, tid_typ: str, tid_fran: str | None,
                        tid_till: str | None, relation: dict | None,
                        handelse_id: str | None, kartplats_id: str | None) -> None:
    """Rätta tidstyp, tid, händelse och plats och bevara första originalet, även null.

    ``klockslag`` kräver HH:MM-tider (``tid_fran`` <= ``tid_till``), ``relativ``
    kräver ``relation`` med riktning, närhet och ett ankare som finns som händelse
    (eller ``None``), ``saknas`` nollar all tid. Fält som inte hör till typen
    nollas, så läsvägen aldrig ser en blandning.
    """
    if tid_typ not in TIDSTYPER:
        raise ValueError(f"Tidstyp måste vara en av {', '.join(TIDSTYPER)}")
    riktning = narhet = ankare = None
    if tid_typ == "klockslag":
        _tid(tid_fran)
        _tid(tid_till)
        if tid_fran is None:
            raise ValueError("Ett klockslag kräver tid_fran")
        if tid_till is not None and tid_fran > tid_till:
            raise ValueError("tid_fran får inte vara senare än tid_till")
    else:
        tid_fran = tid_till = None
        if tid_typ == "relativ":
            riktning, narhet, ankare = _relation(relation)

    def skriv(tx):
        row = _observation(tx, observation_id)
        for label, id in (("Händelse", handelse_id), ("Kartplats", kartplats_id),
                          ("Händelse", ankare)):
            if id is not None:
                _finns(tx, label, id)
        _original(tx, observation_id, row)
        tx.run("""MATCH (o:Observation {id:$id})
                  SET o.tid_typ=$typ, o.tid_fran=$fran, o.tid_till=$till,
                      o.relation_riktning=$riktning, o.relation_narhet=$narhet,
                      o.relation_ankare=$ankare""",
               id=observation_id, typ=tid_typ, fran=tid_fran, till=tid_till,
               riktning=riktning, narhet=narhet, ankare=ankare).consume()
        _koppla(tx, observation_id, "AVSER", "Händelse", handelse_id)
        _koppla(tx, observation_id, "PLATS", "Kartplats", kartplats_id)
        _reviewed(tx, observation_id, "rättad")
        _LOG.debug("Observation %s: rättad tidstyp %s -> %s, tid %s–%s -> %s–%s, relation %s/%s/%s "
                   "-> %s/%s/%s, händelse %s -> %s, plats %s -> %s",
                   observation_id, row["o"].get("tid_typ"), tid_typ,
                   row["o"].get("tid_fran"), row["o"].get("tid_till"), tid_fran, tid_till,
                   row["o"].get("relation_riktning"), row["o"].get("relation_narhet"),
                   row["o"].get("relation_ankare"), riktning, narhet, ankare,
                   row["handelse_id"], handelse_id, row["kartplats_id"], kartplats_id)

    session.execute_write(skriv)


def _lankagare(tx, kind: str, from_id: str, to_id: str) -> None:
    # Vittnen är gemensamma för flera extraktioner. En historisk inaktuell
    # observation får inte låsa deras namngivna identitetsförslag.
    if kind == "SAMMA_PERSON":
        return
    if kind == "KAN_VARA":
        rows = tx.run("""
            MATCH (o:Observation)-[:OBSERVERADE]->(:ObserveradPerson {id:$id})
            RETURN o.id AS id, o.status AS status
        """, id=from_id).data()
        if not rows:
            raise ValueError("Den observerade personen saknar ägarobservation")
    if any(r["status"] == "inaktuell" for r in rows):
        _LOG.debug("Länk %s %s -> %s: inaktuell ägarobservation, ingen ändring",
                   kind, from_id, to_id)
        raise ValueError("Länken tillhör en inaktuell observation")


def set_link_status(session, kind: Literal["KAN_VARA", "SAMMA_PERSON"],
                    from_id: str, to_id: str,
                    status: Literal["godkänd", "avvisad"]) -> None:
    """Granska en befintlig kant; SAMMA_PERSON gäller bara namngivna vittnen."""
    _status(status)
    if kind not in ("KAN_VARA", "SAMMA_PERSON"):
        raise ValueError("Okänd länktyp")
    pattern = ("(a:ObserveradPerson {id:$from_id})-[r:KAN_VARA]->(b:Nyckelperson {id:$to_id})"
               if kind == "KAN_VARA" else
               "(a:Vittne {id:$from_id})-[r:SAMMA_PERSON]-(b:Vittne {id:$to_id})")

    def skriv(tx):
        if kind == "SAMMA_PERSON":
            from ontologi.identity_review import (
                approval_conflicts,
                lock_witnesses,
                rejection_conflicts,
            )

            lock_witnesses(tx)
            conflicts = approval_conflicts if status == "godkänd" else rejection_conflicts
            if conflicts(tx, from_id, to_id):
                raise ValueError("Länken saknas, har fel nodtyper eller strider mot tidigare identitetsbeslut")
        _lankagare(tx, kind, from_id, to_id)
        rows = tx.run(f"MATCH {pattern} SET r.status=$status, r.granskad_at=$at RETURN count(r) AS n",
                      from_id=from_id, to_id=to_id, status=status, at=_nu()).data()
        if not rows or not rows[0]["n"]:
            raise ValueError("Länken saknas eller har fel nodtyper")
        _LOG.debug("Länk %s %s -> %s granskad: %s", kind, from_id, to_id, status)

    session.execute_write(skriv)


def add_kan_vara(session, observerad_person_id: str, nyckelperson_id: str) -> None:
    """Godkänn förslag eller skapa en manuell kant med källmärkning."""
    def skriv(tx):
        _lankagare(tx, "KAN_VARA", observerad_person_id, nyckelperson_id)
        _finns(tx, "ObserveradPerson", observerad_person_id)
        _finns(tx, "Nyckelperson", nyckelperson_id)
        tx.run("""
            MATCH (p:ObserveradPerson {id:$pid}), (n:Nyckelperson {id:$nid})
            MERGE (p)-[r:KAN_VARA]->(n)
            ON CREATE SET r.kalla='granskning'
            SET r.status='godkänd', r.granskad_at=$at
        """, pid=observerad_person_id, nid=nyckelperson_id, at=_nu()).consume()
        _LOG.debug("KAN_VARA %s -> %s godkänd; källmärkning sätts bara vid skapande",
                   observerad_person_id, nyckelperson_id)

    session.execute_write(skriv)


def _tal(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def place_unknown_location(session, observation_id: str, *, namn: str,
                           lat: float, lon: float) -> str:
    """Placera uppgiften på en manuell kartplats och bevara originalkopplingen."""
    if not _tal(lat) or not -90 <= lat <= 90 or not _tal(lon) or not -180 <= lon <= 180:
        raise ValueError("Koordinater måste ligga inom −90..90 och −180..180")
    if not isinstance(namn, str) or not slug(namn):
        raise ValueError("Platsen måste ha ett namn med bokstäver eller siffror")
    pid: str = slug(namn)

    def skriv(tx):
        row = _observation(tx, observation_id)
        _original(tx, observation_id, row)
        tx.run("""
            MERGE (k:Kartplats {id:$id})
            ON CREATE SET k.namn=$namn, k.lat=$lat, k.lon=$lon, k.kalla='granskning'
        """, id=pid, namn=namn.strip(), lat=lat, lon=lon).consume()
        # Lås även befintlig kartplats innan koordinaterna jämförs. En referens
        # utan koordinater kan kompletteras, men får aldrig tyst flyttas.
        tx.run("""
            MATCH (k:Kartplats {id:$id})
            SET k.__granskningslas=true REMOVE k.__granskningslas
        """, id=pid).consume()
        plats = tx.run("MATCH (k:Kartplats {id:$id}) RETURN k.lat AS lat, k.lon AS lon",
                       id=pid).single()
        if any(plats[key] is not None and plats[key] != value
               for key, value in (("lat", lat), ("lon", lon))):
            _LOG.debug("Kartplats %s: koordinatkonflikt, befintligt (%s, %s), begärt (%s, %s)",
                       pid, plats["lat"], plats["lon"], lat, lon)
            raise ValueError("Platsen har andra koordinater; välj ett annat platsnamn")
        tx.run("MATCH (k:Kartplats {id:$id}) SET k.lat=$lat, k.lon=$lon",
               id=pid, lat=lat, lon=lon).consume()
        if plats["lat"] is None or plats["lon"] is None:
            # Dessa manuellt kompletterade koordinater måste också följa med
            # säkerhetskopian, även när referensnoden fanns sedan tidigare.
            tx.run("MATCH (k:Kartplats {id:$id}) SET k.kalla='granskning'", id=pid).consume()
        _koppla(tx, observation_id, "PLATS", "Kartplats", pid)
        _reviewed(tx, observation_id, "rättad")
        _LOG.debug("Observation %s: plats %s -> %s (%s, %s); originalet bevarat",
                   observation_id, row["kartplats_id"], pid, lat, lon)

    session.execute_write(skriv)
    return pid


def correct_signalement(session, observation_id: str, signalement_id: str, *,
                        typ: str, varde_text: str, min: float | None,
                        max: float | None, enhet: str | None) -> None:
    """Rätta en ägd Egenskap och granska observationen med första originalet kvar."""
    if typ not in SIGNALEMENT_TYPER or not isinstance(varde_text, str) or not varde_text.strip():
        raise ValueError("Signalementet måste ha en giltig typ och en värdetext")
    if any(v is not None and (not _tal(v) or v < 0) for v in (min, max)):
        raise ValueError("Signalementsgränser måste vara ändliga, icke-negativa tal eller null")
    if min is not None and max is not None and min > max:
        raise ValueError("Signalementets min får inte vara större än max")
    if typ in NUMERISKA:
        if enhet != NUMERISKA[typ]:
            raise ValueError(f"Enheten för {typ} måste vara {NUMERISKA[typ]}")
    elif min is not None or max is not None or enhet is not None:
        raise ValueError("Kategoriska signalement får inte ha numeriska gränser eller enhet")
    values = dict(typ=typ, varde_text=varde_text, min=min, max=max, enhet=enhet)

    def skriv(tx):
        row = _observation(tx, observation_id)
        rows = tx.run("""
            MATCH (:Observation {id:$oid})-[:OBSERVERADE]->(:ObserveradPerson)
                  -[:SIGNALEMENT]->(e:Egenskap {id:$eid})
            RETURN properties(e) AS e
        """, oid=observation_id, eid=signalement_id).data()
        if not rows:
            raise ValueError("Signalementet saknas eller tillhör en annan observation")
        original = rows[0]["e"]
        update = dict(values)
        if not original.get("original_sparat"):
            update.update({f"original_{key}": original.get(key) for key in values})
            update["original_sparat"] = True
        _original(tx, observation_id, row)
        tx.run("MATCH (e:Egenskap {id:$id}) SET e += $values",
               id=signalement_id, values=update).consume()
        _reviewed(tx, observation_id, "rättad")
        _LOG.debug("Observation %s: signalement %s rättat (%s -> %s); första originalet bevaras",
                   observation_id, signalement_id, original.get("typ"), typ)

    session.execute_write(skriv)
