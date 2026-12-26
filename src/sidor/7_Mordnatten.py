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
from graph import viz  # noqa: E402
from ontologi import handelser_ui, queries, review, vittnen_ui  # noqa: E402
from ontologi.config import SIGNALEMENT_TYPER, load_config  # noqa: E402
from ontologi.source_view import markdown_text, render_source  # noqa: E402
from ontologi.status import (  # noqa: E402
    AVVISAD,
    GODKAND,
    INAKTUELL,
    MANSKLIGT_GODKANDA,
    MASKINKONTROLLERAD,
    OGRANSKAD,
    etikett,
)
from ontologi.tider import NARHETER, RIKTNINGAR  # noqa: E402
from ontologi.view import (  # noqa: E402
    AKTIVA_STATUS,
    contradiction_groups,
    geojson_features,
    time_text,
    time_window_rows,
    timeline_frame,
    witness_groups,
    witness_text,
)
from web_log import get_logger  # noqa: E402

LOG = get_logger("mordnatten")
OFFLINE = ("Kunskapsgrafen svarar inte — starta den i Admin → Databas. "
           "Vyn Händelser fungerar även utan den.")
OVERSIKT, MOTSAGELSER = "Tidslinje och karta", "Motsägelser"
VYER = [OVERSIKT, MOTSAGELSER, "Händelser", "Granskning", "Identiteter"]


