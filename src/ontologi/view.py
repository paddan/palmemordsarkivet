"""Rena vyhjälpare för mordnattens tidslinje, karta och källkort."""

from __future__ import annotations

from datetime import datetime

from karta import build_timestamped_geojson

AKTIVA_STATUS = {"ogranskad", "godkänd", "rättad"}


def witness_text(row: dict) -> str:
    """Visa aldrig ett namn för en maskad uppgift, även vid felaktig indata."""
    witness = row.get("vittne") or {}
    if witness.get("typ") == "maskad":
        details = [str(witness[k]) for k in ("kategori", "roll") if witness.get(k)]
        return "maskat vittne" + (" · " + " · ".join(details) if details else "")
    return witness.get("namn") or "okänt vittne"


def timeline_frame(rows: list[dict]) -> list[dict]:
    """Gör tidsatta aktiva observationer till datarader för Altair."""
    result = []
    for row in rows:
        if row.get("status") not in AKTIVA_STATUS or not row.get("tid_fran"):
            continue
        start = datetime.strptime("1986-02-28 " + row["tid_fran"], "%Y-%m-%d %H:%M")
        end = datetime.strptime(
            "1986-02-28 " + (row.get("tid_till") or row["tid_fran"]), "%Y-%m-%d %H:%M"
        )
        event = row.get("handelse") or {}
        result.append({"id": row["id"], "handelse": event.get("namn") or "Okänd händelse",
                       "ordning": event.get("ordning", 999), "start": start, "slut": end,
                       "status": row["status"], "vittne_text": witness_text(row)})
    return sorted(result, key=lambda r: (r["start"], r["ordning"], r["id"]))


def geojson_features(rows: list[dict]) -> dict:
    """Anpassa aktiva observationer till kartmodulens befintliga GeoJSON-byggare."""
    mapped = []
    for row in rows:
        place = row.get("plats") or {}
        if (row.get("status") not in AKTIVA_STATUS or not row.get("tid_fran")
                or place.get("lat") is None or place.get("lon") is None):
            continue
        mapped.append({"person": (row.get("handelse") or {}).get("namn") or "Okänd händelse",
                       "time": row["tid_fran"], "lat": place["lat"], "lon": place["lon"],
                       "place_name": place.get("namn") or row.get("plats_ra") or "",
                       "nr": row.get("nr") or row.get("stem"), "sida": row.get("sida"),
                       "note": row.get("utdrag") or "", "uncertainty": row.get("osakerhet") or ""})
    data: dict = build_timestamped_geojson(mapped)
    # Observationer av samma händelse är alternativa utsagor, inte en färdväg.
    data["features"] = [f for f in data["features"] if f["geometry"]["type"] == "Point"]
    return data


def time_window_rows(rows: list[dict], start: str, end: str) -> list[dict]:
    """Välj observationer vars tidsintervall överlappar kartans valda fönster."""
    return [r for r in rows if r.get("tid_fran") and r["tid_fran"] <= end
            and (r.get("tid_till") or r["tid_fran"]) >= start]


def contradiction_cards(contradictions: list[dict], rows_by_id: dict[str, dict]) -> list[dict]:
    """Bär båda utsagornas källor utan att para inaktuella eller saknade rader."""
    result = []
    for conflict in contradictions:
        a, b = (rows_by_id.get(conflict[k]) for k in ("a", "b"))
        if not a or not b or any(r.get("status") not in AKTIVA_STATUS for r in (a, b)):
            continue
        card = {k: conflict[k] for k in ("slag", "skal")}
        for key, row in (("a", a), ("b", b)):
            card[key] = {k: row.get(k) for k in ("id", "utdrag", "stem", "sida", "nr", "status")}
        result.append(card)
    return result


def witness_groups(witnesses: list[dict]) -> list[dict]:
    """Gruppera namngivna vittnen på lika namn och transitivt godkända länkar.

    Indata kommer från sidans läsfråga mot enbart Vittne-noder: id, namn,
    observation_ids samt utgående links med id, namn och status.
    """
    by_id = {w["id"]: w for w in witnesses if w.get("namn")}
    parents = {wid: wid for wid in by_id}

    def root(wid):
        while parents[wid] != wid:
            wid = parents[wid]
        return wid

    names: dict[str, str] = {}
    for wid, witness in by_id.items():
        name = " ".join(witness["namn"].casefold().split())
        if name in names:
            parents[root(wid)] = root(names[name])
        names[name] = wid
        for link in witness.get("links", []):
            if link.get("status") == "godkänd" and link["id"] in by_id:
                parents[root(wid)] = root(link["id"])
    groups: dict[str, dict] = {}
    for wid, witness in by_id.items():
        group = groups.setdefault(root(wid), {"names": set(), "observation_ids": set()})
        group["names"].add(" ".join(witness["namn"].split()))
        group["observation_ids"].update(witness.get("observation_ids", []))
    return sorted([{"label": " / ".join(sorted(g["names"])),
                    "observation_ids": sorted(g["observation_ids"])} for g in groups.values()],
                  key=lambda g: g["label"].casefold())
