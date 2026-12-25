"""Mordnatten → Identiteter: rätta ett felläst namn eller byt till rätt vittne."""
from __future__ import annotations

import re
from collections.abc import Callable

import streamlit as st

from ontologi import titelnamn, vittnen
from ontologi.source_view import markdown_text
from ontologi.status import AKTIVA

Decide = Callable[..., None]
ALLA, EN = "Alla från posten", "Bara den som visas"


def _aktiva(witness: dict, rows_by_id: dict[str, dict]) -> list[dict]:
    return [rows_by_id[i] for i in witness.get("observation_ids", [])
            if i in rows_by_id and rows_by_id[i].get("status") in AKTIVA]


def avvikande(witnesses: list[dict], rows_by_id: dict[str, dict]) -> list[dict]:
    """Vittnesposter vars dokumenttitel nämner någon annan än vittnet."""
    return [w for w in witnesses if (rader := _aktiva(w, rows_by_id))
            and titelnamn.avviker_fran_titeln(w.get("namn"), rader[0].get("titel"))]


def _forslag(person: str | None, titel: str) -> str:
    """Titelns namn att fylla i, men inte när filnamnet har brutit det ("Alms_ter")."""
    if not person or re.search(re.escape(person) + r"[ _]\w{1,3}$", titel):
        return ""
    return person


def render_varning(witness: dict, row: dict) -> None:
    """Visas före källan: rättat namn, och om titeln nämner någon annan än vittnet."""
    namn, titel = witness.get("namn") or "", row.get("titel") or ""
    if original := (row.get("vittne") or {}).get("namn_original"):
        st.caption(markdown_text(f"Namnet är rättat. På sidan lästes: {original}"))
    if titelnamn.avviker_fran_titeln(namn, titel):
        st.warning(markdown_text(
            f"Dokumentet handlar enligt titeln om {titelnamn.titelperson(titel)}, inte {namn}. Iakttagelserna kan ha "
            f"hamnat på fel person. Läs källan och välj i så fall Byt vittne, inte Samma person."))


def render_rattningar(session, witness: dict, row: dict, rows_by_id: dict[str, dict],
                      decide: Decide, *, nyckel: str) -> None:
    """**Rätta namn** och **Byt vittne** för en post med ``row`` som visad källa."""
    namn = witness.get("namn") or ""
    titel = row.get("titel") or ""
    person = titelnamn.titelperson(titel)
    avviker = titelnamn.avviker_fran_titeln(namn, titel)
    vanster, hoger = st.columns(2)
    with vanster.popover("Rätta namn", width="stretch"):
        st.caption("Samma person, men namnet är felläst. Det lästa namnet sparas.")
        with st.form(f"namn_{nyckel}", border=False):
            nytt = st.text_input("Rätt namn", value=namn, key=f"namn_text_{nyckel}")
            spara = st.form_submit_button("Spara namnet", key=f"namn_spara_{nyckel}")
        if spara:
            decide(session, vittnen.rename_witness, witness["id"], nytt)
    with hoger.popover("Byt vittne", width="stretch"):
        st.caption("Iakttagelsen gjordes av någon annan än den som står här.")
        ids = [r["id"] for r in _aktiva(witness, rows_by_id)]
        with st.form(f"byt_{nyckel}", border=False):
            vem = st.text_input("Vem gjorde iakttagelsen?", key=f"byt_text_{nyckel}",
                                value=_forslag(person, titel) if avviker else "")
            okand = st.checkbox("Okänt eller maskerat vittne", key=f"byt_okand_{nyckel}")
            omfang = st.radio("Vilka iakttagelser?", [ALLA, EN], key=f"byt_omfang_{nyckel}",
                              format_func=lambda v: f"{v} ({len(ids)})" if v == ALLA else v)
            byt = st.form_submit_button("Byt vittne", key=f"byt_spara_{nyckel}")
        if byt:
            decide(session, vittnen.change_witness, ids if omfang == ALLA else [row["id"]],
                   namn=None if okand else vem)


def render_enskild(session, witnesses: list[dict], rows_by_id: dict[str, dict],
                   decide: Decide, render_source: Callable[..., None]) -> None:
    """Rätta vilken vittnespost som helst; de som avviker från titeln står först."""
    poster = {w["id"]: w for w in witnesses if _aktiva(w, rows_by_id)}
    fel = {w["id"] for w in avvikande(list(poster.values()), rows_by_id)}
    rubrik = "Rätta namn eller vittne"
    if fel:
        rubrik += f" · {len(fel)} poster kan ha fel vittne"
    with st.expander(rubrik):
        if fel:
            st.caption("⚠ betyder att dokumentets titel nämner någon annan än vittnet.")
        ordning = sorted(poster, key=lambda i: (i not in fel, poster[i]["namn"].casefold(), i))
        wid = st.selectbox(
            "Vittnespost", ordning, index=None, key="vittnen_post",
            placeholder="Välj eller skriv ett namn",
            format_func=lambda i: ("⚠ " if i in fel else "") +
            f"{poster[i]['namn']} · {poster[i].get('stem') or i}")
        if wid is not None:
            rader = {r["id"]: r for r in _aktiva(poster[wid], rows_by_id)}
            oid = st.selectbox("Iakttagelse", list(rader), key=f"vittnen_obs_{wid}",
                               format_func=lambda i: f"sida {rader[i]['sida']}: "
                               f"{(rader[i].get('utdrag') or '')[:80]}")
            render_varning(poster[wid], rader[oid])
            render_source(rader[oid], poster[wid].get("namn") or "")
            render_rattningar(session, poster[wid], rader[oid], rows_by_id, decide,
                              nyckel=f"enskild_{wid}")
    andrade = vittnen.changed_observations(session)
    if not andrade:
        return
    with st.expander(f"Bytta vittnen ({len(andrade)})"):
        grupper: dict[tuple, list[dict]] = {}
        for r in andrade:
            grupper.setdefault((r["stem"], r["fran"], r["till"]), []).append(r)
        for n, ((stem, fran, till), rader_) in enumerate(grupper.items()):
            text, knapp = st.columns([5, 1])
            text.markdown(markdown_text(
                f"{fran or 'okänt vittne'} → {till or 'okänt vittne'} · {len(rader_)} iakttagelser · {stem}"))
            if knapp.button("Ångra", key=f"byt_angra_{n}_{rader_[0]['id']}"):
                decide(session, vittnen.restore_witness, [r["id"] for r in rader_])
