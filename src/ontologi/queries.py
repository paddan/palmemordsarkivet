"""Läs observationer ur ontologin och bygg tidslinje och analyser.

Grafen bär bara den uttalade tidsmodellen (``tid_typ``, klockslag och relation).
Härledda klockslag för relativa uppgifter räknas vid läsningen av
``with_effective_times`` ur aktuella händelsefönster och sparas aldrig.
"""
from __future__ import annotations

import math
from collections import defaultdict
from typing import TYPE_CHECKING, cast

from ontologi.tider import effektiv_tid_harledning

if TYPE_CHECKING:
    from ontologi.config import OntologiConfig

from ontologi.status import AKTIVA, AVVISAD, GODKAND, MANSKLIGT_GODKANDA, UTESLUTNA, cypher, lista

HAVERSINE_R = 6_371_000
_KATEGORIER = ("kroppsbyggnad", "hår", "klädsel", "färg", "övrigt")
_GILTIGA_STATUSAR = AKTIVA

_OBSERVATIONER_CYPHER = cypher("""
MATCH (o:Observation)-[:KÄLLA]->(s:Sida)
WHERE ($med_inaktuella OR NOT o.status IN $uteslutna)
  AND (NOT $bara_granskade OR o.status IN $godkanda)
  AND ($stem IS NULL OR s.stem = $stem)
OPTIONAL MATCH (d:Dokument)-[:HAR_SIDA]->(s)
OPTIONAL MATCH (o)-[:AVSER]->(h:Händelse)
WITH o, s, d, h
WHERE $handelse_id IS NULL OR h.id = $handelse_id
OPTIONAL MATCH (o)-[:PLATS]->(k:Kartplats)
OPTIONAL MATCH (o)-[:LÄMNAD_AV]->(v)
// Vittnet är avgjort när en människa har bytt det, rättat namnet eller bekräftat det.
WITH o, s, d, h, k, v, (o.vittne_rattat_at IS NOT NULL OR v.namn_rattat_at IS NOT NULL
                        OR v.bekraftat_at IS NOT NULL) AS avgjort
OPTIONAL MATCH (o)-[:SAMMA_UPPGIFT]-(su:Observation)
OPTIONAL MATCH (v)-[sp:SAMMA_PERSON]-(v2:Vittne)
OPTIONAL MATCH (o)-[:OBSERVERADE]->(p:ObserveradPerson)
OPTIONAL MATCH (p)-[:SIGNALEMENT]->(e:Egenskap)
OPTIONAL MATCH (p)-[kv:KAN_VARA]->(n:Nyckelperson)
WITH o, s, d, h, k, v, avgjort, collect(DISTINCT su.id) AS samma_uppgift,
     collect(DISTINCT CASE WHEN v2 IS NULL THEN null ELSE
       {id: v2.id, namn: v2.namn, status: sp.status} END) AS vittneskopplingar,
     collect(DISTINCT CASE WHEN p IS NULL THEN null ELSE
       {id: p.id, beskrivning: p.beskrivning} END) AS personer,
     collect(DISTINCT CASE WHEN p IS NULL OR e IS NULL THEN null ELSE
       {person_id: p.id, id: e.id, typ: e.typ, varde_text: e.varde_text,
        min: e.min, max: e.max, enhet: e.enhet} END) AS egenskaper,
     collect(DISTINCT CASE WHEN p IS NULL OR n IS NULL THEN null ELSE
       {person_id: p.id, id: n.id, namn: n.namn, status: kv.status} END) AS kandidater
WHERE ($nyckelperson_id IS NULL OR any(kandidat IN kandidater
                                        WHERE kandidat.id = $nyckelperson_id
                                          AND kandidat.status <> @AVVISAD))
RETURN o.id AS id, o.status AS status, o.granskad_at AS granskad_at,
       o.tid_typ AS tid_typ, o.tid_fran AS tid_fran, o.tid_till AS tid_till,
       o.tid_text AS tid_text, o.relation_riktning AS relation_riktning,
       o.relation_narhet AS relation_narhet, o.relation_ankare AS relation_ankare,
       o.original_sparat AS original_sparat, o.original_tid_typ AS original_tid_typ,
       o.original_tid_fran AS original_tid_fran, o.original_tid_till AS original_tid_till,
       o.original_relation_riktning AS original_relation_riktning,
       o.original_relation_narhet AS original_relation_narhet,
       o.original_relation_ankare AS original_relation_ankare,
       o.osakerhet AS osakerhet, o.utdrag AS utdrag, o.plats_ra AS plats_ra,
       CASE WHEN k IS NULL THEN null ELSE
         {id: k.id, namn: k.namn, lat: k.lat, lon: k.lon} END AS plats,
       CASE WHEN h IS NULL THEN null ELSE
         {id: h.id, namn: h.namn, ordning: h.ordning} END AS handelse,
       CASE WHEN v IS NULL THEN null ELSE
         {id: v.id, namn: v.namn, kategori: v.kategori, roll: v.roll,
          namn_kalla: v.namn_kalla, namn_ocr: v.namn_ocr,
          namn_original: v.original_namn,
          osakert: coalesce(o.vittne_osakert, false) AND NOT avgjort,
          avgjort: avgjort, bekraftat: v.bekraftat_at IS NOT NULL,
          typ: CASE WHEN v:MaskadUppgift THEN 'maskad' ELSE 'vittne' END} END AS vittne,
       vittneskopplingar, samma_uppgift, s.stem AS stem, s.sida AS sida, d.nr AS nr, d.titel AS titel,
       personer, egenskaper, kandidater
ORDER BY o.id
""")


