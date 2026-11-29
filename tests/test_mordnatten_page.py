"""Mordnatten körs headless med en datakälla som aldrig öppnar en databas."""

import logging
import sys
from contextlib import nullcontext
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

PAGE = Path(__file__).resolve().parents[1] / "src/pages/7_Mordnatten.py"


@pytest.fixture
def page(monkeypatch):
    import web_log
    from graph import viz
    from ontologi import config

    rows = [
        {"id": oid, "status": status, "granskad_at": None, "tid_fran": time,
         "tid_till": time, "tid_text": time, "osakerhet": "ungefär",
         "handelse": {"id": "skotten", "namn": "Skotten", "ordning": 1},
         "vittne": {"id": f"v{oid}", "typ": typ, "namn": name, "kategori": "vittne",
                    "roll": "på plats", "samma_person": []},
         "plats": None, "plats_ra": "Vid gatan", "stem": oid, "sida": 3,
         "nr": oid, "titel": "Förhör", "utdrag": f"Utdrag {oid}", "samma_uppgift": [],
         "observerade": [{"id": f"p-{oid}", "beskrivning": "Man", "signalement": [
             {"id": "s1", "typ": "längd", "varde_text": "180 cm", "min": 180,
              "max": 180, "enhet": "cm"}],
                          "kan_vara": [{"id": "gm", "namn": "Gärningsmannen",
                                        "status": "ogranskad"}]}] if oid == "a" else []}
        for oid, status, time, typ, name in [
            ("a", "ogranskad", "23:21", "maskad", "HEMLIGT NAMN"),
            ("b", "godkänd", "23:28", "vittne", "Anna"),
            ("c", "inaktuell", "23:22", "vittne", "Bo"),
            ("d", "ogranskad", None, "vittne", "A Andersson"),
        ]
    ]
    rows[1]["vittne"]["samma_person"] = [
        {"id": "vd", "namn": "A Andersson", "status": "godkänd"}]
    rows[0]["samma_uppgift"] = ["d"]
    calls = []

    class Session:
        def run(self, query, **params):
            assert query.lstrip().startswith("MATCH")
            return SimpleNamespace(data=lambda: [])

    driver = SimpleNamespace(session=lambda: nullcontext(Session()), close=lambda: None)
    monkeypatch.setattr(viz, "resolve_password", lambda: "test")
    monkeypatch.setattr(viz, "connect", lambda *_: driver)
    monkeypatch.setattr(web_log, "get_logger", lambda *_: logging.getLogger("test.mordnatten"))
    monkeypatch.setattr(config, "load_config", lambda: SimpleNamespace(
        handelser=[SimpleNamespace(id="skotten", namn="Skotten", ordning=1)],
        nyckelpersoner=[SimpleNamespace(id="gm", namn="Gärningsmannen")]))

    # Ersätt bara gränsen till de parallellt utvecklade läs-/skrivmodulerna.
    queries = ModuleType("ontologi.queries")
    queries.fetch_observations = lambda *_a, **_k: rows
    queries.timeline = lambda rs: sorted([r for r in rs if r["tid_fran"]],
                                         key=lambda r: r["tid_fran"])
    queries.find_contradictions = lambda rs: ([
        {"a": "a", "b": "b", "slag": "tid", "skal": "23:21 mot 23:28"}
    ] if {"a", "b"} <= {r["id"] for r in rs} else [])
    queries.spridning = lambda *_: {}
    review = ModuleType("ontologi.review")
    for name in ("set_status", "correct_observation", "set_link_status", "add_kan_vara",
                 "place_unknown_location", "correct_signalement"):
        def record(*args, _name=name, **kwargs):
            calls.append((_name, args[1:], kwargs))
        setattr(review, name, record)
    monkeypatch.setitem(sys.modules, "ontologi.queries", queries)
    monkeypatch.setitem(sys.modules, "ontologi.review", review)
    import ontologi
    monkeypatch.setattr(ontologi, "queries", queries, raising=False)
    monkeypatch.setattr(ontologi, "review", review, raising=False)
    return SimpleNamespace(at=AppTest.from_file(str(PAGE)), calls=calls, rows=rows,
                           viz=viz, queries=queries)


