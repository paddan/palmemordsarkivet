"""Planera och granska vittnesidentiteter utan att ändra observationer."""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from datetime import UTC, datetime

from ontologi.status import AVVISAD, GODKAND, OGRANSKAD, cypher
from web_log import get_logger

_LOG = get_logger("mordnatten")


def name_key(name: str) -> str:
    return " ".join(name.casefold().split())


def _namnord(name: str) -> list[str]:
    return name_key(name).replace(".", " ").replace(",", " ").split()


def _forenliga(a: str, b: str) -> bool:
    """Samma ord, eller en initial som stämmer med ordets början."""
    return a == b or (len(a) == 1 and b.startswith(a)) or (len(b) == 1 and a.startswith(b))


def liknande_namn(a: str, b: str) -> bool:
    """Olika namn som kan vara samma person: samma efternamn, förenliga förnamn.

    "Engström" ~ "Stig Engström" och "S. Engström" ~ "Stig Engström", men aldrig
    "Anna Engström" ~ "Stig Engström". Ett förslag, inget beslut: kopplingen
    granskas som vilken identitet som helst.
    """
    ta, tb = _namnord(a), _namnord(b)
    if not ta or not tb or ta == tb or ta[-1] != tb[-1] or len(ta[-1]) < 3:
        return False
    kort, lang = sorted((ta[:-1], tb[:-1]), key=len)
    rest = list(lang)
    for ord_ in kort:
        traff = next((x for x in rest if _forenliga(ord_, x)), None)
        if traff is None:
            return False
        rest.remove(traff)
    return True


def _pair(a: str, b: str) -> tuple[str, str]:
    return (a, b) if a < b else (b, a)


def _pairs(witnesses: dict) -> dict[tuple[str, str], set[str]]:
    pairs: dict[tuple[str, str], set[str]] = defaultdict(set)
    for a, witness in witnesses.items():
        for link in witness.get("links", []):
            b = link["id"]
            if a != b and b in witnesses:
                pairs[_pair(a, b)].add(link.get("status") or OGRANSKAD)
    return pairs


def _components(ids, approved) -> dict[str, set[str]]:
    groups = {i: {i} for i in ids}
    for a, b in approved:
        if groups[a] is groups[b]:
            continue
        connected = groups[a] | groups[b]
        for i in connected:
            groups[i] = connected
    return groups


def _violations(component: set[str], rejected: set[tuple[str, str]]) -> bool:
    return any(a in component and b in component for a, b in rejected)


def _named(witnesses: list[dict]) -> dict[str, dict]:
    return {w["id"]: w for w in witnesses if w.get("namn") and not w.get("maskad")
            and w.get("typ", "vittne") == "vittne" and name_key(w["namn"])}


def plan_groups(witnesses: list[dict]) -> list[dict]:
    """Gruppera namnförslag och visa även konflikter via godkända mellanled."""
    named = _named(witnesses)
    by_id = {w["id"]: w for w in witnesses if not w.get("maskad") and w.get("typ", "vittne") == "vittne"}
    pairs = _pairs(by_id)
    linked = {i for pair in pairs for i in pair}
    grouped: dict[str, list[dict]] = defaultdict(list)
    for witness in named.values():
        # En post utan iakttagelser (t.ex. efter ett vittnesbyte) går inte att besluta om.
        if witness.get("observation_ids") or witness["id"] in linked:
            grouped[name_key(witness["namn"])].append(witness)
    approved = {pair for pair, status in pairs.items() if GODKAND in status}
    rejected = {pair for pair, status in pairs.items() if AVVISAD in status}
    components = _components(by_id, approved)
    result = []
    for name, members in sorted(grouped.items()):
        original = {w["id"] for w in members}
        relevant = set().union(*(components[i] for i in original))
        adjacent = {i for pair in pairs if original.intersection(pair) for i in pair}
        related = ((relevant | adjacent) & named.keys()) - original
        relevant.update(adjacent)
        ordered = sorted(members, key=lambda w: w["id"]) + [named[i] for i in sorted(related)]
        shown = {w["id"] for w in ordered}
        similar = [w for other, ws in sorted(grouped.items()) if other != name
                   and liknande_namn(name, other)
                   for w in sorted(ws, key=lambda w: w["id"]) if w["id"] not in shown]
        entry = {"name_key": name, "members": ordered, "similar": similar,
                       "approved_pairs": sorted(p for p in approved if set(p) <= relevant),
                       "rejected_pairs": sorted(p for p in rejected if set(p) <= relevant),
                       "conflict": any(_violations(components[w["id"]], rejected) for w in members)}
        entry["pending"] = pending_decisions(entry)
        result.append(entry)
    return result