def _las(tx, query: str, **params) -> list[dict]:
    """Kör en läsfråga med parametrar, även för vanliga Neo4j-sessioner."""
    return cast(list[dict], tx.run(query, **params).data())


def fetch_observations(
    session, *, handelse_id: str | None = None, stem: str | None = None,
    nyckelperson_id: str | None = None, bara_granskade: bool = False,
    med_inaktuella: bool = False,
) -> list[dict]:
    """Hämta en formad rad per observation; läsningen ändrar inte grafen."""
    params = {"handelse_id": handelse_id, "stem": stem,
              "nyckelperson_id": nyckelperson_id, "bara_granskade": bara_granskade,
              "med_inaktuella": med_inaktuella,
              "uteslutna": lista(UTESLUTNA), "godkanda": lista(MANSKLIGT_GODKANDA)}
    data = session.execute_read(lambda tx: _las(tx, _OBSERVATIONER_CYPHER, **params))
    result = []
    for row in data:
        witness = row.get("vittne")
        if witness is None:
            witness = {"id": None, "namn": None, "kategori": "okänd", "roll": None,
                       "typ": "okänd", "namn_kalla": None, "namn_ocr": None,
                       "samma_person": []}
        else:
            witness = dict(witness)
            masked = witness.get("typ") == "maskad"
            witness["namn"] = None if masked else witness.get("namn")
            # Sidans stavning av ett maskat vittne får aldrig nå läsaren.
            witness["namn_ocr"] = None if masked else witness.get("namn_ocr")
            witness["osakert"] = not masked and bool(witness.get("osakert"))
            witness["namn_original"] = None if masked else witness.get("namn_original")
            witness["namn_kalla"] = None if masked else witness.get("namn_kalla")
            witness["samma_person"] = [] if masked else [
                dict(link) for link in row.get("vittneskopplingar", []) if link
            ]
        people = {p["id"]: {**p, "signalement": [], "kan_vara": []}
                  for p in row.get("personer", []) if p and p.get("id")}
        for prop in row.get("egenskaper", []):
            if prop and prop.get("person_id") in people:
                people[prop["person_id"]]["signalement"].append({k: prop.get(k) for k in
                    ("id", "typ", "varde_text", "min", "max", "enhet")})
        for candidate in row.get("kandidater", []):
            if candidate and candidate.get("person_id") in people:
                people[candidate["person_id"]]["kan_vara"].append({k: candidate.get(k) for k in
                    ("id", "namn", "status")})
        relation = None
        if any(row.get(f"relation_{k}") for k in ("riktning", "narhet", "ankare")):
            relation = {k: row.get(f"relation_{k}") for k in ("riktning", "narhet", "ankare")}
        original = None
        if row.get("original_sparat"):
            original = {k: row.get(f"original_{k}") for k in (
                "tid_typ", "tid_fran", "tid_till",
                "relation_riktning", "relation_narhet", "relation_ankare")}
        result.append({k: row.get(k) for k in (
            "id", "status", "granskad_at", "tid_typ", "tid_fran", "tid_till", "tid_text",
            "osakerhet", "utdrag", "plats_ra", "plats", "handelse")}
            | {"relation": relation, "original": original,
               "vittne": witness, "stem": row.get("stem"), "sida": row.get("sida"),
               "nr": row.get("nr"), "titel": row.get("titel"),
               "observerade": list(people.values()),
               "samma_uppgift": list(row.get("samma_uppgift") or [])})
    return result


