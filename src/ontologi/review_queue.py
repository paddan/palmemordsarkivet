"""Prioritering av observationer i Mordnattens granskningskö."""

from collections import defaultdict

CITED_PAGES_KEY = "mordnatten_cited_pages"
_ACTIVE_STATES = frozenset({"ogranskad", "godkänd", "rättad"})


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


REVIEWED_STATES = frozenset({"godkänd", "rättad", "avvisad"})


def build_queue(
    rows: list[dict], contradictions: list[dict], *, cited_ids: set[str] | None = None,
    include_reviewed: bool = False,
) -> list[dict]:
    """Prioritera ogranskade observationer och ge varje rad sina granskningsskäl.

    Med ``include_reviewed`` tas även redan granskade observationer (godkända,
    rättade, avvisade) med samma skäl med, efter de ogranskade och märkta
    ``klar`` — så att det syns vad som är gjort i stället för att posten bara
    försvinner ur kön.
    """
    active = {r["id"]: r for r in rows if r["status"] in _ACTIVE_STATES}
    considered = {r["id"]: r for r in rows if r["status"] == "ogranskad"
                  or (include_reviewed and r["status"] in REVIEWED_STATES)}
    by_observation: dict[str, list[dict]] = defaultdict(list)
    for pair in contradictions:
        a, b = pair["a"], pair["b"]
        if a in active and b in active and a != b:
            by_observation[a].append(pair)
            by_observation[b].append(pair)

    cited = cited_ids or set()
    queue: list[dict] = []
    for oid, row in considered.items():
        witness = row.get("vittne") or {}
        unclear_witness = witness.get("typ") not in {"vittne", "maskad"} or (
            witness.get("typ") == "vittne" and not witness.get("namn")
        )
        pairs = by_observation.get(oid, [])
        reasons_with_rank = [
            (1, "motsägelse", bool(pairs)),
            (2, "osäkerhet", bool(str(row.get("osakerhet") or "").strip())),
            (2, "oklar attribution", unclear_witness),
            (3, "citerad", oid in cited),
        ]
        ranked = [(rank, reason) for rank, reason, present in reasons_with_rank if present]
        if ranked:
            counterpart_ids = {p["b"] if p["a"] == oid else p["a"] for p in pairs}
            queue.append({"observation_id": oid, "reasons": [reason for _, reason in ranked],
                          "priority": ranked[0][0], "counterpart_ids": sorted(counterpart_ids),
                          "contradictions": pairs, "status": row["status"],
                          "klar": row["status"] != "ogranskad"})

    return sorted(queue, key=lambda item: (
        item["klar"], item["priority"], considered[item["observation_id"]]["stem"],
        considered[item["observation_id"]]["sida"], item["observation_id"],
    ))
