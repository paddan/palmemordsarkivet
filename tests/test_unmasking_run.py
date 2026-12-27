"""Tester för körningen av LLM-härledd omaskning."""

from __future__ import annotations

import json
from pathlib import Path

import mcp_server
import pytest

import config
import db
from operations.context import OperationContext, ProgressSink
from operations.exceptions import OperationFailed
from operations.models import ProgressUpdate
from unmasking import run as run_mod
from unmasking.agent import AgentFatal, AgentOutcome


class _Sink(ProgressSink):
    def __init__(self) -> None:
        self.logs: list[tuple[str, str]] = []
        self.progress: list[ProgressUpdate] = []

    def write_log(self, message: str, level: str = "info") -> None:
        self.logs.append((level, message))

    def write_progress(self, update: ProgressUpdate) -> None:
        self.progress.append(update)


def _context(sink: _Sink | None = None) -> OperationContext:
    return OperationContext(sink=sink or _Sink(), cancel_requested=lambda: False)


def _setup(tmp_path: Path, monkeypatch, *, profiles: dict | None = None,
           default: str = "Test", web_search_default: str = "") -> Path:
    cfg_file = tmp_path / "llm_config.json"
    profiles = profiles or {
        "Test": {
            "backend_name": "OpenAI-kompatibel (custom)",
            "model": "testmodell",
            "base_url": "http://localhost:1234/v1",
            "input_price_usd": 1.0,
            "output_price_usd": 2.0,
        }
    }
    cfg_file.write_text(json.dumps({
        "profiles": profiles,
        "default": default,
        "web_search_default": web_search_default,
        "translate_default": "",
    }), encoding="utf-8")
    monkeypatch.setattr(config, "CONFIG_FILE", cfg_file)
    monkeypatch.setattr(run_mod, "ensure_search_backend", lambda *a, **kw: None)
    return cfg_file


def _texts(tmp_path: Path, files: dict[str, list[str]]) -> Path:
    text_dir = tmp_path / "text"
    text_dir.mkdir(parents=True, exist_ok=True)
    for stem, pages in files.items():
        (text_dir / f"{stem}.txt").write_text("\f".join(pages), encoding="utf-8")
    return text_dir


def _outcome(text: str, **changes) -> AgentOutcome:
    base = dict(web_urls=set(), web_searches=0, tool_calls=1,
                usage={"input": 10, "output": 5, "cache_hit": 0}, cost_usd=0.03)
    base.update(changes)
    return AgentOutcome(text=text, **base)


def _valid_raw(value: str = "Per Lindqvist") -> str:
    return json.dumps({
        "forslag": [{
            "varde": value,
            "kategori": "namn",
            "sakerhet": "hog",
            "motivering": "Står i annat dokument.",
            "belagg": [{
                "typ": "arkiv", "source": "B.txt", "sida": 1,
                "citat": "Per Lindqvist var ordförande",
            }],
        }],
    }, ensure_ascii=False)


def _db_rows():
    conn = db.connect()
    try:
        return {
            "runs": db.list_unmask_runs(conn),
            "targets": db.list_unmask_targets(conn, active_only=False),
            "items": db.list_unmask_review_items(conn, include_stale=True),
            "usage": db.get_llm_usage(conn, "Test"),
        }
    finally:
        conn.close()


def test_dry_run_reports_without_writing_unmask_rows(tmp_path, monkeypatch):
    sink = _Sink()
    _setup(tmp_path, monkeypatch)
    text_dir = _texts(tmp_path, {"A": ["namn [MASKAD] och [MASKAD] slut"]})

    async def forbid(**kwargs):
        raise AssertionError("agenten får inte anropas vid torrkörning")

    monkeypatch.setattr(run_mod, "run_agent", forbid)
    rc = run_mod.run_unmask(
        profile="Test", dry_run=True, web_search=True, max_web_searches=2,
        text_dir=text_dir, context=_context(sink),
    )
    assert rc == 0
    assert any("Torrkörning" in msg for _, msg in sink.logs)
    assert any("kostnad" in msg for _, msg in sink.logs)
    rows = _db_rows()
    assert rows["runs"] == []
    assert rows["targets"] == []
    # Dry run får inte heller skapa körningsrader i databasen.
    conn = db.connect()
    try:
        assert conn.execute("SELECT COUNT(*) FROM unmask_runs").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM unmask_targets").fetchone()[0] == 0
    finally:
        conn.close()