def with_effective_times(rows: list[dict], cfg: OntologiConfig) -> list[dict]:
    """Lägg till effektiv tid per rad: uttalat klockslag eller härledd tid.

    Ger nya rader med ``tid_eff_fran``, ``tid_eff_till``, ``tid_harledd`` och
    ``harledning`` (``HarleddTid`` eller ``None``); övriga fält och indata
    lämnas orörda. Härledningen läser händelsefönstren i ``cfg`` varje gång, så
    en rättad händelsetid slår igenom direkt.
    """
    result = []
    for row in rows:
        fran, till, harledning = effektiv_tid_harledning(row, cfg)
        result.append({**row, "tid_eff_fran": fran, "tid_eff_till": till or fran,
                       "tid_harledd": harledning is not None, "harledning": harledning})
    return result


def _aktiv(row: dict) -> bool:
    return row.get("status") in _GILTIGA_STATUSAR


def timeline(rows: list[dict]) -> list[dict]:
    """Sortera aktiva observationer med effektiv tid för tidslinjen.

    Raderna ska ha gått genom ``with_effective_times``; rader utan effektiv tid
    utelämnas.
    """
    aktiva = [r for r in rows if _aktiv(r) and r.get("tid_eff_fran")]
    return sorted(aktiva, key=lambda r: (r["tid_eff_fran"],
        (r.get("handelse") or {}).get("ordning", 0), r.get("id", "")))


def _minuter(tid: str | None) -> int | None:
    if not isinstance(tid, str):
        return None
    try:
        timmar, minuter = tid.split(":", 1)
        h, m = int(timmar), int(minuter)
        if not (0 <= h <= 23 and 0 <= m <= 59):
            return None
        return h * 60 + m
    except (ValueError, TypeError):
        return None


def _avstand(a: dict, b: dict) -> float:
    lat1, lat2 = math.radians(a["lat"]), math.radians(b["lat"])
    dlat, dlon = lat2 - lat1, math.radians(b["lon"] - a["lon"])
    hav = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * HAVERSINE_R * math.asin(min(1.0, math.sqrt(hav)))


def _ska_paras(a: dict, b: dict) -> bool:
    if (a.get("stem"), a.get("sida")) == (b.get("stem"), b.get("sida")):
        return False
    aid, bid = a.get("id"), b.get("id")
    return not (aid in (b.get("samma_uppgift") or ())
                or bid in (a.get("samma_uppgift") or ()))


def _identiteter(row: dict) -> dict[str, list[dict]]:
    """Behåll alla observerade personer som pekar på respektive nyckelperson."""
    found: dict[str, list[dict]] = defaultdict(list)
    for person in row.get("observerade", []):
        for link in person.get("kan_vara", []):
            if link.get("id") and link.get("status") != AVVISAD:
                found[link["id"]].append(person)
    return found


def _klockslag(row: dict) -> bool:
    return row.get("tid_typ") == "klockslag"


def _vittnesidentiteter(rows: list[dict]) -> dict[str, str]:
    """Vittnespost → gemensam identitet för poster som en människa har kopplat ihop.

    Kopplingarna går via en referenspost, så två poster hör ihop även när länken
    mellan dem är indirekt.
    """
    foralder: dict[str, str] = {}

    def rot(i: str) -> str:
        while foralder.setdefault(i, i) != i:
            i = foralder[i]
        return i

    for row in rows:
        vittne = row.get("vittne") or {}
        if not vittne.get("id"):
            continue
        rot(vittne["id"])
        for link in vittne.get("samma_person") or []:
            if link.get("id") and link.get("status") == GODKAND:
                foralder[rot(link["id"])] = rot(vittne["id"])
    return {i: rot(i) for i in foralder}


# Ett klockslag längre bort från händelsen än så handlar om något annat.
MAX_FRAN_HANDELSEN_MIN = 60


def _nara_handelsen(row: dict, fonster: dict[str, tuple[int, int]]) -> bool:
    """Ligger klockslaget nära händelsens tidsfönster? Okänt fönster räknas som nära."""
    event = fonster.get((row.get("handelse") or {}).get("id", ""))
    start, end = _minuter(row.get("tid_fran")), _minuter(row.get("tid_till"))
    if event is None or start is None or end is None:
        return True

    def avstand(minut: int) -> int:
        if event[0] <= minut <= event[1]:
            return 0
        return min(min(abs(minut - kant), 24 * 60 - abs(minut - kant)) for kant in event)

    return min(avstand(start), avstand(end)) <= MAX_FRAN_HANDELSEN_MIN


