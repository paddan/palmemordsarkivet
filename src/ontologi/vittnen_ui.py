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


def _avviker(witness: dict, row: dict) -> bool:
    """Titeln nämner någon annan och vittnet är inte bytt, rättat eller bekräftat."""
    return (not (row.get("vittne") or {}).get("avgjort")
            and titelnamn.avviker_fran_titeln(witness.get("namn"), row.get("titel")))


def avvikande(witnesses: list[dict], rows_by_id: dict[str, dict]) -> list[dict]:
    """Vittnesposter vars titel nämner någon annan, tills en människa har avgjort vittnet."""
    return [w for w in witnesses
            if any(_avviker(w, row) for row in _aktiva(w, rows_by_id))]


def _forslag(person: str | None, titel: str) -> str:
    """Titelns namn att fylla i, men inte när filnamnet har brutit det ("Alms_ter")."""
    if not person or re.search(re.escape(person) + r"[ _]\w{1,3}$", titel):
        return ""
    return person


def render_hjalp() -> None:
    """Vad valen betyder; visas en gång överst i Identiteter."""
    st.markdown(
        "**Vittnet är den som berättar**, inte den som nämns i berättelsen.\n"
        "- **Rätta namn**: rätt person, men namnet är felläst.\n"
        "- **Byt vittne**: det är någon annan som berättar.\n"
        "- **Vittnet stämmer**: rätt person berättar, fast titeln nämner någon annan.\n"
        "- **Samma person**: vittnet är samma person som i posten du jämför med.\n"
        "- **Inte samma person**: de är två olika personer.")


def render_lage(witness: dict, row: dict, *, referens: str | None = None,
                ar_referens: bool = False, beslutad: bool = False) -> None:
    """Visas före källan: varför posten visas, vem som är vittne nu och vad som ska avgöras.

    ``referens`` är namnet på posten den jämförs med; ``None`` utanför en grupp.
    """
    namn, titel = witness.get("namn") or "", row.get("titel") or ""
    nu = markdown_text(namn)
    if original := (row.get("vittne") or {}).get("namn_original"):
        st.caption(markdown_text(f"Namnet är rättat. På sidan lästes: {original}"))
    if (row.get("vittne") or {}).get("bekraftat"):
        st.caption("Du har bekräftat att vittnet stämmer.")
    if _avviker(witness, row):
        person = markdown_text(titelnamn.titelperson(titel) or "")
        text = (f"**Troligen fel vittne.** Vittne nu är {nu}, men enligt titeln gäller dokumentet "
                f"{person}. Läs källan. Är det {person} som berättar, välj **Byt vittne**")
        text += ", inte Samma person." if referens or ar_referens else "."
        st.warning(f"{text} Är det {nu} som berättar, välj **Vittnet stämmer**.")
    elif ar_referens:
        st.caption("Referensposten, som de andra jämförs med. Här finns inget att rätta om "
                   "namnet stämmer. Ta ställning till posterna nedanför.")
    elif beslutad:
        st.caption(f"Vittne nu: {nu}. Posten har ett beslut, så du behöver inte göra något mer.")
    elif referens:
        lika = "har samma namn som" if namn.casefold() == referens.casefold() else "kan höra ihop med"
        st.info(f"Vittne nu: **{nu}**. Posten visas för att den {lika} posten du jämför med. "
                "Är det samma person som berättar i båda?")
    else:
        st.caption(f"Vittne nu: {nu}.")


def render_rattningar(session, witness: dict, row: dict, rows_by_id: dict[str, dict],
                      decide: Decide, *, nyckel: str) -> None:
    """**Rätta namn**, **Byt vittne** och **Vittnet stämmer** för en post med ``row`` som visad källa."""
    namn = witness.get("namn") or ""
    titel = row.get("titel") or ""
    person = titelnamn.titelperson(titel)
    avviker = _avviker(witness, row)
    vittne = row.get("vittne") or {}
    bekraftat, fraga = bool(vittne.get("bekraftat")), avviker or bool(vittne.get("osakert"))
    vanster, hoger, *rest = st.columns(3 if bekraftat or fraga else 2)
    with vanster.popover("Rätta namn", width="stretch"):
        st.caption("Samma person, men namnet är felläst. Det lästa namnet sparas.")
        with st.form(f"namn_{nyckel}", border=False):
            nytt = st.text_input("Rätt namn", value=namn, key=f"namn_text_{nyckel}")
            spara = st.form_submit_button("Spara namnet", key=f"namn_spara_{nyckel}")
        if spara:
            decide(session, vittnen.rename_witness, witness["id"], nytt)
    with hoger.popover("Byt vittne", width="stretch", type="primary" if avviker else "secondary"):
        st.markdown(f"Nuvarande vittne: **{markdown_text(namn)}**")
        st.caption("Byt om någon annan gjorde iakttagelsen. Bytet sparas först med knappen nedan.")
        forslag = _forslag(person, titel) if avviker else ""
        ids = [r["id"] for r in _aktiva(witness, rows_by_id)]
        with st.form(f"byt_{nyckel}", border=False):
            vem = st.text_input("Vem gjorde iakttagelsen?"
                                + (" (förslag från titeln, inte sparat)" if forslag else ""),
                                key=f"byt_text_{nyckel}", value=forslag)
            okand = st.checkbox("Okänt eller maskerat vittne", key=f"byt_okand_{nyckel}")
            omfang = st.radio("Vilka iakttagelser?", [ALLA, EN], key=f"byt_omfang_{nyckel}",
                              format_func=lambda v: f"{v} ({len(ids)})" if v == ALLA else v)
            byt = st.form_submit_button("Byt vittne", key=f"byt_spara_{nyckel}")
        if byt:
            decide(session, vittnen.change_witness, ids if omfang == ALLA else [row["id"]],
                   namn=None if okand else vem)
    if bekraftat:
        if rest[0].button("Ångra Vittnet stämmer", key=f"stammer_angra_{nyckel}", width="stretch"):
            decide(session, vittnen.unconfirm_witness, witness["id"])
    elif fraga and rest[0].button(
            "Vittnet stämmer", key=f"stammer_{nyckel}", width="stretch",
            help=f"Tar bort varningen för alla iakttagelser från posten ({len(ids)}). "
                 "Iakttagelserna godkänns inte, och beslutet går att ångra."):
        decide(session, vittnen.confirm_witness, witness["id"])


def render_enskild(session, witnesses: list[dict], rows_by_id: dict[str, dict],
                   decide: Decide, render_source: Callable[..., None]) -> None:
    """Rätta vilken vittnespost som helst; de som avviker från titeln står först."""
    poster = {w["id"]: w for w in witnesses if _aktiva(w, rows_by_id)}
    fel = {w["id"] for w in avvikande(list(poster.values()), rows_by_id)}
    rubrik = "Rätta namn eller vittne"
    if fel:
        rubrik += f" · {len(fel)} poster kan ha fel vittne"
    # Webbläsaren skickar etiketten, som ändras när ⚠ försvinner eller namnet rättas. Sätt om
    # valet så att den får den nya; annars nollas valet och nästa klick går förlorat.
    vald = st.session_state.get("vittnen_post")
    st.session_state["vittnen_post"] = vald if vald in poster else None
    with st.expander(rubrik, expanded=vald in poster):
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
            render_lage(poster[wid], rader[oid])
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
