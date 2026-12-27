"""Export och atomisk återställning av mordnattens granskning i Neo4j.

Kopian innehåller granskningsbeslut och rättningar, aldrig dokumenttexter.
Råextraktioner och dokumentlager återläses separat före återställningen.
"""
from __future__ import annotations

import json
import math
import os
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeGuard

import errors_log
from graph.review_service import connect_graph
from ontologi.identity_review import approval_conflicts, lock_witnesses, rejection_conflicts
from ontologi.status import AVVISAD, GODKAND, INAKTUELL, MANSKLIGT_GRANSKADE, lista
from ontologi.tider import NARHETER, RIKTNINGAR
from ontologi.vittnen import (
    aterstall_bekraftelse,
    aterstall_byte,
    aterstall_namn,
    export_beslut,
    validera_beslut,
)
from operations.context import ensure_terminal_context
from operations.exceptions import OperationFailed

_STATUS = tuple(lista(MANSKLIGT_GRANSKADE))
VERSION = 2
# Tidsmodellen (uppgift 5): typ, klockslag och relativ tid; versionen höjdes till 2
# när fälten tillkom, eftersom en version 1-kopia saknar dem och inte kan återställa dem.
_TID_FIELDS = ("tid_fran", "tid_till", "tid_typ",
               "relation_riktning", "relation_narhet", "relation_ankare")
_LINK_FIELDS = ("handelse_id", "kartplats_id")
_OBS_FIELDS = (*_TID_FIELDS[:2], *_LINK_FIELDS, *_TID_FIELDS[2:])
_SIG_FIELDS = ("typ", "varde_text", "min", "max", "enhet")
_GROUPS = ("observationer", "signalement", "kan_vara", "samma_person", "kartplatser",
           "vittnesbyten", "vittnesnamn", "vittnesbekraftelser")
_IDENTITY_FIELDS = ("beslutsorsak", "belagg_stem", "belagg_sida", "belagg_observation_id")

_EXPORT_OBS = """
MATCH (o:Observation) WHERE o.status IN $status
OPTIONAL MATCH (o)-[:AVSER]->(h:Händelse)
OPTIONAL MATCH (o)-[:PLATS]->(k:Kartplats)
RETURN properties(o) AS props, h.id AS handelse_id, k.id AS kartplats_id
ORDER BY o.id
"""
_EXPORT_SIG = """
MATCH (o:Observation)-[:OBSERVERADE]->(:ObserveradPerson)-[:SIGNALEMENT]->(e:Egenskap)
WHERE o.status IN $status AND e.original_sparat = true
RETURN properties(e) AS props, o.id AS observation_id ORDER BY e.id
"""
_EXPORT_PLACES = """
MATCH (k:Kartplats {kalla: 'granskning'})
RETURN k.id AS id, k.namn AS namn, k.lat AS lat, k.lon AS lon ORDER BY k.id
"""


def _properties(props: dict, fields: tuple[str, ...]) -> dict:
    """Bevara även ursprungliga null när markören anger att originalet sparats."""
    result = {key: props.get(key) for key in fields}
    if props.get("original_sparat"):
        result["original_sparat"] = True
        result.update({f"original_{key}": props.get(f"original_{key}") for key in fields})
    else:
        result.update({f"original_{key}": props[f"original_{key}"]
                       for key in fields if f"original_{key}" in props})
    return result