def find_contradictions(rows: list[dict], cfg: OntologiConfig | None = None, *,
                        tolerans_min: int = 2, avstand_m: float = 150.0) -> list[dict]:
    """Hitta uppgifter om samma sak som säger emot varandra.

    Tid: två uttalade klockslag för samma händelse. En härledd tid är en tolkning
    och kan inte motsäga något. Med ``cfg`` utelämnas klockslag som ligger långt
    från händelsen (en smäll kl 21 är inte en uppgift om när skotten föll).
    Plats: bara uppgifter från samma vittne. Platsen är vittnets, så två personer
    på olika ställen motsäger inte varandra.
    """
    fonster: dict[str, tuple[int, int]] = {}
    for event in cfg.handelser if cfg else ():
        start, end = _minuter(event.tid_fran), _minuter(event.tid_till)
        if start is not None and end is not None:
            fonster[event.id] = (start, end)
    active = [r for r in rows if _aktiv(r)]
    identitet = _vittnesidentiteter(rows)

    def vem(row: dict) -> str | None:
        return identitet.get((row.get("vittne") or {}).get("id") or "")

    results: list[dict] = []
    for index, first in enumerate(active):
        for second in active[index + 1:]:
            if not _ska_paras(first, second):
                continue
            h1, h2 = first.get("handelse"), second.get("handelse")
            samma_handelse = bool(h1 and h2 and h1.get("id") == h2.get("id"))
            aid, bid = sorted((first.get("id", ""), second.get("id", "")))
            if (samma_handelse and _klockslag(first) and _klockslag(second)
                    and _nara_handelsen(first, fonster) and _nara_handelsen(second, fonster)):
                a0, a1 = _minuter(first.get("tid_fran")), _minuter(first.get("tid_till"))
                b0, b1 = _minuter(second.get("tid_fran")), _minuter(second.get("tid_till"))
                if all(value is not None for value in (a0, a1, b0, b1)):
                    start_a, end_a, start_b, end_b = cast(
                        tuple[int, int, int, int], (a0, a1, b0, b1))
                    gap = max(start_b - end_a, start_a - end_b, 0)
                    if gap > tolerans_min:
                        results.append({"slag": "tid", "a": aid, "b": bid,
                            "skal": f"{first['tid_fran']}–{first['tid_till']} mot "
                                    f"{second['tid_fran']}–{second['tid_till']}"})
            if samma_handelse and vem(first) is not None and vem(first) == vem(second):
                p1, p2 = first.get("plats"), second.get("plats")
                if (p1 and p2 and all(isinstance(p.get(c), (int, float)) for p in (p1, p2)
                                      for c in ("lat", "lon"))):
                    distance = _avstand(p1, p2)
                    if distance > avstand_m:
                        results.append({"slag": "plats", "a": aid, "b": bid,
                                       "skal": f"Platserna ligger cirka {distance:.0f} meter från varandra."})
            # Signalement kopplas till nyckelpersonen, inte till den extraherade
            # händelsen. Flera observerade personer får inte ge dubbletter.
            keys1, keys2 = _identiteter(first), _identiteter(second)
            for key in sorted(keys1.keys() & keys2.keys()):
                signalement = None
                for person1 in keys1[key]:
                    for person2 in keys2[key]:
                        for sig1 in person1.get("signalement", []):
                            if sig1.get("typ") not in ("längd", "ålder"):
                                continue
                            for sig2 in person2.get("signalement", []):
                                if sig1.get("typ") != sig2.get("typ"):
                                    continue
                                lo1, hi1, lo2, hi2 = (sig1.get("min"), sig1.get("max"),
                                                       sig2.get("min"), sig2.get("max"))
                                if all(isinstance(x, (int, float)) for x in (lo1, hi1, lo2, hi2)) \
                                        and (hi1 < lo2 or hi2 < lo1):
                                    signalement = (sig1["typ"], lo1, hi1, lo2, hi2)
                                    break
                            if signalement:
                                break
                        if signalement:
                            break
                    if signalement:
                        break
                if signalement:
                    typ, lo1, hi1, lo2, hi2 = signalement
                    results.append({"slag": "signalement", "a": aid, "b": bid,
                                    "skal": f"{typ}: {lo1}–{hi1} mot {lo2}–{hi2}."})
                    break
    return sorted(results, key=lambda c: (c["a"], c["b"], c["slag"]))


def spridning(rows: list[dict], nyckelperson_id: str) -> dict[str, list[dict]]:
    """Samla kategoriska signalementsvärden för en nyckelperson."""
    result: dict[str, list[dict]] = {category: [] for category in _KATEGORIER}
    for row in rows:
        if not _aktiv(row):
            continue
        for person in row.get("observerade", []):
            if not any(link.get("id") == nyckelperson_id and link.get("status") != AVVISAD
                       for link in person.get("kan_vara", [])):
                continue
            for signal in person.get("signalement", []):
                category = signal.get("typ")
                value = signal.get("varde_text")
                if category in result and value:
                    result[category].append({"varde_text": value, "observation_id": row.get("id")})
    return result
