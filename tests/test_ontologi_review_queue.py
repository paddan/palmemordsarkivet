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
        "z", "a", "b", "c", "d",
    ]
    assert build_queue([], []) == []


def _ver(outcome: str) -> dict:
    return {"outcome": outcome, "reasons": [], "verdict": {}}


def test_machine_suggestion_reason():
    rows = [_row("1", "A", 1), _row("2", "A", 2)]
    v = {"1": _ver("till_granskning"), "2": _ver("maskinkontrollerad")}
    queue = build_queue(rows, [], verifications=v)
    assert [e["observation_id"] for e in queue] == ["1"]
    assert queue[0]["reasons"] == ["maskinförslag"]
    assert queue[0]["verification"] is v["1"]


def test_machine_checked_in_contradiction_enters_queue():
    rows = [_row("1", "A", 1, status="maskinkontrollerad"), _row("2", "A", 2, status="godkänd")]
    queue = build_queue(rows, [{"slag": "tid", "a": "1", "b": "2"}])
    assert [e["observation_id"] for e in queue] == ["1"]
    assert queue[0]["reasons"] == ["motsägelse"]
    assert queue[0]["verification"] is None


def test_machine_checked_without_reason_not_in_queue():
    rows = [_row("1", "A", 1, status="maskinkontrollerad", osakerhet="osäker")]
    assert build_queue(rows, [], cited_ids={"1"}) == []


def test_reason_order():
    rows = [_row("1", "A", 1, osakerhet="x", vittne={"typ": "okänd"}), _row("2", "A", 2)]
    queue = build_queue(
        rows, [{"slag": "tid", "a": "1", "b": "2"}], cited_ids={"1"},
        verifications={"1": _ver("till_granskning")},
    )
    assert queue[0]["reasons"] == [
        "motsägelse", "citerad", "maskinförslag", "osäkerhet", "oklar attribution",
    ]


def test_citerad_sida_med_flera_aktiva_observationer_blir_en_grupp():
    rows = [
        _row("1", "A", 1), _row("2", "A", 1, status="godkänd"),
        _row("3", "B", 3), _row("4", "B", 3, status="inaktuell"),
    ]
    assert resolve_cited_rows(rows, {("A", 1), ("B", 3), ("D", 1)}) == (
        {"3"}, {("A", 1): ["1", "2"]},
    )


def test_reviewed_rows_come_last_and_are_marked_done():
    from ontologi.review_queue import build_queue

    rows = [{"id": i, "status": st, "stem": "s", "sida": n, "osakerhet": "ungefär",
             "vittne": {"typ": "vittne", "namn": "A"}}
            for n, (i, st) in enumerate([("a", "godkänd"), ("b", "ogranskad"), ("c", "avvisad")])]
    assert [e["observation_id"] for e in build_queue(rows, [])] == ["b"]
    full = build_queue(rows, [], include_reviewed=True)
    assert [(e["observation_id"], e["klar"]) for e in full] == [
        ("b", False), ("a", True), ("c", True)]
    assert full[1]["status"] == "godkänd"


def test_osakert_vittne_ar_oklar_attribution():
    rad = _row("1", "A", 1)
    rad["vittne"]["osakert"] = True
    assert build_queue([rad], [])[0]["reasons"] == ["oklar attribution"]