def _source(row: dict, namn: str = "") -> None:
    """Visa citatet i sidans sammanhang, med hela sidan hopfälld under.

    Utdraget markeras i texten och — via PDF-länken — i en markerad kopia av
    OCR-PDF:en. Med ``namn`` (bara identitetsgranskningen) blir namnets ord gula och
    utdraget diskret; är namnet rättat markeras även det som lästes på sidan. Ett maskerat vittnes namn får aldrig skickas hit.
    """
    sida = row.get("sida")
    last = (row.get("vittne") or {}).get("namn_original")
    render_source(row.get("stem") or "", int(sida) if sida else 0, row.get("utdrag") or "",
                  rubrik=f"Nr {row.get('nr') or row.get('stem')} · {etikett(row['status'])}", root=ROOT,
                  hojd=420, namn=[n for n in (namn, last) if n] if namn else [], kontext_rader=8)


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
        y=alt.Y("handelse:N", title=None, sort=order, axis=alt.Axis(labelLimit=260)),
        tooltip=["id:N", "vittne_text:N", "status:N", alt.Tooltip("tid_text:N", title="Tid")],
    )
    selection = alt.selection_point(name="observation", fields=["id"], nearest=True)
    intervals = chart.mark_rule(color="#6688aa", clip=True).encode(x2="slut:T")
    # ogranskad: vit; maskinkontrollerad: halvfylld (ljusblå); mänskligt godkänd: fylld.
    points = chart.mark_point(size=100, filled=True, stroke="#234f78", clip=True).encode(
        fill=alt.Fill("markering:N", legend=alt.Legend(title=None, orient="top"),
                      scale=alt.Scale(domain=[OGRANSKAD, MASKINKONTROLLERAD, GODKAND],
                                      range=["white", "#9bb8d3", "#234f78"]))
    ).add_params(selection)
    revision = st.session_state.get("mordnatten_chart_revision", 0)
    event = st.altair_chart((intervals + points).properties(height=60 + 34 * len(order)), width="stretch", on_select="rerun",
                           key=f"mordnatten_timeline_{revision}", selection_mode="observation")
    st.caption("Vit = ogranskad · ljusblå = maskinkontrollerad (kontrollerad av regler och en andra "
               "modell, inte av människa) · fylld = mänskligt godkänd eller rättad.")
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
    st.write(markdown_text(witness_text(row)))
    place = row.get("plats") or {}
    event = row.get("handelse") or {}
    st.write(f"Händelse: {event.get('namn') or 'okänd'} · Plats: "
             f"{place.get('namn') or row.get('plats_ra') or 'okänd'}")
    current_time = _time_label(row)
    st.caption(f"Aktuell tid: {current_time} · "
               f"Osäkerhet: {row.get('osakerhet') or 'ej angiven'}")
    if row.get("tid_harledd") and (h := row.get("harledning")) is not None:
        st.caption(markdown_text(
            f"Tiden är härledd ({h.riktning} {h.ankare_namn}, {h.narhet}; händelsen "
            f"{h.ankare_fran}–{h.ankare_till}) — källan anger inget klockslag."))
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
        _decide(session, review.set_status, oid, GODKAND)
    if reject.button("Avvisa", key=f"reject_{oid}"):
        _decide(session, review.set_status, oid, AVVISAD)

    with st.expander("Rätta tid, händelse eller plats"):
        events = {h.id: h.namn for h in cfg.handelser}
        locations = {p["id"]: p["namn"] for p in places}
        # Behåll även en befintlig koppling om referenslistan ändrats.
        if event.get("id"):
            events.setdefault(event["id"], event["namn"])
        if place.get("id"):
            locations.setdefault(place["id"], place["namn"])
        event_ids, place_ids = [None, *events], [None, *locations]
        # Tidstypen styr vilka fält som visas och ligger därför utanför formuläret
        # (en radio i ett formulär ritar inte om förrän formuläret skickas).
        current_type = row.get("tid_typ") or ("klockslag" if row.get("tid_fran") else "saknas")
        tid_typ = st.radio("Tidstyp", TIDSTYPER, index=TIDSTYPER.index(current_type)
                           if current_type in TIDSTYPER else 2, key=f"tidstyp_{oid}",
                           format_func=TIDSTYP_ETIKETT.get, horizontal=True)
        relation_now = row.get("relation") or {}
        with st.form(f"correct_{oid}"):
            start = end = ""
            direction, closeness, anchor = RIKTNINGAR[1], NARHETER[0], None
            if tid_typ == "klockslag":
                start = st.text_input("Tid från (HH:MM)", value=row.get("tid_fran") or "")
                end = st.text_input("Tid till (HH:MM)", value=row.get("tid_till") or "")
            elif tid_typ == "relativ":
                direction = st.selectbox(
                    "Riktning", RIKTNINGAR, index=RIKTNINGAR.index(relation_now["riktning"])
                    if relation_now.get("riktning") in RIKTNINGAR else 1)
                closeness = st.selectbox(
                    "Närhet", NARHETER, index=NARHETER.index(relation_now["narhet"])
                    if relation_now.get("narhet") in NARHETER else 0)
                anchor_ids = [None, *events]
                anchor = st.selectbox(
                    "Ankarhändelse", anchor_ids, format_func=lambda i: events.get(i, "Inget ankare"),
                    index=anchor_ids.index(relation_now.get("ankare"))
                    if relation_now.get("ankare") in anchor_ids else 0)
            hid = st.selectbox("Händelse", event_ids, index=event_ids.index(event.get("id")),
                               format_func=lambda i: events.get(i, "Ingen händelse"))
            pid = st.selectbox("Plats", place_ids, index=place_ids.index(place.get("id")),
                               format_func=lambda i: locations.get(i, "Ingen plats"))
            save = st.form_submit_button("Rätta")
        if (original := row.get("original")) is not None:
            st.caption(markdown_text(f"rättad från: {_original_label(original, events)} (LLM)"))
        if save:
            klock = tid_typ == "klockslag"
            _decide(session, review.correct_observation, oid, tid_typ=tid_typ,
                    tid_fran=(start.strip() or None) if klock else None,
                    tid_till=(end.strip() or None) if klock else None,
                    relation={"riktning": direction, "narhet": closeness, "ankare": anchor}
                    if tid_typ == "relativ" else None,
                    handelse_id=hid, kartplats_id=pid)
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
            for status, label in ((GODKAND, "Godkänn KAN_VARA"), (AVVISAD, "Avvisa KAN_VARA")):
                if st.button(label, key=f"kv_{person['id']}_{link['id']}_{status}"):
                    _decide(session, review.set_link_status, "KAN_VARA", person["id"], link["id"], status)
        if people:
            with st.form(f"manual_{oid}_{person['id']}"):
                key_person = st.selectbox("Koppla till nyckelperson", list(people), format_func=lambda i: people[i])
                add = st.form_submit_button("Lägg till KAN_VARA")
            if add:
                _decide(session, review.add_kan_vara, person["id"], key_person)


