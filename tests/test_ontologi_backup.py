"""Säkerhetskopior av granskningen; riktiga grafer enbart via testfixturen."""
from __future__ import annotations

import json
import re
from contextlib import nullcontext
from datetime import UTC, datetime
from unittest.mock import Mock

import pytest

import admin_ui
from ontologi import backup
from operations.context import OperationContext, ProgressSink
from operations.registry import get_registry


class Sink(ProgressSink):
    def __init__(self):
        self.lines = []

    def write_log(self, message, level="info"):
        self.lines.append((level, message))


def _empty():
    return {"version": 2, "exporterad": "2026-11-28T12:00:00+00:00",
            "observationer": [], "signalement": [], "kan_vara": [],
            "samma_person": [], "kartplatser": []}


def _seed(session):
    session.run("""
    CREATE (o:Observation {id:'o', status:'ogranskad', tid_fran:'23:21', tid_till:'23:22'})
    CREATE (u:Observation {id:'u', status:'ogranskad'})
    CREATE (s:Observation {id:'s', status:'inaktuell'})
    CREATE (h:Händelse {id:'h'}), (h2:Händelse {id:'h2'})
    CREATE (k:Kartplats {id:'k', namn:'Platsen'})
    CREATE (o)-[:AVSER]->(h), (o)-[:PLATS]->(k)
    CREATE (p:ObserveradPerson {id:'p'}), (o)-[:OBSERVERADE]->(p)
    CREATE (e:Egenskap {id:'e', typ:'längd', varde_text:'180 cm', min:180, max:180, enhet:'cm'})
    CREATE (p)-[:SIGNALEMENT]->(e)
    CREATE (n:Nyckelperson {id:'n'}), (n2:Nyckelperson {id:'n2'})
    CREATE (p)-[:KAN_VARA {status:'ogranskad'}]->(n)
    CREATE (a:Vittne {id:'a'}), (b:Vittne {id:'b'})
    CREATE (a)-[:SAMMA_PERSON {status:'ogranskad'}]->(b)
    """).consume()


@pytest.mark.neo4j
def test_roundtrip_restores_null_originals_signalement_and_manual_links(neo4j_session):
    from ontologi import review

    s = neo4j_session
    _seed(s)
    review.correct_observation(s, "o", tid_typ="klockslag", tid_fran="23:23", tid_till=None,
                               relation=None, handelse_id="h2", kartplats_id=None)
    review.correct_signalement(s, "o", "e", typ="längd", varde_text="över 185 cm",
                               min=185, max=None, enhet="cm")
    review.add_kan_vara(s, "p", "n2")
    review.set_link_status(s, "KAN_VARA", "p", "n", "avvisad")
    review.set_link_status(s, "SAMMA_PERSON", "a", "b", "godkänd")
    review.place_unknown_location(s, "o", namn="Granskad plats", lat=59.3, lon=18.1)
    data = backup.export_review(s)
    assert [o["id"] for o in data["observationer"]] == ["o"]
    assert data["observationer"][0]["tid_till"] is None
    assert data["observationer"][0]["original_sparat"] is True
    assert data["signalement"][0]["original_min"] == 180
    assert data["signalement"][0]["max"] is None
    manual = next(r for r in data["kan_vara"] if r["to_id"] == "n2")
    assert manual["kalla"] == "granskning"
    s.run("MATCH (n) DETACH DELETE n").consume()
    _seed(s)
    result = backup.restore_review(s, json.loads(json.dumps(data)))
    assert result == {"observationer": 1, "signalement": 1, "kan_vara": 2,
                      "samma_person": 1, "kartplatser": 1, "vittnesbyten": 0,
                      "vittnesnamn": 0, "vittnesbekraftelser": 0, "saknas": 0}
    restored = backup.export_review(s)
    obs = restored["observationer"][0]
    assert (obs["tid_fran"], obs["tid_till"]) == ("23:23", None)
    egenskap = restored["signalement"][0]
    assert (egenskap["typ"], egenskap["varde_text"], egenskap["min"],
            egenskap["max"], egenskap["enhet"]) == ("längd", "över 185 cm", 185, None, "cm")
    assert restored | {"exporterad": None} == data | {"exporterad": None}
    backup.restore_review(s, data)
    assert s.run("MATCH ()-[r:KAN_VARA]->() RETURN count(r) AS n").single()["n"] == 2


