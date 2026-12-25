"""Prioritering av observationer i Mordnattens granskningskö."""

from collections import defaultdict

from ontologi.status import AKTIVA, MANSKLIGT_GRANSKADE, MASKINKONTROLLERAD, OGRANSKAD

CITED_PAGES_KEY = "mordnatten_cited_pages"
_ACTIVE_STATES = AKTIVA

# Skälens ordning (och därmed prioritet 1–5): motsägelse, citerad, maskinförslag,
# osäkerhet, oklar attribution.
REASON_ORDER = ("motsägelse", "citerad", "maskinförslag", "osäkerhet", "oklar attribution")


def resolve_cited_rows(
    rows: list[dict], cited_pages: set[tuple[str, int]],
) -> tuple[set[str], dict[tuple[str, int], list[str]]]:
    """Identifiera entydiga observationer och gruppera sidor med flera kandidater."""
    by_page: dict[tuple[str, int], set[str]] = defaultdict(set)
    for row in rows:
        source = (row["stem"], row["sida"])
        if source in cited_pages and row["status"] in _ACTIVE_STATES:
            by_page[source].add(row["id"])
    unique_ids = {next(iter(ids)) for ids in by_page.values() if len(ids) == 1}
    groups = {page: sorted(ids) for page, ids in sorted(by_page.items()) if len(ids) > 1}
    return unique_ids, groups


# Mänskligt granskade — ``maskinkontrollerad`` är aldrig klar i kön.
REVIEWED_STATES = MANSKLIGT_GRANSKADE


def build_queue(
    rows: list[dict], contradictions: list[dict], *, cited_ids: set[str] | None = None,
    include_reviewed: bool = False, verifications: dict[str, dict] | None = None,
) -> list[dict]:
    """Prioritera observationer och ge varje rad sina granskningsskäl.

    Kön tar med ogranskade observationer som har ett skäl, samt
    maskinkontrollerade som ingår i en motsägelse (de behåller sin status men
    ska ses över). Skälet `maskinförslag` gäller en ogranskad vars kontrollrad
    har utfallet `till_granskning`.

    Med ``include_reviewed`` tas även mänskligt granskade observationer
    (godkända, rättade, avvisade) med samma skäl med, efter de öppna och märkta
    ``klar`` — så att det syns vad som är gjort i stället för att posten bara
    försvinner ur kön. En maskinkontrollerad är aldrig ``klar``.
    """
    active = {r["id"]: r for r in rows if r["status"] in _ACTIVE_STATES}
    considered = {r["id"]: r for r in rows if r["status"] in (OGRANSKAD, MASKINKONTROLLERAD)
                  or (include_reviewed and r["status"] in REVIEWED_STATES)}
    by_observation: dict[str, list[dict]] = defaultdict(list)
    for pair in contradictions:
        a, b = pair["a"], pair["b"]
        if a in active and b in active and a != b:
            by_observation[a].append(pair)
            by_observation[b].append(pair)

    cited = cited_ids or set()
    checks = verifications or {}
    queue: list[dict] = []
    for oid, row in considered.items():
        status = row["status"]
        pairs = by_observation.get(oid, [])
        verification = checks.get(oid)
        present: set[str] = set()
        if pairs:
            present.add("motsägelse")
        # En maskinkontrollerad kommer bara med via en motsägelse; övriga skäl
        # gäller ogranskade (och granskade när de visas som klara).
        if status != MASKINKONTROLLERAD:
            witness = row.get("vittne") or {}
            unclear_witness = witness.get("typ") not in {"vittne", "maskad"} or (
                witness.get("typ") == "vittne"
                and (not witness.get("namn") or witness.get("osakert"))
            )
            if oid in cited:
                present.add("citerad")
            if verification and verification.get("outcome") == "till_granskning":
                present.add("maskinförslag")
            if str(row.get("osakerhet") or "").strip():
                present.add("osäkerhet")
            if unclear_witness:
                present.add("oklar attribution")
        reasons = [r for r in REASON_ORDER if r in present]
        if reasons:
            counterpart_ids = {p["b"] if p["a"] == oid else p["a"] for p in pairs}
            queue.append({"observation_id": oid, "reasons": reasons,
                          "priority": REASON_ORDER.index(reasons[0]) + 1,
                          "counterpart_ids": sorted(counterpart_ids),
                          "contradictions": pairs, "verification": verification,
                          "status": status, "klar": status in REVIEWED_STATES})

    return sorted(queue, key=lambda item: (
        item["klar"], item["priority"], considered[item["observation_id"]]["stem"],
        considered[item["observation_id"]]["sida"], item["observation_id"],
    ))
