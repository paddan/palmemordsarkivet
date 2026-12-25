"""Flöden och Admin: varje operation har en plats, och Flöden-sidan visar ett flöde åt gången."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import admin_ui
import db
import workflows
from operations.registry import get_registry

ROOT = Path(__file__).resolve().parents[1]
SIDA = ROOT / "src" / "sidor" / "11_Flöden.py"
ADMIN = ROOT / "src" / "sidor" / "8_Admin.py"


@pytest.fixture
def lankar(monkeypatch, tmp_path) -> list[tuple[str, dict]]:
    """Isolerad state.db och profilfil; sidlänkarna samlas i stället för att ritas."""
    seen: list[tuple[str, dict]] = []
    monkeypatch.setenv("STATE_DB", str(tmp_path / "state.db"))
    monkeypatch.setattr("config.CONFIG_FILE", tmp_path / "llm_config.json")
    monkeypatch.setattr("streamlit.page_link",
                        lambda page, **kw: seen.append((page, kw.get("query_params") or {})))
    with db.connect(tmp_path / "state.db") as conn:
        db.init_schema(conn)
    return seen


def _kor(sida: Path = SIDA, **params: str) -> AppTest:
    at = AppTest.from_file(str(sida), default_timeout=60)
    for key, value in params.items():
        at.query_params[key] = value
    at.run()
    assert not at.exception, at.exception
    return at


def _start(at: AppTest) -> set[str]:
    return {b.key.removesuffix("__start") for b in at.button if (b.key or "").endswith("__start")}


def test_every_admin_operation_has_a_place():
    visible = {d.id for d in get_registry().admin_operations()} - {"llm-config"}
    in_flows = {op for flow in workflows.FLOWS for op in flow.operations}
    assert in_flows | set(workflows.ADMIN_OPERATIONS) == visible
    assert not in_flows & set(workflows.ADMIN_OPERATIONS)


def test_flow_never_draws_the_same_form_twice():
    for flow in workflows.FLOWS:
        assert len(flow.operations) == len(set(flow.operations)), flow.id


@pytest.mark.parametrize("flow", workflows.FLOWS, ids=lambda f: f.id)
def test_page_shows_only_the_chosen_flow(flow, lankar):
    at = _kor(flode=flow.id)
    steps = {s.operation for s in flow.steps if s.operation}
    assert _start(at) == steps
    headings = [h.value for h in at.subheader]
    for number, step in enumerate(flow.steps, 1):
        assert f"{number}. {step.title}" in headings
    for step in flow.steps:
        if step.page:
            assert (step.page, dict(step.params)) in lankar
    if flow.extra:
        next(t for t in at.toggle if t.key == f"extra_{flow.id}").set_value(True).run()
        assert _start(at) == steps | set(flow.extra)


def test_page_starts_with_the_first_flow_and_ignores_unknown_names(lankar):
    first = {s.operation for s in workflows.FLOWS[0].steps if s.operation}
    assert _start(_kor()) == first
    assert _start(_kor(flode="finns-inte")) == first


def test_flow_survives_starting_a_job(lankar, monkeypatch):
    started: list[str] = []
    monkeypatch.setattr("operations.job_service.start_job",
                        lambda op, params: started.append(op) or {"id": "x"})
    at = _kor(flode="text")
    next(b for b in at.button if b.key == "normalize__start").click().run()
    assert not at.exception
    assert started == ["normalize"]
    assert [t.value for t in at.toast] == ["Normalisering startat"]
    assert "normalize" in _start(at)


def test_running_job_is_shown_and_blocks_new_starts(lankar, tmp_path):
    log = tmp_path / "jobb.log"
    log.write_text("2026-11-03T10:00:00+00:00 [info] kör\n", encoding="utf-8")
    with db.connect(tmp_path / "state.db") as conn:
        db.create_admin_job(conn, job_id="job-1", operation="quality", params_json="{}",
                            log_path=str(log))
        db.claim_admin_job(conn, "job-1", pid=os.getpid())
    at = _kor(flode="text")
    assert any(b.key == "active_job_cancel" for b in at.button)
    assert all(b.disabled for b in at.button if (b.key or "").endswith("__start"))


def test_admin_has_no_workflow_steps(lankar):
    at = _kor(ADMIN)
    assert [t.label for t in at.tabs] == [
        "Jobbhistorik", "Logg", "Databas", "LLM-profiler", "Inställningar"]
    assert _start(at) == set(workflows.ADMIN_OPERATIONS)


def test_advanced_fields_are_folded_away(lankar):
    at = _kor(flode="granska")
    outside = {w.key for kind in ("checkbox", "selectbox", "number_input", "text_input")
               for w in at.get(kind) if (w.key or "").startswith("rescan-pages__")}
    folded = {w.key for box in at.expander for kind in ("checkbox", "selectbox", "number_input")
              for w in box.get(kind)}
    assert "rescan-pages__dpi" in folded
    assert "rescan-pages__threshold" in outside - folded
    assert "rescan-pages__confirm" in outside - folded


def test_main_fields_exist_and_required_fields_are_never_folded():
    for definition in get_registry().admin_operations():
        names = {p.name for p in definition.parameters}
        assert set(admin_ui.MAIN_FIELDS.get(definition.id, ())) <= names, definition.id
        for parameter in admin_ui.form_fields(definition):
            if parameter.required:
                assert admin_ui.is_main_field(definition.id, parameter), (
                    definition.id, parameter.name)


def test_review_links_open_the_review_view():
    """Länkarna ska landa i granskningen, inte i sidans startvy."""
    links = {(s.page, s.params) for f in workflows.FLOWS for s in f.steps if s.page}
    assert ("sidor/3_Graf.py", (("vy", "granska"),)) in links
    assert ("sidor/7_Mordnatten.py", (("vy", "Granskning"),)) in links
    assert any(page == "sidor/9_Sidgranskning.py" for page, _ in links)