TIDSTYPER = ("klockslag", "relativ", "saknas")
TIDSTYP_ETIKETT = {"klockslag": "Klockslag", "relativ": "Relativ (före/efter en händelse)",
                   "saknas": "Tid saknas"}


def _original_label(original: dict, events: dict[str, str]) -> str:
    """Den ursprungliga (LLM-lästa) tidsuppgiften som kort text.

    Ankaret visas med händelsens namn; ett okänt id visas som det är.
    """
    typ = original.get("tid_typ")
    if typ == "relativ" or original.get("relation_riktning"):
        ankare = original.get("relation_ankare")
        delar = [original.get("relation_narhet"), original.get("relation_riktning"),
                 events.get(ankare, ankare) if ankare else None]
        return "relativ: " + " ".join(d for d in delar if d)
    if original.get("tid_fran"):
        till = original.get("tid_till")
        return f"{original['tid_fran']}–{till}" if till else original["tid_fran"]
    return "tid saknas"


def _time_label(row: dict) -> str:
    """Visa effektivt tidsintervall, även efter en rättning; härledd tid märks."""
    label: str = time_text(row)
    return label


STATUS_ETIKETT = {GODKAND: "✓ samma person (godkänd)", AVVISAD: "✗ inte samma person (avvisad)",
                  "obeslutad": "○ inget beslut"}
BLOCKED_KEY = "mordnatten_identity_blocked"


def _approve_identity(session, service, anchor: str, ids: list[str], evidence: dict,
                      label) -> None:
    """Godkänn en eller flera kopplingar i ett klick.

    Förhandsvisningen körs fortfarande — den är spärren mot avvisningar via
    mellanled och mot att underlaget ändrats — men som ett internt steg. Blockerade
    poster hoppas över och skälet visas efter sparandet.
    """
    def plan_for(member_ids):
        return service.preview_identity_group(
            session, anchor_id=anchor, member_ids=member_ids,
            evidence={k: v for k, v in evidence.items() if k in member_ids})

    try:
        first = plan_for(ids)
        ok = [i for i in ids if i not in first["blocked"]]
        plan = plan_for(ok) if ok and len(ok) != len(ids) else first
    except ValueError as exc:
        st.error(f"Kan inte godkänna: {exc}")
        return
    except Exception as exc:  # noqa: BLE001 — frånkopplad graf
        LOG.error("Identitetsförhandsvisning misslyckades: feltyp=%s", type(exc).__name__)
        st.error(OFFLINE)
        return
    blocked = [f"{label(wid)} · {reason}" for wid, reason in first["blocked"].items()]
    LOG.debug("Identitetsgodkännande %s: valda=%s godkänns=%s blockerade=%d",
              anchor, ids, ok, len(ids) - len(ok))
    if not ok:
        for text in blocked:
            st.warning(text)
        return
    if not (plan["add"] or plan["approve"]):
        st.info("Kopplingen är redan godkänd.")
        return
    st.session_state[BLOCKED_KEY] = blocked
    _decide(session, service.apply_identity_group, anchor_id=anchor, member_ids=ok,
            evidence={k: v for k, v in evidence.items() if k in ok}, expected=plan["token"])