def export_review(session) -> dict:
    """Läs granskningsbeslut, original och manuella platser i en lästransaktion."""
    def _read(tx):
        data: dict[str, Any] = {"version": VERSION, "exporterad": datetime.now(UTC).isoformat()}
        observationer = []
        for row in tx.run(_EXPORT_OBS, status=list(_STATUS)).data():
            p = row["props"]
            o = {"id": p["id"], "status": p["status"], "granskad_at": p.get("granskad_at")}
            o.update(_properties(p, _OBS_FIELDS))
            o.update({key: row[key] for key in ("handelse_id", "kartplats_id")})
            observationer.append(o)
        data["observationer"] = observationer
        data["signalement"] = [
            {"id": row["props"]["id"], "observation_id": row["observation_id"],
             **_properties(row["props"], _SIG_FIELDS)}
            for row in tx.run(_EXPORT_SIG, status=list(_STATUS)).data()
        ]
        for group, kind, source, target in (
            ("kan_vara", "KAN_VARA", "ObserveradPerson", "Nyckelperson"),
            ("samma_person", "SAMMA_PERSON", "Vittne", "Vittne"),
        ):
            # Typerna kommer enbart från den fasta listan ovan, aldrig kopian.
            query = f"""
            MATCH (a:{source})-[r:{kind}]->(b:{target}) WHERE r.status IN $status
            RETURN a.id AS from_id, b.id AS to_id, r.status AS status,
                   r.granskad_at AS granskad_at, r.kalla AS kalla,
                   r.beslutsorsak AS beslutsorsak, r.belagg_stem AS belagg_stem,
                   r.belagg_sida AS belagg_sida, r.belagg_observation_id AS belagg_observation_id
            ORDER BY from_id, to_id
            """
            data[group] = [{k: v for k, v in row.items() if v is not None or k not in _IDENTITY_FIELDS}
                           for row in tx.run(query, status=list(_STATUS)).data()]
        data["kartplatser"] = tx.run(_EXPORT_PLACES).data()
        data.update(export_beslut(tx))
        return data

    result: dict = session.execute_read(_read)
    return result