@pytest.mark.neo4j
def test_restore_counts_missing_items_and_never_creates_observation(neo4j_session):
    s = neo4j_session
    _seed(s)
    data = _empty()
    data["observationer"] = [{"id": "missing", "status": "godkänd", "granskad_at": "2026-11-28T12:00:00+00:00",
                              "tid_fran": None, "tid_till": None,
                              "handelse_id": None, "kartplats_id": None, "tid_typ": None,
                              "relation_riktning": None, "relation_narhet": None,
                              "relation_ankare": None}]
    data["kan_vara"] = [
        {"from_id": "missing", "to_id": "n", "status": "godkänd", "kalla": "granskning"},
        {"from_id": "p", "to_id": "n2", "status": "avvisad"},
        {"from_id": "a", "to_id": "n", "status": "godkänd", "kalla": "granskning"},
    ]
    result = backup.restore_review(s, data)
    assert result["saknas"] == 4
    assert result["observationer"] == result["kan_vara"] == 0
    assert s.run("MATCH (o:Observation) RETURN count(o) AS n").single()["n"] == 3


@pytest.mark.neo4j
def test_restore_cannot_reactivate_stale_observation_or_its_signalement(neo4j_session):
    s = neo4j_session
    _seed(s)
    s.run("MATCH (o:Observation {id:'o'}) SET o.status='rättad', o.granskad_at='2026-11-28T12:00:00+00:00'").consume()
    data = backup.export_review(s)
    data["signalement"] = [{"id": "e", "observation_id": "o", "typ": "längd",
                             "varde_text": "190", "min": 190, "max": 190, "enhet": "cm"}]
    data["kan_vara"] = [{"from_id": "p", "to_id": "n2", "status": "godkänd",
                          "kalla": "granskning"}]
    s.run("MATCH (o:Observation {id:'o'}) SET o.status='inaktuell'").consume()
    res = backup.restore_review(s, data)
    assert res["observationer"] == res["signalement"] == res["kan_vara"] == 0
    assert res["saknas"] == 3
    assert s.run("MATCH (o:Observation {id:'o'}) RETURN o.status AS s").single()["s"] == "inaktuell"
    assert s.run("MATCH (e:Egenskap {id:'e'}) RETURN e.min AS n").single()["n"] == 180


@pytest.mark.neo4j
def test_restore_rolls_back_all_writes_on_late_failure(neo4j_session):
    s = neo4j_session
    _seed(s)
    s.run("CREATE CONSTRAINT backup_test_place IF NOT EXISTS FOR (p:Kartplats) REQUIRE p.namn IS UNIQUE").consume()
    data = _empty()
    data["kartplatser"] = [{"id": "first", "namn": "Ny plats", "lat": 59, "lon": 18},
                           {"id": "second", "namn": "Platsen", "lat": 59, "lon": 18}]
    try:
        with pytest.raises(Exception, match="[Cc]onstraint|already exists"):
            backup.restore_review(s, data)
        assert s.run("MATCH (k:Kartplats {id:'first'}) RETURN count(k) AS n").single()["n"] == 0
    finally:
        s.run("DROP CONSTRAINT backup_test_place IF EXISTS").consume()


@pytest.mark.neo4j
def test_original_null_survives_restore_and_a_second_correction(neo4j_session):
    from ontologi import review

    s = neo4j_session
    _seed(s)
    s.run("MATCH (e:Egenskap {id:'e'}) REMOVE e.max").consume()
    review.correct_observation(s, "u", tid_typ="klockslag", tid_fran="23:23", tid_till=None,
                               relation=None, handelse_id="h", kartplats_id="k")
    review.correct_signalement(s, "o", "e", typ="längd", varde_text="185 cm",
                               min=185, max=185, enhet="cm")
    data = backup.export_review(s)
    obs = next(o for o in data["observationer"] if o["id"] == "u")
    assert obs["original_sparat"] is True
    for key in ("tid_fran", "tid_till", "handelse_id", "kartplats_id"):
        assert obs[f"original_{key}"] is None
    assert data["signalement"][0]["original_max"] is None
    s.run("MATCH (n) DETACH DELETE n").consume()
    _seed(s)
    backup.restore_review(s, data)
    review.correct_observation(s, "u", tid_typ="klockslag", tid_fran="23:24", tid_till=None,
                               relation=None, handelse_id="h2", kartplats_id=None)
    review.correct_signalement(s, "o", "e", typ="längd", varde_text="190 cm",
                               min=190, max=190, enhet="cm")
    again = backup.export_review(s)
    u = next(o for o in again["observationer"] if o["id"] == "u")
    assert u["original_tid_fran"] is u["original_handelse_id"] is None
    assert again["signalement"][0]["original_max"] is None