def _identity_decision(session, group: dict, rows_by_id: dict[str, dict], service,
                       others: list[dict] | None = None) -> None:
    """Granska en namngrupp post för post mot en referenspost.

    Varje post har egna knappar (samma person / inte samma person) och en status
    mot referensposten. Poster med liknande namn (``group["similar"]``, t.ex.
    "Engström" till "Stig Engström") ingår, och andra namngivna poster kan läggas
    till via sökning — annars blev samma person två poster.
    """
    members = {row["id"]: row for row in group["members"]}
    similar = {row["id"]: row for row in group.get("similar", []) if row["id"] not in members}
    rest = {row["id"]: row for row in sorted(others or [], key=lambda w: (w["namn"], w["id"]))
            if row["id"] not in members and row["id"] not in similar}
    st.caption(f"{len(members)} vittnesposter · {len(similar)} med liknande namn · "
               f"{len(group['approved_pairs'])} godkända · "
               f"{len(group['rejected_pairs'])} avvisade kopplingar · "
               f"{group.get('pending', 0)} beslut kvar")
    if group["conflict"]:
        st.warning("Gruppen innehåller motstridiga identitetsbeslut.")
    for text in st.session_state.pop(BLOCKED_KEY, []):
        st.warning(f"Inte godkänd: {text}")
    if len(members) + len(similar) < 2:
        return
    group_key = group["name_key"]
    every = {**members, **similar, **rest}

    def label(witness_id: str) -> str:
        member = every[witness_id]
        mark = " · liknande namn" if witness_id in similar else (
            " · annat namn" if witness_id in rest else "")
        return f"{member['namn']} · {member.get('stem') or witness_id}{mark}"

    fel = {w["id"] for w in vittnen_ui.avvikande(list(every.values()), rows_by_id)}
    # En post som verkar ha fel vittne är en dålig referens; välj hellre en annan.
    forst = next((i for i, wid in enumerate(members) if wid not in fel), 0)
    anchor = st.selectbox("Referenspost", list(members), index=forst, format_func=label,
                          key=f"identity_anchor_{group_key}",
                          help="Posten de andra jämförs med. Ett godkännande kopplar posten "
                               "till referenspostens identitet.")
    suggested = [wid for wid in [*members, *similar] if wid != anchor]
    extra = st.multiselect("Lägg till annan vittnespost", list(rest), format_func=label,
                           key=f"identity_extra_{group_key}_{anchor}",
                           help="Skriv för att söka bland alla andra namngivna vittnesposter, "
                                "t.ex. en OCR-felstavning av namnet.")
    if similar:
        LOG.debug("Identitetsgrupp %s: liknande namn %s", group_key,
                  sorted({row["namn"] for row in similar.values()}))
    status = {wid: service.decision_status(group, anchor, wid) for wid in [*suggested, *extra]}
    undecided = [wid for wid in suggested if status[wid] == "obeslutad"]
    klara = [wid for wid in undecided if wid not in fel] if anchor not in fel else []
    if len(klara) != len(undecided):
        LOG.debug("Identitetsgrupp %s: %d poster tas inte med i samlat godkännande (titeln avviker)",
                  group_key, len(undecided) - len(klara))
    evidence: dict[str, dict] = {}
    for wid in [anchor, *suggested, *extra]:
        head = f"Jämför med: {label(wid)}" if wid == anchor else (
            f"Vittne nu: {label(wid)} — {STATUS_ETIKETT[status[wid]]}")
        with st.expander(("⚠ " if wid in fel else "") + head,
                         expanded=wid == anchor or status[wid] == "obeslutad"):
            ids = [oid for oid in every[wid]["observation_ids"] if oid in rows_by_id
                   and rows_by_id[oid].get("status") in AKTIVA_STATUS]
            if not ids:
                st.caption("Ingen aktiv källobservation för den här posten.")
                continue
            oid = st.selectbox("Källobservation", ids, key=f"identity_source_{group_key}_{wid}")
            row = rows_by_id[oid]
            vittnen_ui.render_lage(every[wid], row, referens=every[anchor]["namn"],
                                   ar_referens=wid == anchor,
                                   beslutad=wid != anchor and status[wid] != "obeslutad")
            _source(row, every[wid].get("namn") or "")
            vittnen_ui.render_rattningar(session, every[wid], row, rows_by_id, _decide,
                                         nyckel=f"{group_key}_{wid}")
            if wid == anchor:
                continue
            if st.checkbox("Källan hänvisar uttryckligen till referensposten",
                           key=f"identity_evidence_{group_key}_{anchor}_{oid}"):
                evidence[wid] = {"stem": row["stem"], "sida": row["sida"], "observation_id": oid}
            yes, no = st.columns(2)
            if yes.button("Samma person", key=f"identity_ok_{anchor}_{wid}",
                          type="secondary" if {wid, anchor} & fel else "primary",
                          disabled=status[wid] == GODKAND):
                _approve_identity(session, service, anchor, [wid], evidence, label)
            if no.button("Inte samma person", key=f"identity_no_{anchor}_{wid}",
                         disabled=status[wid] == AVVISAD):
                _decide(session, service.reject_identity_pair, anchor, wid)
    if len(klara) > 1 and st.button(
            f"Samma person: alla {len(klara)} obeslutade",
            key=f"identity_all_{group_key}_{anchor}",
            help="Godkänner varje obeslutad post med samma eller liknande namn mot "
                 "referensposten. Poster som verkar ha fel vittne tas inte med, och poster "
                 "som en tidigare avvisning spärrar hoppas över."):
        _approve_identity(session, service, anchor, klara, evidence, label)