def test_run_saves_validated_suggestion_evidence_usage_and_skips_next_time(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    text_dir = _texts(tmp_path, {
        "A": ["namn [MASKAD] datum"],
        "B": ["Per Lindqvist var ordförande i klubben."],
    })
    calls: list[dict] = []

    async def fake_agent(**kwargs):
        calls.append(kwargs)
        return _outcome(_valid_raw())

    monkeypatch.setattr(run_mod, "run_agent", fake_agent)
    assert run_mod.run_unmask(profile="Test", limit=0, text_dir=text_dir,
                             context=_context()) == 0
    assert len(calls) == 1
    assert calls[0]["target"]["pdf_stem"] == "A"
    assert calls[0]["target"]["mask_index"] == 0
    assert calls[0]["meta"] is None or isinstance(calls[0]["meta"], dict)

    rows = _db_rows()
    assert len(rows["runs"]) == 1
    run_row = rows["runs"][0]
    assert run_row["status"] == "succeeded"
    assert run_row["suggestions"] == 1
    assert run_row["errors"] == 0
    assert run_row["cost_usd"] == pytest.approx(0.03)
    assert run_row["web_searches"] == 0
    assert [(t["active"], t["pdf_stem"]) for t in rows["targets"]] == [(1, "A")]
    item = rows["items"][0]
    assert item["last_result"]["status"] == "forslag"
    suggestion = item["suggestions"][0]
    assert suggestion["varde"] == "Per Lindqvist"
    assert suggestion["status"] == "pending"
    assert suggestion["evidence"] == [{
        "typ": "arkiv", "source": "B.txt", "page": 1,
        "citat": "Per Lindqvist var ordförande",
    }]
    assert rows["usage"]["calls"] == 1
    assert rows["usage"]["input_tokens"] == 10
    assert rows["usage"]["output_tokens"] == 5
    assert rows["usage"]["cost_usd"] == pytest.approx(0.03)
    # Källtexten är orörd.
    assert (text_dir / "A.txt").read_text(encoding="utf-8") == "namn [MASKAD] datum"

    calls.clear()
    assert run_mod.run_unmask(profile="Test", limit=0, text_dir=text_dir,
                             context=_context()) == 0
    assert calls == []
    assert len(_db_rows()["runs"]) == 1


def test_run_records_no_evidence_invalid_json_and_retries_errors_to_limit(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    text_dir = _texts(tmp_path, {
        "A": ["första [MASKAD] andra [MASKAD]"],
        "B": ["Per Lindqvist var ordförande"],
    })
    calls: list[int] = []

    async def fake_agent(**kwargs):
        index = kwargs["target"]["mask_index"]
        calls.append(index)
        if index == 0:
            return _outcome('{"forslag": [], "inga_forslag_skal": "inget stöd"}')
        return _outcome("inte JSON alls")

    monkeypatch.setattr(run_mod, "run_agent", fake_agent)
    assert run_mod.run_unmask(profile="Test", limit=0, text_dir=text_dir,
                             context=_context()) == 1
    assert calls == [0, 1]
    items = _db_rows()["items"]
    by_index = {item["mask_index"]: item for item in items}
    assert by_index[0]["last_result"]["status"] == "inga_forslag"
    assert "inget stöd" in by_index[0]["last_result"]["reason"]
    assert by_index[1]["last_result"]["status"] == "fel"
    assert by_index[1]["suggestions"] == []
    assert by_index[0]["last_result"]["status"] != "fel"

    assert run_mod.run_unmask(profile="Test", limit=0, text_dir=text_dir,
                             context=_context()) == 1
    assert calls == [0, 1, 1]
    items = _db_rows()["items"]
    by_index = {item["mask_index"]: item for item in items}
    assert by_index[1]["last_result"]["status"] == "fel"

    # Två fel med samma fingeravtryck gör att målet hoppas över nästa gång.
    calls.clear()
    assert run_mod.run_unmask(profile="Test", limit=0, text_dir=text_dir,
                             context=_context()) == 0
    assert calls == []


def test_run_limit_pdf_stem_force_and_changed_page_deactivates_old_target(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    text_dir = _texts(tmp_path, {
        "A": ["A [MASKAD]"],
        "B": ["Per Lindqvist var ordförande", "B-sida [MASKAD]"],
    })
    calls: list[tuple[str, int]] = []

    async def fake_agent(**kwargs):
        target = kwargs["target"]
        calls.append((target["pdf_stem"], target["mask_index"]))
        if target["pdf_stem"] == "A":
            return _outcome(_valid_raw())
        return _outcome('{"forslag": []}')

    monkeypatch.setattr(run_mod, "run_agent", fake_agent)
    assert run_mod.run_unmask(profile="Test", limit=1, text_dir=text_dir,
                             context=_context()) == 0
    assert calls == [("A", 0)]

    calls.clear()
    assert run_mod.run_unmask(profile="Test", pdf_stem="B", limit=0,
                             text_dir=text_dir, context=_context()) == 0
    assert calls == [("B", 0)]
    conn = db.connect()
    try:
        db.set_unmask_suggestion_status(
            conn, db.list_unmask_review_items(conn, pdf_stem="A")[0]["suggestions"][0]["id"],
            "accepted",
        )
    finally:
        conn.close()

    calls.clear()
    assert run_mod.run_unmask(profile="Test", pdf_stem="A", force=True,
                             text_dir=text_dir, context=_context()) == 0
    assert calls == [("A", 0)]

    # Ändrad sidtext: gamla målet blir inaktivt och dess godkända förslag döljs.
    (text_dir / "A.txt").write_text("A ändrad [MASKAD] text", encoding="utf-8")
    calls.clear()
    assert run_mod.run_unmask(profile="Test", pdf_stem="A", limit=0,
                             text_dir=text_dir, context=_context()) == 0
    assert calls == [("A", 0)]
    conn = db.connect()
    try:
        active = db.list_unmask_targets(conn, pdf_stem="A")
        assert len(active) == 1
        assert active[0]["context_before"] == "A ändrad "
        all_a = db.list_unmask_targets(conn, active_only=False, pdf_stem="A")
        assert len(all_a) == 2
        assert sorted(t["active"] for t in all_a) == [0, 1]
        assert db.list_accepted_unmask_suggestions(conn, "A", 1) == []
        assert db.list_unmask_review_items(conn, pdf_stem="A")[0]["mask_index"] == 0
    finally:
        conn.close()


def test_run_rejects_bad_parameters_missing_profile_and_missing_key_before_agent(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, profiles={
        "Test": {
            "backend_name": "OpenAI",
            "model": "gpt-4o",
            "base_url": "https://api.openai.com/v1",
            "api_key_env": "SAKNAD_TESTNYCKEL",
        }
    })
    monkeypatch.delenv("SAKNAD_TESTNYCKEL", raising=False)
    text_dir = _texts(tmp_path, {"A": ["[MASKAD]"]})
    monkeypatch.setattr(
        run_mod, "run_agent",
        lambda **kw: (_ for _ in ()).throw(AssertionError("agenten får inte anropas")),
    )
    monkeypatch.setattr(
        run_mod.state_db if hasattr(run_mod, "state_db") else db, "connect",
        lambda: (_ for _ in ()).throw(AssertionError("databasen får inte öppnas")),
    )
    with pytest.raises(OperationFailed, match="limit"):
        run_mod.run_unmask(profile="Test", limit=-1, text_dir=text_dir)
    with pytest.raises(OperationFailed, match="webbsök"):
        run_mod.run_unmask(profile="Test", max_web_searches=11, text_dir=text_dir)
    with pytest.raises(OperationFailed, match="turer"):
        run_mod.run_unmask(profile="Test", max_turns=0, text_dir=text_dir)
    with pytest.raises(OperationFailed, match="Test|profil|konfiguration"):
        run_mod.run_unmask(profile="Saknas", text_dir=text_dir)
    with pytest.raises(OperationFailed, match="SAKNAD_TESTNYCKEL"):
        run_mod.run_unmask(profile="Test", text_dir=text_dir)


def test_run_web_search_preflight_and_fatal_stops_after_saving_previous(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    text_dir = _texts(tmp_path, {
        "A": ["första [MASKAD] andra [MASKAD]"],
        "B": ["Per Lindqvist var ordförande"],
    })
    for key in ("OPENROUTER_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.delenv(mcp_server.WEB_SEARCH_PROVIDER_ENV, raising=False)
    mcp_server.set_web_search_profile(None)
    mcp_server.set_web_search_provider(None)
    monkeypatch.setattr(
        run_mod, "run_agent",
        lambda **kw: (_ for _ in ()).throw(AssertionError("agenten får inte anropas")),
    )
    with pytest.raises(OperationFailed, match="nyckel|API_KEY|saknas"):
        run_mod.run_unmask(profile="Test", web_search=True, limit=1, text_dir=text_dir)

    monkeypatch.setattr(run_mod, "ensure_search_backend", lambda *a, **kw: None)
    calls = 0

    async def fake_agent(**kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            return _outcome(_valid_raw())
        raise AgentFatal("kvoten slut")

    monkeypatch.setattr(run_mod, "run_agent", fake_agent)
    with pytest.raises(OperationFailed, match="kvoten slut"):
        run_mod.run_unmask(profile="Test", limit=0, text_dir=text_dir, context=_context())
    rows = _db_rows()
    assert len(rows["runs"]) == 1
    assert rows["runs"][0]["status"] == "failed"
    items = {item["mask_index"]: item for item in rows["items"]}
    assert items[0]["suggestions"][0]["varde"] == "Per Lindqvist"
    assert items[0]["last_result"]["status"] == "forslag"
    assert items[1]["last_result"]["status"] == "fel"
    assert "kvoten slut" in items[1]["last_result"]["reason"]

def test_web_search_with_zero_budget_needs_no_key_and_runs_without_search(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    text_dir = _texts(tmp_path, {"A": ["namn [MASKAD] datum"], "B": ["Per Lindqvist"]})
    for key in ("OPENROUTER_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.delenv(mcp_server.WEB_SEARCH_PROVIDER_ENV, raising=False)
    mcp_server.set_web_search_profile(None)
    mcp_server.set_web_search_provider(None)
    calls: list[dict] = []

    async def fake_agent(**kwargs):
        calls.append(kwargs)
        return _outcome('{"forslag": []}')

    monkeypatch.setattr(run_mod, "run_agent", fake_agent)
    rc = run_mod.run_unmask(
        profile="Test", web_search=True, max_web_searches=0, limit=1,
        text_dir=text_dir, context=_context(),
    )
    assert rc == 0
    assert calls and calls[0]["web_search"] is True
    assert calls[0]["max_web_searches"] == 0


def test_wrong_format_is_logged_with_the_start_of_the_answer(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    text_dir = _texts(tmp_path, {"A": ["första [MASKAD] andra [MASKAD]"]})

    async def fake_agent(**kwargs):
        if kwargs["target"]["mask_index"] == 0:
            return _outcome('{"forslag": []}', rejected_text='{"svar":\n "Per"}')
        return _outcome("Jag tror\natt " + "x" * 500, rejected_text="Först fel")

    monkeypatch.setattr(run_mod, "run_agent", fake_agent)
    sink = _Sink()
    run_mod.run_unmask(profile="Test", limit=0, text_dir=text_dir, context=_context(sink))

    warnings = [message for level, message in sink.logs if level == "warning"]
    assert len(warnings) == 3
    assert "mål 0: modellen svarade i fel format (svaret saknar listan forslag)" in warnings[0]
    assert "en gång till" in warnings[0] and '{"svar": "Per"}' in warnings[0]
    assert "Först fel" in warnings[1]
    assert "maskeringen hoppades över" in warnings[2] and "Jag tror att xxx" in warnings[2]
    assert "x" * 300 not in warnings[2]
    results = {i["mask_index"]: i["last_result"] for i in _db_rows()["items"]}
    assert results[0]["status"] == "inga_forslag"
    assert results[1]["status"] == "fel"
    assert "fel format" in results[1]["reason"] and "xxx" not in results[1]["reason"]
