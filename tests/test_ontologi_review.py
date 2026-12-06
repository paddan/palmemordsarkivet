"""Granskningsbeslut: validering samt transaktioner mot en tom testgraf."""
from __future__ import annotations

from datetime import datetime

import pytest

from ontologi import review


class NoDatabase:
    """Ogiltig indata måste avvisas innan en databas kontaktas."""

    def execute_write(self, *args, **kwargs):
        pytest.fail("Ogiltig indata nådde databasen")


@pytest.mark.parametrize("status", ["ogranskad", "inaktuell", "rättad", "ok", ""])
def test_invalid_status_never_reaches_database(status):
    with pytest.raises(ValueError):
        review.set_status(NoDatabase(), "o", status)


@pytest.mark.parametrize("fran,till", [("1:23", None), ("24:00", None),
                                       ("23:60", None), ("23:22", "23:21")])
def test_invalid_time_never_reaches_database(fran, till):
    with pytest.raises(ValueError):
        review.correct_observation(NoDatabase(), "o", tid_typ="klockslag", tid_fran=fran,
                                   tid_till=till, relation=None,
                                   handelse_id=None, kartplats_id=None)


@pytest.mark.parametrize("lat,lon", [(91, 0), (0, -181), (float("nan"), 0),
                                     (0, float("inf")), (True, 0)])
def test_invalid_coordinates_never_reach_database(lat, lon):
    with pytest.raises(ValueError):
        review.place_unknown_location(NoDatabase(), "o", namn="Ny plats", lat=lat, lon=lon)


@pytest.mark.parametrize("changes", [{"typ": "okänd"}, {"min": 190, "max": 180},
                                      {"min": float("nan")}, {"enhet": "år"},
                                      {"typ": "hår"}, {"varde_text": ""}])
def test_invalid_signalement_never_reaches_database(changes):
    values = dict(typ="längd", varde_text="180 cm", min=180, max=180, enhet="cm")
    values.update(changes)
    with pytest.raises(ValueError):
        review.correct_signalement(NoDatabase(), "o", "e", **values)


@pytest.fixture
def graph(neo4j_session):
    neo4j_session.run("""
        CREATE (o:Observation {id:'o', status:'ogranskad', tid_fran:'23:21'})
        CREATE (h:Händelse {id:'h'}), (:Händelse {id:'h2'})
        CREATE (k:Kartplats {id:'k'}), (:Kartplats {id:'k2'})
        CREATE (o)-[:AVSER]->(h), (o)-[:PLATS]->(k)
        CREATE (o)-[:OBSERVERADE]->(p:ObserveradPerson {id:'p'})
        CREATE (p)-[:SIGNALEMENT]->(:Egenskap {id:'e', typ:'hår', varde_text:'mörkt'})
        CREATE (n:Nyckelperson {id:'n'}), (:Nyckelperson {id:'n2'})
        CREATE (p)-[:KAN_VARA {status:'ogranskad'}]->(n)
        CREATE (v:Vittne {id:'v'}), (w:Vittne {id:'w'})
        CREATE (o)-[:LÄMNAD_AV]->(v)
        CREATE (v)-[:SAMMA_PERSON {status:'ogranskad'}]->(w)
        CREATE (m:MaskadUppgift {id:'m'})
        CREATE (m)-[:SAMMA_PERSON {status:'ogranskad'}]->(w)
    """).consume()
    return neo4j_session


def _node(session, label="Observation", id="o"):
    return session.run(f"MATCH (n:{label} {{id:$id}}) RETURN properties(n) AS n", id=id).single()["n"]


def _correction(session, **changes):
    values = dict(tid_typ="klockslag", tid_fran="23:23", tid_till="23:24", relation=None,
                  handelse_id="h2", kartplats_id="k2")
    values.update(changes)
    review.correct_observation(session, "o", **values)


@pytest.mark.neo4j
def test_approve_and_reject_set_status_and_time(graph):
    for status in ("godkänd", "avvisad"):
        review.set_status(graph, "o", status)
        node = _node(graph)
        assert node["status"] == status
        assert datetime.fromisoformat(node["granskad_at"]).utcoffset().total_seconds() == 0


@pytest.mark.neo4j
def test_missing_and_stale_observations_cannot_be_reviewed(graph):
    with pytest.raises(ValueError):
        review.set_status(graph, "saknas", "godkänd")
    graph.run("MATCH (o:Observation) SET o.status='inaktuell'").consume()
    for status, allow in [("godkänd", False), ("godkänd", True), ("avvisad", False)]:
        with pytest.raises(ValueError):
            review.set_status(graph, "o", status, tillat_inaktuell=allow)
    with pytest.raises(ValueError):
        _correction(graph)
    review.set_status(graph, "o", "avvisad", tillat_inaktuell=True)
    assert _node(graph)["status"] == "avvisad"


