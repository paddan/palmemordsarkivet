"""Ontologiverktygen avgränsar läsningar och lämnar användbara verktygssvar."""

from contextlib import contextmanager

import pytest

from ontologi import graph_tools as tools
from ontologi.tool_text import GRAF_INLEDNING


def test_unavailable_graph_returns_archive_fallback(monkeypatch):
    @contextmanager
    def offline():
        raise tools.GraphUnavailable
        yield

    monkeypatch.setattr(tools, "open_session", offline)
    for text in (tools.tool_timeline(), tools.tool_contradictions(),
                 tools.tool_document_context(source="A.txt")):
        assert text.startswith(GRAF_INLEDNING)
        assert "Kunskapsgrafen svarar inte" in text and "Använd search_archive" in text


def test_timeline_applies_arguments_and_overlapping_window(monkeypatch):
    @contextmanager
    def opened():
        yield "session"

    def rows(session, **kwargs):
        assert session == "session"
        assert kwargs == {"handelse_id": "skotten", "nyckelperson_id": "garningsmannen",
                          "bara_granskade": True}
        base = {"sida": 1, "status": "godkänd", "tid_typ": "klockslag",
                "vittne": {"typ": "vittne", "namn": "Anna Berg"}}
        return [dict(base, id="a", stem="A", tid_fran="23:20", tid_till="23:22"),
                dict(base, id="b", stem="B", tid_fran="23:30"),
                dict(base, id="c", stem="C", tid_fran="23:21", vittne={"typ": "maskad", "namn": "Anna Berg"})]

    monkeypatch.setattr(tools, "open_session", opened)
    monkeypatch.setattr(tools, "fetch_observations", rows)
    text = tools.tool_timeline(handelse="skotten", vittne="anna", nyckelperson="garningsmannen",
                               fran="23:21", till="23:25", bara_granskade=True)
    assert 'source: "A.txt"' in text
    assert 'source: "B.txt"' not in text and 'source: "C.txt"' not in text


def test_tool_timeline_window_uses_effective_time(monkeypatch):
    @contextmanager
    def opened():
        yield "session"

    def rows(session, **kwargs):
        base = {"sida": 1, "status": "ogranskad", "vittne": {"typ": "vittne", "namn": "Anna"}}
        efter_filmen = {"riktning": "efter", "narhet": "strax", "ankare": "grand-slut"}
        return [
            # Härledd 23:12–23:22 överlappar fönstret trots att tid_fran saknas.
            dict(base, id="r", stem="R", tid_typ="relativ", tid_fran=None, tid_till=None,
                 tid_text="strax efter filmen", relation=efter_filmen),
            dict(base, id="k", stem="K", tid_typ="klockslag", tid_fran="23:00",
                 tid_till="23:01", relation=None),
            # En relativ uppgift utan ankare har ingen effektiv tid och faller bort.
            dict(base, id="u", stem="U", tid_typ="relativ", tid_fran=None, tid_till=None,
                 tid_text="en stund senare", relation=None),
        ]

    monkeypatch.setattr(tools, "open_session", opened)
    monkeypatch.setattr(tools, "fetch_observations", rows)
    text = tools.tool_timeline(fran="23:20", till="23:25")
    assert 'source: "R.txt"' in text
    assert 'source: "K.txt"' not in text and 'source: "U.txt"' not in text
    assert "(härledd: efter Filmen på Grand slutar, strax)" in text
    assert 'source: "R.txt"' not in tools.tool_timeline(fran="23:30", till="23:40")


def test_invalid_arguments_return_guidance():
    assert "skotten" in tools.tool_timeline(handelse="nonsens")
    assert "HH:MM" in tools.tool_timeline(fran="25:00")
    assert "slut" in tools.tool_timeline(fran="23:30", till="23:10").casefold()
    assert "signalement" in tools.tool_contradictions(slag="nonsens")
    assert "search_archive" in tools.tool_document_context(source="Gissad titel")


def test_document_context_requires_exact_source(monkeypatch):
    @contextmanager
    def opened():
        yield "session"

    def missing(session, stem):
        assert (session, stem) == ("session", 'A — "T"')
        return None, []

    monkeypatch.setattr(tools, "open_session", opened)
    monkeypatch.setattr(tools, "fetch_document_ego", missing)
    text = tools.tool_document_context(source='A — "T".txt')
    assert 'Källan finns inte i grafen: A — "T".txt' in text
    assert "exakt source-värdet" in text


