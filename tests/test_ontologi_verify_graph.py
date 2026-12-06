"""Projektion och återkallning av maskinkontroll i Neo4j (kräver testdatabas)."""
from __future__ import annotations

import pytest

from ontologi import verify_graph

pytestmark = pytest.mark.neo4j


def _rad(oid: str, outcome: str = "maskinkontrollerad", revoked: str | None = None) -> dict:
    return {"observation_id": oid, "outcome": outcome, "verified_at": "2026-12-04T10:00:00",
            "revoked_at": revoked}


@pytest.fixture
def graf(neo4j_session):
    neo4j_session.run("""
        CREATE (:Observation {id:'o', status:'ogranskad'})
        CREATE (:Observation {id:'g', status:'godkänd'})
        CREATE (:Observation {id:'m', status:'maskinkontrollerad',
                              maskinkontrollerad_at:'x'})
    """).consume()
    return neo4j_session


def _nod(session, oid):
    return session.run("MATCH (o:Observation {id:$id}) RETURN properties(o) AS o",
                       id=oid).single()["o"]


def test_projection_sets_unreviewed(graf) -> None:
    assert verify_graph.project(graf, [_rad("o")]) == 1
    nod = _nod(graf, "o")
    assert nod["status"] == "maskinkontrollerad"
    assert nod["maskinkontrollerad_at"] == "2026-12-04T10:00:00"
    assert "__granskningslas" not in nod


def test_projection_never_overwrites_human_decision(graf) -> None:
    assert verify_graph.project(graf, [_rad("g")]) == 0
    assert _nod(graf, "g")["status"] == "godkänd"


def test_projection_skips_revoked_and_other_outcomes(graf) -> None:
    rader = [_rad("o", revoked="2026-12-05"), _rad("o", outcome="till_granskning")]
    assert verify_graph.project(graf, rader) == 0
    assert _nod(graf, "o")["status"] == "ogranskad"


def test_duplicate_rows_and_ids_count_once(graf) -> None:
    assert verify_graph.project(graf, [_rad("o"), _rad("o")]) == 1
    assert verify_graph.revert(graf, ["o", "o"]) == 1


def test_revert_only_touches_machine_checked(graf) -> None:
    assert verify_graph.revert(graf, ["o", "g", "m"]) == 1
    assert _nod(graf, "m")["status"] == "ogranskad"
    assert "maskinkontrollerad_at" not in _nod(graf, "m")
    assert _nod(graf, "g")["status"] == "godkänd"
    assert _nod(graf, "o")["status"] == "ogranskad"
