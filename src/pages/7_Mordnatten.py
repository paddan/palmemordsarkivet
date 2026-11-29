"""Mordnattens källbelagda observationer med tidslinje och granskning."""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

import altair as alt
import folium
import pandas as pd
import streamlit as st
from folium.plugins import TimestampedGeoJson
from streamlit_folium import st_folium

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

import casebook_ui  # noqa: E402
import citations  # noqa: E402
from graph import viz  # noqa: E402
from ontologi import queries, review  # noqa: E402
from ontologi.config import SIGNALEMENT_TYPER, load_config  # noqa: E402
from ontologi.view import (  # noqa: E402
    AKTIVA_STATUS,
    contradiction_cards,
    geojson_features,
    time_window_rows,
    timeline_frame,
    witness_groups,
    witness_text,
)
from web_log import get_logger  # noqa: E402

LOG = get_logger("mordnatten")
OFFLINE = "Kunskapsgrafen svarar inte — starta den i Admin → Extraktion och graf."


def _source(row: dict) -> None:
    """Visa källans utdrag och en sidlänk utan att öppna någon state-databas."""
    st.markdown(row.get("utdrag") or "Utdrag saknas.")
    st.caption(f"Nr {row.get('nr') or row.get('stem')} · sida {row.get('sida')} · {row['status']}")
    stem = row.get("stem") or ""
    # Bara exakt filstam: ett gissat dokument är ingen källa.
    for folder in ("files", "wpu_files"):
        pdf = ROOT / "downloaded" / folder / f"{stem}.pdf"
        if pdf.is_file() and pdf.resolve().parent == (ROOT / "downloaded" / folder).resolve():
            st.markdown(citations.pdf_anchor(pdf, "Öppna PDF", page=row.get("sida")),
                        unsafe_allow_html=True)
            return
    st.caption("Källans PDF finns inte lokalt.")


def _decide(session, operation, *args, **kwargs) -> None:
    """Ge återkoppling efter skrivningen; ett fel får aldrig visas som sparat."""
    try:
        operation(session, *args, **kwargs)
    except ValueError as exc:
        LOG.debug("Beslut avvisades: funktion=%s objekt=%s orsak=%s",
                  operation.__name__, args, exc)
        st.error(f"Kan inte spara: {exc}")
    except Exception as exc:  # noqa: BLE001 — även en frånkoppling under granskning
        LOG.error("Granskning misslyckades: funktion=%s objekt=%s feltyp=%s",
                  operation.__name__, args, type(exc).__name__)
        st.error(OFFLINE)
    else:
        LOG.debug("Granskning sparad: funktion=%s objekt=%s", operation.__name__, args)
        st.session_state["mordnatten_notice"] = "Granskningen sparad"
        st.rerun()


def _witnesses(rows: list[dict]) -> list[dict]:
    """Bygg gruppunderlaget från enbart namngivna vittnen i läs-API:t."""
    result: dict[str, dict] = {}
    for row in rows:
        w = row.get("vittne") or {}
        if w.get("typ") != "vittne" or not w.get("id") or not w.get("namn"):
            continue
        entry = result.setdefault(w["id"], {"id": w["id"], "namn": w["namn"],
                                          "observation_ids": [], "links": []})
        entry["observation_ids"].append(row["id"])
        entry["links"] = w.get("samma_person", [])
    # Mellanled kan sakna egna observationer i den aktuella extraktionen.
    for entry in list(result.values()):
        for link in entry["links"]:
            result.setdefault(link["id"], {"id": link["id"], "namn": link.get("namn"),
                                          "observation_ids": [], "links": []})
    return list(result.values())


