"""Grafsidan: sökrutan på sidan, länken från Sök och hur mycket grafen bygger på."""

from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

SIDA = Path(__file__).resolve().parents[1] / "src" / "sidor" / "3_Graf.py"


@pytest.fixture
def graf(monkeypatch) -> list[str]:
    import streamlit as st

    from graph import viz

    st.cache_data.clear()
    st.cache_resource.clear()
    asked: list[str] = []
    monkeypatch.setattr("streamlit.page_link", lambda *a, **k: None)
    monkeypatch.setattr(viz, "resolve_password", lambda: "x")
    monkeypatch.setattr(viz, "connect", lambda pw: SimpleNamespace(session=lambda: nullcontext()))
    monkeypatch.setattr(viz, "document_layer_loaded", lambda s: True)
    monkeypatch.setattr(viz, "graph_coverage", lambda s: (12, 11034))
    monkeypatch.setattr(viz, "search_entities", lambda s, q, limit: asked.append(q) or [])
    monkeypatch.setattr(viz, "search_documents", lambda s, q, limit: [])
    yield asked
    st.cache_data.clear()
    st.cache_resource.clear()


def _kor(**params: str) -> AppTest:
    at = AppTest.from_file(str(SIDA), default_timeout=60)
    for key, value in params.items():
        at.query_params[key] = value
    at.run()
    assert not at.exception, at.exception
    return at


def test_page_says_how_many_documents_the_graph_builds_on(graf):
    assert any("12 av 11 034 dokument" in c.value for c in _kor().caption)


def test_search_box_is_on_the_page_and_takes_the_linked_query(graf):
    at = _kor(q="Engström")
    assert at.main.text_input[0].value == "Engström"
    assert not at.sidebar.text_input
    assert graf == ["Engström"]


def test_coverage_counts_documents_with_mentions():
    from graph import viz

    row = {"med": 3, "totalt": 10}
    session = SimpleNamespace(run=lambda q: SimpleNamespace(single=lambda: row))
    assert viz.graph_coverage(session) == (3, 10)