@pytest.mark.parametrize("change", [
    {"version": 3}, {"observationer": [{"id": "o", "status": "ogranskad"}]},
    {"observationer": [{"id": "o", "status": "inaktuell"}]},
    {"kan_vara": [{"from_id": "p", "to_id": "n", "status": "ogranskad"}]},
])
def test_invalid_backup_is_rejected_before_opening_transaction(change):
    session = Mock()
    data = _empty() | change
    with pytest.raises(ValueError):
        backup.restore_review(session, data)
    session.execute_write.assert_not_called()


def test_backup_writes_named_json_and_does_not_overwrite_same_second(tmp_path, monkeypatch):
    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 11, 28, 12, tzinfo=UTC)

    monkeypatch.setattr(backup, "datetime", FixedDatetime)
    session = object()
    driver = Mock()
    driver.session.return_value = nullcontext(session)
    monkeypatch.setattr(backup, "connect_graph", lambda **kw: nullcontext(driver))
    monkeypatch.setattr(backup, "export_review", lambda s: _empty())
    sink = Sink()
    ctx = OperationContext(sink=sink, cancel_requested=lambda: False)
    assert backup.run_neo4j_backup(uri="bolt://test", user="test", out_dir=tmp_path, context=ctx) == 0
    files = list(tmp_path.glob("*.json"))
    assert len(files) == 1
    assert re.fullmatch(r"granskning-\d{8}-\d{6}\.json", files[0].name)
    assert json.loads(files[0].read_text()) == _empty()
    assert any(str(files[0]) in message for _, message in sink.lines)
    from operations.exceptions import OperationFailed
    with pytest.raises(OperationFailed):
        backup.run_neo4j_backup(uri="bolt://test", user="test", out_dir=tmp_path, context=ctx)
    assert json.loads(files[0].read_text()) == _empty()
    assert not list(tmp_path.glob("*.tmp"))


def test_restore_rejects_invalid_file_before_connecting(tmp_path, monkeypatch):
    path = tmp_path / "invalid.json"
    path.write_text('{"version":99}')
    connect = Mock(side_effect=AssertionError("Får inte ansluta"))
    monkeypatch.setattr(backup, "connect_graph", connect)
    from operations.exceptions import OperationFailed
    with pytest.raises(OperationFailed):
        backup.run_neo4j_restore(uri="bolt://test", user="test", file=path)
    connect.assert_not_called()


@pytest.mark.parametrize("group, values", [
    ("observationer", {"tid_fran": "25:99"}),
    ("observationer", {"tid_fran": True}),
    ("observationer", {"tid_fran": "23:30", "tid_till": "23:20"}),
    ("observationer", {"original_tid_fran": "23.21"}),
    ("observationer", {"granskad_at": "igår"}),
    ("kartplatser", {"lat": True}),
    ("kartplatser", {"lat": float("nan")}),
    ("kartplatser", {"lon": float("inf")}),
    ("kartplatser", {"lat": 91}),
    ("kartplatser", {"lon": -181}),
    ("kan_vara", {"status": "rättad"}),
    ("samma_person", {"status": "rättad"}),
    ("signalement", {"min": float("nan")}),
    ("signalement", {"original_min": True}),
])
def test_invalid_values_cannot_reach_graph(group, values):
    data = _empty()
    row = {"id": "o", "observation_id": "o", "from_id": "p", "to_id": "n",
           "status": "godkänd", "tid_fran": "23:21", "tid_till": None,
           "handelse_id": None, "kartplats_id": None, "tid_typ": "klockslag",
           "relation_riktning": None, "relation_narhet": None, "relation_ankare": None,
           "lat": 59, "lon": 18, "namn": "Plats"}
    data[group] = [row | values]
    session = Mock()
    with pytest.raises(ValueError):
        backup.restore_review(session, data)
    session.execute_write.assert_not_called()


def test_failed_serialization_leaves_no_discoverable_copy(tmp_path, monkeypatch):
    driver = Mock()
    driver.session.return_value = nullcontext(object())
    monkeypatch.setattr(backup, "connect_graph", lambda **kw: nullcontext(driver))
    monkeypatch.setattr(backup, "export_review", lambda s: _empty() | {"bad": float("nan")})
    from operations.exceptions import OperationFailed
    with pytest.raises(OperationFailed):
        backup.run_neo4j_backup(uri="bolt://test", user="test", out_dir=tmp_path)
    assert not list(tmp_path.glob("granskning-*.json"))


