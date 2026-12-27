"""Mordnatten körs headless med en datakälla som aldrig öppnar en databas."""

import logging
import sys
from contextlib import nullcontext
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

PAGE = Path(__file__).resolve().parents[1] / "src/sidor/7_Mordnatten.py"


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
        nyckelpersoner=[SimpleNamespace(id="gm", namn="Gärningsmannen")],
        verify_version=1))

    # Ersätt bara gränsen till de parallellt utvecklade läs-/skrivmodulerna.
    queries = ModuleType("ontologi.queries")
    queries.fetch_observations = lambda *_a, **_k: rows
    queries.with_effective_times = with_effective_times
    queries.timeline = lambda rs: sorted([r for r in rs if r["tid_eff_fran"]],
                                         key=lambda r: r["tid_eff_fran"])
    queries.find_contradictions = lambda rs, _cfg: ([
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
    # Testerna här gäller observationsvyerna och väljer sin vy.
    at.session_state["mordnatten_vy"] = "Tidslinje och karta"
    return SimpleNamespace(at=at, calls=calls, rows=rows, viz=viz, queries=queries)


def widget(at, kind, label):
    return next(w for w in getattr(at, kind) if w.label == label)


def observation_ids(at):
    return [label.rsplit(" · ", 1)[-1] for label in widget(at, "selectbox", "Observation").options]


def test_page_draws_timeline_and_sources_without_masked_name(page):
    at = page.at.run()
    assert not at.exception
    assert len(at.get("vega_lite_chart")) == 1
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
    assert group.options == ["⚠ 1 beslut kvar · Anna (2)"]  # "ve" saknar iakttagelser
    group.set_value("anna").run()
    widget(at, "selectbox", "Referenspost").set_value("vb").run()
    assert not calls
    assert any("Utdrag d" in m.value for m in at.markdown)
    assert any("inget beslut" in e.label for e in at.expander)
    assert any(e.label.startswith("Jämför med: Anna") for e in at.expander)
    assert any("Här finns inget att rätta om namnet stämmer" in c.value for c in at.caption)
    # Varje post säger varför den visas och vad som ska avgöras.
    assert any("samma namn" in i.value and "Är det samma person" in i.value for i in at.info)
    assert at.button(key="identity_ok_vb_vd").proto.type == "primary"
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
    assert any("palme-iakttagelse" in h and '<mark class="palme-namn">Engström</mark>' in h for h in html_)
    assert any("Namnet (gult) står på rad 2" in c.value for c in at.caption)
    at.button(key="identity_ok_vb_vd").click().run()
    assert calls == [{"anchor_id": "vb", "member_ids": ["vd"], "evidence": {}}]
    assert not at.exception


@pytest.fixture
def flow(page, monkeypatch):
    """Granskningsflödet med fakes för state.db och jobbtjänsten."""
    from ontologi import review_flow_ui as rfu
    from operations import job_service

    state = SimpleNamespace(verifications=[], draws=[], extractions=[], started=[])
    monkeypatch.setattr(rfu, "_load_state",
                        lambda: (state.verifications, state.draws, state.extractions))
    monkeypatch.setattr(job_service, "reconcile_active_job", lambda: None)
    monkeypatch.setattr(job_service, "start_job",
                        lambda op, params: state.started.append((op, params)) or {"id": "j1"})
    monkeypatch.setattr(rfu._llm_config, "load_all", lambda: {
        "default": "p", "profiles": {"p": {"model": "kontroll-modell"}}})
    state.page = page
    return state


def control(at, key):
    return next(w for w in at.get("segmented_control") if w.key == key)


def open_step(flow, label):
    at = flow.page.at.run()
    at.get("segmented_control")[0].set_value("Granskning").run()
    control(at, "mordnatten_flow_step").set_value(label).run()
    return at


def test_views_start_with_timeline_and_map(page):
    at = page.at
    del at.session_state["mordnatten_vy"]
    at.run()
    vy = at.get("segmented_control")[0]
    assert vy.options == ["Tidslinje och karta", "Motsägelser", "Händelser", "Granskning",
                          "Identiteter"]
    assert vy.value == "Tidslinje och karta"
    assert "Tidslinje" in [h.value for h in at.subheader]
    assert not any("Motsägelser" in h.value for h in at.subheader)


def test_contradictions_have_their_own_view_with_the_same_filters(page):
    at = page.at.run()
    widget(at, "multiselect", "Nyckelperson").set_value(["gm"]).run()
    at.segmented_control(key="mordnatten_vy").set_value("Motsägelser").run()
    assert not at.exception
    assert widget(at, "multiselect", "Nyckelperson").value == ["gm"]
    assert not at.get("vega_lite_chart")
    widget(at, "multiselect", "Nyckelperson").set_value([]).run()
    assert any("Skotten: 2 uppgifter om tiden, 23:21–23:28" in h.value for h in at.subheader)
    assert [t.value for t in at.text] == ["Utdrag a", "Utdrag b"]
    assert "HEMLIGT NAMN" not in str(at)


def test_review_step_counts_status_and_hides_reviewed(flow, monkeypatch):
    def approve(_session, oid, status):
        next(row for row in flow.page.rows if row["id"] == oid)["status"] = status

    monkeypatch.setattr(sys.modules["ontologi.review"], "set_status", approve)
    at = open_step(flow, "② Granska")
    widget(at, "selectbox", "Anledning").set_value("motsägelse").run()
    assert any("Utdrag a" in m.value for m in at.markdown)
    assert any("Utdrag b" in m.value for m in at.markdown)
    assert any("**Status:** ○ att granska" in m.value for m in at.markdown)
    assert any("1 att granska · 1 klara" in c.value for c in at.caption)
    widget(at, "button", "Godkänn").click().run()
    assert any("Alla observationer i urvalet är granskade" in m.value for m in at.success)
    assert any("0 att granska · 2 klara" in c.value for c in at.caption)
    at.toggle(key="mordnatten_flow_show_done").set_value(True).run()
    assert any("**Status:** ✓ godkänd" in m.value for m in at.markdown)
    assert not at.exception


def test_status_row_and_default_step(flow):
    at = flow.page.at.run()
    at.get("segmented_control")[0].set_value("Granskning").run()
    assert control(at, "mordnatten_flow_step").value == "① Förbered"
    assert any("Ogranskade: 2 · Maskinkontrollerade: 0 · I kön: 2 · Spärr: av · Nästa steg: ①"
               in c.value for c in at.caption)
    assert not at.exception


def test_approve_advances_to_next(flow):
    at = open_step(flow, "② Granska")
    assert any("Post 1 av 2" in m.value for m in at.markdown)
    widget(at, "button", "Godkänn").click().run()
    assert flow.page.calls[-1] == ("set_status", ("a", "godkänd"), {})
    assert any("Post 2 av 2" in m.value for m in at.markdown)
    assert any("Utdrag d" in m.value for m in at.markdown)


def test_accept_suggestion_calls_correct_observation(flow):
    flow.verifications.append({
        "observation_id": "a", "model": "m", "verify_version": 1, "outcome": "till_granskning",
        "verdict": {"falt": {"tid": {"utfall": "stämmer_inte", "motivering": "Sidan säger 23:25",
                                      "citat": "x", "forslag": "23:25"}},
                    "forslag": {"tid": "23:25"}}})
    at = open_step(flow, "② Granska")
    assert any("✗ **tid**" in m.value for m in at.markdown)
    widget(at, "button", "Godkänn förslaget").click().run()
    assert flow.page.calls[-1] == ("correct_observation", ("a",), {
        "tid_typ": "klockslag", "tid_fran": "23:25", "tid_till": "23:25", "relation": None,
        "handelse_id": "skotten", "kartplats_id": None})


def test_filters_survive_view_switch(flow):
    at = open_step(flow, "② Granska")
    widget(at, "selectbox", "Anledning").set_value("osäkerhet").run()
    at.get("segmented_control")[0].set_value("Tidslinje och karta").run()
    at.get("segmented_control")[0].set_value("Granskning").run()
    assert widget(at, "selectbox", "Anledning").value == "osäkerhet"
    assert control(at, "mordnatten_flow_step").value == "② Granska"


def test_revert_requires_confirmation(flow, monkeypatch):
    from ontologi import review_flow_ui as rfu

    monkeypatch.setattr(rfu.verify_quality, "error_rates", lambda *_: {
        ("m", 1): {"bedomda": 30, "fel": 6, "andel": 0.2}})
    monkeypatch.setattr(rfu.verify_quality, "blocked", lambda *_a, **_k: {("m", 1)})
    flow.verifications.extend({"observation_id": f"x{i}", "model": "m", "verify_version": 1,
                               "outcome": "maskinkontrollerad", "verdict": {}} for i in range(3))
    flow.verifications.append({"observation_id": "y", "model": "m", "verify_version": 1,
                               "outcome": "till_granskning", "verdict": {}})
    at = flow.page.at.run()
    at.get("segmented_control")[0].set_value("Granskning").run()
    assert any("20%" in w.value and "30 bedömda" in w.value for w in at.warning)
    assert widget(at, "button", "Återkalla alla från den här modellen").disabled
    at.checkbox(key="mordnatten_revert_m_1_3").check().run()
    widget(at, "button", "Återkalla alla från den här modellen").click().run()
    assert flow.started == [("verify-mordnatten",
                             {"revert": True, "model": "m", "verify_version": 1})]


def test_estimate_starts_dry_run_job(flow):
    at = flow.page.at.run()
    at.get("segmented_control")[0].set_value("Granskning").run()
    widget(at, "button", "Uppskatta kostnad").click().run()
    assert flow.started == [("verify-mordnatten", {
        "profile": "p", "max_observations": 200, "dry_run": True})]
    assert not at.exception


def test_unreachable_graph_shows_actionable_error(page, monkeypatch):
    def offline(*_):
        raise ConnectionError("test")
    monkeypatch.setattr(page.viz, "connect", offline)
    at = page.at.run()
    assert not at.exception
    assert any("Admin → Databas" in e.value for e in at.error)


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


def test_contradiction_row_opens_the_observation_for_correction(page):
    page.at.session_state["mordnatten_vy"] = "Motsägelser"
    at = page.at.run()
    next(b for b in at.button if b.key == "mots_ratta_tid_b_0").click().run()
    assert not at.exception
    assert at.segmented_control(key="mordnatten_vy").value == "Tidslinje och karta"
    assert widget(at, "selectbox", "Observation").value == "b"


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


def test_machine_checked_row_is_labelled_not_human_reviewed(flow):
    flow.page.rows[0]["status"] = "maskinkontrollerad"
    flow.verifications.append({"observation_id": "a", "model": "m", "verify_version": 1,
                               "outcome": "maskinkontrollerad", "verdict": {"falt": {}}})
    at = open_step(flow, "② Granska")
    assert any("Maskinkontrollerad – inte mänskligt granskad" in c.value for c in at.caption)


def test_filter_change_resets_finished_state(flow):
    at = open_step(flow, "② Granska")
    at.session_state["mordnatten_flow_current"] = None
    at.run()
    assert any("sista posten" in s.value for s in at.success)
    widget(at, "selectbox", "Anledning").set_value("osäkerhet").run()
    assert not any("sista posten" in s.value for s in at.success)


def test_sample_draws_persisted(tmp_path, monkeypatch):
    import db
    from ontologi import review_sample_ui as rsu

    path = tmp_path / "state.db"
    conn = db.connect(path)
    db.init_schema(conn)
    db.upsert_ontology_verification(conn, {
        "observation_id": "o1", "pdf_stem": "A", "sida": 1, "text_hash": "h",
        "extraction_schemaversion": 1, "verify_version": 3, "profile": "p", "model": "kontroll",
        "rules": {}, "reasons": "", "outcome": "maskinkontrollerad", "verdict": {}})
    conn.close()
    real = db.connect
    monkeypatch.setattr(rsu.db, "connect", lambda: real(path))
    rsu._record_draws({"seed": "frö", "machine": [
        {"pdf_stem": "A", "sida": 1, "observation_ids": ["o1", "utan-kontroll"]}]})
    conn = real(path)
    draws = db.list_sample_draws(conn)
    conn.close()
    assert [(d["observation_id"], d["seed"], d["model"], d["verify_version"]) for d in draws] == [
        ("o1", "frö", "kontroll", 3)]


def test_quality_step_shows_rates(flow, monkeypatch):
    from ontologi import review_flow_ui as rfu
    from ontologi import review_sample_ui

    monkeypatch.setattr(review_sample_ui, "render_sample", lambda *a, **k: None)
    flow.draws.extend({"observation_id": oid, "seed": "s", "model": "m", "verify_version": 1}
                      for oid in ("a", "b"))
    flow.page.rows[0]["status"] = "avvisad"
    at = open_step(flow, "③ Kontrollera kvalitet")
    assert not at.exception
    table = at.table[0].value
    assert list(table.iloc[0]) == ["m", 1, 2, 1, "50%", "nej"]
    assert any(str(rfu.verify_quality.MIN_JUDGED) in c.value for c in at.caption)


def _identiteter(page, monkeypatch):
    from ontologi import identity_review, vittnen

    page.rows[1].update(titel="Förhör med Kristoffer Holmsäter")
    witnesses = [
        {"id": "vb", "namn": "Viktor Olan", "stem": "b", "links": [], "observation_ids": ["b"]},
        {"id": "vd", "namn": "Viktor Okman", "stem": "d", "links": [], "observation_ids": ["d"]},
    ]
    calls = []
    monkeypatch.setattr(identity_review, "load_witnesses", lambda *_: witnesses)
    for namn in ("rename_witness", "change_witness", "restore_witness",
                 "confirm_witness", "unconfirm_witness"):
        def record(_session, *args, _namn=namn, **kwargs):
            calls.append((_namn, args, kwargs))
        monkeypatch.setattr(vittnen, namn, record)
    monkeypatch.setattr(vittnen, "changed_observations", lambda *_: [
        {"id": "x", "stem": "s", "sida": 1, "fran": "Bo", "till": None}])
    at = page.at.run()
    at.segmented_control(key="mordnatten_vy").set_value("Identiteter").run()
    return at, calls


def test_wrong_witness_is_listed_first_with_warning_and_can_be_changed(page, monkeypatch):
    at, calls = _identiteter(page, monkeypatch)
    assert any("1 poster kan ha fel vittne" in e.label for e in at.expander)
    post = widget(at, "selectbox", "Vittnespost")
    assert post.options[0].startswith("⚠ Viktor Olan")
    assert not post.options[1].startswith("⚠")
    post.set_value("vb").run()
    assert any("Troligen fel vittne" in w.value and "Kristoffer Holmsäter" in w.value for w in at.warning)
    assert at.text_input(key="byt_text_enskild_vb").value == "Kristoffer Holmsäter"
    # Förslaget får inte se ut som det sparade vittnet.
    assert at.text_input(key="byt_text_enskild_vb").label.endswith("(förslag från titeln, inte sparat)")
    assert any(m.value.startswith("Nuvarande vittne: **") for m in at.markdown)
    at.button(key="byt_spara_enskild_vb").click().run()
    assert calls == [("change_witness", (["b"],), {"namn": "Kristoffer Holmsäter"})]
    assert not at.exception


def test_group_steers_away_from_same_person_when_the_witness_looks_wrong(page, monkeypatch):
    from ontologi import identity_review

    page.rows[1].update(titel="Förhör med Kristoffer Holmsäter")
    monkeypatch.setattr(identity_review, "load_witnesses", lambda *_: [
        {"id": f"v{i}", "namn": "Viktor Okman", "stem": i, "links": [], "observation_ids": [i]}
        for i in ("b", "d", "a")])
    calls = []
    monkeypatch.setattr(identity_review, "preview_identity_group", lambda _s, **kw: calls.append(kw) or {
        "token": "t", "add": [], "approve": [], "already_approved": [], "blocked": {}, "evidence": {}})
    at = page.at.run()
    at.segmented_control(key="mordnatten_vy").set_value("Identiteter").run()
    widget(at, "selectbox", "Identitetsgrupp").set_value("viktor okman").run()
    # Posten med avvikande titel blir inte referens.
    ref = widget(at, "selectbox", "Referenspost").value
    assert ref != "vb"
    assert any(e.label.startswith("⚠ Vittne nu: Viktor Okman") for e in at.expander)
    assert any("Troligen fel vittne" in w.value for w in at.warning)
    assert at.button(key=f"identity_ok_{ref}_vb").proto.type == "secondary"
    # Ett klick för "alla" får inte ta med den.
    assert not any(b.label.startswith("Samma person: alla") for b in at.button)
    # Är det referensen som verkar fel ska inget godkännande lyftas fram.
    widget(at, "selectbox", "Referenspost").set_value("vb").run()
    assert at.button(key="identity_ok_vb_vd").proto.type == "secondary"
    assert not any(b.label.startswith("Samma person: alla") for b in at.button)
    assert not calls and not at.exception


def test_misread_name_can_be_corrected_and_change_undone(page, monkeypatch):
    at, calls = _identiteter(page, monkeypatch)
    widget(at, "selectbox", "Vittnespost").set_value("vd").run()
    assert not any("Troligen fel vittne" in w.value for w in at.warning)
    at.text_input(key="namn_text_enskild_vd").set_value("Viktor Oklund")
    at.button(key="namn_spara_enskild_vd").click().run()
    at.button(key="byt_angra_0_x").click().run()
    assert calls == [("rename_witness", ("vd", "Viktor Oklund"), {}),
                     ("restore_witness", (["x"],), {})]
    assert not at.exception


def test_flagged_witness_can_be_confirmed(page, monkeypatch):
    at, calls = _identiteter(page, monkeypatch)
    widget(at, "selectbox", "Vittnespost").set_value("vb").run()
    assert any("**Vittnet stämmer**" in w.value for w in at.warning)
    at.button(key="stammer_enskild_vb").click().run()
    assert calls == [("confirm_witness", ("vb",), {})]
    # En post utan varning har inget att bekräfta.
    widget(at, "selectbox", "Vittnespost").set_value("vd").run()
    assert not any(b.label == "Vittnet stämmer" for b in at.button)
    assert not at.exception


@pytest.mark.parametrize("bekraftat", [True, False])
def test_settled_witness_has_no_warning(page, monkeypatch, bekraftat):
    # Avgjort utan bekräftelse: vittnet är bytt eller namnet rättat.
    page.rows[1]["vittne"].update(avgjort=True, bekraftat=bekraftat)
    at, calls = _identiteter(page, monkeypatch)
    assert not any("kan ha fel vittne" in e.label for e in at.expander)
    post = widget(at, "selectbox", "Vittnespost")
    assert not any(o.startswith("⚠") for o in post.options)
    post.set_value("vb").run()
    assert not any("Troligen fel vittne" in w.value for w in at.warning)
    assert not any(b.label == "Vittnet stämmer" for b in at.button)
    angra = [b for b in at.button if b.key == "stammer_angra_enskild_vb"]
    assert len(angra) == int(bekraftat)
    if bekraftat:
        assert any("bekräftat att vittnet stämmer" in c.value for c in at.caption)
        angra[0].click().run()
        assert calls == [("unconfirm_witness", ("vb",), {})]
    assert not at.exception


def test_post_stays_selected_in_the_browser_when_its_mark_disappears(page, monkeypatch):
    """Webbläsaren skickar etiketten, inte id:t: en gammal "⚠ …" matchar inget val och
    nästa klick, t.ex. Ångra, går förlorat."""
    at, calls = _identiteter(page, monkeypatch)
    widget(at, "selectbox", "Vittnespost").set_value("vb").run()
    page.rows[1]["vittne"].update(avgjort=True, bekraftat=True)
    at.run()
    post = widget(at, "selectbox", "Vittnespost")
    assert post.value == "vb"
    assert post.proto.set_value and post.proto.raw_value == "Viktor Olan · b"
    # Rubriken byter text när antalet ändras; rutan ska ändå vara öppen så att Ångra syns.
    assert next(e for e in at.expander if e.label == "Rätta namn eller vittne").proto.expanded


def test_post_with_one_unsettled_observation_keeps_its_warning():
    from ontologi import vittnen_ui

    rader = {i: {"id": i, "status": "ogranskad", "titel": "Förhör med Kristoffer Holmsäter",
                 "vittne": {"avgjort": i == "o1"}} for i in ("o1", "o2")}
    post = {"id": "v", "namn": "Viktor Olan", "observation_ids": ["o1", "o2"]}
    assert vittnen_ui.avvikande([post], rader) == [post]
    rader["o2"]["vittne"]["avgjort"] = True
    assert vittnen_ui.avvikande([post], rader) == []