@pytest.mark.neo4j
def test_correction_keeps_first_original_including_null_and_replaces_links(graph):
    _correction(graph)
    _correction(graph, tid_typ="saknas", tid_fran=None, tid_till=None, handelse_id=None,
                kartplats_id=None)
    node = _node(graph)
    assert node["original_sparat"] is True
    assert node["original_tid_fran"] == "23:21"
    assert node.get("original_tid_till") is None
    assert node["original_handelse_id"] == "h"
    assert node["original_kartplats_id"] == "k"
    assert node.get("tid_fran") is None and node.get("tid_till") is None
    assert node["status"] == "rättad" and node["granskad_at"]
    assert graph.run("MATCH (:Observation {id:'o'})-[r:AVSER|PLATS]->() RETURN count(r) AS n").single()["n"] == 0


@pytest.mark.neo4j
@pytest.mark.parametrize("changes", [{"handelse_id": "saknas"}, {"kartplats_id": "saknas"}])
def test_invalid_correction_rolls_back_all_fields(graph, changes):
    before = _node(graph)
    with pytest.raises(ValueError):
        _correction(graph, **changes)
    assert _node(graph) == before


@pytest.mark.neo4j
def test_same_person_never_for_masked_and_reverse_witness_link_works(graph):
    with pytest.raises(ValueError):
        review.set_link_status(graph, "SAMMA_PERSON", "m", "w", "godkänd")
    review.set_link_status(graph, "SAMMA_PERSON", "w", "v", "avvisad")
    edge = graph.run("MATCH (:Vittne {id:'v'})-[r:SAMMA_PERSON]->() RETURN properties(r) AS r").single()["r"]
    assert edge["status"] == "avvisad" and edge["granskad_at"]


@pytest.mark.neo4j
def test_kan_vara_review_preserves_source_and_does_not_approve_observation(graph):
    review.add_kan_vara(graph, "p", "n")
    review.add_kan_vara(graph, "p", "n2")
    review.add_kan_vara(graph, "p", "n2")
    review.set_link_status(graph, "KAN_VARA", "p", "n", "avvisad")
    edges = graph.run("MATCH (:ObserveradPerson {id:'p'})-[r:KAN_VARA]->(n) RETURN n.id AS id, properties(r) AS r ORDER BY id").data()
    assert len(edges) == 2
    assert edges[0]["r"]["status"] == "avvisad"
    assert "kalla" not in edges[0]["r"]
    assert edges[1]["r"]["kalla"] == "granskning"
    assert edges[1]["r"]["granskad_at"]
    assert _node(graph)["status"] == "ogranskad"
    assert "granskad_at" not in _node(graph)


@pytest.mark.neo4j
def test_stale_kan_vara_owner_cannot_change_links(graph):
    graph.run("MATCH (o:Observation) SET o.status='inaktuell'").consume()
    with pytest.raises(ValueError):
        review.add_kan_vara(graph, "p", "n2")
    with pytest.raises(ValueError):
        review.set_link_status(graph, "KAN_VARA", "p", "n", "godkänd")


@pytest.mark.neo4j
def test_unknown_place_gets_coordinates_and_preserves_original(graph):
    pid = review.place_unknown_location(graph, "o", namn="Ny plats / hörnet", lat=59.3, lon=18.0)
    assert pid == "ny-plats-hörnet"
    assert _node(graph, "Kartplats", pid) == dict(id=pid, namn="Ny plats / hörnet", lat=59.3, lon=18.0, kalla="granskning")
    assert _node(graph)["original_kartplats_id"] == "k"
    assert _node(graph)["status"] == "rättad"
    places = graph.run("MATCH (:Observation {id:'o'})-[:PLATS]->(k) RETURN k.id AS id").data()
    assert places == [{"id": pid}]


@pytest.mark.neo4j
def test_signalement_correction_keeps_first_original_and_reviews_observation(graph):
    for lo in (180, 185):
        review.correct_signalement(graph, "o", "e", typ="längd", varde_text="lång", min=lo, max=190, enhet="cm")
    sig = _node(graph, "Egenskap", "e")
    assert sig["original_sparat"] is True
    assert sig["original_typ"] == "hår" and sig["original_varde_text"] == "mörkt"
    assert sig.get("original_min") is None and sig.get("original_max") is None
    assert sig.get("original_enhet") is None
    assert sig["min"] == 185 and sig["max"] == 190
    obs = _node(graph)
    assert obs["status"] == "rättad" and obs["granskad_at"]
    assert obs["original_tid_fran"] == "23:21" and obs["original_sparat"] is True