def _validate(data: dict) -> None:
    """Avvisa fel version, status och struktur innan en skrivtransaktion öppnas."""
    if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != VERSION:
        raise ValueError(f"Okänd version av granskningskopian (version {VERSION} krävs; äldre kopior "
                         "saknar tidsmodellen och måste tas om).")
    _timestamp(data.get("exporterad"))
    for group in _GROUPS:
        rows = data.get(group, [])
        if not isinstance(rows, list):
            raise ValueError(f"{group} måste vara en lista.")
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError(f"Ogiltig post i {group}.")
            ids: tuple[str, ...] = ("from_id", "to_id") if group in ("kan_vara", "samma_person") else ("id",)
            if group == "signalement":
                ids += ("observation_id",)
            if any(not isinstance(row.get(k), str) or not row[k] for k in ids):
                raise ValueError(f"Id saknas i {group}.")
            statuses = _STATUS if group == "observationer" else (GODKAND, AVVISAD)
            if group in ("observationer", "kan_vara", "samma_person") and row.get("status") not in statuses:
                raise ValueError(f"Ogiltig granskningsstatus i {group}.")
            if group == "observationer" and any(k not in row for k in _OBS_FIELDS):
                raise ValueError("Observationen saknar aktuella tider eller kopplingar.")
            if row.get("granskad_at") is not None:
                _timestamp(row["granskad_at"])
            if "original_sparat" in row and type(row["original_sparat"]) is not bool:
                raise ValueError("original_sparat måste vara en boolesk markör.")
            if group == "observationer":
                for prefix in ("", "original_"):
                    start, end = (row.get(f"{prefix}{k}") for k in _OBS_FIELDS[:2])
                    for time in (start, end):
                        if time is not None and (not isinstance(time, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", time)):
                            raise ValueError("Tid måste anges som HH:MM eller null.")
                    if start is not None and end is not None and start > end:
                        raise ValueError("Sluttiden får inte vara före starttiden.")
                    for key in _LINK_FIELDS:
                        value = row.get(f"{prefix}{key}")
                        if value is not None and (not isinstance(value, str) or not value):
                            raise ValueError("Händelse och plats måste vara id eller null.")
                    for key, tillatna, namn in (
                            ("tid_typ", ("klockslag", "relativ", "saknas"), "tidstyp"),
                            ("relation_riktning", RIKTNINGAR, "riktning"),
                            ("relation_narhet", NARHETER, "närhet")):
                        value = row.get(f"{prefix}{key}")
                        if value is not None and value not in tillatna:
                            raise ValueError(f"Ogiltig {namn} {value!r}; tillåtna: {', '.join(tillatna)}.")
                    ankare = row.get(f"{prefix}relation_ankare")
                    if ankare is not None and (not isinstance(ankare, str) or not ankare):
                        raise ValueError("Ankaret måste vara ett händelse-id eller null.")
            if group == "kartplatser":
                for key, limit in (("lat", 90), ("lon", 180)):
                    value = row.get(key)
                    if not _finite_number(value) or not -limit <= value <= limit:
                        raise ValueError(f"Ogiltig koordinat: {key}.")
                if not isinstance(row.get("namn"), str) or not row["namn"].strip():
                    raise ValueError("Kartplatsen saknar namn.")
            if group == "signalement":
                for prefix in ("", "original_"):
                    for key in ("min", "max"):
                        value = row.get(f"{prefix}{key}")
                        if value is not None and not _finite_number(value):
                            raise ValueError("Signalementets intervall måste vara ändliga tal eller null.")
            if group == "samma_person":
                for key in ("beslutsorsak", "belagg_stem", "belagg_observation_id"):
                    value = row.get(key)
                    if value is not None and (not isinstance(value, str) or not value):
                        raise ValueError(f"Ogiltig egenskap {key} i samma_person.")
                page = row.get("belagg_sida")
                if page is not None and (type(page) is not int or page < 1):
                    raise ValueError("Ogiltigt sidnummer för identitetsbelägg.")
            # SET += får bara skalära egenskaper, aldrig nästlade kartor/listor.
            fields = (*_OBS_FIELDS, *_SIG_FIELDS, "granskad_at", "kalla", "namn", "lat", "lon")
            for key in (*fields, *(f"original_{k}" for k in fields)):
                if key in row and row[key] is not None and not isinstance(row[key], (str, int, float, bool)):
                    raise ValueError(f"Ogiltig egenskap {key} i {group}.")

    validera_beslut(data)


def _finite_number(value: Any) -> TypeGuard[int | float]:
    return type(value) in (int, float) and math.isfinite(value)


def _timestamp(value: Any) -> None:
    """Kräv en ISO-tidsstämpel, inte ett datum utan klockslag."""
    if not isinstance(value, str) or "T" not in value:
        raise ValueError("Ogiltig ISO-tidsstämpel i kopian.")
    try:
        datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("Ogiltig ISO-tidsstämpel i kopian.") from exc


def _restore_properties(row: dict, fields: tuple[str, ...]) -> dict:
    """Ersätt också saknade originalfält: frånvaro i Neo4j betyder null."""
    return {**{key: row.get(key) for key in fields},
            **{f"original_{key}": row.get(f"original_{key}") for key in fields},
            "original_sparat": row.get("original_sparat")}


def _restore_identity(tx, row: dict) -> bool:
    a, b = sorted((row["from_id"], row["to_id"]))
    conflicts = approval_conflicts if row["status"] == GODKAND else rejection_conflicts
    if conflicts(tx, a, b):
        return False
    params = {"a": a, "b": b}
    record = tx.run("""MATCH (a:Vittne {id:$a}), (b:Vittne {id:$b})
        OPTIONAL MATCH (a)-[r:SAMMA_PERSON]-(b) RETURN count(r) AS n""", **params).single()
    if record is None:
        return False
    if record["n"]:
        clause = "MATCH (a)-[r:SAMMA_PERSON]-(b)"
    elif row.get("kalla") == "granskning":
        clause = "MERGE (a)-[r:SAMMA_PERSON]->(b)"
    else:
        return False
    props = {k: row.get(k) for k in ("status", "granskad_at", "kalla", *_IDENTITY_FIELDS)}
    tx.run("MATCH (a:Vittne {id:$a}), (b:Vittne {id:$b}) " + clause + " SET r += $props",
           props=props, **params).consume()
    return True


def restore_review(session, data: dict) -> dict[str, int]:
    """Återställ hela kopian i en transaktion; inaktuella observationer skyddas.

    Saknade objekt och inaktuella observationer räknas i ``saknas`` och skapas
    aldrig. Endast manuella kartplatser och manuella KAN_VARA får återskapas.
    """
    _validate(data)

    def _write(tx):
        counts = dict.fromkeys((*_GROUPS, "saknas"), 0)
        if any(data.get(g) for g in ("samma_person", "vittnesbyten", "vittnesnamn",
                                          "vittnesbekraftelser")):
            lock_witnesses(tx)
        # Vittnena först: ett byte kan skapa posten som de andra besluten gäller.
        for group, aterstall in (("vittnesbyten", aterstall_byte), ("vittnesnamn", aterstall_namn),
                                  ("vittnesbekraftelser", aterstall_bekraftelse)):
            for row in data.get(group, []):
                counts[group if aterstall(tx, row) else "saknas"] += 1
        for row in data.get("kartplatser", []):
            tx.run("""
                MERGE (k:Kartplats {id: $id})
                SET k.namn=$namn, k.lat=$lat, k.lon=$lon, k.kalla='granskning'
                """, **{k: row.get(k) for k in ("id", "namn", "lat", "lon")}).consume()
            counts["kartplatser"] += 1
        for row in data.get("observationer", []):
            found = tx.run("""
                MATCH (o:Observation {id:$id}) WHERE o.status <> $inaktuell
                OPTIONAL MATCH (h:Händelse {id:$handelse_id})
                OPTIONAL MATCH (k:Kartplats {id:$kartplats_id})
                WITH o, h, k WHERE ($handelse_id IS NULL OR h IS NOT NULL)
                    AND ($kartplats_id IS NULL OR k IS NOT NULL)
                RETURN o.id AS id
                """, id=row["id"], handelse_id=row["handelse_id"],
                           kartplats_id=row["kartplats_id"], inaktuell=INAKTUELL).data()
            if not found:
                counts["saknas"] += 1
                continue
            props = _restore_properties(row, _TID_FIELDS)
            props.update({f"original_{key}": row.get(f"original_{key}")
                          for key in _LINK_FIELDS})
            props.update(status=row["status"], granskad_at=row.get("granskad_at"))
            tx.run("MATCH (o:Observation {id:$id}) SET o += $props",
                   id=row["id"], props=props).consume()
            tx.run("""
                MATCH (o:Observation {id:$id})
                OPTIONAL MATCH (o)-[r:AVSER|PLATS]->() DELETE r
                """, id=row["id"]).consume()
            for kind, label, key in (("AVSER", "Händelse", "handelse_id"),
                                     ("PLATS", "Kartplats", "kartplats_id")):
                if row[key] is not None:
                    tx.run(f"MATCH (o:Observation {{id:$id}}), (n:{label} {{id:$target}}) "
                           f"MERGE (o)-[:{kind}]->(n)", id=row["id"], target=row[key]).consume()
            counts["observationer"] += 1
        for row in data.get("signalement", []):
            found = tx.run("""
                MATCH (o:Observation {id:$observation_id})-[:OBSERVERADE]->(:ObserveradPerson)
                      -[:SIGNALEMENT]->(e:Egenskap {id:$id})
                WHERE o.status <> $inaktuell
                SET e += $props RETURN e.id AS id
                """, id=row["id"], observation_id=row["observation_id"],
                           props=_restore_properties(row, _SIG_FIELDS), inaktuell=INAKTUELL).data()
            counts["signalement" if found else "saknas"] += 1
        for group, kind, source, target in (
            ("kan_vara", "KAN_VARA", "ObserveradPerson", "Nyckelperson"),
            ("samma_person", "SAMMA_PERSON", "Vittne", "Vittne"),
        ):
            group_rows = data.get(group, [])
            if group == "samma_person":
                group_rows = sorted(group_rows, key=lambda row: row["status"] != AVVISAD)
            for row in group_rows:
                if group == "samma_person":
                    counts["samma_person" if _restore_identity(tx, row) else "saknas"] += 1
                    continue
                start = ("MATCH (o:Observation)-[:OBSERVERADE]->(a:ObserveradPerson {id:$from_id}) "
                         "WHERE o.status <> $inaktuell WITH DISTINCT a " if group == "kan_vara"
                         else f"MATCH (a:{source} {{id:$from_id}}) ")
                manual = group == "kan_vara" and row.get("kalla") == "granskning"
                action = "MERGE" if manual else "MATCH"
                found = tx.run(start + f"MATCH (b:{target} {{id:$to_id}}) "
                               f"{action} (a)-[r:{kind}]->(b) "
                               "SET r.status=$status, r.granskad_at=$granskad_at, r.kalla=$kalla "
                               "RETURN r.status AS status",
                               inaktuell=INAKTUELL,
                               **{k: row.get(k) for k in ("from_id", "to_id", "status", "granskad_at", "kalla")}).data()
                counts[group if found else "saknas"] += 1
        return counts

    result: dict[str, int] = session.execute_write(_write)
    return result


def _summary(counts: dict[str, int]) -> str:
    return ", ".join(f"{n} {kind}" for kind, n in counts.items())


def run_neo4j_backup(*, uri: str, user: str, out_dir: Path, context=None) -> int:
    """Skriv en tidsstämplad JSON-kopia utan att skriva över en befintlig fil."""
    ctx = ensure_terminal_context(context)
    ctx.check_cancelled()
    try:
        with connect_graph(uri=uri, user=user) as driver, driver.session() as session:
            data = export_review(session)
        ctx.check_cancelled()
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"granskning-{datetime.now(UTC):%Y%m%d-%H%M%S}.json"
        serialized = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        # Publicera endast den färdigskrivna filen. Hårdlänken skapas atomiskt
        # och vägrar skriva över en annan kopia från samma sekund.
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=out_dir,
                                         prefix=".granskning-", suffix=".tmp", delete=False) as f:
            temporary = Path(f.name)
            try:
                f.write(serialized)
                f.flush()
                os.fsync(f.fileno())
                ctx.check_cancelled()
                os.link(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
        ctx.log(f"Säkerhetskopia: {path} — {_summary({k: len(data.get(k, [])) for k in _GROUPS})}")
        ctx.log("Endast granskningsbeslut exporterades; ogranskade och inaktuella observationer utelämnades.", level="debug")
    except (OSError, ValueError) as exc:
        errors_log.log_error("neo4j-backup", str(out_dir), str(exc))
        raise OperationFailed(f"Säkerhetskopieringen misslyckades: {exc}") from exc
    return 0


def run_neo4j_restore(*, uri: str, user: str, file: Path, context=None) -> int:
    """Validera filen före anslutning och återställ allt i samma transaktion."""
    ctx = ensure_terminal_context(context)
    ctx.check_cancelled()
    try:
        data = json.loads(Path(file).read_text(encoding="utf-8"))
        _validate(data)
        ctx.check_cancelled()
        with connect_graph(uri=uri, user=user) as driver, driver.session() as session:
            counts = restore_review(session, data)
        ctx.log(f"Återställde {file} — {_summary(counts)}")
        if counts["saknas"]:
            ctx.log(f"{counts['saknas']} poster hoppades över: objekt/kopplingar saknas "
                    "eller observationen är inaktuell; inga gamla observationer återskapades.", level="warning")
        ctx.log("Återställningen använde en transaktion; manuella platser återställdes före kopplingar.", level="debug")
    except (OSError, ValueError) as exc:
        errors_log.log_error("neo4j-restore", str(file), str(exc))
        raise OperationFailed(f"Återställningen misslyckades: {exc}") from exc
    return 0
