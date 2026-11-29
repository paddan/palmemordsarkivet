"""Gruppförslag, bevisning och transaktionella identitetsbeslut."""

import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from neo4j import GraphDatabase
from ontologi.backup import export_review, restore_review
from ontologi.identity_review import (
    apply_identity_group,
    plan_groups,
    preview_identity_group,
    reject_identity_pair,
)
from ontologi.review import set_link_status
from ontologi.view import witness_groups


def _w(i, name="Stig Engström", *, links=(), typ="vittne"):
    return {"id": i, "namn": name, "observation_ids": [i], "typ": typ,
            "links": [{"id": peer, "status": status} for peer, status in links]}


def test_name_matches_form_one_proposal_without_confirming_identity():
    rows = [_w("a"), _w("b", "  STIG  ENGSTRÖM "), _w("c"), _w("m", typ="maskad")]
    group, = plan_groups(rows)
    assert [w["id"] for w in group["members"]] == ["a", "b", "c"]
    assert group["approved_pairs"] == []
    assert len({g["label"] for g in witness_groups(rows)}) == 3


def test_rejection_cannot_be_hidden_by_a_transitive_path():
    rows = [_w("a", links=[("b", "godkänd"), ("c", "avvisad")]),
            _w("b", "S. Engström", links=[("c", "godkänd")]), _w("c")]
    group = next(g for g in plan_groups(rows) if g["name_key"] == "stig engström")
    assert group["conflict"]
    assert group["rejected_pairs"] == [("a", "c")]
    assert sorted(g["observation_ids"] for g in witness_groups(rows)) == [["a"], ["b"], ["c"]]


def test_existing_link_between_different_names_can_be_reviewed_in_group():
    rows = [_w("a", links=[("b", "godkänd")]), _w("b", "S. Engström")]
    group = next(g for g in plan_groups(rows) if g["name_key"] == "stig engström")
    assert [w["id"] for w in group["members"]] == ["a", "b"]
    assert group["approved_pairs"] == [("a", "b")]


def _seed(session):
    session.run("""UNWIND ['a','b','c','d'] AS i
        CREATE (d:Dokument {stem:i}), (s:Sida {id:i+'#1'})
        CREATE (w:Vittne {id:i,namn:'Stig Engström',stem:i})
        CREATE (:Observation {id:'o'+i,stem:i,sida:1,status:'ogranskad',extraktion_hash:'x'})
              -[:KÄLLA]->(s)
        WITH i,w
        MATCH (o:Observation {id:'o'+i}) CREATE (o)-[:LÄMNAD_AV]->(w)
    """).consume()
    session.run("MATCH (a:Dokument {stem:'a'}),(b:Dokument {stem:'b'}) CREATE (b)-[:HÄNVISAR_TILL]->(a)").consume()


def _preview(session, a, members, evidence=None):
    return preview_identity_group(session, anchor_id=a, member_ids=members, evidence=evidence or {})


def _apply(session, a, members, plan, evidence=None):
    return apply_identity_group(session, anchor_id=a, member_ids=members, evidence=evidence or {},
                                expected=plan["token"])


@pytest.mark.neo4j
def test_preview_is_read_only_and_manual_links_roundtrip(neo4j_session):
    s = neo4j_session
    _seed(s)
    reject_identity_pair(s, "a", "c")
    evidence = {"b": {"stem": "b", "sida": 1, "observation_id": "ob"}}
    plan = _preview(s, "a", ["b", "d", "c"], evidence)
    assert plan["add"] == ["b", "d"]
    assert list(plan["blocked"]) == ["c"]
    assert plan["evidence"]["b"]["regel"] == "namn_och_hänvisning"
    assert s.run("MATCH ()-[r:SAMMA_PERSON]->() RETURN count(r) AS n").single()["n"] == 1
    with pytest.raises(ValueError, match="blockerad"):
        _apply(s, "a", ["b", "d", "c"], plan, evidence)
    plan = _preview(s, "a", ["b"], evidence)
    s.run("MATCH (o:Observation {id:'ob'}) SET o.extraktion_hash='y'").consume()
    with pytest.raises(ValueError, match="ändrats"):
        _apply(s, "a", ["b"], plan, evidence)
    plan = _preview(s, "a", ["b"], evidence)
    assert _apply(s, "a", ["b"], plan, evidence)["add"] == ["b"]
    assert _apply(s, "a", ["b"], plan, evidence)["already_approved"] == ["b"]
    backup = export_review(s)
    assert [(r["to_id"], r["status"]) for r in backup["samma_person"]] == [
        ("b", "godkänd"), ("c", "avvisad"),
    ]
    s.run("MATCH ()-[r:SAMMA_PERSON]->() DELETE r").consume()
    assert restore_review(s, backup)["samma_person"] == 2
    assert export_review(s)["samma_person"] == backup["samma_person"]
    reject_identity_pair(s, "b", "a")
    assert s.run("MATCH (:Vittne {id:'a'})-[r:SAMMA_PERSON]->(:Vittne {id:'b'}) RETURN r.status AS status").single()["status"] == "avvisad"


@pytest.mark.neo4j
def test_group_and_single_decision_cannot_race_past_rejection(neo4j_session):
    s = neo4j_session
    _seed(s)
    reject_identity_pair(s, "a", "c")
    s.run("MATCH (b:Vittne {id:'b'}),(c:Vittne {id:'c'}) CREATE (b)-[:SAMMA_PERSON {status:'ogranskad'}]->(c)").consume()
    plan = _preview(s, "a", ["b"])
    start = Barrier(2, timeout=10)

    def worker(group):
        with GraphDatabase.driver(os.environ["NEO4J_TEST_URI"], auth=(
                os.getenv("NEO4J_TEST_USER", "neo4j"), os.getenv("NEO4J_TEST_PASSWORD", ""),
        )) as driver, driver.session() as session:
            start.wait()
            try:
                if group:
                    _apply(session, "a", ["b"], plan)
                else:
                    set_link_status(session, "SAMMA_PERSON", "b", "c", "godkänd")
            except ValueError:
                return False
            return True

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(worker, [False, True])) == [False, True]
    assert s.run("MATCH ()-[r:SAMMA_PERSON {status:'godkänd'}]->() RETURN count(r) AS n").single()["n"] == 1
