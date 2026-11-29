"""Tester för rena ontologifrågor och läsning av observationer."""
from __future__ import annotations

import pytest

from ontologi.config import load_config
from ontologi.queries import fetch_observations, find_contradictions, spridning, timeline


@pytest.fixture
def cfg():
    return load_config()


def _rad(id, *, h="skotten", f=None, t=None, lat=None, lon=None, stem="A", sida=1,
         obs=(), su=(), status="ogranskad"):
    return {
        "id": id, "status": status, "granskad_at": None, "tid_fran": f, "tid_till": t,
        "tid_text": None, "osakerhet": None, "utdrag": "Ett ordagrant utdrag ur sidan.",
        "plats_ra": None,
        "plats": {"id": "p", "namn": "plats", "lat": lat, "lon": lon}
        if lat is not None and lon is not None else None,
        "handelse": {"id": h, "namn": h, "ordning": 1} if h else None,
        "vittne": {"typ": "vittne", "id": f"v-{id}", "namn": "Anna", "kategori": "namn",
                   "roll": None, "samma_person": []},
        "stem": stem, "sida": sida, "nr": stem, "titel": stem,
        "observerade": list(obs), "samma_uppgift": list(su),
    }


def _person(pid, lo, hi, *, key="gerningsmannen", status="ogranskad", typ="längd",
            value="signalement"):
    return {"id": pid, "beskrivning": "person", "signalement": [
        {"id": pid + "-s", "typ": typ, "varde_text": value, "min": lo, "max": hi,
         "enhet": "cm" if typ == "längd" else "år"}],
        "kan_vara": [{"id": key, "namn": "Gärningsmannen", "status": status}]}


def test_timeline_sorts_and_drops_rows_without_time():
    rows = [_rad("b", f="23:10", stem="B"), _rad("utan"),
            _rad("a", f="23:10", stem="A"), _rad("c", f="23:09")]
    assert [r["id"] for r in timeline(rows)] == ["c", "a", "b"]


def test_time_contradiction_respects_tolerance():
    rows = [_rad("1", f="23:20", t="23:21"), _rad("2", f="23:24", t="23:25", stem="B")]
    assert [c["slag"] for c in find_contradictions(rows)] == ["tid"]
    assert find_contradictions(rows, tolerans_min=3) == []


def test_missing_time_or_place_gives_no_contradiction():
    assert find_contradictions([_rad("1", f="23:20"), _rad("2", t="23:40", stem="B")]) == []
    assert find_contradictions([_rad("1", lat=59.33, lon=18.06), _rad("2", stem="B")]) == []


def test_place_contradiction_over_150_m():
    rows = [_rad("1", lat=59.333, lon=18.06), _rad("2", lat=59.3345, lon=18.06, stem="B")]
    assert [c["slag"] for c in find_contradictions(rows)] == ["plats"]
    rows[1]["plats"] = dict(rows[0]["plats"])
    assert find_contradictions(rows) == []


def test_samma_uppgift_and_same_page_are_never_paired():
    a = _rad("a", f="23:10", t="23:11")
    b = _rad("b", f="23:20", t="23:21", stem="B")
    assert find_contradictions([a, dict(b, samma_uppgift=["a"])]) == []
    assert find_contradictions([a, dict(b, stem="A", sida=1)]) == []


def test_height_contradiction_needs_shared_key_person_and_ignores_rejected_link():
    a = _rad("a", obs=[_person("pa", 175, 180)])
    b = _rad("b", stem="B", obs=[_person("pb", 185, 190)])
    assert [c["slag"] for c in find_contradictions([a, b])] == ["signalement"]
    b["observerade"][0]["kan_vara"][0]["status"] = "avvisad"
    assert find_contradictions([a, b]) == []
    b["observerade"][0]["kan_vara"][0].update(status="ogranskad", id="annan")
    assert find_contradictions([a, b]) == []


def test_signalement_is_independent_of_event_and_deduplicated_per_pair():
    person_a = _person("pa", 175, 180)
    person_b = _person("pb", 185, 190)
    # Flera observerade personer och flera gemensamma möjliga identiteter.
    for person in (person_a, person_b):
        person["kan_vara"].append({"id": "annan", "status": "ogranskad"})
    a = _rad("a", h=None, obs=[person_a, _person("pa2", 175, 180)])
    b = _rad("b", h="annan", stem="B", obs=[person_b, _person("pb2", 185, 190)])
    found = find_contradictions([a, b])
    assert [(c["slag"], c["a"], c["b"]) for c in found] == [("signalement", "a", "b")]


def test_spridning_groups_categorical_values():
    rows = [_rad("a", obs=[_person("p1", None, None, typ="hår", value="mörkt")]),
            _rad("b", stem="B", obs=[_person("p2", None, None, typ="hår", value="ljust")])]
    got = spridning(rows, "gerningsmannen")
    assert got["hår"] == [{"varde_text": "mörkt", "observation_id": "a"},
                          {"varde_text": "ljust", "observation_id": "b"}]
    assert set(got) == {"kroppsbyggnad", "hår", "klädsel", "färg", "övrigt"}


def test_analyses_always_exclude_rejected_and_stale_rows():
    rows = [_rad("ok", f="23:00", t="23:01"),
            _rad("no", f="23:30", t="23:31", stem="B", status="avvisad"),
            _rad("old", f="23:40", t="23:41", stem="C", status="inaktuell")]
    assert [r["id"] for r in timeline(rows)] == ["ok"]
    assert find_contradictions(rows) == []
    assert spridning(rows, "x")["hår"] == []