def _render_identities(session, rows: list[dict]) -> None:
    """Rita en identitetsgrupp i taget; grupper med beslut kvar först."""
    from ontologi import identity_review

    st.subheader("Identiteter")
    st.caption("Samma vittne kan finnas i flera dokument. Här avgör du om poster med samma eller "
               "liknande namn är samma person, och rättar namn och vittnen som blivit fel.")
    vittnen_ui.render_hjalp()
    rows_by_id = {row["id"]: row for row in rows}
    witnesses = identity_review.load_witnesses(session)
    plan = identity_review.plan_groups(witnesses)
    named = [w for group in plan for w in group["members"] if w.get("observation_ids")]
    named = list({w["id"]: w for w in named}.values())
    vittnen_ui.render_enskild(session, named, rows_by_id, _decide, _source)
    # Även en ensam post visas när ett liknande namn finns ("Engström" → "Stig Engström").
    groups = {group["name_key"]: group for group in plan
              if len(group["members"]) > 1 or group.get("similar")}
    pending = sum(1 for g in groups.values() if g.get("pending"))
    LOG.debug("Identitetsgrupper: %d (varav %d med liknande namn, %d med beslut kvar)",
              len(groups), sum(1 for g in groups.values() if g.get("similar")), pending)
    if not groups:
        st.info("Inga identitetsgrupper att granska.")
        return
    only_open = st.toggle(f"Bara grupper med beslut kvar ({pending} av {len(groups)})",
                          value=True, key="identity_only_open")
    keys = sorted(groups, key=lambda k: (not groups[k].get("pending"), k))
    if only_open:
        keys = [k for k in keys if groups[k].get("pending")]
    if not keys:
        st.success("Alla identitetsgrupper har beslut.")
        return

    def group_label(key: str) -> str:
        group = groups[key]
        left = group.get("pending", 0)
        text = (f"⚠ {left} beslut kvar · " if left else "✓ ") + \
            f"{group['members'][0]['namn']} ({len(group['members'])})"
        if group.get("similar"):
            names = sorted({w["namn"] for w in group["similar"]})
            text += " · liknande: " + ", ".join(names)
        return text

    name = st.selectbox("Identitetsgrupp", keys, index=None, format_func=group_label)
    if name is not None:
        _identity_decision(session, groups[name], rows_by_id, identity_review, others=named)


def _spegla_vy() -> None:
    """``on_change``: spegla vyvalet så det överlever en körning där kontrollen saknas."""
    if st.session_state.get("mordnatten_vy"):
        st.session_state["mordnatten_vy_sparad"] = st.session_state["mordnatten_vy"]


def _vyval() -> str:
    """Rita vyvalet; en avmarkerad kontroll ger den första vyn.

    Startvärdet sätts via session state i stället för ``default`` — båda samtidigt
    ger Streamlits varning om dubbla startvärden.
    """
    if "mordnatten_vy" not in st.session_state:
        linked = st.query_params.get("vy")  # Flöden länkar direkt till granskningen
        st.session_state["mordnatten_vy"] = (
            linked if linked in VYER else st.session_state.get("mordnatten_vy_sparad", VYER[0]))
    mode = st.segmented_control("Vy", VYER, key="mordnatten_vy", on_change=_spegla_vy,
                                label_visibility="collapsed") or VYER[0]
    LOG.debug("Vald vy: %s", mode)
    return mode