def _timeline(rows: list[dict]) -> str | None:
    """Rita tidsfönster och låt ett klick välja en observations detaljpanel."""
    st.subheader("Tidslinje")
    frame = timeline_frame(queries.timeline(rows))
    if not frame:
        st.info("Inga tidsatta observationer för de valda filtren.")
        return None
    order = list(dict.fromkeys(r["handelse"] for r in sorted(frame, key=lambda r: r["ordning"])))
    chart = alt.Chart(pd.DataFrame(frame)).encode(
        x=alt.X("start:T", title="Klockslag", axis=alt.Axis(format="%H:%M"),
                scale=alt.Scale(domain=[datetime(1986, 2, 28, 23), datetime(1986, 2, 28, 23, 40)])),
        y=alt.Y("handelse:N", title="Händelse", sort=order),
        tooltip=["id:N", "vittne_text:N", "status:N",
                 alt.Tooltip("start:T", format="%H:%M"), alt.Tooltip("slut:T", format="%H:%M")],
    )
    selection = alt.selection_point(name="observation", fields=["id"], nearest=True)
    intervals = chart.mark_rule(color="#6688aa").encode(x2="slut:T")
    points = chart.mark_point(size=100, filled=True, stroke="#234f78").encode(
        fill=alt.condition(alt.datum.status == "ogranskad", alt.value("white"),
                           alt.value("#234f78"))
    ).add_params(selection)
    revision = st.session_state.get("mordnatten_chart_revision", 0)
    event = st.altair_chart(intervals + points, width="stretch", on_select="rerun",
                           key=f"mordnatten_timeline_{revision}", selection_mode="observation")
    picked = event.get("selection", {}).get("observation", [])
    return picked[0].get("id") if picked else None


def _signalement(session, row: dict, person: dict) -> None:
    """Signalementsrättning använder samma granskningsstatus som tidsrättning."""
    for feature in person.get("signalement", []):
        st.write(f"{feature['typ']}: {feature.get('varde_text') or 'värde saknas'}")
        with st.expander("Rätta signalement"):
            with st.form(f"signalement_{row['id']}_{feature['id']}"):
                typ = st.selectbox("Typ", SIGNALEMENT_TYPER,
                                   index=SIGNALEMENT_TYPER.index(feature["typ"]))
                text = st.text_input("Värde", value=feature.get("varde_text") or "")
                minimum = st.text_input("Minimum", value=str(feature.get("min"))
                                        if feature.get("min") is not None else "")
                maximum = st.text_input("Maximum", value=str(feature.get("max"))
                                        if feature.get("max") is not None else "")
                unit = st.text_input("Enhet", value=feature.get("enhet") or "")
                save = st.form_submit_button("Spara signalement")
            if save:
                try:
                    low = float(minimum) if minimum.strip() else None
                    high = float(maximum) if maximum.strip() else None
                except ValueError:
                    st.error("Minimum och maximum måste vara tal eller tomma.")
                else:
                    _decide(session, review.correct_signalement, row["id"], feature["id"],
                            typ=typ, varde_text=text, min=low, max=high, enhet=unit or None)


