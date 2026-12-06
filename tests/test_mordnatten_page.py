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
    from ontologi.queries import with_effective_times

    rows = [
        {"id": oid, "status": status, "granskad_at": None, "tid_fran": time,
         "tid_till": time, "tid_text": time, "osakerhet": "ungefär",
         "tid_typ": "klockslag" if time else "saknas", "relation": None,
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
        handelser=[SimpleNamespace(id="skotten", namn="Skotten", ordning=1,
                                   tid_fran="23:21", tid_till="23:22"),
                   SimpleNamespace(id="grand-slut", namn="Filmen på Grand slutar", ordning=0,
                                   tid_fran="23:05", tid_till="23:12")],
        tidsmarginaler={"strax": (0, 10), "en stund": (5, 30), "obestämd": (0, 60)},
        nyckelpersoner=[SimpleNamespace(id="gm", namn="Gärningsmannen")]))

    # Ersätt bara gränsen till de parallellt utvecklade läs-/skrivmodulerna.
    queries = ModuleType("ontologi.queries")
    queries.fetch_observations = lambda *_a, **_k: rows
    queries.with_effective_times = with_effective_times
    queries.timeline = lambda rs: sorted([r for r in rs if r["tid_eff_fran"]],
                                         key=lambda r: r["tid_eff_fran"])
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
    at = AppTest.from_file(str(PAGE))
    # Händelser är standardvyn; testerna här gäller observationsvyerna och väljer sin vy.
    at.session_state["mordnatten_vy"] = "Översikt"
    return SimpleNamespace(at=at, calls=calls, rows=rows, viz=viz, queries=queries)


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


def test_identity_single_post_can_be_approved_or_rejected(page, monkeypatch):
    from ontologi import identity_review

    witnesses = [
        {"id": "vb", "namn": "Anna", "stem": "b", "links": [], "observation_ids": ["b"]},
        {"id": "vd", "namn": "Anna", "stem": "d", "links": [], "observation_ids": ["d"]},
        {"id": "ve", "namn": "Anna", "stem": "e", "links": [], "observation_ids": []},
    ]
    calls = []

    def preview(_session, **kwargs):
        calls.append(("preview", kwargs))
        return {"token": "kontrollkod", "add": list(kwargs["member_ids"]), "approve": [],
                "already_approved": [], "blocked": {}, "evidence": {}}

    monkeypatch.setattr(identity_review, "load_witnesses", lambda *_: witnesses)
    monkeypatch.setattr(identity_review, "preview_identity_group", preview)
    monkeypatch.setattr(identity_review, "apply_identity_group",
                        lambda _session, **kwargs: calls.append(("apply", kwargs)))
    monkeypatch.setattr(identity_review, "reject_identity_pair",
                        lambda _session, *pair: calls.append(("reject", pair)))
    at = page.at.run()
    at.segmented_control(key="mordnatten_vy").set_value("Identiteter").run()
    group = widget(at, "selectbox", "Identitetsgrupp")
    assert group.options == ["⚠ 3 beslut kvar · Anna (3)"]
    group.set_value("anna").run()
    widget(at, "selectbox", "Referenspost").set_value("vb").run()
    assert not calls
    assert any("Utdrag d" in m.value for m in at.markdown)
    assert any("inget beslut" in e.label for e in at.expander)
    at.button(key="identity_ok_vb_vd").click().run()
    assert calls == [("preview", {"anchor_id": "vb", "member_ids": ["vd"], "evidence": {}}),
                     ("apply", {"anchor_id": "vb", "member_ids": ["vd"], "evidence": {},
                                "expected": "kontrollkod"})]
    at.button(key="identity_no_vb_vd").click().run()
    assert calls[-1] == ("reject", ("vb", "vd"))
    assert not at.exception


def test_identity_blocked_post_is_not_approved(page, monkeypatch):
    from ontologi import identity_review

    witnesses = [
        {"id": "vb", "namn": "Anna", "stem": "b", "links": [], "observation_ids": ["b"]},
        {"id": "vd", "namn": "Anna", "stem": "d", "links": [], "observation_ids": ["d"]},
    ]
    applied = []
    monkeypatch.setattr(identity_review, "load_witnesses", lambda *_: witnesses)
    monkeypatch.setattr(identity_review, "preview_identity_group", lambda _s, **kw: {
        "token": "t", "add": [], "approve": [], "already_approved": [],
        "blocked": {"vd": "En tidigare avvisning blockerar kopplingen."}, "evidence": {}})
    monkeypatch.setattr(identity_review, "apply_identity_group",
                        lambda _s, **kw: applied.append(kw))
    at = page.at.run()
    at.segmented_control(key="mordnatten_vy").set_value("Identiteter").run()
    widget(at, "selectbox", "Identitetsgrupp").set_value("anna").run()
    widget(at, "selectbox", "Referenspost").set_value("vb").run()
    at.button(key="identity_ok_vb_vd").click().run()
    assert not applied
    assert any("tidigare avvisning" in w.value for w in at.warning)