def _group_components(group: dict, extra: tuple[str, ...] = ()) -> dict[str, set[str]]:
    ids = {w["id"] for w in group["members"] + group.get("similar", [])} | set(extra)
    ids |= {i for pair in group["approved_pairs"] + group["rejected_pairs"] for i in pair}
    return _components(ids, [tuple(p) for p in group["approved_pairs"]])


def decision_status(group: dict, a: str, b: str) -> str:
    """Status mellan två poster i gruppen: ``godkänd``, ``avvisad`` eller ``obeslutad``.

    Godkänd även via ett godkänt mellanled; avvisad när någon post i den ena
    komponenten är avvisad mot någon i den andra.
    """
    comps = _group_components(group, (a, b))
    if b in comps[a]:
        return str(GODKAND)
    if any((x in comps[a] and y in comps[b]) or (y in comps[a] and x in comps[b])
           for x, y in group["rejected_pairs"]):
        return str(AVVISAD)
    return "obeslutad"


def pending_decisions(group: dict) -> int:
    """Antal par av ännu inte sammankopplade poster (samma eller liknande namn) utan beslut."""
    comps = _group_components(group)
    ids = [w["id"] for w in group["members"] + group.get("similar", [])]
    distinct = list({id(comps[i]): comps[i] for i in ids}.values())
    return sum(1 for n, a in enumerate(distinct) for b in distinct[n + 1:]
               if not any((x in a and y in b) or (y in a and x in b)
                          for x, y in group["rejected_pairs"]))


def confirmed_identities(witnesses: list[dict]) -> list[list[dict]]:
    """Visa bara konfliktfria godkända komponenter som en gemensam identitet."""
    named = _named(witnesses)
    by_id = {w["id"]: w for w in witnesses if not w.get("maskad") and w.get("typ", "vittne") == "vittne"}
    pairs = _pairs(by_id)
    approved = {p for p, statuses in pairs.items() if GODKAND in statuses}
    rejected = {p for p, statuses in pairs.items() if AVVISAD in statuses}
    components = _components(by_id, approved)
    groups = {tuple(sorted({i} if _violations(components[i], rejected) else components[i] & named.keys()))
              for i in named}
    return [[named[i] for i in group] for group in sorted(groups)]


_READ = cypher("""
MATCH (w:Vittne)
OPTIONAL MATCH (w)-[r:SAMMA_PERSON]->(v:Vittne)
WITH w, collect(CASE WHEN v IS NULL THEN null ELSE {id:v.id, namn:v.namn, status:r.status} END) AS links
OPTIONAL MATCH (w)<-[:LÄMNAD_AV]-(o:Observation)-[:KÄLLA]->(s:Sida)
WHERE o.status <> @INAKTUELL AND o.status <> @AVVISAD
RETURN w.id AS id, w.namn AS namn, w.stem AS stem, links,
       collect(CASE WHEN o IS NULL THEN null ELSE
           {id:o.id, stem:o.stem, sida:o.sida, hash:o.extraktion_hash} END) AS sources
ORDER BY id
""")


def load_witnesses(session) -> list[dict]:
    """Läs identitetsnätet även utanför den för tillfället filtrerade vyn."""
    return _load(session)


def _load(tx) -> list[dict]:
    data: list[dict] = tx.run(_READ).data()
    return [{**row, "observation_ids": [s["id"] for s in row["sources"]]} for row in data]


def lock_witnesses(tx) -> None:
    """Serialisera identitetsbeslut eftersom två skilda par kan dela en komponent."""
    tx.run("""MATCH (w:Vittne) WITH w ORDER BY w.id
              SET w.__identitetslas=true REMOVE w.__identitetslas""").consume()