def _details(session, row: dict, all_rows: dict, cfg, places: list[dict]) -> None:
    """Granska vald aktiv observation och visa kopplade källor utan vittnesantaganden."""
    oid = row["id"]
    st.subheader("Vald observation")
    st.write(witness_text(row))
    place = row.get("plats") or {}
    event = row.get("handelse") or {}
    st.write(f"Händelse: {event.get('namn') or 'okänd'} · Plats: "
             f"{place.get('namn') or row.get('plats_ra') or 'okänd'}")
    current_time = _time_label(row)
    st.caption(f"Aktuell tid: {current_time} · "
               f"Osäkerhet: {row.get('osakerhet') or 'ej angiven'}")
    if row.get("tid_text"):
        st.caption(f"Ursprunglig tidsuppgift: {row['tid_text']}")
    _source(row)
    if row.get("samma_uppgift"):
        st.subheader("Samma uppgift — flera källor")
        st.caption("SAMMA_UPPGIFT kopplar utsagor och fastställer ingen gemensam vittnesidentitet.")
        sources = [row] + [all_rows[i] for i in row["samma_uppgift"] if i in all_rows and i != oid]
        for column, source in zip(st.columns(len(sources)), sources, strict=True):
            with column:
                _source(source)
    approve, reject = st.columns(2)
    if approve.button("Godkänn", key=f"approve_{oid}"):
        _decide(session, review.set_status, oid, "godkänd")
    if reject.button("Avvisa", key=f"reject_{oid}"):
        _decide(session, review.set_status, oid, "avvisad")

    with st.expander("Rätta tid, händelse eller plats"):
        events = {h.id: h.namn for h in cfg.handelser}
        locations = {p["id"]: p["namn"] for p in places}
        # Behåll även en befintlig koppling om referenslistan ändrats.
        if event.get("id"):
            events.setdefault(event["id"], event["namn"])
        if place.get("id"):
            locations.setdefault(place["id"], place["namn"])
        event_ids, place_ids = [None, *events], [None, *locations]
        with st.form(f"correct_{oid}"):
            start = st.text_input("Tid från (HH:MM)", value=row.get("tid_fran") or "")
            end = st.text_input("Tid till (HH:MM)", value=row.get("tid_till") or "")
            hid = st.selectbox("Händelse", event_ids, index=event_ids.index(event.get("id")),
                               format_func=lambda i: events.get(i, "Ingen händelse"))
            pid = st.selectbox("Plats", place_ids, index=place_ids.index(place.get("id")),
                               format_func=lambda i: locations.get(i, "Ingen plats"))
            save = st.form_submit_button("Rätta")
        if save:
            _decide(session, review.correct_observation, oid, tid_fran=start.strip() or None,
                    tid_till=end.strip() or None, handelse_id=hid, kartplats_id=pid)
    if place.get("lat") is None or place.get("lon") is None:
        with st.expander("Ange koordinater"):
            with st.form(f"place_{oid}"):
                name = st.text_input("Platsnamn", value=place.get("namn") or row.get("plats_ra") or "")
                lat = st.number_input("Latitud", min_value=-90.0, max_value=90.0, value=None,
                                      format="%.6f")
                lon = st.number_input("Longitud", min_value=-180.0, max_value=180.0, value=None,
                                      format="%.6f")
                save_place = st.form_submit_button("Ange koordinater")
            if save_place:
                if lat is None or lon is None:
                    st.error("Ange både latitud och longitud.")
                else:
                    _decide(session, review.place_unknown_location, oid, namn=name, lat=lat, lon=lon)

    people = {p.id: p.namn for p in cfg.nyckelpersoner}
    for person in row.get("observerade", []):
        st.write(person.get("beskrivning") or "Observerad person")
        _signalement(session, row, person)
        for link in person.get("kan_vara", []):
            st.caption(f"KAN_VARA: {link['namn']} · {link['status']}")
            for status, label in (("godkänd", "Godkänn KAN_VARA"), ("avvisad", "Avvisa KAN_VARA")):
                if st.button(label, key=f"kv_{person['id']}_{link['id']}_{status}"):
                    _decide(session, review.set_link_status, "KAN_VARA", person["id"], link["id"], status)
        if people:
            with st.form(f"manual_{oid}_{person['id']}"):
                key_person = st.selectbox("Koppla till nyckelperson", list(people), format_func=lambda i: people[i])
                add = st.form_submit_button("Lägg till KAN_VARA")
            if add:
                _decide(session, review.add_kan_vara, person["id"], key_person)


def _time_label(row: dict) -> str:
    """Visa aktuellt tidsintervall, även efter en rättning."""
    start, end = row.get("tid_fran"), row.get("tid_till")
    return f"{start}–{end}" if start and end and start != end else start or "utan tid"


