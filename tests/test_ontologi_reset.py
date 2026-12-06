"""Tester för operationen reset-mordnatten (``ontologi.reset``). Inget test når nätet."""
from __future__ import annotations

from contextlib import closing

import pytest
from neo4j.exceptions import ServiceUnavailable

import db
from ontologi import load_graph
from ontologi import reset as oreset
from ontologi.run import Deps
from operations.context import OperationContext, ProgressSink
from operations.exceptions import OperationFailed

_real_connect = db.connect


class _Sink(ProgressSink):
    def __init__(self) -> None:
        self.rader: list[tuple[str, str]] = []

    def write_log(self, message: str, level: str = "info") -> None:
        self.rader.append((level, message))

    def write_progress(self, update) -> None:
        pass

    def write_traceback(self, exc: BaseException) -> None:
        pass

    def text(self) -> str:
        return "\n".join(m for _, m in self.rader)


def _ctx(sink: _Sink) -> OperationContext:
    return OperationContext(sink=sink, cancel_requested=lambda: False, debug=True)


class _Tx:
    def run(self, query, **params):
        class _Result:
            def data(self):
                return [{"n": 2}]

        return _Result()


class _Session:
    def __init__(self) -> None:
        self.queries: list[str] = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute_write(self, fn, query, **params):
        self.queries.append(query)
        return fn(_Tx(), query, **params)


class _Driver:
    def __init__(self, session, down=False):
        self.session_ = session
        self.down = down

    def verify_connectivity(self):
        if self.down:
            raise ServiceUnavailable("nere")

    def session(self):
        return self.session_

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def state(tmp_path, monkeypatch):
    path = tmp_path / "state.db"
    monkeypatch.setattr(db, "connect", lambda *a, **k: _real_connect(path))
    with closing(_real_connect(path)) as c:
        db.init_schema(c)
        db.upsert_ontology_extraction(c, {
            "pdf_stem": "S", "sida": 1, "text_hash": "h", "schemaversion": 1,
            "profile": "p", "model": "m", "raw": "{}", "parsed": {}, "n_observationer": 0,
        })
        db.record_ontology_failure(c, "S", 2, "h", 1, "m", "length")
    return path


def _counts(path):
    with closing(_real_connect(path)) as c:
        return len(db.list_ontology_extractions(c)), len(db.list_ontology_failures(c))


def test_clear_ontology_extractions(state):
    with closing(_real_connect(state)) as c:
        assert db.clear_ontology_extractions(c) == (1, 1)
        assert db.clear_ontology_extractions(c) == (0, 0)
    assert _counts(state) == (0, 0)


def test_reset_graph_only_touches_ontology_labels():
    session = _Session()
    antal = load_graph.reset_ontology_graph(session)
    assert set(antal) == set(load_graph.RESET_LABELS) | {"Händelse (borttagna)"}
    for q in session.queries[:-1]:
        assert "DETACH DELETE" in q
        assert sum(f":{lbl})" in q for lbl in load_graph.RESET_LABELS) == 1
        for annan in ("Sida", "Kartplats", "Nyckelperson", "NÄMNER", "Dokument", "Händelse"):
            assert annan not in q
    assert "borttagen: true" in session.queries[-1]
    assert "Sida" not in session.queries[-1]


@pytest.fixture
def fellogg(monkeypatch):
    rader: list[tuple[str, str, str]] = []
    monkeypatch.setattr(oreset.errors_log, "log_error", lambda *a: rader.append(a))
    return rader


_INGET_BORTTAGET = "Neo4j svarar inte — ingenting har tagits bort. Kör igen när Neo4j är igång."


def test_reset_fails_without_graph_and_keeps_state(state, fellogg):
    sink = _Sink()
    deps = Deps(driver_factory=lambda uri, auth: _Driver(_Session(), down=True),
                password=lambda: "pw")
    with pytest.raises(OperationFailed) as fel:
        oreset.run_reset_mordnatten(uri="u", user="neo4j", context=_ctx(sink), deps=deps)
    assert str(fel.value) == _INGET_BORTTAGET
    assert _counts(state) == (1, 1)
    assert fellogg and fellogg[0][0] == "reset-mordnatten"


def test_reset_fails_without_password_and_keeps_state(state, fellogg):
    sink = _Sink()
    deps = Deps(password=lambda: None)
    with pytest.raises(OperationFailed) as fel:
        oreset.run_reset_mordnatten(uri="u", user="neo4j", context=_ctx(sink), deps=deps)
    assert str(fel.value) == _INGET_BORTTAGET
    assert _counts(state) == (1, 1)
    assert fellogg and fellogg[0][0] == "reset-mordnatten"
    assert "lösenord" in fellogg[0][2]


def test_reset_logs_counts(state):
    sink = _Sink()
    session = _Session()
    deps = Deps(driver_factory=lambda uri, auth: _Driver(session), password=lambda: "pw")
    assert oreset.run_reset_mordnatten(uri="u", user="neo4j", context=_ctx(sink), deps=deps) == 0
    assert _counts(state) == (0, 0)
    text = sink.text()
    assert "1 extraktioner och 1 felräknare" in text
    for etikett in load_graph.RESET_LABELS:
        assert f"2 {etikett} borttagna" in text
    assert len(session.queries) == len(load_graph.RESET_LABELS) + 1


@pytest.mark.neo4j
def test_reset_graph_keeps_other_layers(neo4j_session):
    s = neo4j_session
    s.run("CREATE (:Sida {id:'S#1'}), (:Händelse {id:'h', namn:'h'}), "
          "(:Kartplats {id:'k', kalla:'granskning'}), (:Nyckelperson {id:'n'}), "
          "(:Entitet {id:'e1'})-[:NÄMNER]->(:Entitet {id:'e2'})").consume()
    s.run("MATCH (n:Nyckelperson {id:'n'}), (h:Händelse {id:'h'}), (sd:Sida) "
          "CREATE (o:Observation {id:'o1'})-[:AVSER]->(h), (o)-[:KÄLLA]->(sd), "
          "(o)-[:OBSERVERADE]->(:ObserveradPerson {id:'p'})-[:KAN_VARA]->(n), "
          "(o)-[:HAR_VITTNE]->(:Vittne {id:'v'}), (o)-[:HAR_MASK]->(:MaskadUppgift {id:'m'}), "
          "(o)-[:HAR_EGENSKAP]->(:Egenskap {id:'eg'})").consume()
    s.run("CREATE (:Händelse {id:'gammal', borttagen:true})").consume()
    antal = load_graph.reset_ontology_graph(s)
    assert antal["Observation"] == 1 and antal["Händelse (borttagna)"] == 1
    for lbl in ("Sida", "Kartplats", "Nyckelperson", "Entitet"):
        assert s.run(f"MATCH (n:{lbl}) RETURN count(n) AS n").single()["n"] >= 1
    assert s.run("MATCH ()-[r:NÄMNER]->() RETURN count(r) AS n").single()["n"] == 1
    assert s.run("MATCH (h:Händelse) RETURN count(h) AS n").single()["n"] == 1
    for lbl in load_graph.RESET_LABELS:
        assert s.run(f"MATCH (n:{lbl}) RETURN count(n) AS n").single()["n"] == 0