@pytest.mark.neo4j
def test_fetch_observations_shapes_rows_and_hides_masked_names(neo4j_session, cfg):
    from graph.document_rows import build_document_rows
    from graph.load_documents import write_document_layer
    from ontologi import load_graph
    from operations.context import OperationContext, ProgressSink

    class Sink(ProgressSink):
        def write_log(self, message, level="info"):
            pass

    ctx = OperationContext(sink=Sink(), cancel_requested=lambda: False)
    stem = "Q — Frivillig läsfråga"
    meta = {"pdf_stem": stem, "arkiv": "palme", "nr": "Q", "titel": "Testtitel",
            "bestallt": None, "upplagt": None, "anmarkning": None, "antal_sidor": None,
            "dokumentdatum": None, "avkortat": False, "uppslag": [], "hanvisningar": [],
            "del_av": None}
    docs = build_document_rows([meta], {stem: 1})
    write_document_layer(neo4j_session, docs, batch=10, ctx=ctx)
    obs = []
    for i, (name, masked) in enumerate((("Anna Berg", False), (None, True))):
        obs.append({"index": i, "tid_text": "23.20", "tid_fran": "23:20", "tid_till": "23:21",
                    "plats": {"namn_ra": "Tunnelgatan", "kartplats_namn": "Tunnelgatan / trapporna",
                              "lat": 59.33734, "lon": 18.06519, "match": "exact"},
                    "handelse_id": "skotten", "vittne": {"namn": name, "maskad": masked,
                    "kategori": "namn", "roll": "vittne"}, "observerade": [], "utdrag":
                    "Jag såg något hända vid Tunnelgatan.", "osakerhet": None})
    ext = {"pdf_stem": stem, "sida": 1, "text_hash": "f" * 64, "schemaversion": 1,
           "profile": "test", "model": "test", "raw": "{}", "parsed": {"observationer": obs},
           "n_observationer": len(obs), "extracted_at": "2026-11-28T00:00:00"}
    load_graph.load_ontology(neo4j_session, [ext], cfg, ctx=ctx)
    witness_id = f"{stem}#anna berg"
    neo4j_session.run(
        "MATCH (v:Vittne {id: $id}) "
        "CREATE (v)-[:SAMMA_PERSON {status: 'godkänd'}]->(:Vittne "
        "{id: 'peer-good', namn: 'Anna Berg'}) "
        "CREATE (v)-[:SAMMA_PERSON {status: 'avvisad'}]->(:Vittne "
        "{id: 'peer-rejected', namn: 'Anna Berg'})",
        id=witness_id,
    ).consume()
    rows = fetch_observations(neo4j_session)
    assert len(rows) == 2
    named = next(r for r in rows if r["vittne"]["typ"] == "vittne")
    assert {link["status"] for link in named["vittne"]["samma_person"]} == {"godkänd", "avvisad"}
    masked_row = next(r for r in rows if r["vittne"]["typ"] == "maskad")
    assert masked_row["vittne"]["namn"] is None
    assert all(r["plats"] and r["handelse"] and r["nr"] == "Q" and r["titel"] == "Testtitel"
               for r in rows)


@pytest.mark.neo4j
def test_filters_status_event_and_stem(neo4j_session, cfg):
    from graph.document_rows import build_document_rows
    from graph.load_documents import write_document_layer
    from ontologi import load_graph
    from operations.context import OperationContext, ProgressSink

    class Sink(ProgressSink):
        def write_log(self, message, level="info"):
            pass

    ctx = OperationContext(sink=Sink(), cancel_requested=lambda: False)
    stem = "Filter-Q"
    meta = {"pdf_stem": stem, "arkiv": "palme", "nr": "Filter-Q", "titel": "Filtertest",
            "bestallt": None, "upplagt": None, "anmarkning": None, "antal_sidor": None,
            "dokumentdatum": None, "avkortat": False, "uppslag": [], "hanvisningar": [],
            "del_av": None}
    write_document_layer(neo4j_session, build_document_rows([meta], {stem: 1}), batch=10, ctx=ctx)
    obs = [{"index": i, "tid_text": None, "tid_fran": None, "tid_till": None,
            "plats": {}, "handelse_id": "skotten" if i == 0 else "efter_skotten",
            "vittne": {"namn": "Anna Berg", "maskad": False, "kategori": "namn", "roll": None},
            "observerade": [], "utdrag": f"Ett utdrag med testnummer {i}.", "osakerhet": None}
           for i in range(2)]
    ext = {"pdf_stem": stem, "sida": 1, "text_hash": "a" * 64, "schemaversion": 1,
           "profile": "test", "model": "test", "raw": "{}", "parsed": {"observationer": obs},
           "n_observationer": 2, "extracted_at": "2026-11-28T00:00:00"}
    load_graph.load_ontology(neo4j_session, [ext], cfg, ctx=ctx)
    approved = load_graph.observation_id(stem, 1, 0, load_graph.extraction_hash(ext))
    neo4j_session.run("MATCH (o:Observation) "
                      "SET o.status = CASE WHEN o.id = $id THEN 'godkänd' ELSE 'avvisad' END",
                      id=approved).consume()
    assert len(fetch_observations(neo4j_session, stem=stem)) == 1
    assert len(fetch_observations(neo4j_session, handelse_id="skotten")) == 1
    assert len(fetch_observations(neo4j_session, bara_granskade=True)) == 1
    assert len(fetch_observations(neo4j_session, med_inaktuella=True)) == 2