@pytest.mark.neo4j
def test_signalement_must_belong_to_active_observation(graph):
    graph.run("CREATE (:Observation {id:'annan', status:'ogranskad'})").consume()
    with pytest.raises(ValueError):
        review.correct_signalement(graph, "annan", "e", typ="hår", varde_text="ljust", min=None, max=None, enhet=None)
    graph.run("MATCH (o:Observation {id:'o'}) SET o.status='inaktuell'").consume()
    with pytest.raises(ValueError):
        review.correct_signalement(graph, "o", "e", typ="hår", varde_text="ljust", min=None, max=None, enhet=None)
    assert _node(graph, "Egenskap", "e")["varde_text"] == "mörkt"


@pytest.mark.parametrize("kind,status", [("SAMMA_UPPGIFT", "godkänd"),
                                          ("KAN_VARA", "ogranskad")])
def test_invalid_link_decision_never_reaches_database(kind, status):
    with pytest.raises(ValueError):
        review.set_link_status(NoDatabase(), kind, "p", "n", status)


@pytest.mark.neo4j
def test_originally_missing_time_and_links_stay_null_after_two_corrections(graph):
    graph.run("MATCH (o:Observation {id:'o'})-[r:AVSER|PLATS]->() DELETE r").consume()
    graph.run("MATCH (o:Observation {id:'o'}) REMOVE o.tid_fran").consume()
    _correction(graph)
    links = graph.run("""
        MATCH (:Observation {id:'o'})-[:AVSER]->(h),
              (:Observation {id:'o'})-[:PLATS]->(k)
        RETURN h.id AS h, k.id AS k
    """).data()
    assert links == [{"h": "h2", "k": "k2"}]
    _correction(graph, tid_fran="23:25", tid_till=None, handelse_id="h", kartplats_id="k")
    obs = _node(graph)
    assert obs["original_sparat"] is True
    assert all(obs.get(k) is None for k in ("original_tid_fran", "original_tid_till",
                                           "original_handelse_id", "original_kartplats_id"))


@pytest.mark.neo4j
def test_missing_link_or_target_never_creates_nodes(graph):
    for action in (
        lambda: review.add_kan_vara(graph, "p", "saknas"),
        lambda: review.add_kan_vara(graph, "saknas", "n"),
        lambda: review.set_link_status(graph, "KAN_VARA", "p", "n2", "godkänd"),
    ):
        with pytest.raises(ValueError):
            action()
    assert graph.run("MATCH (n {id:'saknas'}) RETURN count(n) AS n").single()["n"] == 0
    assert graph.run("MATCH ()-[r:KAN_VARA]->() RETURN count(r) AS n").single()["n"] == 1
    assert _node(graph)["status"] == "ogranskad"


@pytest.mark.neo4j
def test_unknown_place_rejects_conflicting_coordinates_and_stale_observation(graph):
    graph.run("MATCH (k:Kartplats {id:'k'}) SET k.namn='Referens', k.lat=59.0, k.lon=18.0").consume()
    with pytest.raises(ValueError, match="koordinat"):
        review.place_unknown_location(graph, "o", namn="k", lat=1.0, lon=2.0)
    assert _node(graph, "Kartplats", "k") == dict(id="k", namn="Referens", lat=59.0, lon=18.0)
    graph.run("MATCH (o:Observation) SET o.status='inaktuell'").consume()
    with pytest.raises(ValueError):
        review.place_unknown_location(graph, "o", namn="Skapa inte", lat=59.0, lon=18.0)
    assert graph.run("MATCH (k:Kartplats {id:'skapa-inte'}) RETURN count(k) AS n").single()["n"] == 0


@pytest.mark.neo4j
def test_witness_link_review_is_independent_of_historic_observation_status(graph):
    graph.run("MATCH (o:Observation) SET o.status='inaktuell'").consume()
    graph.run("CREATE (o:Observation {id:'ny', status:'ogranskad'}) WITH o MATCH (v:Vittne {id:'v'}) CREATE (o)-[:LÄMNAD_AV]->(v)").consume()
    review.set_link_status(graph, "SAMMA_PERSON", "v", "w", "godkänd")
    edge = graph.run("MATCH (:Vittne {id:'v'})-[r:SAMMA_PERSON]->() RETURN properties(r) AS r").single()["r"]
    assert edge["status"] == "godkänd" and edge["granskad_at"]
    assert _node(graph)["status"] == "inaktuell"