def _open_observation(oid: str) -> None:
    """Visa observationen under tidslinjen, där händelse och tid kan rättas."""
    st.session_state["mordnatten_vy"] = st.session_state["mordnatten_vy_sparad"] = OVERSIKT
    st.session_state["mordnatten_selected"] = oid


def _render_contradictions(visible: list[dict], all_rows: dict[str, dict], cfg,
                           people: dict[str, str], selected_people: list[str]) -> None:
    """Uppgifter om samma sak som säger emot varandra, samlade per händelse."""
    groups = contradiction_groups(queries.find_contradictions(visible, cfg), all_rows)
    st.caption("Här samlas uppgifter om samma händelse som anger olika klockslag, och vittnen "
               "som lämnat olika uppgifter vid olika tillfällen. Kopplingen till händelsen är "
               "gjord av en LLM. Hör en uppgift inte hit, välj **Rätta**.")
    if not groups:
        st.info("Inga motsägelser hittades i urvalet.")
    for number, group in enumerate(groups):
        with st.container(border=True):
            st.subheader(group["rubrik"])
            if group["skal"]:
                st.caption(group["skal"])
            for row in group["rader"]:
                key = f"{group['slag']}_{row['id']}_{number}"
                c_time, c_text, c_source, c_fix = st.columns([1.2, 6, 1.3, 1],
                                                             vertical_alignment="center")
                c_time.markdown(f"**{_time_label(row)}**")
                with c_text:
                    # Arkivtext: ren text, så att Markdown och $ i OCR:en aldrig tolkas.
                    st.text(" ".join((row.get("utdrag") or "").split()))
                    st.caption(markdown_text(f"{witness_text(row)} · Nr {row.get('nr') or row['stem']}, "
                                             f"sida {row['sida']} · {etikett(row['status'])}"))
                show = c_source.toggle("Visa källan", key=f"mots_kalla_{key}")
                c_fix.button("Rätta", key=f"mots_ratta_{key}", on_click=_open_observation,
                             args=(row["id"],), width="stretch")
                if show:
                    _source(row)
    spreads = {pid: queries.spridning(visible, pid) for pid in selected_people or list(people)}
    if any(any(values.values()) for values in spreads.values()):
        st.subheader("Så beskrivs nyckelpersonerna")
    for pid, spread in spreads.items():
        if any(spread.values()):
            st.markdown(f"**{people[pid]}**")
            for kind, values in spread.items():
                for value in values:
                    row = all_rows[value["observation_id"]]
                    st.text(f"{kind}: {value['varde_text']} "
                            f"(Nr {row.get('nr') or row['stem']}, sida {row['sida']})")


