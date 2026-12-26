"""Rena vyhjälpare för mordnattens tidslinje, karta och källkort.

Tidsfunktionerna läser den effektiva tiden från ``queries.with_effective_times``
(``tid_eff_fran``/``tid_eff_till``/``tid_harledd``); en härledd tid märks alltid.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime

from karta import build_timestamped_geojson
from ontologi.identity_review import confirmed_identities
from ontologi.status import (
    AKTIVA,
    GODKAND,
    MANSKLIGT_GODKANDA,
    MASKINKONTROLLERAD,
    OGRANSKAD,
)

AKTIVA_STATUS = AKTIVA


def witness_text(row: dict) -> str:
    """Vittnet med namnets källa; aldrig ett namn för en maskad uppgift.

    Ett namn ur titeln visar sidans avvikande OCR-stavning, och ett namn som bara
    står i sidans OCR-text märks som obekräftat. Texten är rå; den som skriver den
    till markdown escapar den.
    """
    witness = row.get("vittne") or {}
    if witness.get("typ") == "maskad":
        details = [str(witness[k]) for k in ("kategori", "roll") if witness.get(k)]
        return "maskat vittne" + (" · " + " · ".join(details) if details else "")
    namn = witness.get("namn")
    if not namn:
        return "okänt vittne"
    kalla, ocr = witness.get("namn_kalla"), witness.get("namn_ocr")
    if original := witness.get("namn_original"):
        return f"{namn} (rättat; läst som: {original})"
    if witness.get("osakert"):
        return f"{namn} (osäkert vittne: titeln nämner någon annan)"
    if kalla == "titel" and ocr and ocr != namn:
        return f"{namn} (ur titeln; OCR: {ocr})"
    if kalla == "sida":
        return f"{namn} (namn ur OCR-text, ej bekräftat av titeln)"
    return str(namn)


def time_text(row: dict) -> str:
    """Effektivt tidsintervall som text, med ``(härledd)`` för härledda tider."""
    start, end = row.get("tid_eff_fran"), row.get("tid_eff_till")
    if not start:
        return "utan tid"
    text = f"{start}–{end}" if end and end != start else start
    return text + (" (härledd)" if row.get("tid_harledd") else "")


def markering(status: str) -> str:
    """Tidslinjens markering: ogranskad, maskinkontrollerad eller godkänd (människa)."""
    if status == MASKINKONTROLLERAD:
        return str(MASKINKONTROLLERAD)
    if status in MANSKLIGT_GODKANDA:
        return str(GODKAND)
    return str(OGRANSKAD)  # allt oväntat räknas aldrig som mänskligt godkänt


def timeline_frame(rows: list[dict]) -> list[dict]:
    """Gör aktiva observationer med effektiv tid till datarader för Altair."""
    result = []
    for row in rows:
        if row.get("status") not in AKTIVA_STATUS or not row.get("tid_eff_fran"):
            continue
        start = datetime.strptime("1986-02-28 " + row["tid_eff_fran"], "%Y-%m-%d %H:%M")
        end = datetime.strptime(
            "1986-02-28 " + (row.get("tid_eff_till") or row["tid_eff_fran"]), "%Y-%m-%d %H:%M"
        )
        event = row.get("handelse") or {}
        result.append({"id": row["id"], "handelse": event.get("namn") or "Okänd händelse",
                       "ordning": event.get("ordning", 999), "start": start, "slut": end,
                       "status": row["status"], "markering": markering(row["status"]),
                       "vittne_text": witness_text(row),
                       "harledd": bool(row.get("tid_harledd")), "tid_text": time_text(row)})
    return sorted(result, key=lambda r: (r["start"], r["ordning"], r["id"]))


def geojson_features(rows: list[dict]) -> dict:
    """Anpassa aktiva observationer till kartmodulens befintliga GeoJSON-byggare."""
    mapped = []
    for row in rows:
        place = row.get("plats") or {}
        if (row.get("status") not in AKTIVA_STATUS or not row.get("tid_eff_fran")
                or place.get("lat") is None or place.get("lon") is None):
            continue
        mapped.append({"person": (row.get("handelse") or {}).get("namn") or "Okänd händelse",
                       "time": row["tid_eff_fran"], "lat": place["lat"], "lon": place["lon"],
                       "place_name": place.get("namn") or row.get("plats_ra") or "",
                       "nr": row.get("nr") or row.get("stem"), "sida": row.get("sida"),
                       "note": row.get("utdrag") or "",
                       "uncertainty": "; ".join(filter(None, (
                           row.get("osakerhet"),
                           "tiden är härledd ur en händelse" if row.get("tid_harledd") else None)))})
    data: dict = build_timestamped_geojson(mapped)
    # Observationer av samma händelse är alternativa utsagor, inte en färdväg.
    data["features"] = [f for f in data["features"] if f["geometry"]["type"] == "Point"]
    return data


def time_window_rows(rows: list[dict], start: str, end: str) -> list[dict]:
    """Välj observationer vars effektiva tidsintervall överlappar kartans fönster."""
    return [r for r in rows if r.get("tid_eff_fran") and r["tid_eff_fran"] <= end
            and (r.get("tid_eff_till") or r["tid_eff_fran"]) >= start]


def _kvallsordning(klockslag: str | None) -> tuple[bool, str]:
    """Kvällens ordning: ett klockslag efter midnatt kommer sist."""
    tid = klockslag or ""
    return tid < "12:00", tid


def contradiction_groups(contradictions: list[dict], rows_by_id: dict[str, dict]) -> list[dict]:
    """Samla paren efter vad de handlar om, så att varje uppgift står en gång.

    Alla klockslag för samma händelse blir en grupp i tidsordning. Plats och
    signalement är jämförelser av två uppgifter och förblir par. Inaktuella och
    saknade rader utelämnas.
    """
    times: dict[str, dict[str, dict]] = {}
    pairs = []
    for conflict in contradictions:
        rows = [rows_by_id.get(conflict[k]) for k in ("a", "b")]
        found = [r for r in rows if r and r.get("status") in AKTIVA_STATUS]
        if len(found) < 2:
            continue
        event = (found[0].get("handelse") or {}).get("namn") or "Okänd händelse"
        if conflict["slag"] == "tid":
            times.setdefault(event, {}).update({r["id"]: r for r in found})
        else:
            title = (f"{event}: samma vittne anger två platser" if conflict["slag"] == "plats"
                     else "Olika signalement på samma person")
            pairs.append({"slag": conflict["slag"], "rubrik": title,
                          "skal": conflict["skal"], "rader": found})
    groups = []
    for event, members in times.items():
        ordered = sorted(members.values(), key=lambda r: _kvallsordning(r.get("tid_fran")))
        sist = max((r["tid_till"] for r in ordered), key=_kvallsordning)
        groups.append({"slag": "tid", "skal": "", "rader": ordered,
                       "rubrik": f"{event}: {len(ordered)} uppgifter om tiden, "
                                 f"{ordered[0]['tid_fran']}–{sist}"})
    groups.sort(key=lambda g: -len(g["rader"]))
    return groups + pairs


def witness_groups(witnesses: list[dict]) -> list[dict]:
    """Bygg väljaren av enskilda poster och bekräftade identiteter."""
    result = []
    for group in confirmed_identities(witnesses):
        names = {" ".join(w["namn"].split()) for w in group}
        observation_ids = {oid for w in group for oid in w.get("observation_ids", [])}
        if observation_ids:
            root = group[0]
            result.append({"label": " / ".join(sorted(names)), "observation_ids": sorted(observation_ids),
                           "id": root["id"], "stem": root.get("stem")})
    counts = Counter(g["label"].casefold() for g in result)
    for group in result:
        if counts[group["label"].casefold()] > 1:
            group["label"] += f" · {group['stem'] or group['id']}"
    counts = Counter(g["label"].casefold() for g in result)
    for group in result:
        if counts[group["label"].casefold()] > 1:
            group["label"] += f" ({group['id']})"
    return sorted(result, key=lambda g: g["label"].casefold())