def _render(session, rows: list[dict], places: list[dict], cfg) -> None:
    """Rita alla vyer från samma filtrerade mängd aktiva observationer."""
    all_rows = {r["id"]: r for r in rows}
    active = [r for r in rows if r.get("status") in AKTIVA_STATUS]
    witnesses = _witnesses(rows)
    groups = witness_groups(witnesses)
    active_ids = {r["id"] for r in active}
    groups = [g for g in groups if active_ids.intersection(g["observation_ids"])]
    events = {h.id: h.namn for h in cfg.handelser}
    people = {p.id: p.namn for p in cfg.nyckelpersoner}
    with st.sidebar:
        st.subheader("Filter")
        reviewed = st.checkbox("Bara granskade")
        selected_events = st.multiselect("Händelse", list(events), format_func=lambda i: events[i])
        selected_people = st.multiselect("Nyckelperson", list(people), format_func=lambda i: people[i])
        selected_witnesses = st.multiselect("Vittne", [g["label"] for g in groups])
        show_stale = st.checkbox("Visa inaktuella")
    witness_ids = {i for g in groups if g["label"] in selected_witnesses for i in g["observation_ids"]}
    visible = [r for r in active
               if (not reviewed or r["status"] in {"godkänd", "rättad"})
               and (not selected_events or (r.get("handelse") or {}).get("id") in selected_events)
               and (not selected_witnesses or r["id"] in witness_ids)
               and (not selected_people or any(
                   k["id"] in selected_people and k.get("status") != "avvisad"
                   for p in r.get("observerade", []) for k in p.get("kan_vara", [])))]
    LOG.debug("Urval: hämtade=%d aktiva=%d visade=%d granskade=%s händelser=%s nyckelpersoner=%s vittnesgrupper=%d",
              len(rows), len(active), len(visible), reviewed, selected_events, selected_people,
              len(selected_witnesses))
    if st.session_state.get("mordnatten_time_window") and st.button("Visa hela tidsfönstret"):
        st.session_state.pop("mordnatten_time_window", None)
        st.session_state["mordnatten_chart_revision"] = st.session_state.get("mordnatten_chart_revision", 0) + 1
        st.rerun()
    selected = _timeline(visible)
    # Diagrammets markering ligger kvar när användaren väljer i observationslistan.
    new_selection = selected != st.session_state.get("mordnatten_last_chart_selection")
    st.session_state["mordnatten_last_chart_selection"] = selected
    if selected in {r["id"] for r in visible}:
        selected_row = all_rows[selected]
        st.session_state["mordnatten_time_window"] = (
            selected_row["tid_fran"], selected_row.get("tid_till") or selected_row["tid_fran"])
    window = st.session_state.get("mordnatten_time_window")
    map_column, conflict_column = st.columns(2)
    with map_column:
        st.subheader("Karta")
        st.caption("Filtren delas. Tidslinjeklick avgränsar kartan till observationens tidsfönster; "
                   "utan tidsurval har kartan en egen animation.")
        map_rows = time_window_rows(visible, *window) if window else visible
        if window:
            st.caption(f"Kartans tidsfönster: {window[0]}–{window[1]}")
        data = geojson_features(map_rows)
        if data["features"]:
            m = folium.Map(location=[59.337, 18.063], zoom_start=15)
            TimestampedGeoJson(data, period="PT1M", duration="PT1M", auto_play=False,
                               date_options="HH:mm").add_to(m)
            st_folium(m, key=f"mordnatten_map_{window}", height=380, returned_objects=[])
        else:
            st.info("Inga tidsatta observationer med koordinater i urvalet.")
    with conflict_column:
        st.subheader("Motsägelser")
        cards = contradiction_cards(queries.find_contradictions(visible), all_rows)
        st.caption(f"{len(cards)} motsägelser i urvalet")
        if not cards:
            st.info("Inga motsägelser hittades i urvalet.")
        page = 1
        if len(cards) > 10:
            pages = (len(cards) + 9) // 10
            if st.session_state.get("mordnatten_conflict_page", 1) > pages:
                st.session_state["mordnatten_conflict_page"] = 1
            page = st.number_input("Motsägelsesida", min_value=1, max_value=pages,
                                   step=1, key="mordnatten_conflict_page")
        for card in cards[(page - 1) * 10:page * 10]:
            with st.container(border=True):
                st.markdown(f"**{card['slag']}** — {card['skal']}")
                for side in ("a", "b"):
                    _source(card[side])
        st.subheader("Spridning per nyckelperson")
        for pid in selected_people or list(people):
            spread = queries.spridning(visible, pid)
            if spread:
                st.write(people[pid])
                for kind, values in spread.items():
                    st.write(kind)
                    for value in values:
                        st.write(value["varde_text"])
                        _source(all_rows[value["observation_id"]])
    st.subheader("Observationer")
    if visible:
        ids = [r["id"] for r in visible]
        if new_selection and selected in ids:
            st.session_state["mordnatten_selected"] = selected
        elif st.session_state.get("mordnatten_selected") not in ids:
            st.session_state["mordnatten_selected"] = ids[0]
        def observation_label(oid):
            row = all_rows[oid]
            name = (row.get("handelse") or {}).get("namn") or "Okänd händelse"
            return f"{_time_label(row)} · {name} · {witness_text(row)} · {oid}"

        chosen = st.selectbox("Observation", ids, key="mordnatten_selected", format_func=observation_label)
        _details(session, all_rows[chosen], all_rows, cfg, places)
    else:
        st.info("Inga observationer matchar filtren.")

    with st.expander("Vittneskopplingar — SAMMA_PERSON"):
        st.caption("Bara godkända kopplingar grupperar vittnen. Maskade uppgifter kan aldrig kopplas.")
        seen = set()
        for witness in witnesses:
            for link in witness["links"]:
                pair = tuple(sorted((witness["id"], link["id"])))
                if pair in seen:
                    continue
                seen.add(pair)
                st.write(f"{witness['namn']} / {link['namn']} · {link['status']}")
                for status, label in (("godkänd", "Godkänn SAMMA_PERSON"), ("avvisad", "Avvisa SAMMA_PERSON")):
                    if st.button(label, key=f"same_{witness['id']}_{link['id']}_{status}"):
                        _decide(session, review.set_link_status, "SAMMA_PERSON", witness["id"], link["id"], status)
    if show_stale:
        st.subheader("Källtexten har ändrats")
        stale = [r for r in rows if r.get("status") == "inaktuell"]
        if not stale:
            st.info("Inga inaktuella observationer.")
        for row in stale:
            _source(row)
            if st.button("Avvisa", key=f"stale_{row['id']}"):
                _decide(session, review.set_status, row["id"], "avvisad", tillat_inaktuell=True)


