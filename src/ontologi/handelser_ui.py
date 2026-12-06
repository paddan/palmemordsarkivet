"""Vyn Händelser på Mordnatten-sidan: rätta ankarhändelser och deras källbelägg.

Händelsefilen (``data/ontologi/ankarhandelser.json``) är sanningen; grafen
uppdateras efter varje sparande men får vara nere. Beläggens källtext visas
direkt i vyn, utan klick, med den gemensamma källtextkomponenten.
"""

from __future__ import annotations

import dataclasses
import sqlite3
from collections.abc import Callable, Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

import streamlit as st

import db
import dokumentmeta
import errors_log
import web_log
from graph import viz
from ontologi import config, load_graph
from ontologi.config import ROOT, Ankarhandelse
from ontologi.handelser_store import (
    HandelserKonflikt,
    check_belagg,
    file_hash,
    make_belagg,
    new_event_id,
    remove_event,
    save_handelser,
)
from ontologi.sidtext import TEXT_DIR
from ontologi.source_view import markdown_text, render_source

if TYPE_CHECKING:
    from neo4j import Session

LOG = web_log.get_logger("mordnatten")

GRAF_EJ_UPPDATERAD = ("Sparat i händelsefilen, men grafen kunde inte uppdateras — "
                      "den uppdateras vid nästa inläsning.")
_MEDDELANDEN = "handelser_meddelanden"
_NY_VAL = "handelse_val_ny"
_BELAGG_REV = "belagg_rev"
_NY_REV = "ny_handelse_rev"
_FP_BEKRAFTAT = "handelser_fp_bekraftat"

__all__ = ["ROOT", "TEXT_DIR", "graf_session", "render_handelser", "sok_belagg"]


@contextmanager
def graf_session() -> Iterator[Session | None]:
    """Neo4j-session, eller ``None`` när lösenord saknas eller anslutningen felar."""
    password = viz.resolve_password()
    if not password:
        LOG.debug("Grafen öppnas inte: lösenord saknas")
        yield None
        return
    try:
        driver = viz.connect(password)
    except Exception as exc:  # noqa: BLE001 — frånkopplad Neo4j eller saknad drivrutin
        LOG.warning("Grafen kunde inte anslutas: feltyp=%s", type(exc).__name__)
        yield None
        return
    try:
        with driver.session() as session:
            yield session
    finally:
        driver.close()


def sok_belagg(fraga: str, top_k: int = 10) -> list[tuple[str, int]]:
    """Hybridsök sidor för ett belägg; varje (stam, sida) en gång, i träffordning."""
    from ontologi import run  # noqa: PLC0415 — tung import (LanceDB, modell) bara vid sökning

    return list(dict.fromkeys(run._default_search([fraga], top_k)))


def _dokument(stem: str) -> tuple[str, str]:
    """Nr och titel ur filstammen (nr faller tillbaka på stammen)."""
    meta = dokumentmeta.parse_stem(stem)
    return meta.nr or stem, meta.titel


def _etikett(h: Ankarhandelse, felaktiga: int) -> str:
    belagg = f"{len(h.belagg)} belägg" if h.belagg else "obelagd"
    varning = f" · ⚠ {felaktiga} belägg stämmer inte" if felaktiga else ""
    return f"{h.namn} · {h.tid_fran}–{h.tid_till} · {belagg}{varning}"


def _felaktiga_belagg(handelser: Sequence[Ankarhandelse], text_dir: Path) -> dict[str, int]:
    """Antal belägg per händelse som inte längre stämmer mot sidtexten."""
    fel = {h.id: sum(check_belagg(b, text_dir) != "ok" for b in h.belagg) for h in handelser}
    if any(fel.values()):
        LOG.debug("Belägg som inte stämmer: %s", {k: n for k, n in fel.items() if n})
    return fel


def _meddela(slag: str, text: str) -> None:
    """Spara ett meddelande som visas efter omkörningen (toast, caption eller varning)."""
    st.session_state.setdefault(_MEDDELANDEN, []).append((slag, text))