def test_filter_normalizes_uppslag_and_intersects_document_stems(monkeypatch):
    class Session:
        def run(self, query, **params):
            if "handelse" in params:
                assert params == {"handelse": "skotten"}
                return [{"stem": "A"}, {"stem": "B"}]
            assert params == {"uppslag": "D4991"}
            return [{"stem": "B"}, {"stem": "C"}]

    @contextmanager
    def opened():
        yield Session()

    assert tools.stems_for_filter() is None
    monkeypatch.setattr(tools, "open_session", opened)
    assert tools.stems_for_filter(handelse="skotten", uppslag="d- 4991") == {"B"}


@pytest.mark.neo4j
def test_tools_read_real_graph_and_exact_document_sources(neo4j_session, monkeypatch):
    from graph.document_rows import build_document_rows
    from graph.load_documents import write_document_layer
    from ontologi.config import load_config
    from ontologi.load_graph import load_ontology
    from operations.context import OperationContext, ProgressSink

    class Sink(ProgressSink):
        def write_log(self, message, level="info"):
            pass

    @contextmanager
    def opened():
        yield neo4j_session

    monkeypatch.setattr(tools, "open_session", opened)
    ctx = OperationContext(sink=Sink(), cancel_requested=lambda: False)
    stem = 'Q — "Förhör"'
    meta = {"pdf_stem": stem, "arkiv": "palme", "nr": "Q", "titel": "Testtitel",
            "bestallt": None, "upplagt": None, "anmarkning": None, "antal_sidor": None,
            "dokumentdatum": None, "avkortat": False, "uppslag": [], "hanvisningar": [],
            "del_av": None}
    write_document_layer(neo4j_session, build_document_rows([meta], {stem: 1}), batch=10, ctx=ctx)
    neo4j_session.run("MATCH (d:Dokument {stem: $stem}) "
                      "CREATE (d)-[:INGÅR_I]->(u:Uppslag {kod:'D-4991'}) "
                      "CREATE (:Dokument {stem:'Annat'})-[:INGÅR_I]->(u)", stem=stem).consume()
    observation = {"index": 0, "tid_typ": "klockslag", "tid_text": "23.21",
                   "tid_fran": "23:21", "tid_till": "23:22", "relation": None,
                   "plats": {"namn_ra": "Tunnelgatan", "kartplats_namn": "Tunnelgatan / trapporna",
                             "lat": 59.33734, "lon": 18.06519, "match": "exact"},
                   "handelse_id": "skotten", "vittne": {"namn": None, "maskad": True,
                   "kategori": "namn", "roll": "vittne", "namn_kalla": "okänd",
                   "namn_ocr": None}, "observerade": [],
                   "utdrag": "Jag såg något hända.", "osakerhet": None}
    ext = {"pdf_stem": stem, "sida": 1, "text_hash": "f" * 64, "schemaversion": 1,
           "profile": "test", "model": "test", "raw": "{}", "parsed": {"observationer": [observation]},
           "n_observationer": 1, "extracted_at": "2026-11-28T00:00:00"}
    load_ontology(neo4j_session, [ext], load_config(), ctx=ctx)
    timeline = tools.tool_timeline(handelse="skotten")
    assert "23:21–23:22" in timeline and "maskat vittne (namn)" in timeline
    doc = tools.tool_document_context(source=f"{stem}.txt")
    assert "Testtitel" in doc and "D-4991 (1 andra dokument)" in doc and "ogranskad: 1" in doc
    assert tools.stems_for_filter(handelse="skotten", uppslag="d4991") == {stem}


@pytest.mark.parametrize("anrop", [tools.tool_timeline, tools.tool_contradictions])
def test_broken_config_gives_notice_not_exception(monkeypatch, anrop):
    def trasig():
        raise ValueError("ankarhandelser.json: dubblett-id skotten")

    def aldrig():
        raise AssertionError("grafen ska inte öppnas när konfigurationen är trasig")

    monkeypatch.setattr(tools, "load_config", trasig)
    monkeypatch.setattr(tools, "open_session", aldrig)
    text = anrop()
    assert "Ontologins konfiguration kan inte läsas: ankarhandelser.json: dubblett-id skotten" in text