def _roles(pairs):
    return ({p for p, values in pairs.items() if GODKAND in values},
            {p for p, values in pairs.items() if AVVISAD in values})


def approval_conflicts(tx, a: str, b: str) -> bool:
    """Kontrollera om ett godkännande skulle kringgå en tidigare avvisning."""
    # Äldre vittnesnoder utan namn kan fortfarande bära granskade kanter.
    by_id = {row["id"]: row for row in _load(tx)}
    if a not in by_id or b not in by_id or a == b:
        return True
    approved, rejected = _roles(_pairs(by_id))
    groups = _components(by_id, approved)
    return _violations(groups[a] | groups[b], rejected)


def rejection_conflicts(tx, a: str, b: str) -> bool:
    """En avvisning får inte lämna kvar en indirekt godkänd väg mellan posterna."""
    # Äldre vittnesnoder utan namn kan fortfarande bära granskade kanter.
    by_id = {row["id"]: row for row in _load(tx)}
    if a not in by_id or b not in by_id or a == b:
        return True
    approved, _ = _roles(_pairs(by_id))
    return b in _components(by_id, approved - {_pair(a, b)})[a]


def reject_identity_pair(session, anchor_id: str, member_id: str) -> None:
    """Avvisa en föreslagen identitet och bevara avvisningen även utan befintlig kant."""
    if anchor_id == member_id:
        raise ValueError("Välj två olika vittnesposter.")
    a, b = _pair(anchor_id, member_id)

    def write(tx):
        lock_witnesses(tx)
        if rejection_conflicts(tx, a, b):
            raise ValueError("Vittnet saknas eller hör redan till samma bekräftade identitet.")
        row = tx.run("""MATCH (a:Vittne {id:$a}), (b:Vittne {id:$b})
            OPTIONAL MATCH (a)-[r:SAMMA_PERSON]-(b)
            RETURN count(r) AS found, collect(r.status) AS statuses""", a=a, b=b).single()
        if not row:
            raise ValueError("Minst en vittnespost saknas.")
        if row["statuses"] == [AVVISAD]:
            return
        clause = ("MATCH (a)-[r:SAMMA_PERSON]-(b)" if row["found"] else
                  "MERGE (a)-[r:SAMMA_PERSON]->(b) ON CREATE SET r.kalla='granskning'")
        tx.run("MATCH (a:Vittne {id:$a}), (b:Vittne {id:$b}) " + clause +
               cypher(" SET r.status=@AVVISAD, r.granskad_at=$at, r.beslutsorsak='manuell_avvisning'"),
               a=a, b=b, at=datetime.now(UTC).isoformat()).consume()
        _LOG.debug("Identitetsbeslut %s–%s: manuell avvisning", a, b)

    session.execute_write(write)


def _reference_exists(tx, source: str, anchor: str) -> bool:
    if source == anchor or not source or not anchor:
        return False
    row = tx.run("""MATCH (:Dokument {stem:$source})-[r:HÄNVISAR_TILL]-(:Dokument {stem:$anchor})
                    RETURN count(r) AS n""", source=source, anchor=anchor).single()
    return bool(row and row["n"])