def _visa_meddelanden() -> None:
    for slag, text in st.session_state.pop(_MEDDELANDEN, []):
        if slag == "toast":
            st.toast(text)
        elif slag == "caption":
            st.caption(text)
        else:
            st.warning(text)


def _synka_graf(root: Path, graf: Callable[[], AbstractContextManager[Any]]) -> None:
    """Uppdatera grafens referensnoder; ett fel här är aldrig ett misslyckat sparande."""
    try:
        with graf() as session:
            if session is None:
                LOG.warning("Grafen uppdaterades inte efter sparande: feltyp=ingen anslutning")
                _meddela("warning", GRAF_EJ_UPPDATERAD)
                return
            saknas = load_graph.sync_reference_nodes(session, config.load_config(root))
    except Exception as exc:  # noqa: BLE001 — grafen får vara nere
        LOG.warning("Grafen uppdaterades inte efter sparande: feltyp=%s", type(exc).__name__)
        _meddela("warning", GRAF_EJ_UPPDATERAD)
        return
    if saknas > 0:
        LOG.warning("%d belägg fick ingen kant i grafen: sidan saknas (kör load-documents)", saknas)
        _meddela("warning", f"{saknas} belägg pekar på sidor som saknas i grafen — "
                            "kör load-documents.")
    LOG.debug("Grafens referensnoder uppdaterade efter sparande")


def _inaktuella_sidor(handelser: Sequence[Ankarhandelse], root: Path) -> tuple[int, str]:
    """Antal sidor som just den här ändringen gör inaktuella, och nya fingeravtrycket.

    Nuvarande fingeravtryck räknas ur den sparade listan. Är det nya lika med det
    (ett byte som bara rör tider eller belägg) blir inget inaktuellt: 0. Annars räknas
    bara rader extraherade med det nuvarande avtrycket — rader som redan är inaktuella
    efter en tidigare ändring räknas inte igen. Saknad databas eller tabell ger 0.
    """
    try:
        cfg = config.load_config(root)
        nuvarande = config.handelser_fingeravtryck(cfg)
        nytt = config.handelser_fingeravtryck(
            dataclasses.replace(cfg, handelser=tuple(handelser)))
        if nytt == nuvarande:
            LOG.debug("Förvarning behövs inte: fingeravtrycket är oförändrat (%s)", nytt[:12])
            return 0, nytt
        conn = db.connect()
        try:
            antal = db.extraktioner_med_handelser_fp(conn, nuvarande)
        finally:
            conn.close()
    except (sqlite3.Error, ValueError, OSError) as exc:
        LOG.debug("Förvarning hoppades över: feltyp=%s orsak=%s", type(exc).__name__, exc)
        return 0, ""
    LOG.debug("Förvarning: %d extraherade sidor (avtryck %s) skulle bli inaktuella",
              antal, nuvarande[:12])
    return antal, nytt


def _bekrafta_inaktuella(handelser: Sequence[Ankarhandelse], root: Path) -> bool:
    """Visa förvarningen och kräv ett andra tryck på samma sparknapp.

    Formulär ser bara sina värden vid tryck, så första trycket avvisas med
    varningen och minns listans fingeravtryck; samma ändring sparas vid andra
    trycket. En ändrad lista ger ett nytt fingeravtryck och alltså ny varning.
    """
    antal, fp = _inaktuella_sidor(handelser, root)
    if antal == 0:
        st.session_state.pop(_FP_BEKRAFTAT, None)
        return True
    if st.session_state.get(_FP_BEKRAFTAT) == fp:
        st.session_state.pop(_FP_BEKRAFTAT, None)
        return True
    st.session_state[_FP_BEKRAFTAT] = fp
    st.warning(f"Ändringen gör {antal} extraherade sidor inaktuella — de extraheras om vid "
               "nästa körning (granskade sidor bara med --force).")
    st.caption("Tryck på samma knapp igen för att spara ändå.")
    return False