def test_failed_publication_cleans_temporary_file(tmp_path, monkeypatch):
    driver = Mock()
    driver.session.return_value = nullcontext(object())
    monkeypatch.setattr(backup, "connect_graph", lambda **kw: nullcontext(driver))
    monkeypatch.setattr(backup, "export_review", lambda s: _empty())
    monkeypatch.setattr(backup.os, "link", Mock(side_effect=OSError("Skrivfel")))
    from operations.exceptions import OperationFailed
    with pytest.raises(OperationFailed):
        backup.run_neo4j_backup(uri="bolt://test", user="test", out_dir=tmp_path)
    assert not list(tmp_path.iterdir())


def test_admin_shows_latest_backup_and_restore_uses_file_picker(tmp_path):
    from streamlit.testing.v1 import AppTest

    folder = tmp_path / "generated" / "neo4j-backup"
    folder.mkdir(parents=True)
    for name in ("granskning-20261128-100000.json", "granskning-20261128-120000.json", "other.json"):
        (folder / name).write_text("{}")
    app = AppTest.from_string(
        "import admin_ui\nfrom operations.registry import get_registry\n"
        f"admin_ui.render_operation_form(get_registry().get('neo4j-backup'), settings={{'base': {str(tmp_path)!r}}})"
    ).run()
    assert not app.exception
    assert any("granskning-20261128-120000.json" in c.value for c in app.caption)
    assert admin_ui.FILE_PICKERS[("neo4j-restore", "file")]["pattern"] == "granskning-*.json"
    assert get_registry().get("neo4j-restore").confirmation


@pytest.mark.neo4j
def test_backup_v2_roundtrip_time_model(neo4j_session):
    from ontologi import review

    s = neo4j_session
    _seed(s)
    review.correct_observation(s, "o", tid_typ="relativ", tid_fran=None, tid_till=None,
                               relation={"riktning": "efter", "narhet": "strax", "ankare": "h"},
                               handelse_id="h", kartplats_id=None)
    data = backup.export_review(s)
    assert data["version"] == 2
    obs = data["observationer"][0]
    assert (obs["tid_typ"], obs["relation_riktning"], obs["relation_narhet"],
            obs["relation_ankare"]) == ("relativ", "efter", "strax", "h")
    assert obs["original_tid_fran"] == "23:21" and obs["original_tid_typ"] is None
    s.run("MATCH (n) DETACH DELETE n").consume()
    _seed(s)
    assert backup.restore_review(s, json.loads(json.dumps(data)))["observationer"] == 1
    node = s.run("MATCH (o:Observation {id:'o'}) RETURN properties(o) AS o").single()["o"]
    assert node["tid_typ"] == "relativ" and node.get("tid_fran") is None
    assert (node["relation_riktning"], node["relation_ankare"]) == ("efter", "h")
    assert node.get("original_tid_typ") is None and node["original_tid_fran"] == "23:21"
    assert backup.export_review(s) | {"exporterad": None} == data | {"exporterad": None}


def test_backup_rejects_v1():
    with pytest.raises(ValueError, match="version 2"):
        backup.restore_review(Mock(), _empty() | {"version": 1})


def test_backup_rejects_invalid_time_model():
    obs = {"id": "o", "status": "rättad", "handelse_id": None, "kartplats_id": None,
           "tid_fran": None, "tid_till": None, "tid_typ": "relativ",
           "relation_riktning": "snett", "relation_narhet": "strax", "relation_ankare": None}
    session = Mock()
    with pytest.raises(ValueError, match="riktning"):
        backup.restore_review(session, _empty() | {"observationer": [obs]})
    session.execute_write.assert_not_called()


def test_backup_skips_machine_checked():
    tx = Mock()
    tx.run.return_value.data.return_value = []
    session = Mock()
    session.execute_read.side_effect = lambda fn: fn(tx)

    data = backup.export_review(session)

    statusar = [set(call.kwargs["status"]) for call in tx.run.call_args_list
                if "status" in call.kwargs]
    assert statusar and all("maskinkontrollerad" not in s and "ogranskad" not in s
                            for s in statusar)
    backup._validate(data)  # en export utan fel kastar inte


def test_restore_rejects_machine_checked_status():
    session = Mock()
    data = _empty() | {"observationer": [{"id": "o", "status": "maskinkontrollerad"}]}
    with pytest.raises(ValueError):
        backup.restore_review(session, data)
    session.execute_write.assert_not_called()