def _render(session, rows: list[dict], places: list[dict], cfg, mode: str) -> None:
    """Rita den valda vyn över observationer och granskning."""
    if mode == "Identiteter":
        _render_identities(session, rows)
        return
    if mode == "Granskning":
        from ontologi.review_flow_ui import render_review

        all_rows = {row["id"]: row for row in rows}
        render_review(session, rows, places, cfg, render_source=_source,
                      render_details=lambda row: _details(session, row, all_rows, cfg, places),
                      decide=lambda op, *args, **kw: _decide(session, op, *args, **kw))
        return
    all_rows = {r["id"]: r for r in rows}
    active = [r for r in rows if r.get("status") in AKTIVA_STATUS]
    from ontologi.identity_review import load_witnesses

    witnesses = load_witnesses(session) or _witnesses(rows)
    groups = witness_groups(witnesses)
    active_ids = {r["id"] for r in active}
    groups = [g for g in groups if active_ids.intersection(g["observation_ids"])]
    events = {h.id: h.namn for h in cfg.handelser}
    people = {p.id: p.namn for p in cfg.nyckelpersoner}
    with st.sidebar:
        st.subheader("Filter")
        reviewed = st.checkbox("Bara granskade")
        selected_events = st.multiselect("Händelse", list(events), format_func=lambda i: events[i], placeholder="Alla")
        selected_people = st.multiselect("Nyckelperson", list(people), format_func=lambda i: people[i], placeholder="Alla")
        selected_witnesses = st.multiselect("Vittne", [g["label"] for g in groups], placeholder="Alla")
        show_stale = st.checkbox("Visa inaktuella")
    witness_ids = {i for g in groups if g["label"] in selected_witnesses for i in g["observation_ids"]}
    visible = [r for r in active
               if (not reviewed or r["status"] in MANSKLIGT_GODKANDA)
               and (not selected_events or (r.get("handelse") or {}).get("id") in selected_events)
               and (not selected_witnesses or r["id"] in witness_ids)
               and (not selected_people or any(
                   k["id"] in selected_people and k.get("status") != AVVISAD
                   for p in r.get("observerade", []) for k in p.get("kan_vara", [])))]
    LOG.debug("Urval: hämtade=%d aktiva=%d visade=%d granskade=%s händelser=%s nyckelpersoner=%s vittnesgrupper=%d",
              len(rows), len(active), len(visible), reviewed, selected_events, selected_people,
              len(selected_witnesses))
    if mode == MOTSAGELSER:
        _render_contradictions(visible, all_rows, cfg, people, selected_people)
        return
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
            selected_row["tid_eff_fran"],
            selected_row.get("tid_eff_till") or selected_row["tid_eff_fran"])
    window = st.session_state.get("mordnatten_time_window")
    st.subheader("Karta")
    st.caption("Filtren delas. Tidslinjeklick avgränsar kartan till observationens tidsfönster; "
               "utan tidsurval har kartan en egen animation.")
    map_rows = time_window_rows(visible, *window) if window else visible
    if window:
        st.caption(f"Kartans tidsfönster: {window[0]}–{window[1]}")
    data = geojson_features(map_rows)
    if data["features"]:
        m = folium.Map(location=[59.337, 18.063], zoom_start=15, scrollWheelZoom=False)
        TimestampedGeoJson(data, period="PT1M", duration="PT1M", auto_play=False,
                           date_options="HH:mm").add_to(m)
        st_folium(m, key=f"mordnatten_map_{window}", height=480, use_container_width=True,
                  returned_objects=[])
    else:
        st.info("Inga tidsatta observationer med koordinater i urvalet.")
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

    if show_stale:
        st.subheader("Källtexten har ändrats")
        stale = [r for r in rows if r.get("status") == INAKTUELL]
        if not stale:
            st.info("Inga inaktuella observationer.")
        for row in stale:
            _source(row)
            if st.button("Avvisa", key=f"stale_{row['id']}"):
                _decide(session, review.set_status, row["id"], AVVISAD, tillat_inaktuell=True)


def main() -> None:
    """Anslut bara till Neo4j i sidkörningen och stäng sessionen vid varje rerun."""
    st.set_page_config(page_title="Palmemordsarkivet — Mordnatten", layout="wide")
    casebook_ui.render_page_header("Mordnatten", "Händelser med belägg och observationer kring mordnatten")
    casebook_ui.render_pdf_opener(ROOT)
    if notice := st.session_state.pop("mordnatten_notice", None):
        st.toast(notice)
    mode = _vyval()
    if mode == "Händelser":
        # Händelsefilen är sanningen; vyn fungerar även när grafen är nere och läser
        # själv konfigurationen (efter filens hash).
        handelser_ui.render_handelser(root=handelser_ui.ROOT, text_dir=handelser_ui.TEXT_DIR,
                                      graf=handelser_ui.graf_session)
        return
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
                # Härledda tider räknas vid varje läsning ur aktuella händelsefönster.
                rows = queries.with_effective_times(
                    queries.fetch_observations(session, med_inaktuella=True), cfg)
                places = session.run("MATCH (p:Kartplats) RETURN p.id AS id, p.namn AS namn ORDER BY namn").data()
            except Exception as exc:  # noqa: BLE001 — läsfel får inte tömma hela sidan
                LOG.warning("Kunde inte läsa mordnatten: feltyp=%s", type(exc).__name__)
                st.error(OFFLINE)
                return
            _render(session, rows, places, cfg, mode)
    except Exception as exc:  # noqa: BLE001 — frånkopplad Neo4j eller saknad drivrutin
        LOG.error("Mordnatten kunde inte visas: feltyp=%s", type(exc).__name__)
        st.error(OFFLINE)
    finally:
        if driver is not None:
            driver.close()


main()