def _spara(
    handelser: Sequence[Ankarhandelse],
    *,
    forvantad: str,
    root: Path,
    graf: Callable[[], AbstractContextManager[Any]],
    handelse_id: str,
    atgard: str,
    notis: str,
    caption: str | None = None,
) -> bool:
    """Skriv filen; vid fel visas felet och inget skrivs. Lyckat → omkörning."""
    if not _bekrafta_inaktuella(handelser, root):
        LOG.debug("Sparande väntar på bekräftelse: händelse=%s åtgärd=%s", handelse_id, atgard)
        return False
    try:
        ny_hash = save_handelser(handelser, expected_hash=forvantad, root=root)
    except (HandelserKonflikt, ValueError) as exc:
        LOG.debug("Sparande avvisades: händelse=%s åtgärd=%s orsak=%s", handelse_id, atgard, exc)
        st.error(markdown_text(str(exc)))
        return False
    except OSError as exc:
        LOG.error("Händelsefilen kunde inte skrivas: händelse=%s åtgärd=%s fel=%s",
                  handelse_id, atgard, exc)
        errors_log.log_error("mordnatten", "ankarhandelser.json", str(exc))
        st.error(markdown_text(f"Händelsefilen kunde inte skrivas: {exc}"))
        return False
    LOG.debug("Händelsefilen sparad: händelse=%s åtgärd=%s", handelse_id, atgard)
    st.session_state["handelser_hash"] = ny_hash
    _meddela("toast", notis)
    if caption:
        _meddela("caption", caption)
    _synka_graf(root, graf)
    st.rerun()
    return True  # nås inte; st.rerun avbryter körningen


def _ersatt(handelser: Sequence[Ankarhandelse], ny: Ankarhandelse) -> list[Ankarhandelse]:
    return [ny if h.id == ny.id else h for h in handelser]


def render_handelser(
    *,
    root: Path,
    text_dir: Path,
    graf: Callable[[], AbstractContextManager[Session | None]],
) -> None:
    """Rita händelseväljaren, rättningen, beläggen och tilläggen för en händelse.

    Händelserna läses ur ``root`` *efter* att filens hash tagits: en skrivning
    däremellan ger då en falsk konflikt vid sparandet, aldrig en missad.
    """
    _visa_meddelanden()
    # Hashen som gäller för det användaren ser: sparas i slutet av varje körning,
    # så att en ändring mellan visning och sparande upptäcks som konflikt.
    try:
        nu_hash = file_hash(root)
        cfg = config.load_config(root)
    except (ValueError, OSError) as exc:
        LOG.warning("Händelsefilen kunde inte läsas: root=%s feltyp=%s fel=%s",
                    root, type(exc).__name__, exc)
        st.error(markdown_text(f"Händelsefilen kunde inte läsas: {exc}"))
        return
    forvantad = st.session_state.get("handelser_hash", nu_hash)
    handelser = list(cfg.handelser)
    sorterade = sorted(handelser, key=lambda h: h.ordning)
    per_id = {h.id: h for h in handelser}

    if cfg.obelagda:
        st.warning(markdown_text(
            "Obelagda händelser: " + ", ".join(per_id[i].namn for i in cfg.obelagda)))

    felaktiga = _felaktiga_belagg(handelser, text_dir)
    ids = [h.id for h in sorterade]
    if (ny := st.session_state.pop(_NY_VAL, None)) in ids:
        st.session_state["handelse_val"] = ny
    elif st.session_state.get("handelse_val") not in ids:
        st.session_state["handelse_val"] = ids[0]
    valt = st.selectbox("Händelse", ids, key="handelse_val",
                        format_func=lambda i: _etikett(per_id[i], felaktiga[i]))
    h = per_id[valt]
    LOG.debug("Vald händelse: id=%s belägg=%d", h.id, len(h.belagg))
    spara: dict[str, Any] = {"forvantad": forvantad, "root": root, "graf": graf}

    _ratta(h, handelser, spara, version=nu_hash[:12])
    _belagg(h, handelser, spara, text_dir=text_dir, root=root)
    _lagg_till_belagg(h, handelser, spara, text_dir=text_dir, root=root)
    _ta_bort(h, handelser, spara)
    _ny_handelse(sorterade, handelser, spara)
    st.session_state["handelser_hash"] = nu_hash


