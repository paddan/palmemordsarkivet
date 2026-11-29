"""Tester för Mordnattens prioriterade granskningskö."""

from ontologi.review_queue import build_queue, resolve_cited_rows


def _row(oid: str, stem: str, page: int, *, status: str = "ogranskad", **extra) -> dict:
    return {"id": oid, "stem": stem, "sida": page, "status": status,
            "vittne": {"typ": "vittne", "namn": "Namn"}, **extra}


def test_ko_deduplicerar_orsaker_och_behaller_granskad_motpart():
    rows = [
        _row("3", "C", 1, status="godkänd"),
        _row("2", "B", 1, osakerhet="Tiden är svårläst"),
        _row("1", "A", 2),
        _row("4", "D", 2, status="inaktuell"),
    ]
    contradictions = [
        {"slag": "tid", "a": "1", "b": "2"},
        {"slag": "plats", "a": "1", "b": "3"},
        {"slag": "tid", "a": "1", "b": "4"},
    ]
    queue = build_queue(rows, contradictions)
    assert [entry["observation_id"] for entry in queue] == ["1", "2"]
    assert queue[0]["counterpart_ids"] == ["2", "3"]
    assert queue[0]["contradictions"] == contradictions[:2]
    assert queue[0]["reasons"] == ["motsägelse"]
    assert queue[1]["reasons"] == ["motsägelse", "osäkerhet"]
    assert queue[1]["priority"] == 1


def test_ko_sorterar_prioritet_stam_sida_id_och_utelamnar_oprioriterade():
    rows = [
        _row("z", "C", 1),
        _row("c", "A", 3, osakerhet="Osäker"),
        _row("d", "B", 1, osakerhet="Osäker"),
        _row("b", "A", 2, osakerhet="Osäker"),
        _row("a", "A", 2, osakerhet="Osäker"),
        _row("y", "D", 1),
    ]
    assert [entry["observation_id"] for entry in build_queue(rows, [], cited_ids={"z"})] == [
        "a", "b", "c", "d", "z",
    ]
    assert build_queue([], []) == []


def test_citerad_sida_med_flera_aktiva_observationer_blir_en_grupp():
    rows = [
        _row("1", "A", 1), _row("2", "A", 1, status="godkänd"),
        _row("3", "B", 3), _row("4", "B", 3, status="inaktuell"),
    ]
    assert resolve_cited_rows(rows, {("A", 1), ("B", 3), ("D", 1)}) == (
        {"3"}, {("A", 1): ["1", "2"]},
    )