def widget(at, kind, label):
    return next(w for w in getattr(at, kind) if w.label == label)


def observation_ids(at):
    return [label.rsplit(" · ", 1)[-1] for label in widget(at, "selectbox", "Observation").options]


def test_page_draws_timeline_sources_and_contradictions_without_masked_name(page):
    at = page.at.run()
    assert not at.exception
    assert len(at.get("vega_lite_chart")) == 1
    assert any("Motsägelser" in h.value for h in at.subheader)
    assert any("23:21 mot 23:28" in m.value for m in at.markdown)
    assert "HEMLIGT NAMN" not in str(at)
    assert "d" in observation_ids(at)


def test_list_selection_survives_persistent_timeline_selection(page, monkeypatch):
    import streamlit as st

    monkeypatch.setattr(st, "altair_chart", lambda *_a, **_k: {"selection": {"observation": [{"id": "b"}]}})
    at = page.at.run()
    assert widget(at, "selectbox", "Observation").value == "b"
    widget(at, "selectbox", "Observation").set_value("a").run()
    assert widget(at, "selectbox", "Observation").value == "a"


def test_filters_key_person_review_and_grouped_witness(page):
    at = page.at.run()
    widget(at, "multiselect", "Nyckelperson").set_value(["gm"]).run()
    assert observation_ids(at) == ["a"]
    widget(at, "multiselect", "Nyckelperson").set_value([]).run()
    choices = widget(at, "multiselect", "Vittne").options
    assert len(choices) == 1
    widget(at, "multiselect", "Vittne").set_value(choices).run()
    assert observation_ids(at) == ["b", "d"]
    widget(at, "checkbox", "Bara granskade").check().run()
    assert observation_ids(at) == ["b"]


def test_approve_and_stale_rejection_use_different_status_contracts(page):
    at = page.at.run()
    widget(at, "button", "Godkänn").click().run()
    assert page.calls[-1] == ("set_status", ("a", "godkänd"), {})
    widget(at, "checkbox", "Visa inaktuella").check().run()
    at.button(key="stale_c").click().run()
    assert page.calls[-1] == ("set_status", ("c", "avvisad"), {"tillat_inaktuell": True})


def test_manual_link_can_be_reviewed(page):
    at = page.at.run()
    widget(at, "button", "Lägg till KAN_VARA").click().run()
    assert page.calls[-1] == ("add_kan_vara", ("p-a", "gm"), {})


def test_identity_preview_uses_selected_members_and_rejects_pair(page, monkeypatch):
    from ontologi import identity_review

    witnesses = [
        {"id": "vb", "namn": "Anna", "stem": "b", "links": [], "observation_ids": ["b"]},
        {"id": "vd", "namn": "Anna", "stem": "d", "links": [], "observation_ids": ["d"]},
        {"id": "ve", "namn": "Anna", "stem": "e", "links": [], "observation_ids": []},
    ]
    calls = []

    def preview(_session, **kwargs):
        calls.append(("preview", kwargs))
        return {"token": "kontrollkod", "add": ["vd"], "approve": [],
                "already_approved": [], "blocked": {}, "evidence": {}}

    monkeypatch.setattr(identity_review, "load_witnesses", lambda *_: witnesses)
    monkeypatch.setattr(identity_review, "preview_identity_group", preview)
    monkeypatch.setattr(identity_review, "apply_identity_group",
                        lambda _session, **kwargs: calls.append(("apply", kwargs)))
    monkeypatch.setattr(identity_review, "reject_identity_pair",
                        lambda _session, *pair: calls.append(("reject", pair)))
    at = page.at.run()
    at.get("segmented_control")[0].set_value("Identiteter").run()
    widget(at, "selectbox", "Identitetsgrupp").set_value("anna").run()
    widget(at, "selectbox", "Referenspost").set_value("vb").run()
    widget(at, "multiselect", "Vittnesposter att jämföra").set_value(["vd"]).run()
    assert not calls
    assert any("Utdrag d" in m.value for m in at.markdown)
    widget(at, "button", "Förhandsvisa gruppbeslut").click().run()
    assert calls == [("preview", {"anchor_id": "vb", "member_ids": ["vd"], "evidence": {}})]
    widget(at, "button", "Godkänn gruppbeslut").click().run()
    assert calls[-1] == ("apply", {"anchor_id": "vb", "member_ids": ["vd"],
                                  "evidence": {}, "expected": "kontrollkod"})
    widget(at, "button", "Avvisa koppling").click().run()
    assert calls[-1] == ("reject", ("vb", "vd"))
    assert not at.exception