def main() -> None:
    """Anslut bara till Neo4j i sidkörningen och stäng sessionen vid varje rerun."""
    st.set_page_config(page_title="Palmemordsarkivet — Mordnatten", layout="wide")
    casebook_ui.render_page_header("Mordnatten", "Observationer 23.00–23.40 med källa och granskningsstatus")
    casebook_ui.render_pdf_opener(ROOT)
    if notice := st.session_state.pop("mordnatten_notice", None):
        st.toast(notice)
    try:
        cfg = load_config()
    except ValueError as exc:
        st.error(f"Ontologins konfiguration kunde inte läsas: {exc}")
        return
    driver = None
    try:
        password = viz.resolve_password()
        if not password:
            st.error(OFFLINE)
            return
        driver = viz.connect(password)
        with driver.session() as session:
            try:
                rows = queries.fetch_observations(session, med_inaktuella=True)
                places = session.run("MATCH (p:Kartplats) RETURN p.id AS id, p.namn AS namn ORDER BY namn").data()
            except Exception as exc:  # noqa: BLE001 — läsfel får inte tömma hela sidan
                LOG.warning("Kunde inte läsa mordnatten: feltyp=%s", type(exc).__name__)
                st.error(OFFLINE)
                return
            _render(session, rows, places, cfg)
    except Exception as exc:  # noqa: BLE001 — frånkopplad Neo4j eller saknad drivrutin
        LOG.error("Mordnatten kunde inte visas: feltyp=%s", type(exc).__name__)
        st.error(OFFLINE)
    finally:
        if driver is not None:
            driver.close()


main()