def _ratta(h: Ankarhandelse, handelser: list[Ankarhandelse], spara: dict[str, Any], *,
           version: str) -> None:
    st.subheader("Rätta händelsen")
    with st.form("handelse_form"):
        # Nycklar per händelse och filversion: ett misslyckat sparande följer inte med
        # till en annan händelse med samma värden, och en nycklad widget struntar i
        # ändrat ``value`` — utan filens hash i nyckeln visades en ändring gjord
        # utanför sidan aldrig och skrevs sedan över.
        nyckel = f"{h.id}_{version}"
        namn = st.text_input("Namn", value=h.namn, key=f"ratta_namn_{nyckel}")
        fran = st.text_input("Tid från (HH:MM)", value=h.tid_fran, key=f"ratta_fran_{nyckel}")
        till = st.text_input("Tid till (HH:MM)", value=h.tid_till, key=f"ratta_till_{nyckel}")
        beskrivning = st.text_area("Beskrivning", value=h.beskrivning,
                                   key=f"ratta_beskrivning_{nyckel}")
        skicka = st.form_submit_button("Spara händelsen")
    if skicka:
        ny = dataclasses.replace(h, namn=namn.strip(), tid_fran=fran.strip(),
                                 tid_till=till.strip(), beskrivning=beskrivning.strip())
        _spara(_ersatt(handelser, ny), **spara, handelse_id=h.id, atgard="ändrad",
               notis="Händelsen sparad.")


def _belagg(h: Ankarhandelse, handelser: list[Ankarhandelse], spara: dict[str, Any], *,
            text_dir: Path, root: Path) -> None:
    st.subheader("Belägg")
    if not h.belagg:
        st.info("Händelsen har inga belägg ännu.")
    for i, b in enumerate(h.belagg):
        nr, titel = _dokument(b.stem)
        with st.container(border=True):
            render_source(b.stem, b.sida, b.citat, rubrik=f"Nr {nr} · {titel}",
                          text_dir=text_dir, root=root)
            if b.anteckning:
                st.caption(markdown_text(b.anteckning))
            if st.button("Ta bort belägg", key=f"ta_bort_belagg_{h.id}_{i}"):
                ny = dataclasses.replace(h, belagg=h.belagg[:i] + h.belagg[i + 1:])
                _spara(_ersatt(handelser, ny), **spara, handelse_id=h.id,
                       atgard=f"belägg borttaget ({b.stem} s. {b.sida})",
                       notis="Belägget borttaget.")


def _lagg_till_belagg(h: Ankarhandelse, handelser: list[Ankarhandelse], spara: dict[str, Any],
                      *, text_dir: Path, root: Path) -> None:
    rev = st.session_state.get(_BELAGG_REV, 0)
    # Fält och träffar per händelse, så att inget skrivet för en händelse läggs till en annan.
    nyckel = f"{h.id}_{rev}"
    traffar_nyckel = f"belagg_traffar_{h.id}"
    with st.expander("Lägg till belägg", expanded=not h.belagg):
        fraga = st.text_input("Sökfråga", key=f"belagg_fraga_{nyckel}")
        if st.button("Sök", key=f"belagg_sok_{nyckel}") and fraga.strip():
            try:
                traffar = sok_belagg(fraga.strip())
            except Exception as exc:  # noqa: BLE001 — index eller modell saknas
                LOG.warning("Beläggsökning misslyckades: feltyp=%s", type(exc).__name__)
                st.error("Sökningen misslyckades — kontrollera att arkivet är indexerat.")
                traffar = []
            LOG.debug("Beläggsökning: fråga=%r träffar=%d", fraga.strip(), len(traffar))
            st.session_state[traffar_nyckel] = traffar
        traffar = st.session_state.get(traffar_nyckel, [])
        val: tuple[str, int] | None = None
        if traffar:
            def traff_etikett(t: tuple[str, int]) -> str:
                nr, titel = _dokument(t[0])
                etikett: str = markdown_text(f"Nr {nr} · sida {t[1]} · {titel}")
                return etikett

            val = st.radio("Träff", traffar, index=None, format_func=traff_etikett,
                           key=f"belagg_traff_{nyckel}")
        st.caption("Eller ange sidan själv:")
        stam = st.text_input("Stam", key=f"belagg_stam_{nyckel}").strip()
        sida = st.number_input("Sida", min_value=1, step=1, value=None, key=f"belagg_sida_{nyckel}")
        if stam:
            val = (stam, int(sida)) if sida is not None else None
        if val is None:
            return
        stem, nr_sida = val
        nr, titel = _dokument(stem)
        render_source(stem, nr_sida, "", rubrik=f"Nr {nr} · {titel}", text_dir=text_dir, root=root)
        citat = st.text_area("Citat (klistra in ordagrant ur sidan)", key=f"belagg_citat_{nyckel}")
        anteckning = st.text_input("Anteckning", key=f"belagg_anteckning_{nyckel}").strip()
        if st.button("Lägg till", key=f"belagg_lagg_till_{nyckel}"):
            try:
                b = make_belagg(stem, nr_sida, citat, anteckning or None, text_dir)
            except ValueError as exc:
                LOG.debug("Belägg avvisades: händelse=%s stam=%s sida=%d orsak=%s",
                          h.id, stem, nr_sida, exc)
                st.error(markdown_text(str(exc)))
                return
            ny = dataclasses.replace(h, belagg=(*h.belagg, b))
            # Nya nycklar efter sparandet tömmer fälten till nästa belägg.
            st.session_state[_BELAGG_REV] = rev + 1
            st.session_state.pop(traffar_nyckel, None)
            if not _spara(_ersatt(handelser, ny), **spara, handelse_id=h.id,
                          atgard=f"belägg tillagt ({stem} s. {nr_sida})",
                          notis="Belägget sparat."):
                st.session_state[_BELAGG_REV] = rev