def test_identity_view_offers_similar_name_and_shows_page_text(page, monkeypatch):
    from ontologi import identity_review, source_view

    witnesses = [
        {"id": "vb", "namn": "Stig Engström", "stem": "b", "links": [], "observation_ids": ["b"]},
        {"id": "vd", "namn": "Engström", "stem": "d", "links": [], "observation_ids": ["d"]},
    ]
    calls = []
    monkeypatch.setattr(identity_review, "load_witnesses", lambda *_: witnesses)
    monkeypatch.setattr(identity_review, "preview_identity_group",
                        lambda _s, **kw: calls.append(kw) or {
                            "token": "t", "add": ["vd"], "approve": [], "already_approved": [],
                            "blocked": {}, "evidence": {}})
    monkeypatch.setattr(identity_review, "apply_identity_group", lambda _s, **kw: None)
    monkeypatch.setattr(source_view, "page_text",
                        lambda stem, *_: f"rad ett\nEngström sa: Utdrag {stem}\nrad tre")
    at = page.at.run()
    at.segmented_control(key="mordnatten_vy").set_value("Identiteter").run()
    group = widget(at, "selectbox", "Identitetsgrupp")
    assert any("liknande: Engström" in o for o in group.options)
    group.set_value("stig engström").run()
    assert any("liknande namn" in e.label for e in at.expander)
    html_ = [m.value for m in at.markdown if "Utdrag d" in m.value]
    assert any("<mark>Utdrag d</mark>" in h and 'class="palme-namn"' in h for h in html_)
    assert any("Namnet (understruket) står på rad 2" in c.value for c in at.caption)
    at.button(key="identity_ok_vb_vd").click().run()
    assert calls == [{"anchor_id": "vb", "member_ids": ["vd"], "evidence": {}}]
    assert not at.exception


def test_queue_shows_counterpart_and_removes_reviewed_observation(page, monkeypatch):
    def approve(_session, oid, status):
        next(row for row in page.rows if row["id"] == oid)["status"] = status

    monkeypatch.setattr(sys.modules["ontologi.review"], "set_status", approve)
    at = page.at.run()
    at.segmented_control(key="mordnatten_vy").set_value("Granskningskö").run()
    widget(at, "selectbox", "Anledning").set_value("motsägelse").run()
    assert any("Utdrag a" in m.value for m in at.markdown)
    assert any("Utdrag b" in m.value for m in at.markdown)
    assert any("1 att granska · 1 klara" in c.value for c in at.caption)
    widget(at, "button", "Godkänn").click().run()
    assert any("Alla observationer i urvalet är granskade" in m.value for m in at.success)
    assert any("0 att granska · 2 klara" in c.value for c in at.caption)
    at.toggle(key="mordnatten_queue_show_done").set_value(True).run()
    queue = widget(at, "selectbox", "Observation i kön")
    assert queue.options[0].startswith("✓ godkänd")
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
        "tid_typ": "klockslag", "tid_fran": "23:22", "tid_till": "23:21", "relation": None,
        "handelse_id": "skotten", "kartplats_id": None})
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


def test_old_views_handle_relative_rows(page):
    """En relativ uppgift får sin härledda tid, märkt som härledd, i de gamla vyerna."""
    relativ = dict(page.rows[1], id="e", stem="e", nr="e", status="ogranskad",
                   tid_typ="relativ", tid_fran=None, tid_till=None,
                   tid_text="strax efter att filmen slutat",
                   relation={"riktning": "efter", "narhet": "strax", "ankare": "grand-slut"},
                   vittne={"id": "ve", "typ": "maskad", "namn": None, "kategori": "vittne",
                           "roll": None, "samma_person": []},
                   samma_uppgift=[], observerade=[])
    utan_ankare = dict(relativ, id="f", stem="f", nr="f", relation=None)
    page.rows.extend([relativ, utan_ankare])
    at = page.at.run()
    assert not at.exception
    options = widget(at, "selectbox", "Observation").options
    assert any(o.startswith("23:12–23:22 (härledd) · Skotten") and o.endswith("· e")
               for o in options)
    assert any(o.startswith("utan tid · ") and o.endswith("· f") for o in options)
    widget(at, "selectbox", "Observation").set_value("e").run()
    assert any("Aktuell tid: 23:12–23:22 (härledd)" in c.value for c in at.caption)


def test_contradiction_list_is_paginated_and_shows_total(page):
    page.queries.find_contradictions = lambda _rs: [
        {"a": "a", "b": "b", "slag": "tid", "skal": f"Skillnad {i}"} for i in range(25)]
    at = page.at.run()
    assert any("25 motsägelser" in c.value for c in at.caption)
    assert len([m for m in at.markdown if "**tid**" in m.value]) == 10
    widget(at, "number_input", "Motsägelsesida").set_value(3).run()
    assert len([m for m in at.markdown if "**tid**" in m.value]) == 5


def test_correction_form_offers_time_types(page):
    page.rows[0]["original"] = {"tid_typ": "relativ", "tid_fran": None, "tid_till": None,
                                "relation_riktning": "efter", "relation_narhet": "strax",
                                "relation_ankare": "grand-slut"}
    at = page.at.run()
    radio = widget(at, "radio", "Tidstyp")
    assert list(radio.options) == ["Klockslag", "Relativ (före/efter en händelse)", "Tid saknas"]
    assert radio.value == "klockslag"
    # Ankaret visas med händelsens namn, inte dess id.
    assert any("rättad från: relativ: strax efter Filmen på Grand slutar (LLM)" in c.value
               for c in at.caption)
    radio.set_value("relativ").run()
    assert not any(w.label == "Tid från (HH:MM)" for w in at.text_input)
    widget(at, "selectbox", "Riktning").set_value("före")
    widget(at, "selectbox", "Närhet").set_value("en stund")
    widget(at, "selectbox", "Ankarhändelse").set_value("grand-slut")
    widget(at, "button", "Rätta").click().run()
    assert page.calls[-1] == ("correct_observation", ("a",), {
        "tid_typ": "relativ", "tid_fran": None, "tid_till": None,
        "relation": {"riktning": "före", "narhet": "en stund", "ankare": "grand-slut"},
        "handelse_id": "skotten", "kartplats_id": None})
    widget(at, "radio", "Tidstyp").set_value("saknas").run()
    widget(at, "button", "Rätta").click().run()
    assert page.calls[-1][2]["tid_typ"] == "saknas"
    assert page.calls[-1][2]["relation"] is None
