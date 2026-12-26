"""Svar i Utredning överlever att sidkörningen avbryts (headless AppTest)."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path

import pytest
from test_utredning_ui import MCP, _run, sida  # noqa: F401 - fixturen används

from live_answer import LiveAnswer

JAMFOR = "Jämför källor"
UTREDNING = Path(__file__).resolve().parents[1] / "src" / "Utredning.py"

HIT = {"source": "281 — Test.txt", "page": 2, "nr": "281", "titel": "Test", "text": "utdrag",
       "chunk_idx": 0, "also_in": []}


@pytest.fixture(autouse=True)
def _utan_sidlankar(monkeypatch):
    monkeypatch.setattr("streamlit.page_link", lambda *a, **k: None)


def _live(result, text="svar"):
    async def work(live):
        live.markdown(text)
        return result

    live = LiveAnswer.start(work)
    assert live.wait(5)
    return live


def _alltext(at) -> str:
    return "\n".join(m.value for m in at.markdown)


def test_rag_svar_som_blev_klart_under_tiden_visas_med_fragan(sida):  # noqa: F811
    sida.session_state["question"] = "Vem var där?"
    sida.session_state["hits"] = [HIT]
    sida.session_state["rag_live"] = {"live": _live("Det **färdiga** svaret"), "profile": "Test"}
    sida.run()
    assert not sida.exception
    assert sida.session_state["rag_live"] is None
    assert "färdiga" in sida.session_state["answer"]
    assert "Vem var där?" in _alltext(sida)


def test_rag_fel_i_bakgrunden_visas_som_svar(sida):  # noqa: F811
    async def work(live):
        raise RuntimeError("servern svarar inte")

    live = LiveAnswer.start(work)
    live.wait(5)
    sida.session_state["hits"] = [HIT]
    sida.session_state["rag_live"] = {"live": live, "profile": "Test"}
    sida.run()
    assert not sida.exception
    assert sida.session_state["rag_live"] is None
    assert "servern svarar inte" in _alltext(sida)


def test_usage_bokfors_nar_sidan_hamtar_svaret(sida):  # noqa: F811
    live = _live("svar")
    live.usage.append(({"prices": {}}, {"input": 10, "output": 5}, None))
    sida.session_state["hits"] = [HIT]
    sida.session_state["rag_live"] = {"live": live, "profile": "Test"}
    sida.run()
    assert sida.session_state["llm_usage_session"]["input"] == 10


def test_mcp_svar_som_blev_klart_under_tiden_hamnar_i_historiken(sida):  # noqa: F811
    proposal = {"leads": [], "counter_question": None}
    sida.session_state["chat_history"] = [{"role": "user", "text": "Fråga?", "sources": []}]
    sida.session_state["mcp_live"] = {
        "live": _live(("Klart svar", "sess-1", proposal, set(), True)), "profile": "Test",
        "grav_id": None, "kind": "claude", "backend_name": "Test", "model": "m"}
    _run(sida, MCP)
    assert sida.session_state["mcp_live"] is None
    assert [t["role"] for t in sida.session_state["chat_history"]] == ["user", "assistant"]
    assert sida.session_state["chat_history"][1]["text"] == "Klart svar"
    assert sida.session_state["mcp_session_id"] == "sess-1"


def test_ny_konversation_avbryter_pagaende_svar(sida, monkeypatch):  # noqa: F811
    started = threading.Event()

    async def work(live):
        started.set()
        await asyncio.sleep(60)

    live = LiveAnswer.start(work)
    started.wait(5)
    _run(sida, MCP)
    sida.session_state["mcp_live"] = {"live": live, "profile": "Test", "grav_id": None,
                                      "kind": "claude", "backend_name": "T", "model": "m"}
    next(b for b in sida.button if b.label == "Ny konversation").click().run()
    assert live.wait(5)
    assert live.cancelled
    assert sida.session_state["mcp_live"] is None


def test_avbrutet_svar_bokfor_redan_gjorda_anrop(sida):  # noqa: F811
    started = threading.Event()

    async def work(live):
        live.usage.append(({"prices": {}}, {"input": 10, "output": 5}, None))
        started.set()
        await asyncio.sleep(60)

    live = LiveAnswer.start(work)
    started.wait(5)
    _run(sida, MCP)
    sida.session_state["mcp_live"] = {"live": live, "profile": "Test", "grav_id": None,
                                      "kind": "openai", "backend_name": "T", "model": "m"}
    next(b for b in sida.button if b.label == "Ny konversation").click().run()
    assert not sida.exception
    assert sida.session_state["llm_usage_session"]["input"] == 10


def test_laget_finns_kvar_efter_sidbyte(sida):  # noqa: F811
    """Streamlit glömmer widgetvärden vid sidbyte; då doldes utredningssvaret."""
    _run(sida, MCP)
    assert sida.session_state["valt_lage"] == MCP
    igen = type(sida).from_file(str(UTREDNING), default_timeout=60)
    igen.session_state["valt_lage"] = MCP
    igen.run()
    assert not igen.exception
    assert igen.session_state["main_mode"] == MCP


def test_bara_en_chattruta_medan_svaret_skrivs(sida):  # noqa: F811
    """Samma ruta hela tiden: två olika syntes samtidigt under svaret."""
    source = UTREDNING.read_text(encoding="utf-8")
    assert source.count("= st.chat_input(") == 1
    assert "    st.chat_input(" not in source


def test_jamforelse_har_egen_plats_och_egen_instruktion(sida, monkeypatch):  # noqa: F811
    """Tredje läget: egen fråga och eget svar, så RAG-svaret ligger kvar."""
    import compare

    seen = {}

    class _Client:
        def __init__(self, **_):
            self.chat = self.completions = self

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

        async def create(self, **kw):
            seen["messages"] = kw["messages"]
            raise RuntimeError("stopp")

    monkeypatch.setattr("openai.AsyncOpenAI", _Client)
    sida.session_state["hits"] = [HIT]
    sida.session_state["question"] = "Rag-frågan"
    sida.session_state["answer"] = "Rag-svaret"
    _run(sida, JAMFOR)
    assert "Rag-svaret" not in _alltext(sida)
    import asyncio as _a

    from test_utredning_ui import _importera_sidan

    sidan = _importera_sidan()
    with pytest.raises(RuntimeError, match="stopp"):
        _a.run(sidan.stream_to_string(
            [HIT], "ämnet", {"kind": "openai", "model": "m", "base_url": "u", "compare": True},
            LiveAnswer()))
    assert seen["messages"][0]["content"] == compare.COMPARE_SYSTEM_PROMPT
    assert seen["messages"][1]["content"] == compare.build_compare_prompt("ämnet", [HIT])
    _run(sida, "Fråga arkivet (RAG)")
    assert "Rag-svaret" in _alltext(sida)


def test_jamforelsens_svar_visas_nar_det_blev_klart_under_tiden(sida):  # noqa: F811
    sida.session_state["jmf_question"] = "Flyktvägen"
    sida.session_state["jmf_hits"] = [HIT]
    sida.session_state["jmf_rag_live"] = {"live": _live("Motstridiga uppgifter"), "profile": "T"}
    _run(sida, JAMFOR)
    assert "Motstridiga uppgifter" in sida.session_state["jmf_answer"]
    assert sida.session_state["jmf_rag_live"] is None
