"""Tester för rena ontologifrågor och läsning av observationer."""
from __future__ import annotations

import pytest

from ontologi.config import load_config
from ontologi.queries import (
    fetch_observations,
    find_contradictions,
    spridning,
    timeline,
    with_effective_times,
)


@pytest.fixture
def cfg():
    return load_config()


def _rad(id, *, h="skotten", f=None, t=None, lat=None, lon=None, stem="A", sida=1,
         obs=(), su=(), status="ogranskad", tid_typ=None, relation=None):
    if tid_typ is None:
        tid_typ = "klockslag" if f or t else ("relativ" if relation else "saknas")
    return {
        "id": id, "status": status, "granskad_at": None, "tid_fran": f, "tid_till": t,
        "tid_typ": tid_typ, "relation": relation,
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


_EFTER_FILMEN = {"riktning": "efter", "narhet": "strax", "ankare": "grand-slut"}


def test_timeline_sorts_and_drops_rows_without_time(cfg):
    rows = [_rad("b", f="23:10", stem="B"), _rad("utan"),
            _rad("a", f="23:10", stem="A"), _rad("c", f="23:09")]
    assert [r["id"] for r in timeline(with_effective_times(rows, cfg))] == ["c", "a", "b"]


def test_with_effective_times_derives(cfg):
    klocka = _rad("k", f="23:20", t="23:21")
    relativ = _rad("r", relation=_EFTER_FILMEN, stem="B")
    okand_ankare = _rad("x", relation={**_EFTER_FILMEN, "ankare": "finns-inte"}, stem="C")
    saknas = _rad("s", stem="D")
    rows = [klocka, relativ, okand_ankare, saknas]
    original = [dict(r) for r in rows]
    got = {r["id"]: r for r in with_effective_times(rows, cfg)}
    assert rows == original  # indata ändras inte
    assert (got["k"]["tid_eff_fran"], got["k"]["tid_eff_till"]) == ("23:20", "23:21")
    assert got["k"]["tid_harledd"] is False and got["k"]["harledning"] is None
    # Filmen på Grand slutar 23:05–23:12; "strax" efter = 0–10 minuter.
    assert (got["r"]["tid_eff_fran"], got["r"]["tid_eff_till"]) == ("23:12", "23:22")
    assert got["r"]["tid_harledd"] is True
    assert got["r"]["harledning"].ankare_namn == "Filmen på Grand slutar"
    assert got["r"]["tid_fran"] is None and got["r"]["tid_typ"] == "relativ"
    for oid in ("x", "s"):
        assert got[oid]["tid_eff_fran"] is None and got[oid]["tid_eff_till"] is None
        assert got[oid]["tid_harledd"] is False and got[oid]["harledning"] is None
    assert {k: v for k, v in got["r"].items()
            if k not in {"tid_eff_fran", "tid_eff_till", "tid_harledd", "harledning"}} == relativ


def test_timeline_marks_derived(cfg):
    rows = with_effective_times([_rad("sen", f="23:30", t="23:31"),
                                 _rad("rel", relation=_EFTER_FILMEN, stem="B"),
                                 _rad("utan", stem="C")], cfg)
    got = timeline(rows)
    assert [r["id"] for r in got] == ["rel", "sen"]
    assert [r["tid_harledd"] for r in got] == [True, False]


def test_contradictions_only_explicit_clock(cfg):
    # Två relativa uppgifter med olika härledda fönster är ingen motsägelse.
    fore = {"riktning": "före", "narhet": "en stund", "ankare": "skotten"}
    a = _rad("a", relation=_EFTER_FILMEN)
    b = _rad("b", relation=fore, stem="B")
    assert find_contradictions(with_effective_times([a, b], cfg)) == []
    # Ett klockslag mot en härledd tid jämförs inte heller.
    c = _rad("c", f="23:40", t="23:41", stem="C")
    assert find_contradictions(with_effective_times([a, c], cfg)) == []
    # En rad som inte är märkt klockslag jämförs inte, även om tider står kvar.
    d = _rad("d", f="23:20", t="23:21", stem="D", tid_typ="relativ")
    assert find_contradictions([c, d]) == []
    e = _rad("e", f="23:20", t="23:21", stem="E")
    assert [x["slag"] for x in find_contradictions([c, e])] == ["tid"]


def test_fetch_returns_time_model():
    class Tx:
        def run(self, query, **params):
            assert "o.tid_typ AS tid_typ" in query
            assert "relation_ankare" in query and "namn_kalla" in query
            return type("R", (), {"data": lambda self: rows})()

    class Session:
        def execute_read(self, fn):
            return fn(Tx())

    base = {"id": "o1", "status": "ogranskad", "stem": "S", "sida": 1, "personer": [],
            "egenskaper": [], "kandidater": [], "vittneskopplingar": [], "samma_uppgift": []}
    rows = [
        {**base, "tid_typ": "relativ", "tid_fran": None, "tid_till": None,
         "relation_riktning": "efter", "relation_narhet": "strax",
         "relation_ankare": "grand-slut",
         "vittne": {"id": "v", "namn": "Anna Berg", "kategori": "namn", "roll": None,
                    "typ": "vittne", "namn_kalla": "titel", "namn_ocr": "Anna Bcrg"}},
        {**base, "id": "o2", "tid_typ": "klockslag", "tid_fran": "23:20", "tid_till": "23:21",
         "relation_riktning": None, "relation_narhet": None, "relation_ankare": None,
         "vittne": {"id": "m", "namn": None, "kategori": "namn", "roll": None,
                    "typ": "maskad", "namn_kalla": None, "namn_ocr": "HEMLIGT"}},
    ]
    got = fetch_observations(Session())
    assert got[0]["tid_typ"] == "relativ"
    assert got[0]["relation"] == {"riktning": "efter", "narhet": "strax", "ankare": "grand-slut"}
    assert got[0]["vittne"]["namn_kalla"] == "titel"
    assert got[0]["vittne"]["namn_ocr"] == "Anna Bcrg"
    assert got[1]["tid_typ"] == "klockslag" and got[1]["relation"] is None
    # Ett maskat vittne får varken namn eller sidans stavning.
    assert got[1]["vittne"]["namn"] is None and got[1]["vittne"]["namn_ocr"] is None


def test_time_contradiction_respects_tolerance():
    rows = [_rad("1", f="23:20", t="23:21"), _rad("2", f="23:24", t="23:25", stem="B")]
    assert [c["slag"] for c in find_contradictions(rows)] == ["tid"]
    assert find_contradictions(rows, tolerans_min=3) == []


def test_missing_time_or_place_gives_no_contradiction():
    assert find_contradictions([_rad("1", f="23:20"), _rad("2", t="23:40", stem="B")]) == []
    assert find_contradictions([_rad("1", lat=59.33, lon=18.06), _rad("2", stem="B")]) == []


def test_different_witnesses_may_stand_in_different_places():
    # Platsen är vittnets, inte händelsens: två personer kan höra samma skott var för sig.
    rows = [_rad("1", lat=59.333, lon=18.06), _rad("2", lat=59.3345, lon=18.06, stem="B")]
    assert find_contradictions(rows) == []
    # Två okända vittnen är inte samma person bara för att båda saknar id.
    for row in rows:
        row["vittne"] = {"typ": "okänd", "id": None, "namn": None, "samma_person": []}
    assert find_contradictions(rows) == []


def test_same_witness_through_approved_link_is_compared_on_place():
    rows = [_rad("1", lat=59.333, lon=18.06), _rad("2", lat=59.3345, lon=18.06, stem="B")]
    rows[0]["vittne"]["samma_person"] = [{"id": "v-2", "namn": "Anna", "status": "ogranskad"}]
    assert find_contradictions(rows) == []
    rows[0]["vittne"]["samma_person"][0]["status"] = "godkänd"
    assert [c["slag"] for c in find_contradictions(rows)] == ["plats"]


def test_same_witness_through_a_shared_reference_post_is_compared_on_place():
    # I Identiteter kopplas varje post till referensposten, inte till varandra.
    rows = [_rad("1", lat=59.333, lon=18.06), _rad("2", lat=59.3345, lon=18.06, stem="B")]
    for row in rows:
        row["vittne"]["samma_person"] = [{"id": "v-ref", "namn": "Anna", "status": "godkänd"}]
    assert [c["slag"] for c in find_contradictions(rows)] == ["plats"]
    rows[1]["vittne"]["samma_person"][0]["status"] = "avvisad"
    assert find_contradictions(rows) == []


def test_time_far_from_the_event_is_about_something_else(cfg):
    # En smäll kl 21 och ett dödsbud 01:30 är inte uppgifter om när skotten föll.
    rows = [_rad("skott", f="23:21", t="23:21"),
            _rad("sent", f="23:35", t="23:35", stem="B"),
            _rad("smäll", f="21:00", t="22:00", stem="C"),
            _rad("bud", f="01:30", t="01:30", stem="D")]
    assert [(c["a"], c["b"]) for c in find_contradictions(rows, cfg)] == [("sent", "skott")]


def test_place_contradiction_over_150_m():
    rows = [_rad("1", lat=59.333, lon=18.06), _rad("2", lat=59.3345, lon=18.06, stem="B")]
    rows[1]["vittne"]["id"] = rows[0]["vittne"]["id"]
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


def test_analyses_always_exclude_rejected_and_stale_rows(cfg):
    rows = [_rad("ok", f="23:00", t="23:01"),
            _rad("no", f="23:30", t="23:31", stem="B", status="avvisad"),
            _rad("old", f="23:40", t="23:41", stem="C", status="inaktuell")]
    assert [r["id"] for r in timeline(with_effective_times(rows, cfg))] == ["ok"]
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
        obs.append({"index": i, "tid_typ": "klockslag", "tid_text": "23.20",
                    "tid_fran": "23:20", "tid_till": "23:21", "relation": None,
                    "plats": {"namn_ra": "Tunnelgatan", "kartplats_namn": "Tunnelgatan / trapporna",
                              "lat": 59.33734, "lon": 18.06519, "match": "exact"},
                    "handelse_id": "skotten", "vittne": {"namn": name, "maskad": masked,
                    "kategori": "namn", "roll": "vittne", "namn_kalla": "sida",
                    "namn_ocr": None}, "observerade": [], "utdrag":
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
    assert all(r["tid_typ"] == "klockslag" and r["relation"] is None for r in rows)
    assert named["vittne"]["namn_kalla"] == "sida"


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
    obs = [{"index": i, "tid_typ": "saknas", "tid_text": None, "tid_fran": None,
            "tid_till": None, "relation": None,
            "plats": {}, "handelse_id": "skotten" if i == 0 else "efter_skotten",
            "vittne": {"namn": "Anna Berg", "maskad": False, "kategori": "namn", "roll": None,
                       "namn_kalla": "sida", "namn_ocr": None},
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


def test_with_effective_times_treats_non_dict_relation_as_missing(cfg):
    rows = [_rad("t", relation="efter"), _rad("l", relation=["efter", "strax"], stem="B")]
    for row in with_effective_times(rows, cfg):
        assert row["tid_eff_fran"] is None and row["tid_harledd"] is False
        assert row["harledning"] is None


@pytest.mark.neo4j
def test_bara_granskade_excludes_machine_checked(neo4j_session, cfg):
    from graph.document_rows import build_document_rows
    from graph.load_documents import write_document_layer
    from ontologi import load_graph
    from operations.context import OperationContext, ProgressSink

    class Sink(ProgressSink):
        def write_log(self, message, level="info"):
            pass

    ctx = OperationContext(sink=Sink(), cancel_requested=lambda: False)
    stem = "Maskin-Q"
    meta = {"pdf_stem": stem, "arkiv": "palme", "nr": "Maskin-Q", "titel": "Maskintest",
            "bestallt": None, "upplagt": None, "anmarkning": None, "antal_sidor": None,
            "dokumentdatum": None, "avkortat": False, "uppslag": [], "hanvisningar": [],
            "del_av": None}
    write_document_layer(neo4j_session, build_document_rows([meta], {stem: 1}), batch=10, ctx=ctx)
    obs = [{"index": i, "tid_text": None, "tid_fran": None, "tid_till": None,
            "plats": {}, "handelse_id": "skotten",
            "vittne": {"namn": "Anna Berg", "maskad": False, "kategori": "namn", "roll": None},
            "observerade": [], "utdrag": f"Ett utdrag med testnummer {i}.", "osakerhet": None}
           for i in range(2)]
    ext = {"pdf_stem": stem, "sida": 1, "text_hash": "b" * 64, "schemaversion": 1,
           "profile": "test", "model": "test", "raw": "{}", "parsed": {"observationer": obs},
           "n_observationer": 2, "extracted_at": "2026-11-28T00:00:00"}
    load_graph.load_ontology(neo4j_session, [ext], cfg, ctx=ctx)
    approved = load_graph.observation_id(stem, 1, 0, load_graph.extraction_hash(ext))
    neo4j_session.run("MATCH (o:Observation) "
                      "SET o.status = CASE WHEN o.id = $id THEN 'godkänd' "
                      "ELSE 'maskinkontrollerad' END", id=approved).consume()

    granskade = fetch_observations(neo4j_session, stem=stem, bara_granskade=True)
    assert [r["id"] for r in granskade] == [approved]
    alla = fetch_observations(neo4j_session, stem=stem)
    assert {r["status"] for r in alla} == {"godkänd", "maskinkontrollerad"}