@pytest.mark.neo4j
def test_unknown_place_completes_existing_missing_coordinates(graph):
    graph.run("MATCH (k:Kartplats {id:'k'}) SET k.namn='Referens', k.lat=59.0").consume()
    review.place_unknown_location(graph, "o", namn="k", lat=59.0, lon=18.0)
    assert _node(graph, "Kartplats", "k") == dict(
        id="k", namn="Referens", lat=59.0, lon=18.0, kalla="granskning")
    assert _node(graph)["status"] == "rättad"


@pytest.mark.neo4j
def test_corrections_leave_no_lock_property(graph):
    _correction(graph)
    assert set(_node(graph)) == {
        "id", "status", "tid_typ", "tid_fran", "tid_till", "granskad_at", "original_sparat",
        "original_tid_fran", "original_handelse_id", "original_kartplats_id",
    }


@pytest.mark.neo4j
def test_correction_waits_for_lock_before_reading_first_original(graph, monkeypatch):
    import os
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from neo4j import GraphDatabase

    reached_original = Event()
    original = review._original

    def record_original(*args):
        reached_original.set()
        return original(*args)

    monkeypatch.setattr(review, "_original", record_original)
    # En annan skrivare håller nodlåset och har ännu inte committat sin ändring.
    with graph.begin_transaction() as held:
        held.run("MATCH (o:Observation {id:'o'}) SET o.tid_fran='23:25'").consume()
        with GraphDatabase.driver(os.environ["NEO4J_TEST_URI"], auth=(
            os.environ.get("NEO4J_TEST_USER", "neo4j"),
            os.environ.get("NEO4J_TEST_PASSWORD", ""),
        )) as driver, ThreadPoolExecutor(max_workers=1) as pool:
            def correct():
                with driver.session() as other:
                    _correction(other)

            result = pool.submit(correct)
            try:
                # Utan lås nås originalskrivningen med ett gammalt, läst värde.
                # Med lås väntar läsningen tills den första skrivaren är klar.
                reached_original.wait(timeout=0.3)
            finally:
                held.commit()
            result.result(timeout=10)
    assert _node(graph)["original_tid_fran"] == "23:25"


@pytest.mark.neo4j
def test_correct_to_relative_keeps_original(graph):
    graph.run("""MATCH (o:Observation {id:'o'})
                 SET o.tid_typ='klockslag', o.tid_till='23:22'""").consume()
    _correction(graph, tid_typ="relativ", tid_fran=None, tid_till=None,
                relation={"riktning": "efter", "narhet": "strax", "ankare": "h"})
    node = _node(graph)
    assert node["tid_typ"] == "relativ"
    assert node.get("tid_fran") is None and node.get("tid_till") is None
    assert (node["relation_riktning"], node["relation_narhet"],
            node["relation_ankare"]) == ("efter", "strax", "h")
    assert node["original_tid_typ"] == "klockslag"
    assert node["original_tid_fran"] == "23:21" and node["original_tid_till"] == "23:22"
    assert node.get("original_relation_riktning") is None
    # Tillbaka till klockslag: relationen nollas, första originalet står kvar.
    _correction(graph)
    node = _node(graph)
    assert node["tid_typ"] == "klockslag" and node["tid_fran"] == "23:23"
    assert all(node.get(k) is None for k in ("relation_riktning", "relation_narhet",
                                             "relation_ankare"))
    assert node["original_tid_typ"] == "klockslag"
    # En relativ rättning efter en relativ sparar den första relationen som original.
    _correction(graph, tid_typ="relativ", relation={"riktning": "före", "narhet": "en stund",
                                                    "ankare": None})
    _correction(graph, tid_typ="relativ", relation={"riktning": "under", "narhet": "obestämd",
                                                    "ankare": "h"})
    assert _node(graph)["original_tid_typ"] == "klockslag"


@pytest.mark.neo4j
@pytest.mark.parametrize("changes", [
    {"tid_typ": "relativ", "relation": {"riktning": "snett", "narhet": "strax", "ankare": "h"}},
    {"tid_typ": "relativ", "relation": {"riktning": "efter", "narhet": "mycket", "ankare": "h"}},
    {"tid_typ": "relativ", "relation": {"riktning": "efter", "narhet": "strax", "ankare": "saknas"}},
    {"tid_typ": "relativ", "relation": None},
    {"tid_typ": "klockslag", "tid_fran": None},
    {"tid_typ": "okänd"},
])
def test_correct_validation_rejects_bad_relation(graph, changes):
    before = _node(graph)
    with pytest.raises(ValueError):
        _correction(graph, **changes)
    assert _node(graph) == before