def test_queue_shows_counterpart_and_removes_reviewed_observation(page, monkeypatch):
    def approve(_session, oid, status):
        next(row for row in page.rows if row["id"] == oid)["status"] = status

    monkeypatch.setattr(sys.modules["ontologi.review"], "set_status", approve)
    at = page.at.run()
    at.get("segmented_control")[0].set_value("Granskningskö").run()
    widget(at, "selectbox", "Anledning").set_value("motsägelse").run()
    assert any(m.value == "Utdrag a" for m in at.markdown)
    assert any(m.value == "Utdrag b" for m in at.markdown)
    widget(at, "button", "Godkänn").click().run()
    assert any("Inga ogranskade" in item.value for item in at.info)
    assert not at.exception


def test_unreachable_graph_shows_actionable_error(page, monkeypatch):
    def offline(*_):
        raise ConnectionError("test")
    monkeypatch.setattr(page.viz, "connect", offline)
    at = page.at.run()
    assert not at.exception
    assert any("Admin → Extraktion och graf" in e.value for e in at.error)


def test_signalement_correction_passes_numeric_and_nullable_fields(page):
    at = page.at.run()
    widget(at, "text_input", "Värde").set_value("185–190 cm")
    widget(at, "text_input", "Minimum").set_value("185")
    widget(at, "text_input", "Maximum").set_value("190")
    widget(at, "button", "Spara signalement").click().run()
    assert page.calls[-1] == ("correct_signalement", ("a", "s1"), {
        "typ": "längd", "varde_text": "185–190 cm", "min": 185.0,
        "max": 190.0, "enhet": "cm"})


def test_correction_and_unknown_coordinates_use_review_api(page):
    at = page.at.run()
    widget(at, "text_input", "Tid från (HH:MM)").set_value("23:22")
    widget(at, "button", "Rätta").click().run()
    assert page.calls[-1] == ("correct_observation", ("a",), {
        "tid_fran": "23:22", "tid_till": "23:21", "handelse_id": "skotten",
        "kartplats_id": None})
    widget(at, "text_input", "Platsnamn").set_value("Gatan")
    widget(at, "number_input", "Latitud").set_value(59.34)
    widget(at, "number_input", "Longitud").set_value(18.06)
    widget(at, "button", "Ange koordinater").click().run()
    assert page.calls[-1] == ("place_unknown_location", ("a",), {
        "namn": "Gatan", "lat": 59.34, "lon": 18.06})


def test_same_statement_keeps_other_source_outside_witness_filter(page):
    at = page.at.run()
    widget(at, "multiselect", "Nyckelperson").set_value(["gm"]).run()
    assert observation_ids(at) == ["a"]
    assert any("Utdrag d" in m.value for m in at.markdown)
    assert any("vittnesidentitet" in c.value for c in at.caption)


def test_corrected_time_is_visible_in_detail_and_observation_label(page):
    page.rows[0].update(status="rättad", tid_fran="23:24", tid_till="23:26", tid_text="kring 23:21")
    at = page.at.run()
    assert any("Aktuell tid: 23:24–23:26" in c.value for c in at.caption)
    assert any("Ursprunglig tidsuppgift: kring 23:21" in c.value for c in at.caption)
    assert widget(at, "selectbox", "Observation").options[0].startswith("23:24–23:26 · Skotten · maskat vittne")


def test_contradiction_list_is_paginated_and_shows_total(page):
    page.queries.find_contradictions = lambda _rs: [
        {"a": "a", "b": "b", "slag": "tid", "skal": f"Skillnad {i}"} for i in range(25)]
    at = page.at.run()
    assert any("25 motsägelser" in c.value for c in at.caption)
    assert len([m for m in at.markdown if "**tid**" in m.value]) == 10
    widget(at, "number_input", "Motsägelsesida").set_value(3).run()
    assert len([m for m in at.markdown if "**tid**" in m.value]) == 5