def _ta_bort(h: Ankarhandelse, handelser: list[Ankarhandelse], spara: dict[str, Any]) -> None:
    st.subheader("Ta bort händelsen")
    bekraftad = st.checkbox(markdown_text(f"Jag vill ta bort {h.namn}"), key=f"ta_bort_bekraftelse_{h.id}")
    if st.button("Ta bort händelse", disabled=bool(h.belagg) or not bekraftad,
                 help="Ta bort beläggen först." if h.belagg else None,
                 key=f"ta_bort_handelse_{h.id}"):
        try:
            kvar = remove_event(handelser, h.id)
        except ValueError as exc:
            st.error(markdown_text(str(exc)))
            return
        _spara(kvar, **spara, handelse_id=h.id, atgard="borttagen", notis="Händelsen borttagen.")


def _ny_handelse(sorterade: list[Ankarhandelse], handelser: list[Ankarhandelse],
                 spara: dict[str, Any]) -> None:
    nasta = max((h.ordning for h in sorterade), default=0) + 1
    # Fälten töms bara efter lyckat sparande (nya nycklar); ett avvisat sparande
    # behåller det skrivna så att det kan rättas.
    rev = st.session_state.get(_NY_REV, 0)
    with st.expander("Lägg till händelse"), st.form("ny_handelse_form"):
        namn = st.text_input("Nytt namn", key=f"ny_namn_{rev}").strip()
        fran = st.text_input("Ny tid från (HH:MM)", key=f"ny_fran_{rev}").strip()
        till = st.text_input("Ny tid till (HH:MM)", key=f"ny_till_{rev}").strip()
        beskrivning = st.text_area("Ny beskrivning", key=f"ny_beskrivning_{rev}").strip()
        ordning = st.number_input("Ordning", value=nasta, step=1, key=f"ny_ordning_{rev}")
        skicka = st.form_submit_button("Skapa händelse")
    if not skicka:
        return
    try:
        hid = new_event_id(namn, (h.id for h in handelser))
    except ValueError as exc:
        st.error(markdown_text(str(exc)))
        return
    ny = Ankarhandelse(hid, namn, int(ordning), fran, till, beskrivning, ())
    st.session_state[_NY_VAL] = hid
    st.session_state[_NY_REV] = rev + 1
    if not _spara([*handelser, ny], **spara, handelse_id=hid, atgard="skapad",
                  notis="Händelsen skapad.", caption=f"id: {hid}"):
        st.session_state.pop(_NY_VAL, None)
        st.session_state[_NY_REV] = rev