def _preview(tx, anchor_id: str, member_ids: list[str], evidence: dict[str, dict]) -> dict:
    witnesses = _load(tx)
    by_id = {row["id"]: row for row in witnesses}
    named = _named(witnesses)
    members = sorted(set(member_ids) - {anchor_id})
    pairs = _pairs(by_id)
    approved, rejected = _roles(pairs)
    groups = _components(by_id, approved)
    plan: dict = {"add": [], "approve": [], "already_approved": [], "blocked": {}, "evidence": {}}
    anchor = named.get(anchor_id)
    for i in members:
        member = named.get(i)
        if not anchor or not member or not anchor["sources"] or not member["sources"]:
            plan["blocked"][i] = "Aktiv vittnespost eller källobservation saknas."
            continue
        merged = groups[anchor_id] | groups[i]
        if _violations(merged, rejected):
            plan["blocked"][i] = "En tidigare avvisning blockerar kopplingen."
            continue
        proof = evidence.get(i)
        saved = None
        if proof is not None:
            saved = next((s for s in member["sources"] if (s["id"], s["stem"], s["sida"])
                          == (proof.get("observation_id"), proof.get("stem"), proof.get("sida"))), None)
            if saved is None:
                plan["blocked"][i] = "Det angivna belägget finns inte på vittnesposten."
                continue
        strong = bool(saved and name_key(member["namn"]) == name_key(anchor["namn"])
                      and _reference_exists(tx, member["stem"], anchor["stem"]))
        plan["evidence"][i] = {"regel": "namn_och_hänvisning" if strong else "manuell_grupp",
                               **({"stem": saved["stem"], "sida": saved["sida"],
                                   "observation_id": saved["id"]} if saved else {})}
        pair = _pair(anchor_id, i)
        action = "already_approved" if pair in approved else "approve" if pair in pairs else "add"
        plan[action].append(i)
        for connected in merged:
            groups[connected] = merged
    relevant = {anchor_id, *members}
    relevant.update(i for member in tuple(relevant) for i in groups.get(member, ()))
    snapshot = [(i, by_id[i]["namn"], by_id[i]["stem"],
                 sorted((s["id"], s["stem"], s["sida"], s.get("hash") or "")
                        for s in by_id[i]["sources"])) for i in sorted(relevant & by_id.keys())]
    statuses = [(pair, sorted(values)) for pair, values in sorted(pairs.items()) if set(pair) <= relevant]
    wire = json.dumps([anchor_id, members, snapshot, statuses, plan], sort_keys=True, ensure_ascii=False)
    plan["token"] = hashlib.sha256(wire.encode()).hexdigest()
    return plan


def preview_identity_group(session, *, anchor_id: str, member_ids: list[str],
                           evidence: dict[str, dict]) -> dict:
    """Förhandsvisa gruppbeslut utan skrivningar."""
    plan: dict = session.execute_read(lambda tx: _preview(tx, anchor_id, member_ids, evidence))
    _LOG.debug("Identitetsförslag %s: %d valda, %d blockerade", anchor_id, len(member_ids), len(plan["blocked"]))
    return plan


def apply_identity_group(session, *, anchor_id: str, member_ids: list[str],
                         evidence: dict[str, dict], expected: str) -> dict:
    """Spara ett verifierat gruppbeslut atomiskt och utan dubbla länkar."""
    if not member_ids or set(member_ids) <= {anchor_id}:
        raise ValueError("Välj minst en annan vittnespost.")

    def write(tx):
        lock_witnesses(tx)
        plan = _preview(tx, anchor_id, member_ids, evidence)
        if plan["blocked"]:
            _LOG.debug("Identitetsbeslut %s blockerat: %s", anchor_id, plan["blocked"])
            raise ValueError("Minst en vald koppling är blockerad. Förhandsvisa på nytt.")
        if not (plan["add"] or plan["approve"]):
            return plan
        if plan["token"] != expected:
            _LOG.debug("Identitetsbeslut %s: förhandsvisningen är inaktuell", anchor_id)
            raise ValueError("Underlaget har ändrats. Förhandsvisa på nytt.")
        at = datetime.now(UTC).isoformat()
        for i in plan["add"] + plan["approve"]:
            a, b = _pair(anchor_id, i)
            proof = plan["evidence"][i]
            props = {"status": GODKAND, "granskad_at": at, "beslutsorsak": proof["regel"],
                     "belagg_stem": proof.get("stem"), "belagg_sida": proof.get("sida"),
                     "belagg_observation_id": proof.get("observation_id")}
            if i in plan["add"]:
                clause = "MERGE (a)-[r:SAMMA_PERSON]->(b) ON CREATE SET r.kalla='granskning'"
            else:
                clause = "MATCH (a)-[r:SAMMA_PERSON]-(b)"
            tx.run("MATCH (a:Vittne {id:$a}), (b:Vittne {id:$b}) " + clause +
                   " SET r += $props", a=a, b=b, props=props).consume()
            _LOG.debug("Identitetsbeslut %s–%s: %s", a, b, proof["regel"])
        return plan

    result: dict = session.execute_write(write)
    return result
